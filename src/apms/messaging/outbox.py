"""Transactional Outbox repository and exponential-backoff relay (Deliverable D2.13)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import event, func, insert, select, update
from sqlalchemy.orm import Session, sessionmaker

from apms.db.models import OutboxEventRow, utc_now
from apms.messaging.event_bus import EventBus
from apms.messaging.schemas import EventEnvelope, TopicName

_INSERT_OUTBOX_STMT = insert(OutboxEventRow)


@dataclass(frozen=True)
class OutboxFlushResult:
    """Summary of one OutboxRelay polling pass."""

    polled: int
    published: int
    failed: int
    exhausted: int


def _is_postgresql(session: Session) -> bool:
    bind = session.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _row_to_envelope(row: OutboxEventRow) -> EventEnvelope:
    return EventEnvelope(
        event_id=row.event_id,
        simulation_run_id=row.simulation_run_id,
        client_id=row.client_id,
        client_event_seq=row.client_event_seq,
        causation_id=row.causation_id,
        topic=cast(TopicName, row.topic),
        event_type=row.event_type,
        payload=dict(row.payload),
        created_utc=row.created_utc,
    )


class OutboxRepository:
    """Enqueues monotonic per-client outbox records strictly inside caller DB transactions."""

    def enqueue(
        self,
        session: Session,
        *,
        simulation_run_id: str,
        client_id: str,
        topic: TopicName,
        event_type: str,
        payload: Mapping[str, Any],
        causation_id: UUID | None = None,
        event_id: UUID | None = None,
        core_insert: bool = False,
    ) -> OutboxEventRow:
        """Allocate next monotonic client_event_seq and persist unpublished OutboxEventRow."""
        if not session.info.get("_outbox_hooks_installed"):
            session.info["_outbox_hooks_installed"] = True
            event.listen(session, "after_commit", lambda s: s.info.pop("_outbox_seqs", None))
            event.listen(session, "after_rollback", lambda s: s.info.pop("_outbox_seqs", None))

        seq_cache: dict[tuple[str, str], int] = session.info.setdefault("_outbox_seqs", {})
        cache_key = (simulation_run_id, client_id)
        if cache_key in seq_cache:
            next_seq = seq_cache[cache_key] + 1
        else:
            last_seq = (
                session.scalar(
                    select(func.coalesce(func.max(OutboxEventRow.client_event_seq), 0)).where(
                        OutboxEventRow.simulation_run_id == simulation_run_id,
                        OutboxEventRow.client_id == client_id,
                    )
                )
                or 0
            )
            next_seq = int(last_seq) + 1
        seq_cache[cache_key] = next_seq

        resolved_event_id = uuid4() if event_id is None else event_id
        payload_dict = dict(payload)
        created_ts = utc_now()
        row = OutboxEventRow(
            event_id=resolved_event_id,
            simulation_run_id=simulation_run_id,
            client_id=client_id,
            client_event_seq=next_seq,
            causation_id=causation_id,
            topic=topic,
            event_type=event_type,
            payload=payload_dict,
            created_utc=created_ts,
            published_at=None,
            retry_count=0,
            last_error=None,
        )
        if core_insert:
            session.connection().execute(
                _INSERT_OUTBOX_STMT,
                {
                    "event_id": resolved_event_id,
                    "simulation_run_id": simulation_run_id,
                    "client_id": client_id,
                    "client_event_seq": next_seq,
                    "causation_id": causation_id,
                    "topic": topic,
                    "event_type": event_type,
                    "payload": payload_dict,
                    "created_utc": created_ts,
                    "published_at": None,
                    "retry_count": 0,
                    "last_error": None,
                },
            )
            return row
        session.add(row)
        return row


class OutboxRelay:
    """Polls committed unpublished OutboxEventRows, publishes to EventBus, and tracks retries."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        event_bus: EventBus,
        max_retries: int = 5,
        base_backoff_seconds: float = 0.01,
        max_backoff_seconds: float = 1.0,
        batch_size: int = 100,
    ) -> None:
        self._session_factory = session_factory
        self._event_bus = event_bus
        self._max_retries = max_retries
        self._base_backoff_seconds = base_backoff_seconds
        self._max_backoff_seconds = max_backoff_seconds
        self._batch_size = batch_size

    def compute_backoff_seconds(self, retry_count: int) -> float:
        """Compute bounded exponential retry backoff for retry_count >= 1."""
        if retry_count <= 0:
            return 0.0
        delay = self._base_backoff_seconds * (2 ** (retry_count - 1))
        return float(min(self._max_backoff_seconds, delay))

    async def flush_once(self, *, simulation_run_id: str | None = None) -> OutboxFlushResult:
        """Poll committed, unpublished outbox rows and publish them with bounded retry tracking."""
        published = 0
        failed = 0
        exhausted = 0
        backoff_needed: float = 0.0

        with self._session_factory() as session:
            stmt = (
                select(OutboxEventRow)
                .where(
                    OutboxEventRow.published_at.is_(None),
                    OutboxEventRow.retry_count < self._max_retries,
                )
                .order_by(OutboxEventRow.created_utc.asc(), OutboxEventRow.client_event_seq.asc())
                .limit(self._batch_size)
            )
            if simulation_run_id is not None:
                stmt = stmt.where(OutboxEventRow.simulation_run_id == simulation_run_id)
            if _is_postgresql(session):
                stmt = stmt.with_for_update(skip_locked=True)

            rows = list(session.scalars(stmt).all())
            polled = len(rows)

            published_ids: list[UUID] = []
            if rows:
                envelopes = [_row_to_envelope(r) for r in rows]
                results = await asyncio.gather(
                    *(self._event_bus.publish(env) for env in envelopes),
                    return_exceptions=True,
                )
                for row, outcome in zip(rows, results, strict=True):
                    if isinstance(outcome, BaseException):
                        row.retry_count += 1
                        row.last_error = str(outcome)[:1000]
                        failed += 1
                        if row.retry_count >= self._max_retries:
                            exhausted += 1
                        backoff_needed = max(backoff_needed, self.compute_backoff_seconds(row.retry_count))
                    else:
                        published_ids.append(row.event_id)
                        published += 1

            if published_ids:
                pub_ts = utc_now()
                for idx in range(0, len(published_ids), 400):
                    id_chunk = published_ids[idx : idx + 400]
                    session.execute(
                        update(OutboxEventRow)
                        .where(OutboxEventRow.event_id.in_(id_chunk))
                        .values(published_at=pub_ts, last_error=None)
                    )

            session.commit()

        if backoff_needed > 0.0:
            await asyncio.sleep(backoff_needed)

        return OutboxFlushResult(polled=polled, published=published, failed=failed, exhausted=exhausted)

    async def flush_until_drained(
        self,
        *,
        simulation_run_id: str | None = None,
        max_passes: int = 10,
    ) -> OutboxFlushResult:
        """Flush outbox batches repeatedly until unpublished queue drains or max_passes reached."""
        total_polled = 0
        total_published = 0
        total_failed = 0
        total_exhausted = 0

        for _ in range(max_passes):
            res = await self.flush_once(simulation_run_id=simulation_run_id)
            total_polled += res.polled
            total_published += res.published
            total_failed += res.failed
            total_exhausted += res.exhausted
            if res.polled == 0 or (res.polled < self._batch_size and res.failed == 0):
                break
        return OutboxFlushResult(
            polled=total_polled,
            published=total_published,
            failed=total_failed,
            exhausted=total_exhausted,
        )


__all__ = [
    "OutboxFlushResult",
    "OutboxRelay",
    "OutboxRepository",
]
