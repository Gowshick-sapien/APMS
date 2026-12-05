"""Integration tests for Deliverable D2.13 EventBus, OutboxRelay, deduplication, and Kafka parity."""

from __future__ import annotations

import ast
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from apms.config import Settings
from apms.db.models import Base, OutboxEventRow, ProcessedEventRow
from apms.db.session import create_db_engine, create_session_factory
from apms.messaging import (
    EventBus,
    EventEnvelope,
    IdempotentEventConsumer,
    InMemoryEventBus,
    KafkaEventBus,
    KafkaTopicConsumer,
    OutboxRelay,
    OutboxRepository,
    build_event_bus,
)


async def test_outbox_uncommitted_isolation_retry_backoff_and_delivery(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'outbox_d213.db'}")
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    repo = OutboxRepository()
    bus = InMemoryEventBus()
    relay = OutboxRelay(
        session_factory=factory,
        event_bus=bus,
        max_retries=3,
        base_backoff_seconds=0.001,
        max_backoff_seconds=0.01,
    )

    # 1. Enqueue inside an open UNCOMMITTED transaction -> relay must see 0 rows!
    uncommitted_session = factory()
    try:
        repo.enqueue(
            uncommitted_session,
            simulation_run_id="RUN-MSG",
            client_id="CLT-001",
            topic="trade.proposals",
            event_type="TRADE_PROPOSED",
            payload={"step": "uncommitted"},
        )
        res_uncommitted = await relay.flush_once(simulation_run_id="RUN-MSG")
        assert res_uncommitted.polled == 0
        assert res_uncommitted.published == 0
        assert bus.published_events() == []
        uncommitted_session.commit()
    finally:
        uncommitted_session.close()

    # 2. Enqueue second event on committed session with transient broker failure -> retry_count increments.
    with factory() as s:
        repo.enqueue(
            s,
            simulation_run_id="RUN-MSG",
            client_id="CLT-001",
            topic="trade.decisions",
            event_type="TRADE_AUTHORIZED",
            payload={"step": "committed"},
        )
        s.commit()

    bus.inject_transient_failures(1)
    res_fail = await relay.flush_once(simulation_run_id="RUN-MSG")
    assert res_fail.polled == 2
    assert res_fail.failed == 1
    assert res_fail.published == 1

    # Verify exponential backoff calculation & retry persistence.
    assert relay.compute_backoff_seconds(1) == pytest.approx(0.001)
    assert relay.compute_backoff_seconds(2) == pytest.approx(0.002)
    with factory() as s:
        rows = list(s.scalars(select(OutboxEventRow).order_by(OutboxEventRow.client_event_seq)).all())
        assert rows[0].retry_count == 1
        assert rows[0].published_at is None
        assert rows[0].last_error is not None
        assert rows[1].published_at is not None

    # Second pass publishes previously failed event cleanly and clears last_error.
    res_recover = await relay.flush_until_drained(simulation_run_id="RUN-MSG")
    assert res_recover.published == 1
    assert res_recover.failed == 0
    assert len(bus.published_events()) == 2
    with factory() as s:
        rows_after = list(s.scalars(select(OutboxEventRow).order_by(OutboxEventRow.client_event_seq)).all())
        assert all(r.published_at is not None for r in rows_after)
        assert rows_after[0].last_error is None


def test_consumer_deduplication_and_cross_topic_out_of_order_detection(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'consumer_d213.db'}")
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    consumer = IdempotentEventConsumer(consumer_group="apms-audit-consumer")

    ev1 = EventEnvelope(
        event_id=uuid4(),
        simulation_run_id="RUN-MSG",
        client_id="CLT-002",
        client_event_seq=1,
        topic="portfolio.events",
        event_type="PORTFOLIO_REVIEW_REQUIRED",
        payload={},
        created_utc=datetime.now(UTC),
    )
    ev2 = EventEnvelope(
        event_id=uuid4(),
        simulation_run_id="RUN-MSG",
        client_id="CLT-002",
        client_event_seq=2,
        causation_id=ev1.event_id,
        topic="trade.decisions",
        event_type="TRADE_AUTHORIZED",
        payload={},
        created_utc=datetime.now(UTC),
    )
    ev3 = EventEnvelope(
        event_id=uuid4(),
        simulation_run_id="RUN-MSG",
        client_id="CLT-002",
        client_event_seq=3,
        causation_id=ev2.event_id,
        topic="trade.executions",
        event_type="TRADE_EXECUTED",
        payload={},
        created_utc=datetime.now(UTC),
    )

    processed_log: list[int] = []
    with factory() as s:
        # 1. Normal seq=1 accepted once.
        r1 = consumer.consume(s, ev1, on_accept=lambda e: processed_log.append(e.client_event_seq))
        assert r1.accepted is True and r1.duplicate is False and r1.gap_detected is False

        # 2. Duplicate delivery of ev1 yields 0 double processing.
        r1_dup = consumer.consume(s, ev1, on_accept=lambda e: processed_log.append(e.client_event_seq))
        assert r1_dup.accepted is False and r1_dup.duplicate is True

        # 3. Cross-topic arrival: ev3 (seq=3 on trade.executions) arrives BEFORE ev2 (seq=2 on trade.decisions).
        r3 = consumer.consume(s, ev3, on_accept=lambda e: processed_log.append(e.client_event_seq))
        assert r3.accepted is True
        assert r3.gap_detected is True
        assert r3.expected_seq == 2
        assert consumer.contiguous_seq_for("CLT-002") == 1

        # 4. Out-of-order delayed ev2 arrives -> out_of_order=True, contiguous advances smoothly to 3.
        r2 = consumer.consume(s, ev2, on_accept=lambda e: processed_log.append(e.client_event_seq))
        assert r2.accepted is True
        assert r2.out_of_order is True
        assert consumer.contiguous_seq_for("CLT-002") == 3
        s.commit()

        assert processed_log == [1, 3, 2]
        assert s.scalar(select(func.count()).select_from(ProcessedEventRow)) == 3


def test_dual_mode_bus_protocol_parity_and_boundaries() -> None:
    mem_bus = build_event_bus(Settings(event_bus_backend="memory"))
    kafka_bus = build_event_bus(Settings(event_bus_backend="kafka", kafka_bootstrap_servers="localhost:9092"))
    assert isinstance(mem_bus, InMemoryEventBus)
    assert isinstance(kafka_bus, KafkaEventBus)
    assert isinstance(mem_bus, EventBus)
    assert isinstance(kafka_bus, EventBus)

    for py_file in Path("src/apms/messaging").glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        mods = [
            *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
            *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
        ]
        assert not any(m.startswith(("apms.data.generator", "apms.agents")) for m in mods)


async def test_live_kafka_kraft_parity_when_configured(tmp_path: Path) -> None:
    bootstrap = os.environ.get("APMS_TEST_KAFKA_BOOTSTRAP")
    if not bootstrap:
        pytest.skip("Set APMS_TEST_KAFKA_BOOTSTRAP to verify live Kafka KRaft transport parity.")

    engine = create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'kafka_live.db'}")
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)

    bus = KafkaEventBus(bootstrap_servers=bootstrap)
    consumer = KafkaTopicConsumer(
        bootstrap_servers=bootstrap,
        topics=["trade.executions"],
        consumer_group=f"apms-test-{uuid4().hex[:8]}",
        session_factory=factory,
    )
    ev = EventEnvelope(
        event_id=uuid4(),
        simulation_run_id="RUN-KAFKA-LIVE",
        client_id="CLT-001",
        client_event_seq=1,
        topic="trade.executions",
        event_type="TRADE_EXECUTED",
        payload={"ok": True},
        created_utc=datetime.now(UTC),
    )

    await bus.start()
    await consumer.start()
    try:
        await bus.publish(ev)
        seen: list[EventEnvelope] = []
        for _ in range(45):
            batch = await consumer.poll_and_process(timeout_ms=400)
            seen.extend(res.envelope for res in batch if res.accepted)
            if any(x.event_id == ev.event_id for x in seen):
                break
        assert any(x.event_id == ev.event_id and x.client_id == "CLT-001" for x in seen)
    finally:
        await consumer.stop()
        await bus.stop()
