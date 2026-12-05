"""Three-track empirical evaluation, 2-year performance telemetry, and scenario oracle runner (D3.3-D3.4)."""

from apms.evaluation.ablation import (
    AblationDeltaEntry,
    AblationSuiteReport,
    run_ablation_suite,
)
from apms.evaluation.benchmark import (
    BENCHMARK_CONFIGS,
    BenchmarkSuiteReport,
    CachedEvaluationWorld,
    EvaluationVariantSpec,
    VariantEvaluationMetrics,
    evaluate_variant_on_cached_world,
    load_cached_evaluation_world,
    run_comparative_benchmark,
)
from apms.evaluation.metrics import (
    ClientMetricsSummary,
    EvaluationMetricsReport,
    HorizonEvaluationMetrics,
    MPIEvaluationResult,
    PCAPQualitySummary,
    SafetyInvariantSummary,
    SegmentMetricsSummary,
    compute_run_evaluation_metrics,
    evaluate_mpi_criteria,
    persist_evaluation_reports,
)
from apms.evaluation.scenarios import (
    ScenarioCaseOutcome,
    ScenarioSuiteReport,
    run_scenario_oracle_suite,
)

__all__ = [
    "BENCHMARK_CONFIGS",
    "AblationDeltaEntry",
    "AblationSuiteReport",
    "BenchmarkSuiteReport",
    "CachedEvaluationWorld",
    "ClientMetricsSummary",
    "EvaluationMetricsReport",
    "EvaluationVariantSpec",
    "HorizonEvaluationMetrics",
    "MPIEvaluationResult",
    "PCAPQualitySummary",
    "SafetyInvariantSummary",
    "ScenarioCaseOutcome",
    "ScenarioSuiteReport",
    "SegmentMetricsSummary",
    "VariantEvaluationMetrics",
    "compute_run_evaluation_metrics",
    "evaluate_mpi_criteria",
    "evaluate_variant_on_cached_world",
    "load_cached_evaluation_world",
    "persist_evaluation_reports",
    "run_ablation_suite",
    "run_comparative_benchmark",
    "run_scenario_oracle_suite",
]
