"""Canonical causal event envelope and consumer deduplication schemas (Deliverable D2.13)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

APMS_TOPICS: tuple[str, ...] = (
    "market.events",
    "portfolio.events",
    "trade.proposals",
    "trade.decisions",
    "trade.executions",
    "system.audit",
)

TopicName = Literal[
    "market.events",
    "portfolio.events",
    "trade.proposals",
    "trade.decisions",
    "trade.executions",
    "system.audit",
]


class EventEnvelope(BaseModel):
    """Causal event envelope partitioning client streams by client_id with monotonic sequence."""

    model_config = ConfigDict(frozen=True)

    event_id: UUID
    simulation_run_id: str = Field(min_length=1)
    client_id: str = Field(min_length=1)
    client_event_seq: int = Field(ge=1)
    causation_id: UUID | None = None
    topic: TopicName
    event_type: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    created_utc: datetime


class ConsumerProcessResult(BaseModel):
    """Deduplication and cross-topic sequence-continuity verdict for a consumed event."""

    model_config = ConfigDict(frozen=True)

    accepted: bool
    duplicate: bool
    out_of_order: bool
    gap_detected: bool
    expected_seq: int = Field(ge=1)
    observed_seq: int = Field(ge=1)
    envelope: EventEnvelope


__all__ = [
    "APMS_TOPICS",
    "ConsumerProcessResult",
    "EventEnvelope",
    "TopicName",
]
