"""Integration tests verifying Deliverable D0.3 ORM schema, constraints, and Alembic migrations."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_mock_engine, inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from apms.db.models import (
    AuthorizationRow,
    Base,
    ClientMandateRow,
    ClientRow,
    DeliberationRow,
    ExecutionRow,
    HoldingRow,
    InstrumentRow,
    IssuerRow,
    MarketSnapshotRow,
    OrderRow,
    OutboxEventRow,
    PortfolioRow,
    ProofCarryingTradeRow,
)
from apms.db.session import create_db_engine, create_session_factory, session_scope

EXPECTED_TABLES_32: set[str] = {
    "clients",
    "client_mandates",
    "client_restrictions",
    "issuers",
    "instruments",
    "instrument_rating_history",
    "market_snapshots",
    "instrument_prices",
    "market_events",
    "portfolios",
    "holdings",
    "portfolio_daily_snapshots",
    "deliberations",
    "proposals",
    "challenges",
    "challenge_responses",
    "evidence_records",
    "claim_assessments",
    "adjudications",
    "policies",
    "proof_carrying_trades",
    "compliance_checks",
    "authorizations",
    "orders",
    "executions",
    "outbox_events",
    "processed_events",
    "simulation_runs",
    "evaluation_reports",
    "ablation_results",
    "scenario_results",
    "audit_ledger",
}


def test_metadata_contains_all_nine_domain_tables() -> None:
    assert len(EXPECTED_TABLES_32) == 32
    assert EXPECTED_TABLES_32.issubset(set(Base.metadata.tables.keys()))


def test_postgresql_16_ddl_compiles_cleanly() -> None:
    statements: list[str] = []

    def dump(sql: object, *_multiparams: object, **_params: object) -> None:
        statements.append(str(sql.compile(dialect=postgresql.dialect())))  # type: ignore[attr-defined]

    mock_pg = create_mock_engine("postgresql+psycopg://", dump)
    Base.metadata.create_all(mock_pg, checkfirst=False)
    joined = "\n".join(statements)
    assert "CREATE TABLE executions" in joined
    assert "CREATE TABLE proof_carrying_trades" in joined
    assert "CREATE TABLE audit_ledger" in joined


def _run_alembic_roundtrip(db_url: str) -> None:
    """Verify full Alembic upgrade head, schema parity check, and downgrade base."""
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url

    up = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert up.returncode == 0, f"alembic upgrade failed:\n{up.stderr}\n{up.stdout}"

    engine = create_db_engine(db_url)
    insp = inspect(engine)
    assert EXPECTED_TABLES_32.issubset(set(insp.get_table_names()))
    engine.dispose()

    chk = subprocess.run(
        [sys.executable, "-m", "alembic", "check"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert chk.returncode == 0, f"alembic check detected drift:\n{chk.stderr}\n{chk.stdout}"

    down = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "base"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert down.returncode == 0, f"alembic downgrade failed:\n{down.stderr}\n{down.stdout}"

    engine_after = create_db_engine(db_url)
    remaining = set(inspect(engine_after).get_table_names()) - {"alembic_version"}
    engine_after.dispose()
    assert remaining == set()


def test_alembic_upgrade_downgrade_and_offline_pg_sql(tmp_path: Path) -> None:
    db_file = tmp_path / "apms_migration_test.db"
    _run_alembic_roundtrip(f"sqlite:///{db_file.as_posix()}")

    # Offline PostgreSQL 16 SQL script generation test
    pg_env = os.environ.copy()
    pg_env["DATABASE_URL"] = "postgresql+psycopg://apms:apms@localhost:5432/apms"
    sql_gen = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        capture_output=True,
        text=True,
        env=pg_env,
        check=False,
    )
    assert sql_gen.returncode == 0, f"offline PostgreSQL SQL generation failed:\n{sql_gen.stderr}"
    assert "CREATE TABLE outbox_events" in sql_gen.stdout


def _exercise_db_constraints(db_url: str, *, use_alembic_schema: bool = False) -> None:
    """Exercise CHECK, UNIQUE, and FK constraints against any configured SQLAlchemy engine."""
    if use_alembic_schema:
        env = os.environ.copy()
        env["DATABASE_URL"] = db_url
        up = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        assert up.returncode == 0, f"alembic upgrade failed:\n{up.stderr}\n{up.stdout}"
        engine = create_db_engine(db_url)
    else:
        engine = create_db_engine(db_url)
        Base.metadata.create_all(engine)

    factory = create_session_factory(engine)

    with session_scope(factory) as s:
        s.add(
            ClientRow(
                client_id="CLT-001",
                client_label="Test",
                segment="BALANCED_GROWTH",
                initial_capital=1_000_000.0,
            )
        )
        s.add(
            IssuerRow(
                issuer_id="ISS-CASH",
                issuer_name="Cash Pool",
                sector="CASH_EQUIVALENT",
                is_sovereign=False,
                is_diversified_fund=False,
            )
        )
        s.add(
            MarketSnapshotRow(
                snapshot_id="MKT-000",
                sim_session=0,
                sim_date="2025-01-01",
                regime="NORMAL",
                split_tag="BASELINE",
                policy_rate_pct=0.0625,
                yield_2y_pct=0.0650,
                yield_10y_pct=0.0700,
                credit_spread_bbb_bps=120.0,
                equity_index_level=1000.0,
                market_stress_index=0.10,
            )
        )
        s.flush()
        s.add(
            ClientMandateRow(
                client_id="CLT-001",
                mandate_version=1,
                effective_from_session=0,
                segment="BALANCED_GROWTH",
                risk_profile="MODERATE",
                primary_objective="BALANCED",
                investment_horizon_months=60,
                target_weights={"CASH": 1.0},
                drift_tolerance=0.05,
                max_equity_exposure=0.30,
                max_credit_exposure=0.30,
                max_issuer_exposure=0.10,
                max_sector_exposure=0.25,
                min_liquidity_ratio=0.10,
                max_credit_tier=4,
                max_duration=5.0,
                max_drawdown_tolerance=0.15,
                max_stress_loss_tolerance=0.08,
            )
        )
        s.add(
            InstrumentRow(
                instrument_id="INS-CASH-01",
                name="Operating Cash",
                asset_class="CASH",
                issuer_id="ISS-CASH",
                sector="CASH_EQUIVALENT",
                is_diversified_fund=False,
                par_value=1.0,
                initial_clean_price=1.0,
                credit_rating="AAA",
                credit_tier=1,
                modified_duration=0.0,
                convexity=0.0,
                liquidity_tier="TIER_1_HIGH",
                base_liquidity_haircut=1.0,
                base_spread_bps=0.0,
                min_lot_size=1.0,
            )
        )
        s.add(
            InstrumentRow(
                instrument_id="INS-CASH-02",
                name="Overnight Sweep",
                asset_class="CASH",
                issuer_id="ISS-CASH",
                sector="CASH_EQUIVALENT",
                is_diversified_fund=False,
                par_value=1.0,
                initial_clean_price=1.0,
                credit_rating="AAA",
                credit_tier=1,
                modified_duration=0.0,
                convexity=0.0,
                liquidity_tier="TIER_1_HIGH",
                base_liquidity_haircut=1.0,
                base_spread_bps=0.0,
                min_lot_size=1.0,
            )
        )
        s.add(
            PortfolioRow(
                client_id="CLT-001",
                portfolio_version=1,
                sim_session=0,
                cash_balance=500_000.0,
                nav=1_000_000.0,
                peak_nav=1_000_000.0,
            )
        )

    # 1. INS-CASH-01 rejected in holdings; INS-CASH-02 allowed.
    with pytest.raises(IntegrityError):
        with session_scope(factory) as s:
            s.add(
                HoldingRow(
                    client_id="CLT-001",
                    instrument_id="INS-CASH-01",
                    quantity=100.0,
                    cost_basis_dirty_price=1.0,
                )
            )

    with session_scope(factory) as s:
        s.add(
            HoldingRow(
                client_id="CLT-001",
                instrument_id="INS-CASH-02",
                quantity=100.0,
                cost_basis_dirty_price=1.0,
            )
        )

    # 2. PCT suitability_verification_mode check constraint.
    delib_id = uuid4()
    pct_id = uuid4()
    trade_id = uuid4()
    tok_id = uuid4()
    order_id = uuid4()
    with session_scope(factory) as s:
        s.add(
            DeliberationRow(
                deliberation_id=delib_id,
                simulation_run_id="RUN-1",
                client_id="CLT-001",
                sim_session=1,
                mandate_version=1,
                snapshot_id="MKT-000",
                deliberation_level=1,
                outcome="ACCEPT",
            )
        )

    with pytest.raises(IntegrityError):
        with session_scope(factory) as s:
            s.add(
                ProofCarryingTradeRow(
                    pct_id=uuid4(),
                    trade_id=uuid4(),
                    idempotency_key="bad-pct-level2",
                    client_id="CLT-001",
                    mandate_version=1,
                    portfolio_version=1,
                    market_snapshot_id="MKT-000",
                    policy_version="1.0.0",
                    deliberation_id=delib_id,
                    suitability_verification_mode="ANALYST_LEVEL_2",
                    suitability_report_id=None,
                    payload_sha256="a" * 64,
                    compliance_status="PENDING",
                    payload={},
                )
            )

    with session_scope(factory) as s:
        s.add(
            ProofCarryingTradeRow(
                pct_id=pct_id,
                trade_id=trade_id,
                idempotency_key="ok-pct-level1",
                client_id="CLT-001",
                mandate_version=1,
                portfolio_version=1,
                market_snapshot_id="MKT-000",
                policy_version="1.0.0",
                deliberation_id=delib_id,
                suitability_verification_mode="COUNTERFACTUAL_BASELINE",
                suitability_report_id=None,
                payload_sha256="b" * 64,
                compliance_status="APPROVED",
                payload={},
            )
        )
        s.flush()
        s.add(
            AuthorizationRow(
                token_id=tok_id,
                pct_id=pct_id,
                trade_id=trade_id,
                client_id="CLT-001",
                portfolio_version=1,
                mandate_version=1,
                market_snapshot_id="MKT-000",
                payload_sha256="b" * 64,
                hmac_signature="c" * 64,
                expires_at_session=1,
            )
        )
        s.flush()
        s.add(
            OrderRow(
                order_id=order_id,
                trade_id=trade_id,
                pct_id=pct_id,
                client_id="CLT-001",
                sim_session=1,
                action="BUY",
                instrument_id="INS-CASH-02",
                quantity=100.0,
                idempotency_key="run1:CLT-001:001:exec",
                authorization_token_id=tok_id,
            )
        )
        s.flush()
        s.add(
            ExecutionRow(
                execution_id=uuid4(),
                order_id=order_id,
                trade_id=trade_id,
                client_id="CLT-001",
                idempotency_key="run1:CLT-001:001:exec",
                sim_session=1,
                action="BUY",
                instrument_id="INS-CASH-02",
                quantity=100.0,
                fill_price=1.0,
                fee=0.0,
                slippage_cost=0.0,
                cash_before=500_000.0,
                cash_after=499_900.0,
                realized_pnl=0.0,
                portfolio_version_before=1,
                portfolio_version_after=2,
            )
        )

    # 3. Duplicate (client_id, idempotency_key) rejected at DB level.
    with pytest.raises(IntegrityError):
        with session_scope(factory) as s:
            s.add(
                ExecutionRow(
                    execution_id=uuid4(),
                    order_id=order_id,
                    trade_id=trade_id,
                    client_id="CLT-001",
                    idempotency_key="run1:CLT-001:001:exec",
                    sim_session=1,
                    action="BUY",
                    instrument_id="INS-CASH-02",
                    quantity=100.0,
                    fill_price=1.0,
                    fee=0.0,
                    slippage_cost=0.0,
                    cash_before=499_900.0,
                    cash_after=499_800.0,
                    realized_pnl=0.0,
                    portfolio_version_before=2,
                    portfolio_version_after=3,
                )
            )

    # 4. Duplicate (simulation_run_id, client_id, client_event_seq) rejected in outbox_events.
    with session_scope(factory) as s:
        s.add(
            OutboxEventRow(
                event_id=uuid4(),
                simulation_run_id="RUN-1",
                client_id="CLT-001",
                client_event_seq=1,
                topic="trade.executions",
                event_type="TRADE_EXECUTED",
                payload={"ok": True},
            )
        )
    with pytest.raises(IntegrityError):
        with session_scope(factory) as s:
            s.add(
                OutboxEventRow(
                    event_id=uuid4(),
                    simulation_run_id="RUN-1",
                    client_id="CLT-001",
                    client_event_seq=1,
                    topic="trade.executions",
                    event_type="TRADE_EXECUTED",
                    payload={"ok": True},
                )
            )

    # 5. Negative cash_balance rejected on portfolios.
    with pytest.raises(IntegrityError):
        with session_scope(factory) as s:
            s.add(
                PortfolioRow(
                    client_id="CLT-999",
                    portfolio_version=1,
                    sim_session=0,
                    cash_balance=-10.0,
                    nav=100.0,
                    peak_nav=100.0,
                )
            )

    engine.dispose()


def test_db_constraints_enforced_across_critical_tables(tmp_path: Path) -> None:
    db_file = tmp_path / "apms_constraints.db"
    _exercise_db_constraints(f"sqlite:///{db_file.as_posix()}", use_alembic_schema=False)


@pytest.mark.skipif(
    not os.environ.get("APMS_TEST_POSTGRES_URL"),
    reason="Set APMS_TEST_POSTGRES_URL to execute live PostgreSQL 16 integration verification.",
)
def test_live_postgresql_16_migrations_and_constraints() -> None:
    from sqlalchemy import text

    pg_url = os.environ["APMS_TEST_POSTGRES_URL"]
    clean_eng = create_db_engine(pg_url)
    Base.metadata.drop_all(clean_eng)
    with clean_eng.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    clean_eng.dispose()
    _run_alembic_roundtrip(pg_url)
    _exercise_db_constraints(pg_url, use_alembic_schema=True)

    # Confirm PostgreSQL native UUID and DOUBLE PRECISION types on migrated tables.
    engine = create_db_engine(pg_url)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_name = 'executions' AND column_name IN ('execution_id', 'realized_pnl')"
            )
        ).fetchall()
    engine.dispose()
    col_types = {row[0]: row[1] for row in rows}
    assert col_types["execution_id"] == "uuid"
    assert col_types["realized_pnl"] == "double precision"
