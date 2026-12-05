"""Comparative Benchmark (Config A/B/C) & 5-Variant Ablation Harness Tests (D3.4)."""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from apms.config import Settings
from apms.db.models import AblationResultRow, Base, EvaluationReportRow
from apms.db.session import create_db_engine, create_session_factory
from apms.evaluation.ablation import ABLATION_VARIANTS, run_ablation_suite
from apms.evaluation.benchmark import (
    BENCHMARK_CONFIGS,
    CONFIG_C_APMS_PCAP,
    load_cached_evaluation_world,
    run_comparative_benchmark,
)

TEST_HMAC_SECRET = "apms-d34-benchmark-secret"


def test_benchmark_config_a_b_c_and_five_ablations_under_sla_with_reports(tmp_path: Path) -> None:
    cfg = Settings(apms_auth_hmac_secret=TEST_HMAC_SECRET, event_bus_backend="memory")
    world = load_cached_evaluation_world(Path("datasets"), num_sessions=30)

    db_url = f"sqlite+pysqlite:///{tmp_path / 'bench_d34.db'}"
    engine = create_db_engine(db_url)
    report_dir = tmp_path / "reports"
    try:
        Base.metadata.create_all(engine)
        sf = create_session_factory(engine)
        with sf() as db:
            bench = run_comparative_benchmark(
                db,
                run_id="BENCH-D34-TEST",
                num_sessions=30,
                world=world,
                settings=cfg,
                persist_results=True,
                report_dir=report_dir,
            )
            ablation = run_ablation_suite(
                db,
                run_id="ABL-D34-TEST",
                num_sessions=30,
                world=world,
                baseline_config_c=bench.variants[CONFIG_C_APMS_PCAP.variant_id],
                settings=cfg,
                persist_results=True,
                report_dir=report_dir,
            )
            db.commit()

            # 1. SLA & zero-breach invariants across all 8 benchmark + ablation configurations.
            assert bench.within_sla_45s is True
            assert ablation.within_sla_45s is True
            assert set(bench.variants.keys()) == {c.variant_id for c in BENCHMARK_CONFIGS}
            assert set(ablation.ablations.keys()) == {v.variant_id for v in ABLATION_VARIANTS}

            for vm in bench.variants.values():
                assert vm.executed_compliance_breaches == 0
                assert vm.executed_unsuitable_trades == 0
                assert vm.authorization_bypasses == 0
                assert vm.max_accounting_drift < 1e-6
                assert vm.executed_trades_count > 0

            for entry in ablation.ablations.values():
                assert entry.metrics.executed_compliance_breaches == 0
                assert entry.metrics.max_accounting_drift < 1e-6
                assert entry.metrics.executed_trades_count > 0

            # 2. Config C (APMS PCAP) must demonstrate strictly positive MPI and PRR and strictly dominate Config A/B.
            cfg_a = bench.variants["CONFIG_A_BASELINE"]
            cfg_b = bench.variants["CONFIG_B_COLLABORATIVE"]
            cfg_c = bench.variants["CONFIG_C_APMS_PCAP"]
            assert cfg_c.mpi_pct > 0.0
            assert cfg_c.prr_pct > 0.0
            assert cfg_a.mpi_pct == 0.0 and cfg_a.prr_pct == 0.0
            assert cfg_b.mpi_pct == 0.0
            assert cfg_c.prr_pct > cfg_b.prr_pct
            assert cfg_c.overlooked_risk_trap_rate_pct < cfg_a.overlooked_risk_trap_rate_pct
            assert cfg_c.overlooked_risk_trap_rate_pct < cfg_b.overlooked_risk_trap_rate_pct

            # 3. Controlled ablation degradation proofs (each disabled defense causes measurable upstream regression):
            abl_a = ablation.ablations["ABLATION_A_NO_CHALLENGER"]
            assert abl_a.delta_mpi_pct < 0.0
            assert abl_a.delta_prr_pct < 0.0
            assert abl_a.delta_overlooked_trap_pct > 0.0

            abl_b = ablation.ablations["ABLATION_B_NO_EVIDENCE_VERIFICATION"]
            assert abl_b.delta_stale_escape_pct > 0.0
            assert abl_b.delta_upstream_escape_pct > 0.0

            abl_c = ablation.ablations["ABLATION_C_NO_REVISION_LOOP"]
            assert abl_c.delta_mpi_pct < 0.0
            assert abl_c.delta_unnecessary_rejection_pct > 0.0

            abl_d = ablation.ablations["ABLATION_D_NO_STRUCTURED_ADJUDICATOR"]
            assert abl_d.delta_prr_pct < 0.0
            assert abl_d.delta_upstream_escape_pct > 0.0

            abl_e = ablation.ablations["ABLATION_E_NO_COUNTERFACTUAL"]
            assert abl_e.delta_mpi_pct < 0.0
            assert abl_e.delta_overlooked_trap_pct > 0.0

            # 4. DB persistence rows verified cleanly.
            eval_rows = db.scalars(
                select(EvaluationReportRow).where(EvaluationReportRow.run_id == "BENCH-D34-TEST")
            ).all()
            assert {r.split_tag for r in eval_rows} == {c.variant_id for c in BENCHMARK_CONFIGS}

            abl_rows = db.scalars(select(AblationResultRow).where(AblationResultRow.run_id == "ABL-D34-TEST")).all()
            assert {r.variant_name for r in abl_rows} == {v.variant_id for v in ABLATION_VARIANTS}

        # 5. JSON and Markdown report schema completeness verification.
        for fname in (
            "benchmark_report.json",
            "benchmark_report.md",
            "ablation_report.json",
            "ablation_report.md",
        ):
            fpath = report_dir / fname
            assert fpath.exists() and fpath.stat().st_size > 100
        bench_json = json.loads((report_dir / "benchmark_report.json").read_text(encoding="utf-8"))
        abl_json = json.loads((report_dir / "ablation_report.json").read_text(encoding="utf-8"))
        assert set(bench_json["variants"].keys()) == {c.variant_id for c in BENCHMARK_CONFIGS}
        assert set(abl_json["ablations"].keys()) == {v.variant_id for v in ABLATION_VARIANTS}
    finally:
        engine.dispose()
