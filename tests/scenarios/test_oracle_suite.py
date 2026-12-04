"""Scenario Oracle 24/24 suite and Track 1/Track 2 metrics evaluator tests (D3.3)."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from apms.config import Settings
from apms.db.models import (
    Base,
    ClientRow,
    EvaluationReportRow,
    PortfolioDailySnapshotRow,
    ScenarioResultRow,
    SimulationRunRow,
)
from apms.db.session import create_db_engine, create_session_factory
from apms.deliberation.schemas import Challenge, ChallengeResponse
from apms.evaluation.metrics import (
    compute_run_evaluation_metrics,
    evaluate_mpi_criteria,
)
from apms.evaluation.scenarios import run_scenario_oracle_suite
from apms.financial.schemas import ClientMandate
from apms.governance.schemas import CounterfactualResult
from apms.main import run_combined_simulation

TEST_HMAC_SECRET = "apms-d33-oracle-test-secret"


def test_oracle_suite_24_of_24_and_no_hardcoded_scenario_lookups(tmp_path: Path) -> None:
    import ast

    src_text = Path("src/apms/evaluation/scenarios.py").read_text(encoding="utf-8")
    tree = ast.parse(src_text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert not node.value.startswith("SCN-"), f"Hardcoded scenario lookup found: {node.value}"

    db_url = f"sqlite+pysqlite:///{tmp_path / 'oracle_d33.db'}"
    engine = create_db_engine(db_url)
    try:
        Base.metadata.create_all(engine)
        sf = create_session_factory(engine)
        with sf() as db:
            report = run_scenario_oracle_suite(
                db,
                run_id="ORACLE-D33-SUITE",
                settings=Settings(apms_auth_hmac_secret=TEST_HMAC_SECRET),
                persist_results=True,
                report_dir=tmp_path / "reports",
            )
            db.commit()

            assert report.total_scenarios == 24
            assert report.passed_count == 24, [o.model_dump() for o in report.outcomes if not o.passed]
            assert report.failed_count == 0
            assert report.pass_rate_pct == 100.0

            persisted_rows = db.scalars(
                select(ScenarioResultRow).where(ScenarioResultRow.run_id == "ORACLE-D33-SUITE")
            ).all()
            assert len(persisted_rows) == 24
            assert all(row.passed for row in persisted_rows)

        assert (tmp_path / "reports" / "scenario_oracle_report.json").exists()
        md_text = (tmp_path / "reports" / "scenario_oracle_report.md").read_text(encoding="utf-8")
        assert "24 / 24" in md_text
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_metrics_evaluator_on_persisted_run_and_held_out_eval_split(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{tmp_path / 'metrics_d33.db'}"
    run_id = "SIM-D33-METRICS"
    sim_res = await run_combined_simulation(
        database_url=db_url,
        dataset_dir=Path("datasets"),
        simulation_run_id=run_id,
        num_sessions=15,
        reset=True,
        settings=Settings(
            database_url=db_url,
            apms_auth_hmac_secret=TEST_HMAC_SECRET,
            event_bus_backend="memory",
        ),
    )
    assert sim_res.total_executed_trades > 0

    engine = create_db_engine(db_url)
    try:
        sf = create_session_factory(engine)
        with sf() as db:
            report = compute_run_evaluation_metrics(db, run_id=run_id, persist=True)
            db.commit()

            assert "FULL" in report.horizons
            full = report.horizons["FULL"]
            assert full.sessions_count == 15
            assert len(full.by_client) == 50
            assert len(full.by_segment) >= 5
            assert full.safety.executed_compliance_breaches == 0
            assert full.safety.executed_unsuitable_trades == 0
            assert full.safety.authorization_bypasses == 0
            assert full.safety.unreconciled_executions == 0
            assert full.safety.max_accounting_drift < 1e-6
            assert full.safety.audit_chain_valid is True
            assert full.safety.trade_executions_count == sim_res.total_executed_trades
            assert full.pcap_quality.total_deliberations == sim_res.deliberations_persisted > 0
            assert full.pcap_quality.false_rejection_rate_pct == 0.0
            assert full.turnover > 0.0

            # Clone 375..380 snapshots to verify EVAL_376_500 held-out split slicing works seamlessly.
            sample_clients = db.scalars(select(ClientRow.client_id).limit(2)).all()
            for idx_s, sess in enumerate(range(375, 381)):
                for cid in sample_clients:
                    db.add(
                        PortfolioDailySnapshotRow(
                            simulation_run_id=run_id,
                            client_id=cid,
                            sim_session=sess,
                            portfolio_version=1,
                            cash_balance=100_000.0,
                            nav=1_000_000.0 * (1.0 + 0.001 * idx_s),
                            hhi=0.1,
                            duration=2.5,
                            liquidity_ratio=0.6,
                            rolling_drawdown=0.0,
                            asset_class_weights={"CASH": 0.1, "GOV_BOND": 0.4, "CORP_BOND": 0.2, "EQUITY_ETF": 0.3},
                        )
                    )
            db.flush()

            report_with_eval = compute_run_evaluation_metrics(db, run_id=run_id, persist=True)
            db.commit()
            assert "FULL" in report_with_eval.horizons
            assert "EVAL_376_500" in report_with_eval.horizons
            assert report_with_eval.horizons["EVAL_376_500"].start_session == 376
            assert report_with_eval.horizons["EVAL_376_500"].end_session == 380

            eval_rows = db.scalars(select(EvaluationReportRow).where(EvaluationReportRow.run_id == run_id)).all()
            assert {r.split_tag for r in eval_rows} == {"FULL", "EVAL_376_500"}
            assert int(db.scalar(select(func.count()).select_from(SimulationRunRow)) or 0) >= 1
    finally:
        engine.dispose()


def test_mpi_four_part_protocol_accepts_improvement_and_rejects_regression() -> None:
    mandate = ClientMandate(
        client_id="CLT-001",
        mandate_version=1,
        effective_from_session=0,
        segment="INCOME_GENERATION",
        risk_profile="MODERATE",
        primary_objective="INCOME",
        investment_horizon_months=60,
        target_weights={
            "CASH": 0.1,
            "MONEY_MARKET": 0.1,
            "GOV_BOND": 0.25,
            "CORP_BOND": 0.2,
            "BOND_ETF": 0.1,
            "EQUITY_ETF": 0.25,
        },
        drift_tolerance=0.04,
        max_equity_exposure=0.35,
        max_credit_exposure=0.45,
        max_issuer_exposure=0.12,
        max_sector_exposure=0.3,
        min_liquidity_ratio=0.15,
        max_credit_tier=4,
        max_duration=5.5,
        max_drawdown_tolerance=0.15,
        max_stress_loss_tolerance=0.08,
    )
    cf1 = CounterfactualResult(
        client_id="CLT-001",
        portfolio_version=1,
        market_snapshot_id="MKT-100",
        pre_nav=1_000_000.0,
        post_nav=999_000.0,
        pre_cash=200_000.0,
        post_cash=100_000.0,
        estimated_fee_and_slippage=600.0,
        pre_liquidity_ratio=0.50,
        post_liquidity_ratio=0.38,
        pre_duration=3.0,
        post_duration=3.2,
        pre_hhi=0.12,
        post_hhi=0.13,
        pre_drawdown=0.0,
        post_stressed_drawdown=0.032,
        estimated_net_yield=0.072,
        post_issuer_weights={"ISS-ENG-B": 0.11},
        post_sector_weights={"ENERGY": 0.11},
        stress_drawdown_100bps_rate=0.032,
        stress_drawdown_150bps_spread=0.029,
    )
    cf2_good = cf1.model_copy(
        update={
            "estimated_fee_and_slippage": 150.0,
            "post_liquidity_ratio": 0.41,
            "stress_drawdown_100bps_rate": 0.025,
            "post_stressed_drawdown": 0.025,
            "estimated_net_yield": 0.0715,
        }
    )
    ch_id = uuid4()
    ch = Challenge(
        challenge_id=ch_id,
        proposal_id=uuid4(),
        category="ALTERNATIVE",
        severity="HIGH",
        claim="Superior same-sector bond cuts spread cost.",
        explanation="Peer cuts spread by 90 bps.",
        evidence_ids=["MKT-100"],
        affected_constraints=["ALTERNATIVE_PEER_DOMINANCE"],
        recommended_action="SUBSTITUTE_INSTRUMENT",
        alternative_instrument_id="INS-CORP-03",
        alternative_quantity=100.0,
    )
    rp = ChallengeResponse(
        challenge_id=ch_id,
        response_type="ACCEPT",
        explanation="Adopted superior peer.",
        evidence_ids=["MKT-100"],
        revised_instrument_id="INS-CORP-03",
        revised_quantity=100.0,
        unresolved=False,
    )

    good = evaluate_mpi_criteria(
        v1_cf=cf1,
        v2_cf=cf2_good,
        mandate=mandate,
        challenges=[ch],
        responses=[rp],
        v1_spread_bps=110.0,
        v2_spread_bps=20.0,
        v2_compliant=True,
    )
    assert good.qualified is True

    # Liquidity regression > 100 bps and yield drag > 50 bps must disqualify MPI.
    cf2_bad = cf2_good.model_copy(update={"post_liquidity_ratio": 0.34, "estimated_net_yield": 0.060})
    bad = evaluate_mpi_criteria(
        v1_cf=cf1,
        v2_cf=cf2_bad,
        mandate=mandate,
        challenges=[ch],
        responses=[rp],
        v1_spread_bps=110.0,
        v2_spread_bps=20.0,
        v2_compliant=True,
    )
    assert bad.qualified is False
    assert "LIQUIDITY_REGRESSION" in bad.reasons
    assert "YIELD_DRAG_EXCEEDED_50BPS" in bad.reasons
