"""Kafka KRaft EventBus producer wrapper implementing EventBus protocol (D2.13)."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from aiokafka import AIOKafkaProducer  # type: ignore[import-untyped]

from apms.messaging.event_bus import EventHandler
from apms.messaging.schemas import EventEnvelope, TopicName


def _serialize_utf8(value: str) -> bytes:
    return value.encode("utf-8")


class KafkaEventBus:
    """AIOKafkaProducer-backed EventBus partitioned by client_id with broker-ack guarantees."""

    def __init__(
        self,
        *,
        bootstrap_servers: str = "localhost:9092",
        acks: str = "all",
    ) -> None:
        self._bootstrap_servers = bootstrap_servers
        self._acks = acks
        self._producer: AIOKafkaProducer | None = None
        self._handlers: dict[TopicName, list[EventHandler]] = {}

    async def start(self) -> None:
        if self._producer is None:
            self._producer = AIOKafkaProducer(
                bootstrap_servers=self._bootstrap_servers,
                acks=self._acks,
                enable_idempotence=(self._acks == "all"),
                key_serializer=_serialize_utf8,
                value_serializer=_serialize_utf8,
            )
            await self._producer.start()

    async def stop(self) -> None:
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None

    async def publish(self, envelope: EventEnvelope) -> None:
        if self._producer is None:
            await self.start()
        assert self._producer is not None
        await self._producer.send_and_wait(
            envelope.topic,
            value=envelope.model_dump_json(),
            key=envelope.client_id,
        )

    async def publish_batch(self, envelopes: Sequence[EventEnvelope]) -> None:
        if not envelopes:
            return
        if self._producer is None:
            await self.start()
        assert self._producer is not None
        producer = self._producer
        await asyncio.gather(
            *(
                producer.send_and_wait(
                    env.topic,
                    value=env.model_dump_json(),
                    key=env.client_id,
                )
                for env in envelopes
            )
        )

    def subscribe(self, topic: TopicName, handler: EventHandler) -> None:
        self._handlers.setdefault(topic, []).append(handler)


__all__ = ["KafkaEventBus"]
