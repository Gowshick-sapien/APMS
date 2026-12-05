"""Integration test verifying compiled D3.6 React bundle static serving alongside live API hydration."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from fastapi.testclient import TestClient

from apms.api.app import create_app
from apms.config import Settings
from apms.db.session import create_db_engine, create_session_factory
from apms.evaluation.metrics import compute_run_evaluation_metrics
from apms.main import run_combined_simulation


def test_compiled_frontend_dist_served_with_live_api_hydration(tmp_path: Path) -> None:
    """Backend serves built `src/frontend/dist` SPA routes + assets alongside live `/api/v1/*` JSON."""
    dist_dir = Path("src/frontend/dist")
    index_html = dist_dir / "index.html"
    assert index_html.exists(), "Run `npm.cmd run build` in src/frontend before running this smoke test."

    db_path = tmp_path / "d36_ui_smoke.db"
    db_url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    run_id = "RUN-D36-UI-SMOKE"
    cfg = Settings(
        database_url=db_url,
        simulation_run_id=run_id,
        event_bus_backend="memory",
        enable_governance_strict_mode=True,
    )

    asyncio.run(
        run_combined_simulation(
            database_url=db_url,
            dataset_dir=Path("datasets"),
            simulation_run_id=run_id,
            num_sessions=3,
            reset=True,
            settings=cfg,
        )
    )

    engine = create_db_engine(db_url)
    sf = create_session_factory(engine)
    with sf() as db:
        compute_run_evaluation_metrics(db, run_id=run_id, persist=True)
        db.commit()
    engine.dispose()

    app = create_app(
        database_url=db_url,
        settings=cfg,
        dataset_dir=Path("datasets"),
        report_dir=Path("reports"),
        frontend_dist_dir=dist_dir,
    )

    with TestClient(app) as client:
        for route_path in ("/", "/clients", "/deliberations", "/governance", "/evaluation"):
            page = client.get(route_path)
            assert page.status_code == 200
            assert "APMS Control Tower" in page.text
            assert 'data-theme="light"' in page.text

        # Verify emitted JS and CSS asset bundles referenced in dist/index.html return HTTP 200.
        html_text = index_html.read_text(encoding="utf-8")
        asset_paths = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html_text)
        assert len(asset_paths) >= 2
        for asset_path in asset_paths:
            asset_resp = client.get(asset_path)
            assert asset_resp.status_code == 200
            assert len(asset_resp.content) > 0

        # Verify live backend endpoints hydrate cleanly alongside static SPA bundle.
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        hjson = health.json()
        assert hjson["frontend_dist_available"] is True
        assert hjson["clients_count"] == 50

        for api_path in (
            "/api/v1/runs",
            "/api/v1/clients?limit=10",
            f"/api/v1/deliberations?run_id={run_id}",
            f"/api/v1/governance/trades?run_id={run_id}",
            f"/api/v1/audit/ALL?run_id={run_id}",
            f"/api/v1/evaluation/summary?run_id={run_id}",
            "/api/v1/evaluation/scenarios",
            "/api/v1/evaluation/ablation",
        ):
            resp = client.get(api_path)
            assert resp.status_code == 200
