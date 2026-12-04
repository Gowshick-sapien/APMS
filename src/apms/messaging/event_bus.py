"""Protocol-identical dual-mode EventBus abstraction and InMemoryEventBus (D2.13)."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Sequence
from typing import Protocol, runtime_checkable

from apms.config import Settings, get_settings
from apms.messaging.schemas import EventEnvelope, TopicName

EventHandler = Callable[[EventEnvelope], Awaitable[None] | None]


@runtime_checkable
class EventBus(Protocol):
    """Unified async event transport protocol backed cleanly by InMemory or Kafka KRaft."""

    async def start(self) -> None:
        """Initialize transport resources."""
        ...

    async def stop(self) -> None:
        """Flush pending writes and release transport resources cleanly."""
        ...

    async def publish(self, envelope: EventEnvelope) -> None:
        """Publish one EventEnvelope and await delivery acknowledgement."""
        ...

    async def publish_batch(self, envelopes: Sequence[EventEnvelope]) -> None:
        """Publish an ordered batch of EventEnvelopes."""
        ...

    def subscribe(self, topic: TopicName, handler: EventHandler) -> None:
        """Register an event handler for one APMS topic."""
        ...


class InMemoryEventBus:
    """Deterministic offline EventBus matching Kafka partition ordering per topic & client."""

    def __init__(self) -> None:
        self._started: bool = False
        self._published: list[EventEnvelope] = []
        self._by_topic: dict[TopicName, list[EventEnvelope]] = {}
        self._handlers: dict[TopicName, list[EventHandler]] = {}
        self._fail_next_publishes: int = 0

    async def start(self) -> None:
        self._started = True

    async def stop(self) -> None:
        self._started = False

    def inject_transient_failures(self, count: int) -> None:
        """Test helper simulating transient broker failures for OutboxRelay retry verification."""
        self._fail_next_publishes = max(0, count)

    async def publish(self, envelope: EventEnvelope) -> None:
        if not self._started:
            await self.start()
        if self._fail_next_publishes > 0:
            self._fail_next_publishes -= 1
            raise ConnectionError("Simulated transient InMemoryEventBus publish failure.")

        self._published.append(envelope)
        self._by_topic.setdefault(envelope.topic, []).append(envelope)

        for handler in self._handlers.get(envelope.topic, ()):
            maybe_coro = handler(envelope)
            if inspect.isawaitable(maybe_coro):
                await maybe_coro

    async def publish_batch(self, envelopes: Sequence[EventEnvelope]) -> None:
        for env in envelopes:
            await self.publish(env)

    def subscribe(self, topic: TopicName, handler: EventHandler) -> None:
        self._handlers.setdefault(topic, []).append(handler)

    def published_events(self, topic: TopicName | None = None) -> list[EventEnvelope]:
        if topic is None:
            return list(self._published)
        return list(self._by_topic.get(topic, ()))

    def clear(self) -> None:
        self._published.clear()
        self._by_topic.clear()


def build_event_bus(settings: Settings | None = None) -> EventBus:
    """Construct InMemoryEventBus or KafkaEventBus from configured EVENT_BUS_BACKEND."""
    cfg = get_settings() if settings is None else settings
    if cfg.event_bus_backend == "kafka":
        from apms.messaging.kafka_producer import KafkaEventBus

        return KafkaEventBus(bootstrap_servers=cfg.kafka_bootstrap_servers)
    return InMemoryEventBus()


__all__ = [
    "EventBus",
    "EventHandler",
    "InMemoryEventBus",
    "build_event_bus",
]
