"""Isolated 5-client, 20-session SimulationEngine end-to-end tests (Deliverable D2.14)."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from apms.config import Settings
from apms.db.models import (
    AdjudicationRow,
    Base,
    ClaimAssessmentRow,
    ClientMandateRow,
    ClientRow,
    DeliberationRow,
    EvidenceRecordRow,
    ExecutionRow,
    HoldingRow,
    InstrumentPriceRow,
    InstrumentRow,
    IssuerRow,
    MarketSnapshotRow,
    OrderRow,
    OutboxEventRow,
    PortfolioDailySnapshotRow,
    PortfolioRow,
    ProposalRow,
)
from apms.db.session import create_db_engine, create_session_factory
from apms.financial.schemas import Instrument, MarketEvent, RegimeType
from apms.governance.audit_ledger import verify_audit_chain
from apms.messaging.event_bus import EventBus, InMemoryEventBus
from apms.messaging.kafka_producer import KafkaEventBus
from apms.simulation.clock import SimulationClock, build_weekday_calendar
from apms.simulation.engine import SimulationEngine, SimulationRunSummary
from apms.simulation.events import DiscreteEventDispatcher

TEST_HMAC_SECRET = "d214-simulation-engine-hmac-secret-key"


def _build_instruments() -> list[Instrument]:
    return [
        Instrument(
            instrument_id="INS-CASH-01",
            name="Operating Cash",
            asset_class="CASH",
            issuer_id="ISS-SOV-IN",
            sector="CASH_EQUIVALENT",
            par_value=1.0,
            credit_rating="AAA",
            credit_tier=1,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.0,
            base_spread_bps=0.0,
            transaction_fee_bps=0.0,
        ),
        Instrument(
            instrument_id="INS-CASH-02",
            name="Overnight Cash Sweep",
            asset_class="CASH",
            issuer_id="ISS-SOV-IN",
            sector="CASH_EQUIVALENT",
            par_value=1.0,
            credit_rating="AAA",
            credit_tier=1,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.0,
            base_spread_bps=0.0,
            transaction_fee_bps=0.0,
        ),
        Instrument(
            instrument_id="INS-GOV-01",
            name="India Sovereign 2030",
            asset_class="GOV_BOND",
            issuer_id="ISS-SOV-IN",
            sector="SOVEREIGN",
            par_value=1000.0,
            credit_rating="AAA",
            credit_tier=1,
            maturity_session=120,
            maturity_months_remaining=6.0,
            coupon_rate=0.072,
            coupon_frequency=2,
            coupon_sessions=[5, 65],
            modified_duration=4.2,
            convexity=21.0,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.02,
            base_spread_bps=4.0,
            transaction_fee_bps=2.0,
        ),
        Instrument(
            instrument_id="INS-CORP-01",
            name="Apex Finance Senior Note",
            asset_class="CORP_BOND",
            issuer_id="ISS-FIN-A",
            sector="FINANCE",
            par_value=1000.0,
            credit_rating="A",
            credit_tier=3,
            maturity_session=80,
            maturity_months_remaining=4.0,
            coupon_rate=0.085,
            coupon_frequency=2,
            coupon_sessions=[15, 75],
            modified_duration=2.8,
            convexity=10.5,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.06,
            base_spread_bps=12.0,
            transaction_fee_bps=4.0,
        ),
        Instrument(
            instrument_id="INS-CORP-02",
            name="Grid Infra Short Bond",
            asset_class="CORP_BOND",
            issuer_id="ISS-INF-B",
            sector="INFRASTRUCTURE",
            par_value=1000.0,
            credit_rating="BBB",
            credit_tier=4,
            maturity_session=12,
            maturity_months_remaining=0.6,
            coupon_rate=0.08,
            coupon_frequency=2,
            coupon_sessions=[12],
            modified_duration=0.45,
            convexity=0.4,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.07,
            base_spread_bps=14.0,
            transaction_fee_bps=4.0,
        ),
        Instrument(
            instrument_id="INS-BETF-01",
            name="Core Bond ETF",
            asset_class="BOND_ETF",
            issuer_id="ISS-ETF-BD",
            sector="DIVERSIFIED_ETF",
            is_diversified_fund=True,
            par_value=500.0,
            credit_rating="AA",
            credit_tier=2,
            modified_duration=4.5,
            convexity=24.0,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.015,
            base_spread_bps=3.0,
            transaction_fee_bps=1.5,
        ),
        Instrument(
            instrument_id="INS-EQ-01",
            name="Nifty Broad Equity ETF",
            asset_class="EQUITY_ETF",
            issuer_id="ISS-ETF-EQ",
            sector="DIVERSIFIED_ETF",
            is_diversified_fund=True,
            par_value=250.0,
            credit_rating=None,
            credit_tier=None,
            equity_beta=1.0,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.01,
            base_spread_bps=3.0,
            transaction_fee_bps=1.5,
        ),
    ]


def _build_events() -> list[MarketEvent]:
    return [
        MarketEvent(
            event_id="EVT-001",
            sim_session=8,
            event_type="CREDIT_DOWNGRADE",
            target_scope="ISSUER",
            target_id="ISS-FIN-A",
            parameters={
                "oas_jump_bps": 140.0,
                "event_liq_mult": 0.70,
                "instrument_updates": {"INS-CORP-01": {"new_rating": "BB", "new_tier": 5}},
            },
            severity="HIGH",
        ),
        MarketEvent(
            event_id="EVT-002",
            sim_session=15,
            event_type="STALE_QUOTE_ANOMALY",
            target_scope="INSTRUMENT",
            target_id="INS-EQ-01",
            parameters={},
            severity="MODERATE",
        ),
        MarketEvent(
            event_id="EVT-003",
            sim_session=17,
            event_type="STALE_QUOTE_CLEARED",
            target_scope="INSTRUMENT",
            target_id="INS-EQ-01",
            parameters={},
            severity="INFO",
        ),
    ]


def _seed_engine_on_url(
    db_url: str,
    *,
    bus: EventBus | None = None,
    create_schema: bool = True,
) -> tuple[sessionmaker[Session], SimulationEngine, EventBus]:
    from apms.simulation.market import ProceduralMarketFeed

    db_engine = create_db_engine(db_url)
    if create_schema:
        Base.metadata.create_all(db_engine)
    session_factory = create_session_factory(db_engine)

    clock = SimulationClock(start_date=date(2025, 1, 1), max_session=150)
    instruments = _build_instruments()
    regime_schedule: dict[int, RegimeType] = {
        **dict.fromkeys(range(0, 8), "NORMAL"),
        **dict.fromkeys(range(8, 12), "CREDIT_LIQUIDITY_STRESS"),
        **dict.fromkeys(range(12, 21), "NORMAL"),
    }
    feed = ProceduralMarketFeed(
        instruments=instruments,
        session_dates=clock.session_dates,
        seed=20261204,
        regime_schedule=regime_schedule,
    )
    dispatcher = DiscreteEventDispatcher(_build_events())
    active_bus: EventBus = InMemoryEventBus() if bus is None else bus
    settings = Settings(
        authorization_hmac_secret=TEST_HMAC_SECRET,
        max_execution_staleness_sessions=0,
        policy_version="v1.0",
    )

    with session_factory() as db:
        db.add_all(
            [
                IssuerRow(
                    issuer_id="ISS-SOV-IN",
                    issuer_name="Sovereign India",
                    sector="SOVEREIGN",
                    is_sovereign=True,
                    is_diversified_fund=False,
                ),
                IssuerRow(
                    issuer_id="ISS-FIN-A",
                    issuer_name="Apex Finance",
                    sector="FINANCE",
                    is_sovereign=False,
                    is_diversified_fund=False,
                ),
                IssuerRow(
                    issuer_id="ISS-INF-B",
                    issuer_name="Grid Infra",
                    sector="INFRASTRUCTURE",
                    is_sovereign=False,
                    is_diversified_fund=False,
                ),
                IssuerRow(
                    issuer_id="ISS-ETF-BD",
                    issuer_name="Core Bond ETF Trust",
                    sector="DIVERSIFIED_ETF",
                    is_sovereign=False,
                    is_diversified_fund=True,
                ),
                IssuerRow(
                    issuer_id="ISS-ETF-EQ",
                    issuer_name="Broad Equity ETF Trust",
                    sector="DIVERSIFIED_ETF",
                    is_sovereign=False,
                    is_diversified_fund=True,
                ),
            ]
        )
        db.flush()

        baseline = feed.load_baseline(db)

        for inst in instruments:
            db.add(
                InstrumentRow(
                    instrument_id=inst.instrument_id,
                    name=inst.name,
                    asset_class=inst.asset_class,
                    issuer_id=inst.issuer_id,
                    sector=inst.sector,
                    is_diversified_fund=inst.is_diversified_fund,
                    currency=inst.currency,
                    par_value=inst.par_value,
                    initial_clean_price=baseline.quotes[inst.instrument_id].clean_price,
                    credit_rating=inst.credit_rating,
                    credit_tier=inst.credit_tier,
                    issue_session=0,
                    maturity_session=inst.maturity_session,
                    initial_maturity_months=inst.maturity_months_remaining,
                    coupon_rate=inst.coupon_rate,
                    coupon_frequency=inst.coupon_frequency,
                    coupon_sessions=inst.coupon_sessions,
                    modified_duration=inst.modified_duration,
                    convexity=inst.convexity,
                    liquidity_tier=inst.liquidity_tier,
                    base_liquidity_haircut=inst.base_liquidity_haircut,
                    base_spread_bps=inst.base_spread_bps,
                    transaction_fee_bps=inst.transaction_fee_bps,
                    equity_beta=inst.equity_beta,
                    min_lot_size=inst.min_lot_size,
                    is_tradable=inst.is_tradable,
                    defaulted=inst.defaulted,
                )
            )
        db.flush()

        db.add(
            MarketSnapshotRow(
                snapshot_id=baseline.snapshot.snapshot_id,
                sim_session=0,
                sim_date=baseline.snapshot.sim_date,
                regime=baseline.snapshot.regime,
                split_tag=baseline.snapshot.split_tag,
                policy_rate_pct=baseline.snapshot.policy_rate_pct,
                yield_2y_pct=baseline.snapshot.yield_2y_pct,
                yield_10y_pct=baseline.snapshot.yield_10y_pct,
                credit_spread_bbb_bps=baseline.snapshot.credit_spread_bbb_bps,
                equity_index_level=baseline.snapshot.equity_index_level,
                market_stress_index=baseline.snapshot.market_stress_index,
            )
        )
        db.flush()
        for iid, q in baseline.quotes.items():
            db.add(
                InstrumentPriceRow(
                    snapshot_id=baseline.snapshot.snapshot_id,
                    sim_session=0,
                    instrument_id=iid,
                    clean_price=q.clean_price,
                    accrued_interest=q.accrued_interest,
                    dirty_price=q.dirty_price,
                    coupon_cash_paid=q.coupon_cash_paid,
                    principal_or_recovery_paid=q.principal_or_recovery_paid,
                    default_recovery_ref_price=q.default_recovery_ref_price,
                    daily_return=q.daily_return,
                    yield_to_maturity=q.yield_to_maturity,
                    credit_rating=q.credit_rating,
                    credit_tier=q.credit_tier,
                    credit_spread_bps=q.credit_spread_bps,
                    modified_duration=q.modified_duration,
                    convexity=q.convexity,
                    effective_spread_bps=q.effective_spread_bps,
                    liquidity_factor=q.liquidity_factor,
                    is_tradable=q.is_tradable,
                    defaulted=q.defaulted,
                    quote_as_of_session=q.quote_as_of_session,
                    quote_age_sessions=q.quote_age_sessions,
                    is_stale=q.is_stale,
                )
            )

        client_configs = [
            (
                "CLT-001",
                "Capital Preservation Client",
                "CAPITAL_PRESERVATION",
                "CONSERVATIVE",
                "PRESERVATION",
                {"CASH": 0.25, "GOV_BOND": 0.60, "CORP_BOND": 0.15},
                0.08,
                0.0,
                0.30,
                3,  # Max credit tier A; downgraded INS-CORP-01 (tier 5) triggers liquidation!
                5.5,
                20,
                {"INS-GOV-01": 1000.0, "INS-CORP-01": 350.0, "INS-CASH-02": 350_000.0},
                200_000.0,
            ),
            (
                "CLT-002",
                "Income Generation Client",
                "INCOME_GENERATION",
                "MODERATE",
                "INCOME",
                {"CASH": 0.15, "GOV_BOND": 0.50, "CORP_BOND": 0.35},
                0.08,
                0.0,
                0.50,
                4,
                6.0,
                20,
                {"INS-GOV-01": 900.0, "INS-CORP-02": 600.0, "INS-CASH-02": 200_000.0},
                150_000.0,
            ),
            (
                "CLT-003",
                "Balanced Growth Client",
                "BALANCED_GROWTH",
                "MODERATE",
                "BALANCED",
                {"CASH": 0.10, "GOV_BOND": 0.30, "BOND_ETF": 0.30, "EQUITY_ETF": 0.30},
                0.06,
                0.40,
                0.35,
                4,
                6.5,
                10,
                {"INS-GOV-01": 550.0, "INS-BETF-01": 1100.0, "INS-EQ-01": 2200.0, "INS-CASH-02": 120_000.0},
                100_000.0,
            ),
            (
                "CLT-004",
                "Long Term Growth Client",
                "LONG_TERM_GROWTH",
                "AGGRESSIVE",
                "GROWTH",
                {"CASH": 0.10, "BOND_ETF": 0.25, "EQUITY_ETF": 0.65},
                0.08,
                0.75,
                0.30,
                5,
                8.0,
                15,  # Cadence trigger hits on session 15 while INS-EQ-01 quote is stale!
                {"INS-BETF-01": 950.0, "INS-EQ-01": 3500.0, "INS-CASH-02": 150_000.0},
                120_000.0,
            ),
            (
                "CLT-005",
                "Liquidity Focused Client",
                "LIQUIDITY_FOCUSED",
                "CONSERVATIVE",
                "LIQUIDITY",
                {"CASH": 0.70, "GOV_BOND": 0.30},
                0.08,
                0.0,
                0.20,
                2,
                3.5,
                20,
                {"INS-GOV-01": 550.0, "INS-CASH-02": 1_000_000.0},
                300_000.0,
            ),
        ]

        p0 = baseline.quotes
        for (
            cid,
            label,
            seg,
            rprof,
            obj,
            targets,
            drift_tol,
            max_eq,
            max_cred,
            max_tier,
            max_dur,
            cadence,
            holdings_map,
            cash_bal,
        ) in client_configs:
            holdings_mv = sum(qty * p0[iid].dirty_price for iid, qty in holdings_map.items())
            nav0 = cash_bal + holdings_mv
            db.add(
                ClientRow(
                    client_id=cid,
                    client_label=label,
                    segment=seg,
                    initial_capital=nav0,
                    edge_profile_tags=[],
                )
            )
            db.flush()
            db.add(
                ClientMandateRow(
                    client_id=cid,
                    mandate_version=1,
                    effective_from_session=0,
                    segment=seg,
                    risk_profile=rprof,
                    primary_objective=obj,
                    investment_horizon_months=60,
                    target_weights=targets,
                    drift_tolerance=drift_tol,
                    max_equity_exposure=max_eq,
                    max_credit_exposure=max_cred,
                    max_issuer_exposure=0.50,
                    max_sector_exposure=0.80,
                    min_liquidity_ratio=0.10,
                    max_credit_tier=max_tier,
                    max_duration=max_dur,
                    max_drawdown_tolerance=0.25,
                    max_stress_loss_tolerance=0.25,
                    risk_aversion_lambda=2.5,
                    rebalance_cadence_sessions=cadence,
                    restricted_instruments=[],
                    restricted_classes=["EQUITY_ETF"] if max_eq == 0.0 else [],
                    restricted_sectors=[],
                )
            )
            db.add(
                PortfolioRow(
                    client_id=cid,
                    portfolio_version=1,
                    sim_session=0,
                    cash_balance=cash_bal,
                    accrued_interest_breakdown=0.0,
                    nav=nav0,
                    peak_nav=nav0,
                    hhi=0.35,
                    duration=2.5,
                    liquidity_ratio=0.8,
                    rolling_drawdown=0.0,
                )
            )
            db.flush()
            for iid, qty in holdings_map.items():
                db.add(
                    HoldingRow(
                        client_id=cid,
                        instrument_id=iid,
                        quantity=qty,
                        cost_basis_dirty_price=p0[iid].dirty_price,
                    )
                )
        db.commit()

    engine = SimulationEngine(
        session_factory=session_factory,
        clock=clock,
        market_feed=feed,
        event_dispatcher=dispatcher,
        event_bus=active_bus,
        settings=settings,
    )
    return session_factory, engine, active_bus


def _seed_mini_db(tmp_path: Path, db_name: str) -> tuple[sessionmaker[Session], SimulationEngine, InMemoryEventBus]:
    sf, eng, bus = _seed_engine_on_url(f"sqlite+pysqlite:///{tmp_path / db_name}")
    assert isinstance(bus, InMemoryEventBus)
    return sf, eng, bus


def test_clock_weekday_calendar_and_events_dispatcher() -> None:
    cal = build_weekday_calendar(date(2025, 1, 3), 4)
    # 2025-01-03 is Friday; Sat 01-04 and Sun 01-05 must be skipped.
    assert cal == {
        0: "2025-01-03",
        1: "2025-01-06",
        2: "2025-01-07",
        3: "2025-01-08",
        4: "2025-01-09",
    }

    clock = SimulationClock(start_date=date(2025, 1, 3), max_session=2)
    assert clock.advance() == (1, "2025-01-06")
    assert clock.advance() == (2, "2025-01-07")
    with pytest.raises(StopIteration, match="max_session"):
        clock.advance()

    dispatcher = DiscreteEventDispatcher(_build_events())
    d8 = dispatcher.build_session_delta(8)
    assert "INS-CORP-01" in d8.rating_changes
    assert d8.rating_changes["INS-CORP-01"].new_tier == 5
    d15 = dispatcher.build_session_delta(15)
    assert "INS-EQ-01" in d15.stale_instruments


@pytest.mark.asyncio
async def test_mini_20_session_5_client_end_to_end_simulation(tmp_path: Path) -> None:
    session_factory, engine, bus = _seed_mini_db(tmp_path, "mini_sim.db")

    summary: SimulationRunSummary = await engine.run(simulation_run_id="SIM-D214-MINI", num_sessions=20)

    assert summary.sessions_executed == 20
    assert summary.audit_chain_valid is True
    assert summary.max_nav_conservation_error < 1e-6
    assert summary.total_corporate_actions > 0
    assert summary.total_executed_trades > 0

    # Both Level 0 calm ticks and Level 1/2 deliberations must occur across the 20 sessions.
    assert any(len(s.calm_clients) > 0 for s in summary.session_summaries)
    assert any(len(s.triggered_clients) > 0 for s in summary.session_summaries)

    with session_factory() as db:
        snap_count = db.scalar(
            select(func.count())
            .select_from(PortfolioDailySnapshotRow)
            .where(PortfolioDailySnapshotRow.simulation_run_id == "SIM-D214-MINI")
        )
        assert snap_count == 5 * 20

        pending_outbox = db.scalar(
            select(func.count())
            .select_from(OutboxEventRow)
            .where(OutboxEventRow.simulation_run_id == "SIM-D214-MINI")
            .where(OutboxEventRow.published_at.is_(None))
        )
        assert pending_outbox == 0

        # Ensure stale instrument INS-EQ-01 had zero orders or executions on sessions 15 & 16.
        stale_orders = db.scalar(
            select(func.count())
            .select_from(OrderRow)
            .where(OrderRow.instrument_id == "INS-EQ-01")
            .where(OrderRow.sim_session.in_([15, 16]))
        )
        assert stale_orders == 0

        # Session 12 bond INS-CORP-02 matured; verify client CLT-002 holds zero residual INS-CORP-02.
        clt2_corp2 = db.scalar(
            select(HoldingRow.quantity)
            .where(HoldingRow.client_id == "CLT-002")
            .where(HoldingRow.instrument_id == "INS-CORP-02")
        )
        assert clt2_corp2 is None

        # Verify maturity/corporate action cash credits happened & persisted cleanly.
        exec_count = db.scalar(select(func.count()).select_from(ExecutionRow))
        assert exec_count is not None and exec_count == summary.total_executed_trades
        assert verify_audit_chain(db, "SIM-D214-MINI") is True

        # Verify Stage 3.0 full PCAP trace persistence across all tables.
        delib_count = db.scalar(select(func.count()).select_from(DeliberationRow))
        prop_count = db.scalar(select(func.count()).select_from(ProposalRow))
        adj_rows = db.scalars(select(AdjudicationRow)).all()
        ev_count = db.scalar(select(func.count()).select_from(EvidenceRecordRow))
        claim_count = db.scalar(select(func.count()).select_from(ClaimAssessmentRow))
        assert delib_count is not None and delib_count > 0
        assert prop_count is not None and prop_count >= delib_count
        assert len(adj_rows) == delib_count
        assert all("counterfactual_v1" in r.payload for r in adj_rows)
        assert ev_count is not None and ev_count > 0
        assert claim_count is not None and claim_count > 0

        # Verify DatabaseMarketFeed reads back synced session snapshots & downgrade flags identically.
        from apms.simulation.events import PreMarketEventDelta
        from apms.simulation.market import DatabaseMarketFeed

        db_feed = DatabaseMarketFeed()
        tick0 = db_feed.load_baseline(db)
        assert tick0.instruments["INS-CORP-01"].credit_tier == 3
        tick8 = db_feed.advance_session(
            db, sim_session=8, sim_date="2025-01-13", event_delta=PreMarketEventDelta(sim_session=8)
        )
        assert tick8.instruments["INS-CORP-01"].credit_tier == 5
        assert tick8.instruments["INS-CORP-01"].credit_rating == "BB"

    assert len(bus.published_events()) > 0


@pytest.mark.asyncio
async def test_deterministic_replay_identical_runs(tmp_path: Path) -> None:
    sf1, eng1, _ = _seed_mini_db(tmp_path, "run1.db")
    sf2, eng2, _ = _seed_mini_db(tmp_path, "run2.db")

    sum1 = await eng1.run(simulation_run_id="SIM-REPLAY", num_sessions=20)
    sum2 = await eng2.run(simulation_run_id="SIM-REPLAY", num_sessions=20)

    assert sum1.sessions_executed == sum2.sessions_executed == 20
    assert sum1.total_executed_trades == sum2.total_executed_trades
    assert sum1.total_rejected_or_deferred == sum2.total_rejected_or_deferred
    assert sum1.total_corporate_actions == sum2.total_corporate_actions
    assert abs(sum1.max_nav_conservation_error - sum2.max_nav_conservation_error) < 1e-12

    for s1, s2 in zip(sum1.session_summaries, sum2.session_summaries, strict=True):
        assert s1.sim_session == s2.sim_session
        assert s1.regime == s2.regime
        assert s1.triggered_clients == s2.triggered_clients
        assert s1.calm_clients == s2.calm_clients
        assert s1.executed_trades == s2.executed_trades

    with sf1() as d1, sf2() as d2:
        p1 = {r.client_id: (r.cash_balance, r.nav) for r in d1.scalars(select(PortfolioRow)).all()}
        p2 = {r.client_id: (r.cash_balance, r.nav) for r in d2.scalars(select(PortfolioRow)).all()}
        assert p1.keys() == p2.keys()
        for cid in p1:
            assert p1[cid][0] == pytest.approx(p2[cid][0], abs=1e-9)
            assert p1[cid][1] == pytest.approx(p2[cid][1], abs=1e-9)


def test_ast_boundary_no_data_generator_imports() -> None:
    sim_dir = Path(__file__).resolve().parents[2] / "src" / "apms" / "simulation"
    for py_file in sim_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("apms.data.generator"), f"Forbidden import in {py_file.name}"
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                assert not node.module.startswith("apms.data.generator"), f"Forbidden import in {py_file.name}"


@pytest.mark.skipif(
    not os.environ.get("APMS_TEST_POSTGRES_URL") or not os.environ.get("APMS_TEST_KAFKA_BOOTSTRAP"),
    reason="Set APMS_TEST_POSTGRES_URL and APMS_TEST_KAFKA_BOOTSTRAP for live PostgreSQL 16 + Kafka simulation.",
)
@pytest.mark.asyncio
async def test_live_postgresql_16_and_kafka_mini_simulation() -> None:
    pg_url = os.environ["APMS_TEST_POSTGRES_URL"]
    kafka_bootstrap = os.environ["APMS_TEST_KAFKA_BOOTSTRAP"]

    clean_eng = create_db_engine(pg_url)
    Base.metadata.drop_all(clean_eng)
    with clean_eng.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    clean_eng.dispose()

    env = os.environ.copy()
    env["DATABASE_URL"] = pg_url
    subprocess.run([sys.executable, "-m", "alembic", "downgrade", "base"], env=env, check=False, capture_output=True)
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True, capture_output=True)

    bus = KafkaEventBus(bootstrap_servers=kafka_bootstrap)
    session_factory, engine, _ = _seed_engine_on_url(pg_url, bus=bus, create_schema=False)
    try:
        summary = await engine.run(simulation_run_id="SIM-D214-PG-KAFKA", num_sessions=12)
        assert summary.sessions_executed == 12
        assert summary.audit_chain_valid is True
        assert summary.max_nav_conservation_error < 1e-6
        assert summary.total_corporate_actions > 0
        assert summary.total_executed_trades > 0

        with session_factory() as db:
            pending_outbox = db.scalar(
                select(func.count())
                .select_from(OutboxEventRow)
                .where(OutboxEventRow.simulation_run_id == "SIM-D214-PG-KAFKA")
                .where(OutboxEventRow.published_at.is_(None))
            )
            assert pending_outbox == 0
            snap_count = db.scalar(
                select(func.count())
                .select_from(PortfolioDailySnapshotRow)
                .where(PortfolioDailySnapshotRow.simulation_run_id == "SIM-D214-PG-KAFKA")
            )
            assert snap_count == 5 * 12
            assert verify_audit_chain(db, "SIM-D214-PG-KAFKA") is True
    finally:
        await bus.stop()
