"""Unified APMS CLI entrypoint and combined Dataset -> Engine -> Ledger runner (Deliverable D3.1)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, func, select

from apms.config import Settings, get_settings
from apms.data.repositories.loader import load_dataset_to_db, verify_manifest_integrity
from apms.data.repositories.market_repo import MarketRepository
from apms.data.schemas import DatasetManifest
from apms.db.models import (
    AuthorizationRow,
    Base,
    ClientMandateRow,
    ClientRow,
    DeliberationRow,
    ExecutionRow,
    InstrumentPriceRow,
    OrderRow,
    OutboxEventRow,
    PortfolioDailySnapshotRow,
    ProofCarryingTradeRow,
    SimulationRunRow,
)
from apms.db.session import create_db_engine, create_session_factory
from apms.evaluation.ablation import ABLATION_VARIANTS, run_ablation_suite
from apms.evaluation.benchmark import (
    BENCHMARK_CONFIGS,
    evaluate_variants_batch,
    load_cached_evaluation_world,
    run_comparative_benchmark,
)
from apms.evaluation.metrics import compute_run_evaluation_metrics
from apms.evaluation.scenarios import run_scenario_oracle_suite
from apms.governance.audit_ledger import verify_audit_chain
from apms.messaging.event_bus import EventBus, build_event_bus
from apms.simulation.clock import SimulationClock
from apms.simulation.engine import SimulationEngine, SimulationRunSummary
from apms.simulation.events import DiscreteEventDispatcher
from apms.simulation.market import DatabaseMarketFeed


@dataclass(frozen=True)
class CombinedSimulationResult:
    """Verified end-to-end invariant and runtime telemetry for a combined dataset run."""

    simulation_run_id: str
    sessions_executed: int
    clients_count: int
    client_day_snapshots: int
    total_executed_trades: int
    total_rejected_or_deferred: int
    total_corporate_actions: int
    max_nav_conservation_error: float
    audit_chain_valid: bool
    compliance_breaches: int
    unsuitable_trades: int
    authorization_bypasses: int
    unpublished_outbox_events: int
    deliberations_persisted: int
    duration_sec: float
    event_bus_backend: str
    manifest_sha256: str


def ensure_schema(engine: Engine, *, reset: bool = False) -> None:
    """Create missing schema tables or reset database state cleanly when requested."""
    if reset:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


def run_load_dataset(
    engine: Engine,
    *,
    dataset_dir: Path = Path("datasets"),
    reset: bool = False,
    expected_schema_version: str = "1.0.0",
) -> DatasetManifest:
    """Verify dataset checksums and populate DB idempotently if empty (or force reset)."""
    ensure_schema(engine, reset=reset)
    factory = create_session_factory(engine)
    with factory() as db:
        existing_clients = db.scalar(select(func.count()).select_from(ClientRow)) or 0
    if existing_clients == 0 or reset:
        return load_dataset_to_db(
            engine,
            dataset_dir=dataset_dir,
            expected_schema_version=expected_schema_version,
        )
    return verify_manifest_integrity(dataset_dir, expected_schema_version=expected_schema_version)


def verify_simulation_invariants(
    engine: Engine,
    *,
    simulation_run_id: str,
) -> tuple[int, int, int, int, int, bool, int]:
    """Audit DB execution, authorization, suitability, outbox, and ledger invariants post-run."""
    factory = create_session_factory(engine)
    market_repo = MarketRepository()

    with factory() as db:
        exec_rows = db.scalars(select(ExecutionRow)).all()
        order_by_id = {r.order_id: r for r in db.scalars(select(OrderRow)).all()}
        pct_by_id = {r.pct_id: r for r in db.scalars(select(ProofCarryingTradeRow)).all()}
        auth_by_pct = {r.pct_id: r for r in db.scalars(select(AuthorizationRow)).all()}
        base_instruments = market_repo.list_instruments(db)

        mandate_rows = db.scalars(
            select(ClientMandateRow).order_by(ClientMandateRow.client_id, ClientMandateRow.mandate_version.desc())
        ).all()
        mandates_by_client: dict[str, list[ClientMandateRow]] = {}
        for m_row in mandate_rows:
            mandates_by_client.setdefault(m_row.client_id, []).append(m_row)

        buy_execs = [ex for ex in exec_rows if ex.action == "BUY"]
        buy_sessions = sorted({ex.sim_session for ex in buy_execs})
        buy_iids = sorted({ex.instrument_id for ex in buy_execs})
        quote_tiers: dict[tuple[int, str], int | None] = {}
        if buy_sessions and buy_iids:
            for s_idx in range(0, len(buy_sessions), 400):
                sess_chunk = buy_sessions[s_idx : s_idx + 400]
                q_rows = db.execute(
                    select(
                        InstrumentPriceRow.sim_session,
                        InstrumentPriceRow.instrument_id,
                        InstrumentPriceRow.credit_tier,
                    ).where(
                        InstrumentPriceRow.sim_session.in_(sess_chunk),
                        InstrumentPriceRow.instrument_id.in_(buy_iids),
                    )
                ).all()
                for sim_sess, iid, c_tier in q_rows:
                    quote_tiers[(sim_sess, iid)] = c_tier

        compliance_breaches = 0
        authorization_bypasses = 0
        unsuitable_trades = 0

        for ex in exec_rows:
            if ex.action not in {"BUY", "SELL"}:
                continue
            order = order_by_id.get(ex.order_id)
            if order is None:
                authorization_bypasses += 1
                continue
            pct = pct_by_id.get(order.pct_id)
            auth = auth_by_pct.get(order.pct_id)
            if pct is None or pct.compliance_status != "APPROVED":
                compliance_breaches += 1
            if auth is None or auth.consumed_at is None:
                authorization_bypasses += 1

            # Verify post-run suitability of executed BUY positions against active session mandate & quote tier.
            if ex.action == "BUY":
                mandate = next(
                    (m for m in mandates_by_client.get(ex.client_id, ()) if m.effective_from_session <= ex.sim_session),
                    None,
                )
                inst = base_instruments.get(ex.instrument_id)
                if inst is None or mandate is None:
                    unsuitable_trades += 1
                    continue
                eff_tier = quote_tiers.get((ex.sim_session, ex.instrument_id), inst.credit_tier)
                if (
                    inst.instrument_id in mandate.restricted_instruments
                    or inst.asset_class in mandate.restricted_classes
                    or inst.sector in mandate.restricted_sectors
                    or (eff_tier is not None and eff_tier > mandate.max_credit_tier)
                ):
                    unsuitable_trades += 1

        snapshot_count = int(
            db.scalar(
                select(func.count())
                .select_from(PortfolioDailySnapshotRow)
                .where(PortfolioDailySnapshotRow.simulation_run_id == simulation_run_id)
            )
            or 0
        )
        unpublished = int(
            db.scalar(
                select(func.count())
                .select_from(OutboxEventRow)
                .where(OutboxEventRow.simulation_run_id == simulation_run_id)
                .where(OutboxEventRow.published_at.is_(None))
            )
            or 0
        )
        deliberation_count = int(
            db.scalar(
                select(func.count())
                .select_from(DeliberationRow)
                .where(DeliberationRow.simulation_run_id == simulation_run_id)
            )
            or 0
        )
        chain_ok = verify_audit_chain(db, simulation_run_id)

    return (
        compliance_breaches,
        unsuitable_trades,
        authorization_bypasses,
        snapshot_count,
        unpublished,
        chain_ok,
        deliberation_count,
    )


async def run_combined_simulation(
    *,
    database_url: str | None = None,
    dataset_dir: Path = Path("datasets"),
    simulation_run_id: str | None = None,
    num_sessions: int = 500,
    reset: bool = False,
    settings: Settings | None = None,
    event_bus: EventBus | None = None,
) -> CombinedSimulationResult:
    """Load verified dataset artifacts, execute SimulationEngine, and persist run telemetry."""
    t0 = time.perf_counter()
    cfg = get_settings() if settings is None else settings
    run_id = cfg.simulation_run_id if simulation_run_id is None else simulation_run_id
    db_url = cfg.database_url if database_url is None else database_url

    engine = create_db_engine(db_url)
    try:
        manifest = run_load_dataset(
            engine,
            dataset_dir=dataset_dir,
            reset=reset,
            expected_schema_version=cfg.data_schema_version,
        )
        session_factory = create_session_factory(engine)
        market_repo = MarketRepository()

        with session_factory() as db:
            snapshots = market_repo.list_all_snapshots(db)
            events = market_repo.list_all_events(db)
            clients_count = int(db.scalar(select(func.count()).select_from(ClientRow)) or 0)

            existing_run = db.scalar(select(SimulationRunRow).where(SimulationRunRow.run_id == run_id))
            if existing_run is None:
                db.add(
                    SimulationRunRow(
                        run_id=run_id,
                        seed=manifest.root_seed,
                        config_hash=manifest.config_sha256,
                        event_bus_backend=cfg.event_bus_backend,
                        execution_duration_sec=0.0,
                        status="RUNNING",
                        summary_metrics={},
                    )
                )
            else:
                existing_run.status = "RUNNING"
                existing_run.event_bus_backend = cfg.event_bus_backend
            db.commit()

        session_dates = {sess: snap.sim_date for sess, snap in snapshots.items()}
        clock = SimulationClock(session_dates=session_dates)
        feed = DatabaseMarketFeed(cache=True)
        dispatcher = DiscreteEventDispatcher(events)
        active_bus = build_event_bus(cfg) if event_bus is None else event_bus

        sim_engine = SimulationEngine(
            session_factory=session_factory,
            clock=clock,
            market_feed=feed,
            event_dispatcher=dispatcher,
            event_bus=active_bus,
            settings=cfg,
        )
        try:
            summary: SimulationRunSummary = await sim_engine.run(
                simulation_run_id=run_id,
                num_sessions=num_sessions,
            )
        except Exception:
            with session_factory() as err_db:
                err_row = err_db.scalar(select(SimulationRunRow).where(SimulationRunRow.run_id == run_id))
                if err_row is not None:
                    err_row.status = "FAILED"
                    err_db.commit()
            raise
        duration_sec = round(time.perf_counter() - t0, 4)

        (
            compliance_breaches,
            unsuitable_trades,
            authorization_bypasses,
            snapshot_count,
            unpublished_outbox,
            chain_ok,
            deliberation_count,
        ) = verify_simulation_invariants(engine, simulation_run_id=run_id)

        result = CombinedSimulationResult(
            simulation_run_id=run_id,
            sessions_executed=summary.sessions_executed,
            clients_count=clients_count,
            client_day_snapshots=snapshot_count,
            total_executed_trades=summary.total_executed_trades,
            total_rejected_or_deferred=summary.total_rejected_or_deferred,
            total_corporate_actions=summary.total_corporate_actions,
            max_nav_conservation_error=summary.max_nav_conservation_error,
            audit_chain_valid=summary.audit_chain_valid and chain_ok,
            compliance_breaches=compliance_breaches,
            unsuitable_trades=unsuitable_trades,
            authorization_bypasses=authorization_bypasses,
            unpublished_outbox_events=unpublished_outbox,
            deliberations_persisted=deliberation_count,
            duration_sec=duration_sec,
            event_bus_backend=cfg.event_bus_backend,
            manifest_sha256=manifest.dataset_content_sha256,
        )

        with session_factory() as db:
            run_row = db.scalar(select(SimulationRunRow).where(SimulationRunRow.run_id == run_id))
            if run_row is not None:
                run_row.execution_duration_sec = duration_sec
                run_row.status = "COMPLETED"
                run_row.summary_metrics = asdict(result)
                db.commit()

        return result
    finally:
        engine.dispose()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="apms",
        description="APMS - Autonomous Portfolio Management System CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_load = sub.add_parser("load-dataset", help="Verify manifest checksums and load datasets/ into DB.")
    p_load.add_argument("--dataset-dir", type=Path, default=Path("datasets"))
    p_load.add_argument("--database-url", type=str, default=None)
    p_load.add_argument("--reset", action="store_true")

    p_sim = sub.add_parser("simulate", help="Run full combined simulation over loaded dataset.")
    p_sim.add_argument("--dataset-dir", type=Path, default=Path("datasets"))
    p_sim.add_argument("--database-url", type=str, default=None)
    p_sim.add_argument("--run-id", type=str, default=None)
    p_sim.add_argument("--sessions", type=int, default=500)
    p_sim.add_argument("--reset", action="store_true")
    p_sim.add_argument("--backend", choices=["memory", "kafka"], default=None)

    p_eval = sub.add_parser("evaluate", help="Compute Track 1/2 metrics, 24-case oracle, and Track 3 benchmarks.")
    p_eval.add_argument("--database-url", type=str, default=None)
    p_eval.add_argument("--run-id", type=str, default=None)
    p_eval.add_argument("--include-scenarios", action="store_true")
    p_eval.add_argument("--include-benchmarks", action="store_true")
    p_eval.add_argument("--benchmark-sessions", type=int, default=30)
    p_eval.add_argument("--report-dir", type=Path, default=None)

    p_pipe = sub.add_parser("pipeline", help="Run single-process dataset load, 500-session sim, and full evaluation.")
    p_pipe.add_argument("--dataset-dir", type=Path, default=Path("datasets"))
    p_pipe.add_argument("--database-url", type=str, default=None)
    p_pipe.add_argument("--run-id", type=str, default=None)
    p_pipe.add_argument("--sessions", type=int, default=500)
    p_pipe.add_argument("--reset", action=argparse.BooleanOptionalAction, default=True)
    p_pipe.add_argument("--backend", choices=["memory", "kafka"], default=None)
    p_pipe.add_argument("--benchmark-sessions", type=int, default=30)
    p_pipe.add_argument("--report-dir", type=Path, default=Path("reports"))

    p_serve = sub.add_parser("serve", help="Launch APMS FastAPI REST & SSE observability gateway.")
    p_serve.add_argument("--host", type=str, default="0.0.0.0")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--database-url", type=str, default=None)
    p_serve.add_argument("--dataset-dir", type=Path, default=Path("datasets"))
    p_serve.add_argument("--report-dir", type=Path, default=Path("reports"))
    p_serve.add_argument("--frontend-dist", type=Path, default=Path("src/frontend/dist"))

    return parser


def _execute_evaluation_suite(
    *,
    db_url: str,
    run_id: str,
    cfg: Settings,
    include_scenarios: bool,
    include_benchmarks: bool,
    benchmark_sessions: int,
    report_dir: Path | None,
    dataset_dir: Path = Path("datasets"),
) -> dict[str, Any]:
    """Run metrics, optional 24-case oracle, and unified parallel benchmark/ablation suites."""
    out_payload: dict[str, Any] = {}
    precomputed_variants = None
    world = None
    if include_benchmarks:
        world = load_cached_evaluation_world(dataset_dir, num_sessions=benchmark_sessions)
        all_specs = (*BENCHMARK_CONFIGS, *ABLATION_VARIANTS)
        prefixes = {
            **{spec.variant_id: f"{run_id}-BENCH" for spec in BENCHMARK_CONFIGS},
            **{spec.variant_id: f"{run_id}-ABL" for spec in ABLATION_VARIANTS},
        }
        precomputed_variants = evaluate_variants_batch(
            world,
            all_specs,
            num_sessions=benchmark_sessions,
            settings=cfg,
            run_id_prefixes=prefixes,
        )

    engine = create_db_engine(db_url)
    try:
        ensure_schema(engine)
        sf = create_session_factory(engine)
        with sf() as db:
            metrics_rep = compute_run_evaluation_metrics(db, run_id=run_id, persist=True)
            out_payload["metrics"] = metrics_rep.model_dump(mode="json")
            if include_scenarios:
                oracle_rep = run_scenario_oracle_suite(
                    db,
                    run_id=f"{run_id}-ORACLE",
                    settings=cfg,
                    persist_results=True,
                    report_dir=report_dir,
                )
                out_payload["oracle"] = {
                    "passed_count": oracle_rep.passed_count,
                    "total_scenarios": oracle_rep.total_scenarios,
                    "pass_rate_pct": oracle_rep.pass_rate_pct,
                }
            if include_benchmarks and world is not None:
                bench_rep = run_comparative_benchmark(
                    db,
                    run_id=f"{run_id}-BENCH",
                    dataset_dir=dataset_dir,
                    num_sessions=benchmark_sessions,
                    world=world,
                    settings=cfg,
                    persist_results=True,
                    report_dir=report_dir,
                    precomputed_variants=precomputed_variants,
                )
                ablation_rep = run_ablation_suite(
                    db,
                    run_id=f"{run_id}-ABL",
                    dataset_dir=dataset_dir,
                    num_sessions=benchmark_sessions,
                    world=world,
                    baseline_config_c=bench_rep.variants["CONFIG_C_APMS_PCAP"],
                    settings=cfg,
                    persist_results=True,
                    report_dir=report_dir,
                    precomputed_variants=precomputed_variants,
                )
                out_payload["benchmark"] = bench_rep.model_dump(mode="json")
                out_payload["ablation"] = ablation_rep.model_dump(mode="json")
            db.commit()
    finally:
        engine.dispose()
    return out_payload


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting dataset load and full 50-account x 500-session simulation."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    base_cfg = get_settings()

    if args.command == "load-dataset":
        db_url = base_cfg.database_url if args.database_url is None else args.database_url
        engine = create_db_engine(db_url)
        try:
            manifest = run_load_dataset(
                engine,
                dataset_dir=args.dataset_dir,
                reset=bool(args.reset),
                expected_schema_version=base_cfg.data_schema_version,
            )
            print(
                json.dumps(
                    {
                        "status": "loaded",
                        "data_schema_version": manifest.data_schema_version,
                        "dataset_content_sha256": manifest.dataset_content_sha256,
                        "counts": manifest.counts,
                    },
                    indent=2,
                )
            )
        finally:
            engine.dispose()
        return 0

    if args.command == "simulate":
        cfg = base_cfg.model_copy(update={"event_bus_backend": args.backend}) if args.backend is not None else base_cfg
        res = asyncio.run(
            run_combined_simulation(
                database_url=args.database_url,
                dataset_dir=args.dataset_dir,
                simulation_run_id=args.run_id,
                num_sessions=int(args.sessions),
                reset=bool(args.reset),
                settings=cfg,
            )
        )
        print(json.dumps(asdict(res), indent=2))
        return 0

    if args.command == "evaluate":
        db_url = base_cfg.database_url if args.database_url is None else args.database_url
        run_id = base_cfg.simulation_run_id if args.run_id is None else args.run_id
        out_payload = _execute_evaluation_suite(
            db_url=db_url,
            run_id=run_id,
            cfg=base_cfg,
            include_scenarios=bool(args.include_scenarios),
            include_benchmarks=bool(args.include_benchmarks),
            benchmark_sessions=int(args.benchmark_sessions),
            report_dir=args.report_dir,
        )
        print(json.dumps(out_payload, indent=2))
        return 0

    if args.command == "pipeline":
        cfg = base_cfg.model_copy(update={"event_bus_backend": args.backend}) if args.backend is not None else base_cfg
        db_url = cfg.database_url if args.database_url is None else args.database_url
        run_id = cfg.simulation_run_id if args.run_id is None else args.run_id

        t_sim0 = time.perf_counter()
        sim_res = asyncio.run(
            run_combined_simulation(
                database_url=db_url,
                dataset_dir=args.dataset_dir,
                simulation_run_id=run_id,
                num_sessions=int(args.sessions),
                reset=bool(args.reset),
                settings=cfg,
            )
        )
        sim_elapsed = round(time.perf_counter() - t_sim0, 3)

        t_eval0 = time.perf_counter()
        eval_payload = _execute_evaluation_suite(
            db_url=db_url,
            run_id=run_id,
            cfg=cfg,
            include_scenarios=True,
            include_benchmarks=True,
            benchmark_sessions=int(args.benchmark_sessions),
            report_dir=args.report_dir,
            dataset_dir=args.dataset_dir,
        )
        eval_elapsed = round(time.perf_counter() - t_eval0, 3)

        print(
            json.dumps(
                {
                    "simulation": asdict(sim_res),
                    "oracle": eval_payload.get("oracle"),
                    "benchmark_duration_sec": (eval_payload.get("benchmark") or {}).get("total_duration_sec"),
                    "ablation_duration_sec": (eval_payload.get("ablation") or {}).get("total_duration_sec"),
                    "pipeline_timing": {
                        "simulation_sec": sim_elapsed,
                        "evaluation_sec": eval_elapsed,
                    },
                },
                indent=2,
            )
        )
        return 0

    if args.command == "serve":
        import uvicorn

        from apms.api.app import create_app

        app = create_app(
            database_url=args.database_url,
            settings=base_cfg,
            dataset_dir=args.dataset_dir,
            report_dir=args.report_dir,
            frontend_dist_dir=args.frontend_dist,
        )
        uvicorn.run(app, host=str(args.host), port=int(args.port))
        return 0

    return 1


__all__: list[str] = [
    "CombinedSimulationResult",
    "ensure_schema",
    "main",
    "run_combined_simulation",
    "run_load_dataset",
    "verify_simulation_invariants",
]


if __name__ == "__main__":
    sys.exit(main())
