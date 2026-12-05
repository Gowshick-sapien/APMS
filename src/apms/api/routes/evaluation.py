"""Evaluation summary, 24-case Scenario Oracle, and 5-variant Ablation endpoints (D3.5)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import select

from apms.api.dependencies import DbDep, RuntimeDep
from apms.api.schemas import (
    AblationResultsResponse,
    EvaluationSummaryResponse,
    ScenarioResultsResponse,
)
from apms.db.models import AblationResultRow, EvaluationReportRow, ScenarioResultRow

router = APIRouter(prefix="/api/v1/evaluation", tags=["evaluation"])


def _read_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return dict(data) if isinstance(data, dict) else None


@router.get("/summary", response_model=EvaluationSummaryResponse)
def get_evaluation_summary(
    db: DbDep,
    runtime: RuntimeDep,
    run_id: str | None = Query(default=None),
) -> EvaluationSummaryResponse:
    """Return Track 1/2 FULL and EVAL_376_500 telemetry plus Config A/B/C benchmarks."""
    stmt = select(EvaluationReportRow).order_by(EvaluationReportRow.id.desc())
    if run_id is not None:
        stmt = stmt.where(EvaluationReportRow.run_id == run_id)
    rows = db.scalars(stmt).all()

    reports: list[dict[str, Any]] = []
    bench_variants: dict[str, Any] = {}
    resolved_run_id = run_id

    for row in rows:
        if resolved_run_id is None:
            resolved_run_id = row.run_id
        if row.track_name == "TRACK3_BENCHMARK":
            if row.split_tag not in bench_variants:
                bench_variants[row.split_tag] = dict(row.metrics_json)
        else:
            reports.append(
                {
                    "run_id": row.run_id,
                    "track_name": row.track_name,
                    "split_tag": row.split_tag,
                    **dict(row.metrics_json),
                }
            )

    benchmark_block: dict[str, Any] | None = (
        {"run_id": resolved_run_id, "variants": bench_variants} if bench_variants else None
    )
    if benchmark_block is None:
        benchmark_block = _read_json_if_exists(runtime.report_dir / "benchmark_report.json")

    return EvaluationSummaryResponse(
        run_id=resolved_run_id,
        reports=reports,
        benchmark=benchmark_block,
    )


@router.get("/scenarios", response_model=ScenarioResultsResponse)
def get_scenario_results(
    db: DbDep,
    runtime: RuntimeDep,
    run_id: str | None = Query(default=None),
) -> ScenarioResultsResponse:
    """Return 24-case Scenario Oracle scorecard from DB or fallback generated artifact."""
    stmt = select(ScenarioResultRow).order_by(ScenarioResultRow.id)
    if run_id is not None:
        stmt = stmt.where(ScenarioResultRow.run_id == run_id)
    rows = db.scalars(stmt).all()

    if rows:
        target_rid = run_id or rows[-1].run_id
        filtered = [r for r in rows if r.run_id == target_rid]
        passed = sum(1 for r in filtered if r.passed)
        total = len(filtered)
        return ScenarioResultsResponse(
            run_id=target_rid,
            total_scenarios=total,
            passed_count=passed,
            failed_count=total - passed,
            pass_rate_pct=round(passed / max(1, total) * 100.0, 2),
            outcomes=[dict(r.details_json) for r in filtered],
        )

    fallback = _read_json_if_exists(runtime.report_dir / "scenario_oracle_report.json")
    if fallback is not None:
        return ScenarioResultsResponse(
            run_id=str(fallback.get("run_id", "")),
            total_scenarios=int(fallback.get("total_scenarios", 0)),
            passed_count=int(fallback.get("passed_count", 0)),
            failed_count=int(fallback.get("failed_count", 0)),
            pass_rate_pct=float(fallback.get("pass_rate_pct", 0.0)),
            outcomes=list(fallback.get("outcomes", [])),
        )

    return ScenarioResultsResponse(
        run_id=run_id,
        total_scenarios=0,
        passed_count=0,
        failed_count=0,
        pass_rate_pct=0.0,
        outcomes=[],
    )


@router.get("/ablation", response_model=AblationResultsResponse)
def get_ablation_results(
    db: DbDep,
    runtime: RuntimeDep,
    run_id: str | None = Query(default=None),
) -> AblationResultsResponse:
    """Return 5-variant controlled PCAP ablation metrics and deltas vs Config C."""
    stmt = select(AblationResultRow).order_by(AblationResultRow.id)
    if run_id is not None:
        stmt = stmt.where(AblationResultRow.run_id == run_id)
    rows = db.scalars(stmt).all()

    if rows:
        target_rid = run_id or rows[-1].run_id
        filtered = [r for r in rows if r.run_id == target_rid]
        bench_fallback = _read_json_if_exists(runtime.report_dir / "benchmark_report.json")
        baseline_c = (
            bench_fallback.get("variants", {}).get("CONFIG_C_APMS_PCAP") if isinstance(bench_fallback, dict) else None
        )
        return AblationResultsResponse(
            run_id=target_rid,
            variants_count=len(filtered),
            baseline_config_c=baseline_c,
            ablations=[dict(r.metrics_json) for r in filtered],
        )

    fallback = _read_json_if_exists(runtime.report_dir / "ablation_report.json")
    if fallback is not None:
        raw_abls = fallback.get("ablations", {})
        abls: list[dict[str, Any]] = []
        if isinstance(raw_abls, dict):
            abls = [dict(v) if isinstance(v, dict) else {"value": v} for v in raw_abls.values()]
        elif isinstance(raw_abls, list):
            abls = [dict(v) for v in raw_abls if isinstance(v, dict)]
        return AblationResultsResponse(
            run_id=str(fallback.get("run_id", "")),
            variants_count=len(abls),
            baseline_config_c=fallback.get("baseline_config_c"),
            ablations=abls,
        )

    return AblationResultsResponse(
        run_id=run_id,
        variants_count=0,
        baseline_config_c=None,
        ablations=[],
    )
