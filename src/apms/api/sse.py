"""Server-Sent Events (SSE) hub translating EventBus & Outbox telemetry to browsers (D3.5)."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from apms.db.models import OutboxEventRow
from apms.messaging.event_bus import EventBus
from apms.messaging.schemas import APMS_TOPICS, EventEnvelope, TopicName

sse_router = APIRouter(tags=["stream"])


def format_sse_frame(*, event: str, data: Mapping[str, Any], event_id: str | None = None) -> str:
    """Format a standards-compliant RFC 8895 Server-Sent Event frame."""
    lines: list[str] = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    payload_str = json.dumps(dict(data), default=str, separators=(",", ":"))
    lines.append(f"data: {payload_str}")
    return "\n".join(lines) + "\n\n"


class TelemetryStreamHub:
    """Thread-safe async pub/sub broadcaster linking EventBus/Outbox updates to HTTP SSE clients."""

    def __init__(self, *, history_limit: int = 200) -> None:
        self._history: deque[dict[str, Any]] = deque(maxlen=history_limit)
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._attached_buses: set[int] = set()

    def attach_event_bus(self, event_bus: EventBus) -> None:
        """Subscribe once to all domain topics on an EventBus instance without exposing Kafka directly."""
        bus_id = id(event_bus)
        if bus_id in self._attached_buses:
            return
        self._attached_buses.add(bus_id)

        def _on_envelope(env: EventEnvelope) -> None:
            self.publish_event(
                event_type=env.event_type,
                event_id=str(env.event_id),
                payload={
                    "simulation_run_id": env.simulation_run_id,
                    "client_id": env.client_id,
                    "client_event_seq": env.client_event_seq,
                    "topic": env.topic,
                    "event_type": env.event_type,
                    "created_utc": env.created_utc.isoformat(),
                    **env.payload,
                },
            )

        for topic in APMS_TOPICS:
            event_bus.subscribe(cast(TopicName, topic), _on_envelope)

    def publish_event(
        self,
        *,
        event_type: str,
        payload: Mapping[str, Any],
        event_id: str | None = None,
    ) -> dict[str, Any]:
        """Broadcast one JSON event frame to all active SSE subscriber queues."""
        record = {
            "event_id": event_id or str(uuid4()),
            "event_type": event_type,
            "timestamp": datetime.now(UTC).isoformat(),
            "payload": dict(payload),
        }
        self._history.append(record)
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for q in self._subscribers:
            try:
                q.put_nowait(record)
            except asyncio.QueueFull:
                stale.append(q)
        for q in stale:
            self._subscribers.discard(q)
        return record

    def recent_events(self, limit: int = 50) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        return list(self._history)[-limit:]

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)


@sse_router.get("/api/v1/stream/events")
async def stream_events(
    request: Request,
    run_id: str | None = Query(default=None),
    replay_limit: int = Query(default=20, ge=0, le=200),
    max_events: int | None = Query(default=None, ge=1, le=500),
    heartbeat_sec: float = Query(default=15.0, ge=0.1, le=60.0),
) -> StreamingResponse:
    """Stream Outbox/EventBus telemetry updates as RFC 8895 text/event-stream frames."""
    runtime = request.app.state.apms_runtime
    hub: TelemetryStreamHub = runtime.stream_hub

    async def event_generator() -> AsyncIterator[str]:
        sent = 0
        seen_ids: set[str] = set()
        q = hub.subscribe()
        try:
            # 1. Replay persisted OutboxEventRow tail + hub history cleanly.
            if replay_limit > 0:
                with runtime.session_factory() as db:
                    stmt = select(OutboxEventRow).order_by(OutboxEventRow.created_utc.desc()).limit(replay_limit)
                    if run_id is not None:
                        stmt = stmt.where(OutboxEventRow.simulation_run_id == run_id)
                    rows = list(reversed(db.scalars(stmt).all()))
                for row in rows:
                    eid = str(row.event_id)
                    seen_ids.add(eid)
                    yield format_sse_frame(
                        event=row.event_type,
                        event_id=eid,
                        data={
                            "simulation_run_id": row.simulation_run_id,
                            "client_id": row.client_id,
                            "client_event_seq": row.client_event_seq,
                            "topic": row.topic,
                            "event_type": row.event_type,
                            "created_utc": row.created_utc.isoformat(),
                            "payload": row.payload,
                        },
                    )
                    sent += 1
                    if max_events is not None and sent >= max_events:
                        return

                for item in hub.recent_events(replay_limit):
                    eid = str(item["event_id"])
                    if eid in seen_ids:
                        continue
                    item_run = item["payload"].get("simulation_run_id")
                    if run_id is not None and item_run != run_id:
                        continue
                    seen_ids.add(eid)
                    yield format_sse_frame(
                        event=str(item["event_type"]),
                        event_id=eid,
                        data=item["payload"],
                    )
                    sent += 1
                    if max_events is not None and sent >= max_events:
                        return

            # Emit an immediate status/ready frame so streams always flush headers/body promptly.
            yield format_sse_frame(
                event="STREAM_CONNECTED",
                event_id=str(uuid4()),
                data={
                    "event_bus_backend": runtime.settings.event_bus_backend,
                    "run_id": run_id,
                    "replayed": sent,
                },
            )
            sent += 1
            if max_events is not None and sent >= max_events:
                return

            # 2. Live push loop until client disconnect or max_events reached.
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(q.get(), timeout=heartbeat_sec)
                except TimeoutError:
                    yield format_sse_frame(
                        event="HEARTBEAT",
                        data={"event_bus_backend": runtime.settings.event_bus_backend, "run_id": run_id},
                    )
                    sent += 1
                    if max_events is not None and sent >= max_events:
                        break
                    continue

                eid = str(item["event_id"])
                if eid in seen_ids:
                    continue
                item_run = item["payload"].get("simulation_run_id")
                if run_id is not None and item_run != run_id:
                    continue
                seen_ids.add(eid)
                yield format_sse_frame(
                    event=str(item["event_type"]),
                    event_id=eid,
                    data=item["payload"],
                )
                sent += 1
                if max_events is not None and sent >= max_events:
                    break
        finally:
            hub.unsubscribe(q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


__all__ = ["TelemetryStreamHub", "format_sse_frame", "sse_router"]
