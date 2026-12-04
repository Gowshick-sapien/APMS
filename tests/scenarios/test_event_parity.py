"""Dual-mode EventBus parity and deterministic fault-injection suite (Deliverable D3.2)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import func, select

import apms.messaging.kafka_consumer as kafka_consumer_mod
import apms.messaging.kafka_producer as kafka_producer_mod
from apms.config import Settings
from apms.data.repositories.portfolio_repo import PortfolioRepository
from apms.db.models import (
    AuditLedgerRow,
    AuthorizationRow,
    ExecutionRow,
    OrderRow,
    OutboxEventRow,
    ProcessedEventRow,
)
from apms.db.session import create_db_engine, create_session_factory
from apms.financial.schemas import Order
from apms.governance.audit_ledger import verify_audit_chain
from apms.governance.schemas import AuthorizationToken
from apms.main import CombinedSimulationResult, run_combined_simulation
from apms.messaging import (
    EventEnvelope,
    IdempotentEventConsumer,
    InMemoryEventBus,
    KafkaEventBus,
    KafkaTopicConsumer,
    OutboxRelay,
    OutboxRepository,
    TopicName,
)
from apms.simulation.execution import ExecutionSimulator, UnauthorizedExecutionError

TEST_HMAC_SECRET = "d32-event-parity-hmac-secret-key"


@dataclass(frozen=True)
class _FakeKafkaRecord:
    topic: str
    partition: int
    offset: int
    key: bytes | None
    value: bytes


class _InProcessKafkaBroker:
    """Protocol-faithful single-broker in-memory Kafka transport for offline dual-mode parity tests."""

    def __init__(self, *, num_partitions: int = 4) -> None:
        self.num_partitions = num_partitions
        self.topics: dict[str, dict[int, list[_FakeKafkaRecord]]] = {}
        self.committed_offsets: dict[tuple[str, str, int], int] = {}

    def publish(self, topic: str, *, key_bytes: bytes | None, value_bytes: bytes) -> None:
        part_idx = 0 if key_bytes is None else (sum(key_bytes) % self.num_partitions)
        part_log = self.topics.setdefault(topic, {}).setdefault(part_idx, [])
        offset = len(part_log)
        part_log.append(
            _FakeKafkaRecord(
                topic=topic,
                partition=part_idx,
                offset=offset,
                key=key_bytes,
                value=value_bytes,
            )
        )


def _install_fake_aiokafka(monkeypatch: pytest.MonkeyPatch, broker: _InProcessKafkaBroker) -> None:
    """Bind AIOKafkaProducer and AIOKafkaConsumer inside apms.messaging to an in-process broker."""

    class _FakeAIOKafkaProducer:
        def __init__(
            self,
            *,
            bootstrap_servers: str,
            acks: str = "all",
            enable_idempotence: bool = True,
            key_serializer: Any = None,
            value_serializer: Any = None,
        ) -> None:
            self.bootstrap_servers = bootstrap_servers
            self.acks = acks
            self.enable_idempotence = enable_idempotence
            self._key_serializer = key_serializer
            self._value_serializer = value_serializer
            self.started = False
            self.stopped = False

        async def start(self) -> None:
            self.started = True

        async def stop(self) -> None:
            self.stopped = True

        async def send_and_wait(self, topic: str, *, value: str, key: str | None = None) -> None:
            assert self.started and not self.stopped
            val_bytes = self._value_serializer(value) if self._value_serializer is not None else value.encode("utf-8")
            key_bytes = (
                None
                if key is None
                else (self._key_serializer(key) if self._key_serializer is not None else key.encode("utf-8"))
            )
            broker.publish(topic, key_bytes=key_bytes, value_bytes=val_bytes)

    class _FakeAIOKafkaConsumer:
        def __init__(
            self,
            *topics: str,
            bootstrap_servers: str,
            group_id: str,
            auto_offset_reset: str = "earliest",
            enable_auto_commit: bool = False,
        ) -> None:
            self.topics = list(topics)
            self.bootstrap_servers = bootstrap_servers
            self.group_id = group_id
            self.auto_offset_reset = auto_offset_reset
            self.enable_auto_commit = enable_auto_commit
            self._cursors: dict[tuple[str, int], int] = {}
            self._pending_commit: dict[tuple[str, int], int] = {}
            self.started = False

        async def start(self) -> None:
            self.started = True
            for t in self.topics:
                for p in range(broker.num_partitions):
                    committed = broker.committed_offsets.get((self.group_id, t, p), 0)
                    self._cursors[(t, p)] = committed

        async def stop(self) -> None:
            self.started = False

        async def getmany(
            self,
            *,
            timeout_ms: int = 500,
            max_records: int = 100,
        ) -> dict[tuple[str, int], list[_FakeKafkaRecord]]:
            _ = timeout_ms
            assert self.started
            batch: dict[tuple[str, int], list[_FakeKafkaRecord]] = {}
            taken = 0
            for t in self.topics:
                part_map = broker.topics.get(t, {})
                for p, records in sorted(part_map.items()):
                    if taken >= max_records:
                        break
                    cur = self._cursors.get((t, p), 0)
                    if cur < len(records):
                        take_n = min(max_records - taken, len(records) - cur)
                        slice_recs = records[cur : cur + take_n]
                        batch[(t, p)] = slice_recs
                        self._pending_commit[(t, p)] = cur + take_n
                        self._cursors[(t, p)] = cur + take_n
                        taken += take_n
            return batch

        async def commit(self) -> None:
            for (t, p), next_off in self._pending_commit.items():
                broker.committed_offsets[(self.group_id, t, p)] = next_off
            self._pending_commit.clear()

    monkeypatch.setattr(kafka_producer_mod, "AIOKafkaProducer", _FakeAIOKafkaProducer)
    monkeypatch.setattr(kafka_consumer_mod, "AIOKafkaConsumer", _FakeAIOKafkaConsumer)


def _assert_simulation_parity(
    mem_res: CombinedSimulationResult,
    kafka_res: CombinedSimulationResult,
    mem_db_url: str,
    kafka_db_url: str,
    run_id: str,
) -> None:
    """Assert identical portfolio states, executions, orders, and audit chains across backends."""
    assert mem_res.event_bus_backend == "memory"
    assert kafka_res.event_bus_backend == "kafka"
    assert mem_res.sessions_executed == kafka_res.sessions_executed
    assert mem_res.clients_count == kafka_res.clients_count == 50
    assert mem_res.client_day_snapshots == kafka_res.client_day_snapshots
    assert mem_res.total_executed_trades == kafka_res.total_executed_trades > 0
    assert mem_res.total_rejected_or_deferred == kafka_res.total_rejected_or_deferred
    assert mem_res.total_corporate_actions == kafka_res.total_corporate_actions
    assert mem_res.unpublished_outbox_events == 0
    assert kafka_res.unpublished_outbox_events == 0
    assert mem_res.compliance_breaches == 0 and kafka_res.compliance_breaches == 0
    assert mem_res.unsuitable_trades == 0 and kafka_res.unsuitable_trades == 0
    assert mem_res.authorization_bypasses == 0 and kafka_res.authorization_bypasses == 0
    assert mem_res.audit_chain_valid is True and kafka_res.audit_chain_valid is True
    assert mem_res.max_nav_conservation_error == pytest.approx(kafka_res.max_nav_conservation_error, abs=1e-12)

    eng_m = create_db_engine(mem_db_url)
    eng_k = create_db_engine(kafka_db_url)
    try:
        sf_m = create_session_factory(eng_m)
        sf_k = create_session_factory(eng_k)
        p_repo = PortfolioRepository()

        with sf_m() as db_m, sf_k() as db_k:
            ports_m = {p.client_id: p for p in p_repo.list_all_portfolios(db_m)}
            ports_k = {p.client_id: p for p in p_repo.list_all_portfolios(db_k)}
            assert ports_m.keys() == ports_k.keys()
            for cid in sorted(ports_m):
                pm, pk = ports_m[cid], ports_k[cid]
                assert pm.cash_balance == pytest.approx(pk.cash_balance, abs=1e-9)
                assert pm.nav == pytest.approx(pk.nav, abs=1e-9)
                assert pm.holdings.keys() == pk.holdings.keys()
                for iid in pm.holdings:
                    assert pm.holdings[iid] == pytest.approx(pk.holdings[iid], abs=1e-9)

            ord_m = [
                (r.sim_session, r.client_id, r.action, r.instrument_id, round(r.quantity, 8))
                for r in db_m.scalars(
                    select(OrderRow).order_by(
                        OrderRow.sim_session, OrderRow.client_id, OrderRow.instrument_id, OrderRow.action
                    )
                ).all()
            ]
            ord_k = [
                (r.sim_session, r.client_id, r.action, r.instrument_id, round(r.quantity, 8))
                for r in db_k.scalars(
                    select(OrderRow).order_by(
                        OrderRow.sim_session, OrderRow.client_id, OrderRow.instrument_id, OrderRow.action
                    )
                ).all()
            ]
            assert ord_m == ord_k

            exec_m = [
                (
                    r.sim_session,
                    r.client_id,
                    r.action,
                    r.instrument_id,
                    round(r.quantity, 8),
                    round(r.fill_price, 8),
                    round(r.fee, 8),
                    round(r.slippage_cost, 8),
                    round(r.cash_before, 8),
                    round(r.cash_after, 8),
                    round(r.realized_pnl, 8),
                    r.portfolio_version_before,
                    r.portfolio_version_after,
                )
                for r in db_m.scalars(
                    select(ExecutionRow).order_by(ExecutionRow.sim_session, ExecutionRow.client_id)
                ).all()
            ]
            exec_k = [
                (
                    r.sim_session,
                    r.client_id,
                    r.action,
                    r.instrument_id,
                    round(r.quantity, 8),
                    round(r.fill_price, 8),
                    round(r.fee, 8),
                    round(r.slippage_cost, 8),
                    round(r.cash_before, 8),
                    round(r.cash_after, 8),
                    round(r.realized_pnl, 8),
                    r.portfolio_version_before,
                    r.portfolio_version_after,
                )
                for r in db_k.scalars(
                    select(ExecutionRow).order_by(ExecutionRow.sim_session, ExecutionRow.client_id)
                ).all()
            ]
            assert exec_m == exec_k

            assert verify_audit_chain(db_m, run_id) is True
            assert verify_audit_chain(db_k, run_id) is True

            audit_m = db_m.scalars(
                select(AuditLedgerRow)
                .where(AuditLedgerRow.simulation_run_id == run_id)
                .order_by(AuditLedgerRow.sequence_no)
            ).all()
            audit_k = db_k.scalars(
                select(AuditLedgerRow)
                .where(AuditLedgerRow.simulation_run_id == run_id)
                .order_by(AuditLedgerRow.sequence_no)
            ).all()
            assert len(audit_m) == len(audit_k) > 0
            for am, ak in zip(audit_m, audit_k, strict=True):
                assert (am.sequence_no, am.sim_session, am.client_id, am.actor, am.event_type) == (
                    ak.sequence_no,
                    ak.sim_session,
                    ak.client_id,
                    ak.actor,
                    ak.event_type,
                )
                assert len(am.record_hash) == 64 and len(ak.record_hash) == 64
    finally:
        eng_m.dispose()
        eng_k.dispose()


@pytest.mark.asyncio
async def test_dual_mode_memory_vs_kafka_simulation_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broker = _InProcessKafkaBroker()
    _install_fake_aiokafka(monkeypatch, broker)

    run_id = "SIM-D32-PARITY"
    mem_db_url = f"sqlite+pysqlite:///{tmp_path / 'parity_mem.db'}"
    kafka_db_url = f"sqlite+pysqlite:///{tmp_path / 'parity_kafka.db'}"

    mem_res = await run_combined_simulation(
        database_url=mem_db_url,
        dataset_dir=Path("datasets"),
        simulation_run_id=run_id,
        num_sessions=10,
        reset=True,
        settings=Settings(
            database_url=mem_db_url,
            apms_auth_hmac_secret=TEST_HMAC_SECRET,
            event_bus_backend="memory",
        ),
    )

    kafka_res = await run_combined_simulation(
        database_url=kafka_db_url,
        dataset_dir=Path("datasets"),
        simulation_run_id=run_id,
        num_sessions=10,
        reset=True,
        settings=Settings(
            database_url=kafka_db_url,
            apms_auth_hmac_secret=TEST_HMAC_SECRET,
            event_bus_backend="kafka",
            kafka_bootstrap_servers="inprocess-kafka:9092",
        ),
    )

    _assert_simulation_parity(mem_res, kafka_res, mem_db_url, kafka_db_url, run_id)

    # Consume all published Kafka topic partitions through KafkaTopicConsumer to prove wire serialization parity.
    consumer_db_url = f"sqlite+pysqlite:///{tmp_path / 'consumer_check.db'}"
    eng_c = create_db_engine(consumer_db_url)
    eng_k = create_db_engine(kafka_db_url)
    try:
        kafka_consumer_mod.ProcessedEventRow.metadata.create_all(eng_c)
        sf_c = create_session_factory(eng_c)
        sf_k = create_session_factory(eng_k)
        topics: list[TopicName] = ["market.events", "portfolio.events", "trade.decisions", "trade.executions"]
        consumer = KafkaTopicConsumer(
            bootstrap_servers="inprocess-kafka:9092",
            topics=topics,
            consumer_group="d32-parity-audit",
            session_factory=sf_c,
        )
        await consumer.start()
        consumed_keys: list[tuple[str, str, int, str]] = []
        try:
            while True:
                batch = await consumer.poll_and_process(timeout_ms=10, max_records=250)
                if not batch:
                    break
                assert all(r.accepted and not r.duplicate for r in batch)
                consumed_keys.extend(
                    (r.envelope.topic, r.envelope.client_id, r.envelope.client_event_seq, r.envelope.event_type)
                    for r in batch
                )
        finally:
            await consumer.stop()

        with sf_k() as db_k:
            outbox_keys = [
                (r.topic, r.client_id, r.client_event_seq, r.event_type)
                for r in db_k.scalars(select(OutboxEventRow).where(OutboxEventRow.simulation_run_id == run_id)).all()
            ]
        assert sorted(consumed_keys) == sorted(outbox_keys)
    finally:
        eng_c.dispose()
        eng_k.dispose()


@pytest.mark.asyncio
async def test_fault_injection_duplicate_delivery_and_execution_idempotency(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{tmp_path / 'fault_dup.db'}"
    run_id = "SIM-D32-DUP"
    settings = Settings(
        database_url=db_url,
        apms_auth_hmac_secret=TEST_HMAC_SECRET,
        event_bus_backend="memory",
    )
    res = await run_combined_simulation(
        database_url=db_url,
        dataset_dir=Path("datasets"),
        simulation_run_id=run_id,
        num_sessions=3,
        reset=True,
        settings=settings,
    )
    assert res.total_executed_trades > 0

    engine = create_db_engine(db_url)
    try:
        sf = create_session_factory(engine)
        p_repo = PortfolioRepository()

        with sf() as db:
            # 1. Duplicate Outbox TRADE_AUTHORIZED delivery -> ProcessedEventRow blocks double side effects.
            auth_outbox = db.scalar(
                select(OutboxEventRow)
                .where(
                    OutboxEventRow.simulation_run_id == run_id,
                    OutboxEventRow.event_type == "TRADE_AUTHORIZED",
                )
                .limit(1)
            )
            assert auth_outbox is not None
            envelope = EventEnvelope(
                event_id=auth_outbox.event_id,
                simulation_run_id=auth_outbox.simulation_run_id,
                client_id=auth_outbox.client_id,
                client_event_seq=auth_outbox.client_event_seq,
                causation_id=auth_outbox.causation_id,
                topic="trade.decisions",
                event_type="TRADE_AUTHORIZED",
                payload=dict(auth_outbox.payload),
                created_utc=auth_outbox.created_utc,
            )

            audit_consumer = IdempotentEventConsumer(consumer_group="d32-exec-dedup")
            replay_consumer = IdempotentEventConsumer(consumer_group="d32-independent-reader")
            applied_events = 0

            def _apply(_ev: EventEnvelope) -> None:
                nonlocal applied_events
                applied_events += 1

            first = audit_consumer.consume(db, envelope, on_accept=_apply)
            dup = audit_consumer.consume(db, envelope, on_accept=_apply)
            other_group = replay_consumer.consume(db, envelope)
            assert first.accepted is True and first.duplicate is False
            assert dup.accepted is False and dup.duplicate is True
            assert applied_events == 1
            assert other_group.accepted is True

            # 2. Duplicate ExecutionSimulator delivery with matching (client_id, idempotency_key) & token.
            order_row = db.scalar(select(OrderRow).order_by(OrderRow.sim_session, OrderRow.client_id).limit(1))
            assert order_row is not None
            auth_row = db.scalar(
                select(AuthorizationRow).where(AuthorizationRow.token_id == order_row.authorization_token_id)
            )
            exec_row = db.scalar(select(ExecutionRow).where(ExecutionRow.order_id == order_row.order_id))
            assert auth_row is not None and exec_row is not None

            state_before = p_repo.get_portfolio_state(db, order_row.client_id)
            exec_count_before = int(db.scalar(select(func.count()).select_from(ExecutionRow)) or 0)

            simulator = ExecutionSimulator(hmac_secret=TEST_HMAC_SECRET)
            token = AuthorizationToken(
                token_id=auth_row.token_id,
                pct_id=auth_row.pct_id,
                payload_sha256=auth_row.payload_sha256,
                trade_id=auth_row.trade_id,
                client_id=auth_row.client_id,
                portfolio_version=auth_row.portfolio_version,
                mandate_version=auth_row.mandate_version,
                market_snapshot_id=auth_row.market_snapshot_id,
                expires_at_session=auth_row.expires_at_session,
                hmac_signature=auth_row.hmac_signature,
                consumed_at=auth_row.consumed_at,
            )
            order = Order(
                order_id=order_row.order_id,
                trade_id=order_row.trade_id,
                pct_id=order_row.pct_id,
                client_id=order_row.client_id,
                sim_session=order_row.sim_session,
                action="BUY" if order_row.action == "BUY" else "SELL",
                instrument_id=order_row.instrument_id,
                quantity=order_row.quantity,
                ref_dirty_price=exec_row.fill_price,
                idempotency_key=order_row.idempotency_key,
                authorization_token=auth_row.hmac_signature,
            )
            replay_outcome = simulator.execute_authorized_order(
                db,
                order=order,
                token=token,
                simulation_run_id=run_id,
                sim_date="2025-01-06",
            )
            db.commit()

            state_after = p_repo.get_portfolio_state(db, order_row.client_id)
            exec_count_after = int(db.scalar(select(func.count()).select_from(ExecutionRow)) or 0)
            assert replay_outcome.idempotent_replay is True
            assert exec_count_after == exec_count_before
            assert state_after.cash_balance == pytest.approx(state_before.cash_balance, abs=1e-12)
            assert state_after.holdings == state_before.holdings

            # 3. Altered quantity reusing the same idempotency_key must raise UnauthorizedExecutionError.
            tampered_order = order.model_copy(update={"quantity": order.quantity + 1.0})
            with pytest.raises(UnauthorizedExecutionError, match="different trade"):
                simulator.execute_authorized_order(
                    db,
                    order=tampered_order,
                    token=token,
                    simulation_run_id=run_id,
                    sim_date="2025-01-06",
                )
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_fault_injection_out_of_order_and_gap_cross_topic_events(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{tmp_path / 'fault_ooo.db'}"
    run_id = "SIM-D32-OOO"
    await run_combined_simulation(
        database_url=db_url,
        dataset_dir=Path("datasets"),
        simulation_run_id=run_id,
        num_sessions=2,
        reset=True,
        settings=Settings(
            database_url=db_url,
            apms_auth_hmac_secret=TEST_HMAC_SECRET,
            event_bus_backend="memory",
        ),
    )

    engine = create_db_engine(db_url)
    try:
        sf = create_session_factory(engine)
        p_repo = PortfolioRepository()
        consumer = IdempotentEventConsumer(consumer_group="d32-cross-topic-ooo")
        cid = "CLT-001"

        with sf() as db:
            port_before = p_repo.get_portfolio_state(db, cid)
            exec_count_before = int(db.scalar(select(func.count()).select_from(ExecutionRow)) or 0)

            now = datetime.now(UTC)
            ev1 = EventEnvelope(
                event_id=uuid4(),
                simulation_run_id=run_id,
                client_id=cid,
                client_event_seq=1,
                topic="portfolio.events",
                event_type="PORTFOLIO_REVIEW_REQUIRED",
                payload={},
                created_utc=now,
            )
            ev2 = EventEnvelope(
                event_id=uuid4(),
                simulation_run_id=run_id,
                client_id=cid,
                client_event_seq=2,
                topic="trade.decisions",
                event_type="TRADE_AUTHORIZED",
                payload={},
                created_utc=now,
            )
            ev3 = EventEnvelope(
                event_id=uuid4(),
                simulation_run_id=run_id,
                client_id=cid,
                client_event_seq=3,
                topic="trade.executions",
                event_type="TRADE_EXECUTED",
                payload={},
                created_utc=now,
            )
            ev4 = EventEnvelope(
                event_id=uuid4(),
                simulation_run_id=run_id,
                client_id=cid,
                client_event_seq=4,
                topic="market.events",
                event_type="MARKET_EVENT_OCCURRED",
                payload={},
                created_utc=now,
            )

            r1 = consumer.consume(db, ev1)
            assert r1.accepted is True and r1.gap_detected is False and r1.out_of_order is False
            assert consumer.contiguous_seq_for(cid) == 1

            r4 = consumer.consume(db, ev4)
            assert r4.accepted is True and r4.gap_detected is True and r4.out_of_order is False and r4.expected_seq == 2
            assert consumer.contiguous_seq_for(cid) == 1

            r3 = consumer.consume(db, ev3)
            assert r3.accepted is True and r3.out_of_order is True and r3.gap_detected is True
            assert consumer.contiguous_seq_for(cid) == 1

            r2 = consumer.consume(db, ev2)
            assert r2.accepted is True and r2.out_of_order is True and r2.gap_detected is False
            assert consumer.contiguous_seq_for(cid) == 4

            r3_dup = consumer.consume(db, ev3)
            assert r3_dup.accepted is False and r3_dup.duplicate is True
            db.commit()

            assert int(db.scalar(select(func.count()).select_from(ProcessedEventRow)) or 0) == 4
            port_after = p_repo.get_portfolio_state(db, cid)
            exec_count_after = int(db.scalar(select(func.count()).select_from(ExecutionRow)) or 0)
            assert exec_count_after == exec_count_before
            assert port_after.cash_balance == pytest.approx(port_before.cash_balance, abs=1e-12)
            assert port_after.holdings == port_before.holdings
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_fault_injection_midflight_broker_failures_and_recovery(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{tmp_path / 'fault_broker.db'}"
    engine = create_db_engine(db_url)
    kafka_consumer_mod.ProcessedEventRow.metadata.create_all(engine)
    sf = create_session_factory(engine)
    repo = OutboxRepository()
    bus = InMemoryEventBus()
    relay = OutboxRelay(
        session_factory=sf,
        event_bus=bus,
        max_retries=4,
        base_backoff_seconds=0.002,
        max_backoff_seconds=0.01,
        batch_size=50,
    )
    run_id = "RUN-D32-FAULT"
    try:
        # 1. Enqueue uncommitted events -> relay polls 0 rows.
        open_sess = sf()
        try:
            for seq_i in range(3):
                repo.enqueue(
                    open_sess,
                    simulation_run_id=run_id,
                    client_id="CLT-005",
                    topic="trade.executions",
                    event_type="TRADE_EXECUTED",
                    payload={"idx": seq_i},
                    core_insert=True,
                )
            pre_commit = await relay.flush_once(simulation_run_id=run_id)
            assert pre_commit.polled == 0
            open_sess.commit()
        finally:
            open_sess.close()

        # 2. Inject mid-flight failures for first 2 out of 3 committed events -> retry_count & last_error recorded.
        bus.inject_transient_failures(2)
        res_pass1 = await relay.flush_once(simulation_run_id=run_id)
        assert res_pass1.polled == 3
        assert res_pass1.failed == 2
        assert res_pass1.published == 1
        assert res_pass1.exhausted == 0
        assert relay.compute_backoff_seconds(1) == pytest.approx(0.002)
        assert relay.compute_backoff_seconds(2) == pytest.approx(0.004)
        assert relay.compute_backoff_seconds(3) == pytest.approx(0.008)
        assert relay.compute_backoff_seconds(4) == pytest.approx(0.01)

        with sf() as db:
            rows_mid = list(
                db.scalars(
                    select(OutboxEventRow)
                    .where(OutboxEventRow.simulation_run_id == run_id)
                    .order_by(OutboxEventRow.client_event_seq)
                ).all()
            )
            assert rows_mid[0].retry_count == 1 and rows_mid[0].published_at is None
            assert rows_mid[0].last_error is not None and "Simulated transient" in rows_mid[0].last_error
            assert rows_mid[1].retry_count == 1 and rows_mid[1].published_at is None
            assert rows_mid[2].retry_count == 0 and rows_mid[2].published_at is not None

        # 3. Subsequent recovery drains remaining 2 events cleanly without losing committed rows.
        res_recover = await relay.flush_until_drained(simulation_run_id=run_id)
        assert res_recover.published == 2
        assert res_recover.failed == 0
        assert len(bus.published_events()) == 3

        with sf() as db:
            rows_done = list(
                db.scalars(
                    select(OutboxEventRow)
                    .where(OutboxEventRow.simulation_run_id == run_id)
                    .order_by(OutboxEventRow.client_event_seq)
                ).all()
            )
            assert all(r.published_at is not None and r.last_error is None for r in rows_done)

        # 4. Permanent outage reaches max_retries and marks exhausted cleanly without dropping event.
        perm_run_id = "RUN-D32-PERM"
        with sf() as db:
            repo.enqueue(
                db,
                simulation_run_id=perm_run_id,
                client_id="CLT-006",
                topic="trade.decisions",
                event_type="TRADE_REJECTED",
                payload={"reason": "permanent-failure"},
            )
            db.commit()

        perm_relay = OutboxRelay(
            session_factory=sf,
            event_bus=bus,
            max_retries=2,
            base_backoff_seconds=0.001,
            max_backoff_seconds=0.005,
        )
        bus.inject_transient_failures(2)
        p1 = await perm_relay.flush_once(simulation_run_id=perm_run_id)
        p2 = await perm_relay.flush_once(simulation_run_id=perm_run_id)
        assert p1.failed == 1 and p1.exhausted == 0
        assert p2.failed == 1 and p2.exhausted == 1

        p3 = await perm_relay.flush_once(simulation_run_id=perm_run_id)
        assert p3.polled == 0

        with sf() as db:
            perm_row = db.scalar(select(OutboxEventRow).where(OutboxEventRow.simulation_run_id == perm_run_id))
            assert perm_row is not None
            assert perm_row.retry_count == 2
            assert perm_row.published_at is None
            assert perm_row.last_error is not None
    finally:
        engine.dispose()


@pytest.mark.skipif(
    not os.environ.get("APMS_TEST_KAFKA_BOOTSTRAP"),
    reason="Set APMS_TEST_KAFKA_BOOTSTRAP to verify live Kafka KRaft vs InMemory dual-mode parity.",
)
@pytest.mark.asyncio
async def test_live_kafka_kraft_dual_mode_parity(tmp_path: Path) -> None:
    bootstrap = os.environ["APMS_TEST_KAFKA_BOOTSTRAP"]
    run_id = f"SIM-D32-LIVE-{uuid4().hex[:8]}"
    mem_db_url = os.environ.get("APMS_TEST_POSTGRES_URL") or f"sqlite+pysqlite:///{tmp_path / 'live_mem.db'}"
    kafka_db_url = f"sqlite+pysqlite:///{tmp_path / 'live_kafka.db'}"

    mem_res = await run_combined_simulation(
        database_url=mem_db_url,
        dataset_dir=Path("datasets"),
        simulation_run_id=run_id,
        num_sessions=10,
        reset=True,
        settings=Settings(
            database_url=mem_db_url,
            apms_auth_hmac_secret=TEST_HMAC_SECRET,
            event_bus_backend="memory",
        ),
    )

    kafka_bus = KafkaEventBus(bootstrap_servers=bootstrap)
    kafka_res = await run_combined_simulation(
        database_url=kafka_db_url,
        dataset_dir=Path("datasets"),
        simulation_run_id=run_id,
        num_sessions=10,
        reset=True,
        event_bus=kafka_bus,
        settings=Settings(
            database_url=kafka_db_url,
            apms_auth_hmac_secret=TEST_HMAC_SECRET,
            event_bus_backend="kafka",
            kafka_bootstrap_servers=bootstrap,
        ),
    )
    _assert_simulation_parity(mem_res, kafka_res, mem_db_url, kafka_db_url, run_id)
