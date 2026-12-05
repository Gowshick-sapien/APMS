"""Integration tests for Deliverable D1.7 bulk loader, repositories, and Track 1 Sign-Off Gate."""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from apms.data.repositories import (
    ClientRepository,
    DatasetIntegrityError,
    MarketRepository,
    OptimisticVersionConflictError,
    PortfolioRepository,
    load_dataset_to_db,
)
from apms.data.validation.runner import DEFAULT_DATASET_DIR
from apms.db.models import (
    Base,
    ClientMandateRow,
    ClientRow,
    InstrumentPriceRow,
    InstrumentRow,
    IssuerRow,
    MarketSnapshotRow,
    PortfolioRow,
)
from apms.db.session import create_db_engine, create_session_factory, session_scope


def _verify_bulk_load_and_repos(db_url: str) -> None:
    clean_eng = create_db_engine(db_url)
    Base.metadata.drop_all(clean_eng)
    with clean_eng.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    clean_eng.dispose()

    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "base"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    up = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert up.returncode == 0, f"alembic upgrade failed:\n{up.stderr}"

    engine = create_db_engine(db_url)
    manifest = load_dataset_to_db(engine, DEFAULT_DATASET_DIR, batch_size=2000)
    assert manifest.counts["clients"] == 50
    assert manifest.counts["quote_rows"] == 18_036

    factory = create_session_factory(engine)
    client_repo = ClientRepository()
    market_repo = MarketRepository()
    port_repo = PortfolioRepository()

    with session_scope(factory) as s:
        assert s.scalar(select(func.count(ClientRow.client_id))) == 50
        assert s.scalar(select(func.count(ClientMandateRow.mandate_version))) == 52
        assert s.scalar(select(func.count(IssuerRow.issuer_id))) == 13
        assert s.scalar(select(func.count(InstrumentRow.instrument_id))) == 36
        assert s.scalar(select(func.count(MarketSnapshotRow.snapshot_id))) == 501
        assert s.scalar(select(func.count(InstrumentPriceRow.instrument_id))) == 18_036
        assert s.scalar(select(func.count(PortfolioRow.client_id))) == 50

        # Verify v2 mandate resolution across sessions (CLT-025@180, CLT-015@300).
        m25_179 = client_repo.get_active_mandate(s, "CLT-025", 179)
        m25_180 = client_repo.get_active_mandate(s, "CLT-025", 180)
        assert m25_179.mandate_version == 1
        assert m25_180.mandate_version == 2 and m25_180.max_equity_exposure == 0.30

        m15_299 = client_repo.get_active_mandate(s, "CLT-015", 299)
        m15_300 = client_repo.get_active_mandate(s, "CLT-015", 300)
        assert m15_299.mandate_version == 1
        assert m15_300.mandate_version == 2 and m15_300.max_duration == 3.5

        # Verify MarketRepository quotes & events.
        snap_365 = market_repo.get_snapshot(s, 365)
        quotes_365 = market_repo.get_quotes_for_session(s, 365)
        events_365 = market_repo.get_events_for_session(s, 365)
        assert snap_365.regime == "CREDIT_LIQUIDITY_STRESS"
        assert len(quotes_365) == 36
        assert quotes_365["INS-CORP-14"].defaulted is True
        assert any(ev.event_id == "EVT-015" for ev in events_365)

        # Verify Day-0 NAV conservation across all 50 portfolios & strict client isolation + optimistic locking.
        quotes_0 = market_repo.get_quotes_for_session(s, 0)
        all_ports = port_repo.list_all_portfolios(s)
        assert len(all_ports) == 50
        for p in all_ports:
            reval = p.cash_balance + sum(q * quotes_0[iid].dirty_price for iid, q in p.holdings.items())
            assert abs(p.nav - reval) < 1e-4

        p1_before = port_repo.get_portfolio_state(s, "CLT-001")
        p2_before = port_repo.get_portfolio_state(s, "CLT-002")
        p1_updated = port_repo.update_portfolio_state(
            s,
            client_id="CLT-001",
            expected_version=p1_before.portfolio_version,
            sim_session=1,
            cash_balance=p1_before.cash_balance,
            accrued_interest_breakdown=p1_before.accrued_interest_breakdown,
            holdings=p1_before.holdings,
            cost_basis=p1_before.cost_basis,
            nav=p1_before.nav,
            peak_nav=p1_before.peak_nav,
            hhi=0.1,
            duration=2.0,
            liquidity_ratio=0.3,
            rolling_drawdown=0.0,
        )
        assert p1_updated.portfolio_version == p1_before.portfolio_version + 1
        assert port_repo.get_portfolio_state(s, "CLT-002") == p2_before

        # Stale expected_version MUST fail with OptimisticVersionConflictError.
        with pytest.raises(OptimisticVersionConflictError):
            port_repo.update_portfolio_state(
                s,
                client_id="CLT-001",
                expected_version=p1_before.portfolio_version,
                sim_session=2,
                cash_balance=p1_before.cash_balance,
                accrued_interest_breakdown=0.0,
                holdings=p1_before.holdings,
                cost_basis=p1_before.cost_basis,
                nav=p1_before.nav,
                peak_nav=p1_before.peak_nav,
                hhi=0.1,
                duration=2.0,
                liquidity_ratio=0.3,
                rolling_drawdown=0.0,
            )

    engine.dispose()


def test_tampered_dataset_checksum_aborts_bulk_load(tmp_path: Path) -> None:
    work = tmp_path / "tampered_datasets"
    shutil.copytree(DEFAULT_DATASET_DIR, work)
    # Tamper clients_v1.json byte -> must raise DatasetIntegrityError before touching DB.
    clients_path = work / "clients" / "clients_v1.json"
    clients_path.write_text(clients_path.read_text(encoding="utf-8") + " ", encoding="utf-8")

    engine = create_db_engine(f"sqlite:///{(tmp_path / 'tamper.db').as_posix()}")
    with pytest.raises(DatasetIntegrityError, match="Tampered artifact checksum"):
        load_dataset_to_db(engine, work)
    engine.dispose()


def test_bulk_load_and_repositories_sqlite(tmp_path: Path) -> None:
    db_file = tmp_path / "apms_track1_loaded.db"
    _verify_bulk_load_and_repos(f"sqlite:///{db_file.as_posix()}")


def test_track1_subtask_independence_no_agent_imports() -> None:
    """Sign-Off Gate: Track 1 src/apms/data/ must never import agents or deliberation."""
    for py_file in Path("src/apms/data").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("apms.agents", "apms.deliberation"))
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(("apms.agents", "apms.deliberation"))


@pytest.mark.skipif(
    not os.environ.get("APMS_TEST_POSTGRES_URL"),
    reason="Set APMS_TEST_POSTGRES_URL to execute live PostgreSQL 16 bulk-load verification.",
)
def test_bulk_load_and_repositories_postgres_16() -> None:
    _verify_bulk_load_and_repos(os.environ["APMS_TEST_POSTGRES_URL"])
