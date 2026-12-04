"""Combined Track 1 Dataset -> Track 2 SimulationEngine 50x500 verification (Deliverable D3.1)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select

from apms.config import Settings
from apms.db.models import ClientRow, InstrumentRow, MarketSnapshotRow, SimulationRunRow
from apms.db.session import create_db_engine, create_session_factory
from apms.main import main, run_combined_simulation

TEST_HMAC_SECRET = "d31-combined-pipeline-hmac-secret-key"


def test_cli_load_dataset_and_idempotency(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{tmp_path / 'cli_load.db'}"
    rc1 = main(["load-dataset", "--database-url", db_url, "--reset"])
    assert rc1 == 0
    rc2 = main(["load-dataset", "--database-url", db_url])
    assert rc2 == 0

    engine = create_db_engine(db_url)
    try:
        factory = create_session_factory(engine)
        with factory() as db:
            assert db.scalar(select(func.count()).select_from(ClientRow)) == 50
            assert db.scalar(select(func.count()).select_from(InstrumentRow)) == 36
            assert db.scalar(select(func.count()).select_from(MarketSnapshotRow)) == 501
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_combined_50_client_500_session_end_to_end_pipeline(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{tmp_path / 'combined_50x500.db'}"
    settings = Settings(
        database_url=db_url,
        apms_auth_hmac_secret=TEST_HMAC_SECRET,
        event_bus_backend="memory",
        max_execution_staleness_sessions=0,
    )

    res = await run_combined_simulation(
        database_url=db_url,
        dataset_dir=Path("datasets"),
        simulation_run_id="SIM-D31-50X500",
        num_sessions=500,
        reset=True,
        settings=settings,
    )

    assert res.simulation_run_id == "SIM-D31-50X500"
    assert res.sessions_executed == 500
    assert res.clients_count == 50
    assert res.client_day_snapshots == 25_000
    assert res.compliance_breaches == 0
    assert res.unsuitable_trades == 0
    assert res.authorization_bypasses == 0
    assert res.unpublished_outbox_events == 0
    assert res.audit_chain_valid is True
    assert res.max_nav_conservation_error < 1e-6
    assert res.total_executed_trades > 0
    assert res.total_corporate_actions > 0
    assert res.deliberations_persisted > 0
    assert res.duration_sec < 180.0

    engine = create_db_engine(db_url)
    try:
        factory = create_session_factory(engine)
        with factory() as db:
            run_row = db.scalar(select(SimulationRunRow).where(SimulationRunRow.run_id == "SIM-D31-50X500"))
            assert run_row is not None
            assert run_row.status == "COMPLETED"
            assert run_row.execution_duration_sec == pytest.approx(res.duration_sec)
            assert run_row.summary_metrics["client_day_snapshots"] == 25_000
    finally:
        engine.dispose()
