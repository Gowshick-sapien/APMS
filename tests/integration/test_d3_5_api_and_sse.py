"""Integration tests for D3.5 FastAPI REST & SSE Observability Telemetry Gateway."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apms.api.app import create_app
from apms.config import Settings
from apms.db.models import AuditLedgerRow
from apms.db.session import create_db_engine, create_session_factory
from apms.evaluation.metrics import compute_run_evaluation_metrics
from apms.main import _build_parser, run_combined_simulation
from apms.messaging.event_bus import InMemoryEventBus
from apms.messaging.schemas import EventEnvelope


def _parse_sse_frames(raw_body: str) -> list[dict[str, Any]]:
    """Parse raw RFC 8895 SSE stream payload into structured frame dicts."""
    frames: list[dict[str, Any]] = []
    for block in raw_body.strip().split("\n\n"):
        if not block.strip():
            continue
        frame: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith("id: "):
                frame["id"] = line[4:]
            elif line.startswith("event: "):
                frame["event"] = line[7:]
            elif line.startswith("data: "):
                frame["data"] = json.loads(line[6:])
        frames.append(frame)
    return frames


@pytest.fixture(scope="module")
def seeded_gateway(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[TestClient, Path, Path]]:
    """Create an isolated SQLite DB with 50 accounts simulated for 5 sessions plus mock report artifacts."""
    root = tmp_path_factory.mktemp("d35_api")
    db_path = root / "apms_d35.db"
    db_url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    report_dir = root / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    dist_dir = root / "frontend_dist_missing"
    dataset_dir = Path("datasets")

    run_id = "RUN-D35-API-TEST"
    cfg = Settings(
        database_url=db_url,
        simulation_run_id=run_id,
        event_bus_backend="memory",
        enable_governance_strict_mode=True,
    )

    asyncio.run(
        run_combined_simulation(
            database_url=db_url,
            dataset_dir=dataset_dir,
            simulation_run_id=run_id,
            num_sessions=5,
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

    # Seed fallback benchmark/oracle/ablation reports into isolated temp report_dir.
    (report_dir / "benchmark_report.json").write_text(
        json.dumps(
            {
                "run_id": f"{run_id}-BENCH",
                "num_sessions": 30,
                "variants": {
                    "CONFIG_A_SINGLE_AGENT": {"variant_name": "CONFIG_A_SINGLE_AGENT", "sharpe_ratio": 0.65},
                    "CONFIG_B_PIPELINE_NO_CHALLENGE": {
                        "variant_name": "CONFIG_B_PIPELINE_NO_CHALLENGE",
                        "sharpe_ratio": 0.90,
                    },
                    "CONFIG_C_APMS_PCAP": {"variant_name": "CONFIG_C_APMS_PCAP", "sharpe_ratio": 1.35},
                },
            }
        ),
        encoding="utf-8",
    )
    (report_dir / "scenario_oracle_report.json").write_text(
        json.dumps(
            {
                "run_id": f"{run_id}-ORACLE",
                "total_scenarios": 2,
                "passed_count": 2,
                "failed_count": 0,
                "pass_rate_pct": 100.0,
                "outcomes": [
                    {"scenario_id": "SCN-01", "passed": True, "observed_outcome": "APPROVE"},
                    {"scenario_id": "SCN-02", "passed": True, "observed_outcome": "REJECT"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (report_dir / "ablation_report.json").write_text(
        json.dumps(
            {
                "run_id": f"{run_id}-ABL",
                "variants_count": 1,
                "baseline_config_c": {"variant_name": "CONFIG_C_APMS_PCAP", "sharpe_ratio": 1.35},
                "ablations": {
                    "ABLATION_A_NO_CHALLENGER": {
                        "variant_id": "ABLATION_A_NO_CHALLENGER",
                        "metrics": {"compliance_breach_count": 1},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    app = create_app(
        database_url=db_url,
        settings=cfg,
        dataset_dir=dataset_dir,
        report_dir=report_dir,
        frontend_dist_dir=dist_dir,
    )
    with TestClient(app) as client:
        yield client, db_path, root


def test_openapi_routes_and_no_manual_trade_mutations(seeded_gateway: tuple[TestClient, Path, Path]) -> None:
    """Gateway exposes required observability routes and strictly forbids manual order overrides."""
    client, _db_path, _root = seeded_gateway

    spec = client.get("/openapi.json")
    assert spec.status_code == 200
    paths = set(spec.json()["paths"].keys())
    expected = {
        "/api/v1/health",
        "/api/v1/runs",
        "/api/v1/runs/{run_id}",
        "/api/v1/clients",
        "/api/v1/clients/{client_id}/portfolio",
        "/api/v1/clients/{client_id}/history",
        "/api/v1/deliberations",
        "/api/v1/deliberations/{delib_id}",
        "/api/v1/governance/trades",
        "/api/v1/governance/rejections",
        "/api/v1/audit/{client_id}",
        "/api/v1/evaluation/summary",
        "/api/v1/evaluation/scenarios",
        "/api/v1/evaluation/ablation",
        "/api/v1/stream/events",
    }
    assert expected.issubset(paths)

    for forbidden in ("/api/v1/orders", "/api/v1/trades", "/api/v1/approve", "/api/v1/override"):
        resp = client.post(forbidden, json={"client_id": "CL-001", "action": "BUY"})
        assert resp.status_code in {404, 405}


def test_health_and_run_telemetry_endpoints(seeded_gateway: tuple[TestClient, Path, Path]) -> None:
    """Health and run telemetry endpoints report real DB metrics and zero breaches."""
    client, _db_path, _root = seeded_gateway

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    hjson = health.json()
    assert hjson["status"] == "ok"
    assert hjson["db_connected"] is True
    assert hjson["clients_count"] == 50
    assert hjson["event_bus_backend"] == "memory"
    assert hjson["latest_run_id"] == "RUN-D35-API-TEST"
    assert hjson["frontend_dist_available"] is False

    runs = client.get("/api/v1/runs")
    assert runs.status_code == 200
    rlist = runs.json()
    assert len(rlist) >= 1

    detail = client.get("/api/v1/runs/RUN-D35-API-TEST")
    assert detail.status_code == 200
    rjson = detail.json()
    assert rjson["sessions_executed"] == 5
    assert rjson["total_aum"] > 0.0
    assert rjson["compliance_breaches"] == 0
    assert rjson["unsuitable_trades"] == 0
    assert rjson["authorization_bypasses"] == 0
    assert rjson["audit_chain_valid"] is True
    assert rjson["max_nav_conservation_error"] < 1e-4

    missing = client.get("/api/v1/runs/NON-EXISTENT-RUN")
    assert missing.status_code == 404


def test_clients_pagination_filtering_portfolio_and_history(seeded_gateway: tuple[TestClient, Path, Path]) -> None:
    """Client list, portfolio inspection, and chronological history return consistent data."""
    client, _db_path, _root = seeded_gateway

    page = client.get("/api/v1/clients?limit=15&offset=0")
    assert page.status_code == 200
    pjson = page.json()
    assert pjson["total"] == 50
    assert pjson["limit"] == 15
    assert len(pjson["items"]) == 15
    first_item = pjson["items"][0]

    filtered = client.get(f"/api/v1/clients?segment={first_item['segment']}&risk_profile={first_item['risk_profile']}")
    assert filtered.status_code == 200
    fjson = filtered.json()
    assert 1 <= fjson["total"] <= 50
    for item in fjson["items"]:
        assert item["segment"] == first_item["segment"]
        assert item["risk_profile"] == first_item["risk_profile"]

    first_cid = first_item["client_id"]
    port = client.get(f"/api/v1/clients/{first_cid}/portfolio")
    assert port.status_code == 200
    port_json = port.json()
    assert port_json["client_id"] == first_cid
    assert port_json["nav"] > 0.0
    assert "CASH" in port_json["actual_weights"]
    assert "max_equity_exposure" in port_json["mandate_bounds"]
    assert len(port_json["holdings"]) >= 1

    hist = client.get(f"/api/v1/clients/{first_cid}/history?run_id=RUN-D35-API-TEST&start_session=0&end_session=5")
    assert hist.status_code == 200
    hist_json = hist.json()
    assert hist_json["client_id"] == first_cid
    assert hist_json["run_id"] == "RUN-D35-API-TEST"
    sessions = [pt["sim_session"] for pt in hist_json["points"]]
    assert sessions == sorted(sessions)
    assert len(sessions) >= 5


def test_deliberations_and_full_pcap_trace(seeded_gateway: tuple[TestClient, Path, Path]) -> None:
    """Deliberation listing and detail inspector surface complete Proposal -> Adjudication traces."""
    client, _db_path, _root = seeded_gateway

    lst = client.get("/api/v1/deliberations?run_id=RUN-D35-API-TEST&limit=25")
    assert lst.status_code == 200
    ljson = lst.json()
    assert ljson["total"] >= 1
    assert len(ljson["items"]) >= 1

    delib_id = ljson["items"][0]["deliberation_id"]
    detail = client.get(f"/api/v1/deliberations/{delib_id}")
    assert detail.status_code == 200
    djson = detail.json()
    assert djson["deliberation_id"] == delib_id
    assert len(djson["proposals"]) >= 1
    assert djson["adjudication"] is not None
    assert "outcome" in djson["adjudication"]

    bad = client.get("/api/v1/deliberations/not-a-uuid")
    assert bad.status_code == 404


def test_governance_trades_rejections_and_audit_chain(seeded_gateway: tuple[TestClient, Path, Path]) -> None:
    """Governance PCT, rejections filter, and hash-chained AuditLedger endpoints operate cleanly."""
    client, _db_path, _root = seeded_gateway

    trades = client.get("/api/v1/governance/trades?run_id=RUN-D35-API-TEST&limit=20")
    assert trades.status_code == 200
    tjson = trades.json()
    assert tjson["total"] >= 1
    first = tjson["items"][0]
    assert len(first["payload_sha256"]) == 64
    assert isinstance(first["policy_check_results"], list)

    rej = client.get("/api/v1/governance/rejections?run_id=RUN-D35-API-TEST")
    assert rej.status_code == 200
    for item in rej.json()["items"]:
        assert item["compliance_status"] in {"REJECTED", "DEFERRED", "REQUIRES_REVISION"}

    audit_all = client.get("/api/v1/audit/ALL?run_id=RUN-D35-API-TEST&limit=100")
    assert audit_all.status_code == 200
    ajson = audit_all.json()
    assert ajson["audit_chain_valid"] is True
    assert ajson["records_count"] >= 1


def test_evaluation_summary_scenarios_and_ablation(seeded_gateway: tuple[TestClient, Path, Path]) -> None:
    """Evaluation summary, scenarios oracle, and ablation endpoints serve DB + JSON reports cleanly."""
    client, _db_path, _root = seeded_gateway

    summary = client.get("/api/v1/evaluation/summary?run_id=RUN-D35-API-TEST")
    assert summary.status_code == 200
    sjson = summary.json()
    assert len(sjson["reports"]) >= 1
    assert sjson["benchmark"] is not None
    assert "CONFIG_C_APMS_PCAP" in sjson["benchmark"]["variants"]

    scn = client.get("/api/v1/evaluation/scenarios")
    assert scn.status_code == 200
    assert scn.json()["passed_count"] == 2
    assert scn.json()["pass_rate_pct"] == 100.0

    abl = client.get("/api/v1/evaluation/ablation")
    assert abl.status_code == 200
    assert abl.json()["variants_count"] == 1


def test_sse_stream_frames_and_event_bus_bridge(seeded_gateway: tuple[TestClient, Path, Path]) -> None:
    """SSE endpoint replays persisted Outbox rows and bridges EventBus topics in text/event-stream format."""
    client, _db_path, _root = seeded_gateway

    # Attach an InMemoryEventBus and publish one envelope to verify TelemetryStreamHub bridge.
    hub = client.app.state.apms_runtime.stream_hub  # type: ignore[attr-defined]
    bus = InMemoryEventBus()
    hub.attach_event_bus(bus)
    env = EventEnvelope(
        event_id=uuid4(),
        simulation_run_id="RUN-D35-API-TEST",
        client_id="CL-001",
        client_event_seq=9999,
        causation_id=None,
        topic="system.audit",
        event_type="CUSTOM_BRIDGE_PROBE",
        payload={"probe": True},
        created_utc=datetime.now(UTC),
    )
    asyncio.run(bus.publish(env))

    with client.stream(
        "GET",
        "/api/v1/stream/events?run_id=RUN-D35-API-TEST&replay_limit=2&max_events=4&heartbeat_sec=0.2",
    ) as stream_resp:
        assert stream_resp.status_code == 200
        assert stream_resp.headers["content-type"].startswith("text/event-stream")
        body = "".join(stream_resp.iter_text())

    frames = _parse_sse_frames(body)
    assert len(frames) == 4
    events = [str(frame.get("event")) for frame in frames]
    assert "CUSTOM_BRIDGE_PROBE" in events
    for frame in frames:
        assert "event" in frame
        assert isinstance(frame["data"], dict)


def test_post_runs_tamper_detection_and_static_ui_serving(tmp_path: Path) -> None:
    """Verify POST /api/v1/runs execution, tamper detection on AuditLedger, and SPA bundle serving."""
    db_path = tmp_path / "isolated_run.db"
    db_url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>APMS Control Tower</body></html>", encoding="utf-8")
    (assets_dir / "bundle.js").write_text("console.log('apms');", encoding="utf-8")

    cfg = Settings(
        database_url=db_url,
        simulation_run_id="RUN-D35-POST",
        event_bus_backend="memory",
        enable_governance_strict_mode=True,
    )
    app = create_app(
        database_url=db_url,
        settings=cfg,
        dataset_dir=Path("datasets"),
        report_dir=tmp_path / "reports",
        frontend_dist_dir=dist_dir,
    )

    with TestClient(app) as client:
        # 1. Static SPA + assets + API 404 separation
        home = client.get("/")
        assert home.status_code == 200
        assert "APMS Control Tower" in home.text

        deep_link = client.get("/deliberations/inspect")
        assert deep_link.status_code == 200
        assert "APMS Control Tower" in deep_link.text

        js = client.get("/assets/bundle.js")
        assert js.status_code == 200
        assert "console.log('apms')" in js.text

        api_missing = client.get("/api/v1/does-not-exist")
        assert api_missing.status_code == 404

        manual_order = client.post("/api/v1/orders", json={"client_id": "CL-001"})
        assert manual_order.status_code in {404, 405}

        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["frontend_dist_available"] is True

        # 2. Trigger short autonomous simulation via POST /api/v1/runs
        created = client.post(
            "/api/v1/runs",
            json={"run_id": "RUN-D35-POST", "num_sessions": 2, "reset": True, "execute_sync": True},
        )
        assert created.status_code == 201
        cjson = created.json()
        assert cjson["run_id"] == "RUN-D35-POST"
        assert cjson["sessions_executed"] == 2
        assert cjson["compliance_breaches"] == 0
        assert cjson["audit_chain_valid"] is True

        # 2b. Re-running without reset=true after advancing past session 0 returns clean 409 Conflict
        conflict = client.post(
            "/api/v1/runs",
            json={"run_id": "RUN-D35-CONFLICT", "num_sessions": 2, "reset": False, "execute_sync": True},
        )
        assert conflict.status_code == 409
        assert "reset=true" in conflict.json()["detail"]

        # 3. Mutate an AuditLedger row in DB and confirm GET /audit/ALL detects tampering
        sf = app.state.apms_runtime.session_factory
        with sf() as db:
            row = db.query(AuditLedgerRow).filter(AuditLedgerRow.simulation_run_id == "RUN-D35-POST").first()
            assert row is not None
            row.event_payload = {**dict(row.event_payload), "tampered": True}
            db.commit()

        tampered = client.get("/api/v1/audit/ALL?run_id=RUN-D35-POST")
        assert tampered.status_code == 200
        assert tampered.json()["audit_chain_valid"] is False


def test_cli_parser_supports_serve_subcommand() -> None:
    """CLI parser accepts `serve` with host, port, and frontend-dist flags cleanly."""
    parser = _build_parser()
    args = parser.parse_args(["serve", "--host", "127.0.0.1", "--port", "8123", "--frontend-dist", "src/frontend/dist"])
    assert args.command == "serve"
    assert args.host == "127.0.0.1"
    assert args.port == 8123
    assert args.frontend_dist == Path("src/frontend/dist")
