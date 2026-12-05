"""System, health, and autonomous simulation run endpoints (/api/v1/health, /runs) (D3.5)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from apms.api.dependencies import DbDep, RuntimeDep
from apms.api.schemas import HealthResponse, RunTelemetryResponse, StartRunRequest
from apms.db.models import (
    ClientRow,
    DeliberationRow,
    ExecutionRow,
    MarketSnapshotRow,
    OrderRow,
    PortfolioRow,
    ProofCarryingTradeRow,
    SimulationRunRow,
)
from apms.evaluation.metrics import compute_run_evaluation_metrics
from apms.governance.audit_ledger import verify_audit_chain
from apms.main import CombinedSimulationResult, run_combined_simulation
from apms.messaging.event_bus import build_event_bus

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["system"])


def _build_run_telemetry(db: Session, run_row: SimulationRunRow) -> RunTelemetryResponse:
    rid = run_row.run_id
    summary = dict(run_row.summary_metrics or {})

    total_aum = float(db.scalar(select(func.coalesce(func.sum(PortfolioRow.nav), 0.0))) or 0.0)
    latest_snap = db.scalar(select(MarketSnapshotRow).order_by(MarketSnapshotRow.sim_session.desc()).limit(1))
    latest_sess = int(latest_snap.sim_session) if latest_snap is not None else 0
    latest_regime = str(latest_snap.regime) if latest_snap is not None else "UNKNOWN"

    delibs_count = int(
        db.scalar(select(func.count()).select_from(DeliberationRow).where(DeliberationRow.simulation_run_id == rid))
        or 0
    )
    executed_count = (
        int(summary["total_executed_trades"])
        if "total_executed_trades" in summary
        else int(
            db.scalar(
                select(func.count())
                .select_from(ExecutionRow)
                .join(OrderRow, ExecutionRow.order_id == OrderRow.order_id)
                .join(ProofCarryingTradeRow, OrderRow.pct_id == ProofCarryingTradeRow.pct_id)
                .join(DeliberationRow, ProofCarryingTradeRow.deliberation_id == DeliberationRow.deliberation_id)
                .where(DeliberationRow.simulation_run_id == rid)
            )
            or 0
        )
    )
    rej_def_count = (
        int(summary["total_rejected_or_deferred"])
        if "total_rejected_or_deferred" in summary
        else int(
            db.scalar(
                select(func.count())
                .select_from(DeliberationRow)
                .where(DeliberationRow.simulation_run_id == rid, DeliberationRow.outcome.in_(("REJECT", "DEFER")))
            )
            or 0
        )
    )
    sessions_executed = int(summary.get("sessions_executed", latest_sess))
    breaches = int(summary.get("compliance_breaches", 0))
    unsuitable = int(summary.get("unsuitable_trades", 0))
    bypasses = int(summary.get("authorization_bypasses", 0))
    max_err = float(summary.get("max_nav_conservation_error", 0.0))
    audit_ok = bool(summary["audit_chain_valid"]) if "audit_chain_valid" in summary else verify_audit_chain(db, rid)

    return RunTelemetryResponse(
        run_id=rid,
        status=run_row.status,
        seed=int(run_row.seed),
        event_bus_backend=run_row.event_bus_backend,
        execution_duration_sec=float(run_row.execution_duration_sec),
        sessions_executed=sessions_executed,
        latest_sim_session=latest_sess,
        latest_regime=latest_regime,
        total_aum=round(total_aum, 2),
        total_executed_trades=executed_count,
        total_rejected_or_deferred=rej_def_count,
        deliberations_count=delibs_count,
        compliance_breaches=breaches,
        unsuitable_trades=unsuitable,
        authorization_bypasses=bypasses,
        max_nav_conservation_error=max_err,
        audit_chain_valid=audit_ok,
        summary_metrics=summary,
    )


@router.get("/health", response_model=HealthResponse)
def get_health(
    db: DbDep,
    runtime: RuntimeDep,
) -> HealthResponse:
    """Report DB connectivity, EventBus mode, loaded client count, and static UI readiness."""
    db_ok = True
    clients_count = 0
    latest_run_id: str | None = None
    try:
        db.execute(text("SELECT 1"))
        clients_count = int(db.scalar(select(func.count()).select_from(ClientRow)) or 0)
        all_runs = db.scalars(select(SimulationRunRow).order_by(SimulationRunRow.started_utc.desc())).all()
        primary_run = next(
            (r for r in all_runs if not r.run_id.endswith(("-ORACLE", "-BENCH", "-ABL"))),
            all_runs[0] if all_runs else None,
        )
        latest_run_id = primary_run.run_id if primary_run is not None else None
    except Exception:
        logger.exception("Health check database query failed.")
        db_ok = False

    frontend_ready = (runtime.frontend_dist_dir / "index.html").exists()
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        db_connected=db_ok,
        event_bus_backend=runtime.settings.event_bus_backend,
        policy_version=runtime.settings.policy_version,
        data_schema_version=runtime.settings.data_schema_version,
        clients_count=clients_count,
        latest_run_id=latest_run_id,
        frontend_dist_available=frontend_ready,
    )


@router.get("/runs", response_model=list[RunTelemetryResponse])
def list_runs(db: DbDep) -> list[RunTelemetryResponse]:
    """List persisted simulation runs ordered most recent first."""
    rows = db.scalars(select(SimulationRunRow).order_by(SimulationRunRow.started_utc.desc())).all()
    return [_build_run_telemetry(db, r) for r in rows]


@router.get("/runs/{run_id}", response_model=RunTelemetryResponse)
def get_run_detail(run_id: str, db: DbDep) -> RunTelemetryResponse:
    """Return runtime telemetry, safety invariant status, and aggregate counts for one run."""
    row = db.get(SimulationRunRow, run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown simulation run_id={run_id!r}.")
    return _build_run_telemetry(db, row)


@router.post("/runs", response_model=RunTelemetryResponse, status_code=status.HTTP_201_CREATED)
async def start_run(
    payload: StartRunRequest,
    runtime: RuntimeDep,
) -> RunTelemetryResponse:
    """Trigger an autonomous dataset simulation run (no manual order overrides)."""
    if not payload.reset:
        with runtime.session_factory() as db:
            max_sess = int(db.scalar(select(func.coalesce(func.max(PortfolioRow.sim_session), 0))) or 0)
        if max_sess > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Existing portfolios are already at sim_session={max_sess}; "
                    "pass reset=true to restore the session-0 baseline before starting a new run."
                ),
            )

    run_id = payload.run_id or f"RUN-API-{uuid4().hex[:8].upper()}"
    cfg = (
        runtime.settings.model_copy(update={"event_bus_backend": payload.backend})
        if payload.backend is not None
        else runtime.settings
    )
    bus = build_event_bus(cfg)
    runtime.stream_hub.attach_event_bus(bus)
    runtime.stream_hub.publish_event(
        event_type="SIMULATION_RUN_STARTED",
        payload={"simulation_run_id": run_id, "num_sessions": payload.num_sessions, "backend": cfg.event_bus_backend},
    )

    async def _execute() -> CombinedSimulationResult:
        res = await run_combined_simulation(
            database_url=cfg.database_url,
            dataset_dir=runtime.dataset_dir,
            simulation_run_id=run_id,
            num_sessions=payload.num_sessions,
            reset=payload.reset,
            settings=cfg,
            event_bus=bus,
        )
        if payload.evaluate_after:
            with runtime.session_factory() as eval_db:
                compute_run_evaluation_metrics(eval_db, run_id=run_id, persist=True)
                eval_db.commit()
        runtime.stream_hub.publish_event(
            event_type="SIMULATION_RUN_COMPLETED",
            payload={
                "simulation_run_id": run_id,
                "sessions_executed": res.sessions_executed,
                "total_executed_trades": res.total_executed_trades,
                "compliance_breaches": res.compliance_breaches,
                "duration_sec": res.duration_sec,
            },
        )
        return res

    if payload.execute_sync:
        await _execute()
        with runtime.session_factory() as db:
            row = db.get(SimulationRunRow, run_id)
            assert row is not None
            return _build_run_telemetry(db, row)

    with runtime.session_factory() as db:
        if db.get(SimulationRunRow, run_id) is None:
            db.add(
                SimulationRunRow(
                    run_id=run_id,
                    seed=42,
                    config_hash="0" * 64,
                    event_bus_backend=cfg.event_bus_backend,
                    status="RUNNING",
                    summary_metrics={"num_sessions": payload.num_sessions},
                )
            )
            db.commit()
        row = db.get(SimulationRunRow, run_id)
        assert row is not None
        resp_init = _build_run_telemetry(db, row)

    task: asyncio.Task[Any] = asyncio.create_task(_execute())
    _ = task
    return resp_init
