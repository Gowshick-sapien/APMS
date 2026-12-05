"""Five-Variant Controlled PCAP Ablation Harness & Delta Reporting (D3.4)."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.orm import Session

from apms.config import Settings, get_settings
from apms.db.models import AblationResultRow, SimulationRunRow
from apms.evaluation.benchmark import (
    CONFIG_C_APMS_PCAP,
    DEFAULT_BENCHMARK_SESSIONS,
    DEFAULT_REPORTS_DIR,
    CachedEvaluationWorld,
    EvaluationVariantSpec,
    VariantEvaluationMetrics,
    evaluate_variant_on_cached_world,
    evaluate_variants_batch,
    load_cached_evaluation_world,
)

ABLATION_A_NO_CHALLENGER = EvaluationVariantSpec(
    variant_id="ABLATION_A_NO_CHALLENGER",
    display_name="Ablation A: No Challenger",
    category="ABLATION",
    enable_challenger=False,
)

ABLATION_B_NO_EVIDENCE_VERIFICATION = EvaluationVariantSpec(
    variant_id="ABLATION_B_NO_EVIDENCE_VERIFICATION",
    display_name="Ablation B: No Evidence Verification",
    category="ABLATION",
    enable_evidence_verification=False,
)

ABLATION_C_NO_REVISION_LOOP = EvaluationVariantSpec(
    variant_id="ABLATION_C_NO_REVISION_LOOP",
    display_name="Ablation C: No Revision Loop",
    category="ABLATION",
    enable_revision_loop=False,
)

ABLATION_D_NO_STRUCTURED_ADJUDICATOR = EvaluationVariantSpec(
    variant_id="ABLATION_D_NO_STRUCTURED_ADJUDICATOR",
    display_name="Ablation D: No Structured Adjudicator",
    category="ABLATION",
    enable_structured_adjudicator=False,
)

ABLATION_E_NO_COUNTERFACTUAL = EvaluationVariantSpec(
    variant_id="ABLATION_E_NO_COUNTERFACTUAL",
    display_name="Ablation E: No Counterfactual Evaluation",
    category="ABLATION",
    enable_counterfactual_upstream=False,
)

ABLATION_VARIANTS: tuple[EvaluationVariantSpec, ...] = (
    ABLATION_A_NO_CHALLENGER,
    ABLATION_B_NO_EVIDENCE_VERIFICATION,
    ABLATION_C_NO_REVISION_LOOP,
    ABLATION_D_NO_STRUCTURED_ADJUDICATOR,
    ABLATION_E_NO_COUNTERFACTUAL,
)


class AblationDeltaEntry(BaseModel):
    """Measured ablation variant metrics and signed deltas relative to full Config C baseline."""

    variant_id: str
    display_name: str
    metrics: VariantEvaluationMetrics
    delta_mpi_pct: float
    delta_prr_pct: float
    delta_upstream_escape_pct: float
    delta_overlooked_trap_pct: float
    delta_unnecessary_rejection_pct: float
    delta_stale_escape_pct: float


class AblationSuiteReport(BaseModel):
    """Complete 5-variant ablation evaluation summary anchored to Config C full pipeline."""

    run_id: str
    sessions_evaluated: int
    total_duration_sec: float
    within_sla_45s: bool
    baseline_config_c: VariantEvaluationMetrics
    ablations: dict[str, AblationDeltaEntry] = Field(default_factory=dict)


def run_ablation_suite(
    db: Session | None = None,
    *,
    run_id: str = "ABLATION-D34-TRACK3",
    dataset_dir: Path = Path("datasets"),
    num_sessions: int = DEFAULT_BENCHMARK_SESSIONS,
    world: CachedEvaluationWorld | None = None,
    baseline_config_c: VariantEvaluationMetrics | None = None,
    settings: Settings | None = None,
    persist_results: bool = True,
    report_dir: Path | None = DEFAULT_REPORTS_DIR,
    precomputed_variants: Mapping[str, VariantEvaluationMetrics] | None = None,
) -> AblationSuiteReport:
    """Execute all 5 controlled PCAP ablations cleanly over shared cached series."""
    t0 = time.perf_counter()
    cfg = get_settings() if settings is None else settings
    active_world = load_cached_evaluation_world(dataset_dir, num_sessions=num_sessions) if world is None else world

    baseline = (
        evaluate_variant_on_cached_world(
            active_world,
            CONFIG_C_APMS_PCAP,
            num_sessions=num_sessions,
            settings=cfg,
            run_id_prefix=run_id,
        )
        if baseline_config_c is None
        else baseline_config_c
    )

    if precomputed_variants is not None and all(s.variant_id in precomputed_variants for s in ABLATION_VARIANTS):
        evaluated = {s.variant_id: precomputed_variants[s.variant_id] for s in ABLATION_VARIANTS}
        from_precomputed = True
    else:
        evaluated = evaluate_variants_batch(
            active_world,
            ABLATION_VARIANTS,
            num_sessions=num_sessions,
            settings=cfg,
            default_run_id_prefix=run_id,
        )
        from_precomputed = False

    ablations: dict[str, AblationDeltaEntry] = {}
    for spec in ABLATION_VARIANTS:
        m = evaluated[spec.variant_id]
        ablations[spec.variant_id] = AblationDeltaEntry(
            variant_id=spec.variant_id,
            display_name=spec.display_name,
            metrics=m,
            delta_mpi_pct=round(m.mpi_pct - baseline.mpi_pct, 4),
            delta_prr_pct=round(m.prr_pct - baseline.prr_pct, 4),
            delta_upstream_escape_pct=round(
                m.upstream_invalid_escape_rate_pct - baseline.upstream_invalid_escape_rate_pct, 2
            ),
            delta_overlooked_trap_pct=round(
                m.overlooked_risk_trap_rate_pct - baseline.overlooked_risk_trap_rate_pct, 2
            ),
            delta_unnecessary_rejection_pct=round(
                m.unnecessary_rejection_rate_pct - baseline.unnecessary_rejection_rate_pct, 2
            ),
            delta_stale_escape_pct=round(m.stale_evidence_escape_rate_pct - baseline.stale_evidence_escape_rate_pct, 2),
        )

    total_dur = (
        round(max((m.duration_sec for m in evaluated.values()), default=0.0), 3)
        if from_precomputed
        else round(time.perf_counter() - t0, 3)
    )
    report = AblationSuiteReport(
        run_id=run_id,
        sessions_evaluated=min(num_sessions, active_world.max_session_loaded),
        total_duration_sec=total_dur,
        within_sla_45s=total_dur <= 45.0,
        baseline_config_c=baseline,
        ablations=ablations,
    )

    if persist_results and db is not None:
        if db.get(SimulationRunRow, run_id) is None:
            db.add(
                SimulationRunRow(
                    run_id=run_id,
                    seed=active_world.root_seed,
                    config_hash=active_world.config_sha256,
                    event_bus_backend=cfg.event_bus_backend,
                    execution_duration_sec=total_dur,
                    status="COMPLETED",
                    summary_metrics={"ablation_variants": list(ablations.keys())},
                )
            )
            db.flush()
        db.execute(delete(AblationResultRow).where(AblationResultRow.run_id == run_id))
        for vid, entry in ablations.items():
            db.add(
                AblationResultRow(
                    run_id=run_id,
                    variant_name=vid,
                    metrics_json=entry.model_dump(mode="json"),
                )
            )
        db.flush()

    if report_dir is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / "ablation_report.json").write_text(
            json.dumps(report.model_dump(mode="json"), indent=2) + "\n",
            encoding="utf-8",
        )
        lines = [
            f"# APMS Controlled Five-Variant Ablation Study (`{run_id}`)",
            "",
            (
                f"- **Reference Baseline:** `{baseline.display_name}` (`MPI={baseline.mpi_pct:.2f}%`, "
                f"`PRR={baseline.prr_pct:.2f}%`, `Breaches={baseline.executed_compliance_breaches}`)"
            ),
            f"- **Ablation Suite Runtime:** `{total_dur:.2f} s` (SLA `<= 45 s`: `{report.within_sla_45s}`)",
            "",
            (
                "| Variant | MPI (%) | Delta MPI | PRR (%) | Delta PRR | "
                "Traps (%) | Escape (%) | Unnec Reject (%) | Breaches |"
            ),
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for spec in ABLATION_VARIANTS:
            e = ablations[spec.variant_id]
            m = e.metrics
            lines.append(
                f"| `{e.display_name}` | `{m.mpi_pct:.2f}%` | `{e.delta_mpi_pct:+.2f}%` | "
                f"`{m.prr_pct:.2f}%` | `{e.delta_prr_pct:+.2f}%` | `{m.overlooked_risk_trap_rate_pct:.2f}%` | "
                f"`{m.upstream_invalid_escape_rate_pct:.2f}%` | `{m.unnecessary_rejection_rate_pct:.2f}%` | "
                f"`{m.executed_compliance_breaches}` |"
            )
        (report_dir / "ablation_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    return report


__all__ = [
    "ABLATION_A_NO_CHALLENGER",
    "ABLATION_B_NO_EVIDENCE_VERIFICATION",
    "ABLATION_C_NO_REVISION_LOOP",
    "ABLATION_D_NO_STRUCTURED_ADJUDICATOR",
    "ABLATION_E_NO_COUNTERFACTUAL",
    "ABLATION_VARIANTS",
    "AblationDeltaEntry",
    "AblationSuiteReport",
    "run_ablation_suite",
]
