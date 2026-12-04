"""Dual-mode EventBus, causal envelopes, transactional outbox relay, and Kafka adapters."""

from apms.messaging.event_bus import EventBus, EventHandler, InMemoryEventBus, build_event_bus
from apms.messaging.kafka_consumer import IdempotentEventConsumer, KafkaTopicConsumer
from apms.messaging.kafka_producer import KafkaEventBus
from apms.messaging.outbox import OutboxFlushResult, OutboxRelay, OutboxRepository
from apms.messaging.schemas import APMS_TOPICS, ConsumerProcessResult, EventEnvelope, TopicName

__all__ = [
    "APMS_TOPICS",
    "ConsumerProcessResult",
    "EventBus",
    "EventEnvelope",
    "EventHandler",
    "IdempotentEventConsumer",
    "InMemoryEventBus",
    "KafkaEventBus",
    "KafkaTopicConsumer",
    "OutboxFlushResult",
    "OutboxRelay",
    "OutboxRepository",
    "TopicName",
    "build_event_bus",
]
