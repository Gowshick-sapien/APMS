"""Idempotent event consumer deduplication, sequence-gap tracker, and AIOKafka consumer (D2.13)."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from aiokafka import AIOKafkaConsumer  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from apms.db.models import ProcessedEventRow, utc_now
from apms.messaging.schemas import ConsumerProcessResult, EventEnvelope, TopicName

EnvelopeCallback = Callable[[ConsumerProcessResult], Awaitable[None] | None]


class IdempotentEventConsumer:
    """Backend-agnostic consumer enforcing (consumer_group, event_id) deduplication & seq checks."""

    def __init__(self, *, consumer_group: str) -> None:
        if not consumer_group:
            raise ValueError("consumer_group cannot be empty.")
        self._consumer_group = consumer_group
        # Tracks highest observed seq & contiguous sequence per client_id for cross-topic gap checks.
        self._contiguous_seq: dict[str, int] = {}
        self._highest_seq: dict[str, int] = {}
        self._seen_seqs: dict[str, set[int]] = {}

    @property
    def consumer_group(self) -> str:
        return self._consumer_group

    def consume(
        self,
        session: Session,
        envelope: EventEnvelope,
        *,
        on_accept: Callable[[EventEnvelope], Any] | None = None,
    ) -> ConsumerProcessResult:
        """Process one EventEnvelope exactly once per (consumer_group, event_id) and track sequence order."""
        existing = session.scalar(
            select(ProcessedEventRow).where(
                ProcessedEventRow.consumer_group == self._consumer_group,
                ProcessedEventRow.event_id == envelope.event_id,
            )
        )
        expected_seq = self._contiguous_seq.get(envelope.client_id, 0) + 1
        if existing is not None:
            return ConsumerProcessResult(
                accepted=False,
                duplicate=True,
                out_of_order=False,
                gap_detected=False,
                expected_seq=expected_seq,
                observed_seq=envelope.client_event_seq,
                envelope=envelope,
            )

        try:
            with session.begin_nested():
                session.add(
                    ProcessedEventRow(
                        consumer_group=self._consumer_group,
                        event_id=envelope.event_id,
                        client_id=envelope.client_id,
                        client_event_seq=envelope.client_event_seq,
                        processed_utc=utc_now(),
                    )
                )
                session.flush()
        except IntegrityError:
            return ConsumerProcessResult(
                accepted=False,
                duplicate=True,
                out_of_order=False,
                gap_detected=False,
                expected_seq=expected_seq,
                observed_seq=envelope.client_event_seq,
                envelope=envelope,
            )

        seen = self._seen_seqs.setdefault(envelope.client_id, set())
        seen.add(envelope.client_event_seq)

        prev_highest = self._highest_seq.get(envelope.client_id, 0)
        out_of_order = envelope.client_event_seq < prev_highest
        gap_detected = envelope.client_event_seq > expected_seq

        if envelope.client_event_seq > prev_highest:
            self._highest_seq[envelope.client_id] = envelope.client_event_seq

        cur_contig = self._contiguous_seq.get(envelope.client_id, 0)
        while (cur_contig + 1) in seen:
            cur_contig += 1
        self._contiguous_seq[envelope.client_id] = cur_contig

        if on_accept is not None:
            on_accept(envelope)

        return ConsumerProcessResult(
            accepted=True,
            duplicate=False,
            out_of_order=out_of_order,
            gap_detected=gap_detected,
            expected_seq=expected_seq,
            observed_seq=envelope.client_event_seq,
            envelope=envelope,
        )

    def contiguous_seq_for(self, client_id: str) -> int:
        """Return highest contiguous client_event_seq observed without gaps."""
        return self._contiguous_seq.get(client_id, 0)


class KafkaTopicConsumer:
    """Async AIOKafkaConsumer adapter piping Kafka records through IdempotentEventConsumer."""

    def __init__(
        self,
        *,
        bootstrap_servers: str,
        topics: Sequence[TopicName],
        consumer_group: str,
        session_factory: sessionmaker[Session],
        auto_offset_reset: str = "earliest",
    ) -> None:
        self._bootstrap_servers = bootstrap_servers
        self._topics = list(topics)
        self._session_factory = session_factory
        self._idempotent = IdempotentEventConsumer(consumer_group=consumer_group)
        self._consumer = AIOKafkaConsumer(
            *self._topics,
            bootstrap_servers=self._bootstrap_servers,
            group_id=consumer_group,
            auto_offset_reset=auto_offset_reset,
            enable_auto_commit=False,
        )

    @property
    def idempotent_consumer(self) -> IdempotentEventConsumer:
        return self._idempotent

    async def start(self) -> None:
        await self._consumer.start()

    async def stop(self) -> None:
        await self._consumer.stop()

    async def poll_and_process(
        self,
        *,
        timeout_ms: int = 500,
        max_records: int = 100,
        callback: EnvelopeCallback | None = None,
    ) -> list[ConsumerProcessResult]:
        """Fetch one batch of Kafka messages, deduplicate into DB, and commit offsets."""
        batch = await self._consumer.getmany(timeout_ms=timeout_ms, max_records=max_records)
        results: list[ConsumerProcessResult] = []
        if not batch:
            return results

        with self._session_factory() as session:
            for records in batch.values():
                for rec in records:
                    envelope = EventEnvelope.model_validate_json(rec.value.decode("utf-8"))
                    res = self._idempotent.consume(session, envelope)
                    results.append(res)
                    if res.accepted and callback is not None:
                        maybe_coro = callback(res)
                        if inspect.isawaitable(maybe_coro):
                            await maybe_coro
            session.commit()

        await self._consumer.commit()
        return results


__all__ = [
    "EnvelopeCallback",
    "IdempotentEventConsumer",
    "KafkaTopicConsumer",
]
