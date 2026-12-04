"""Unit and tamper-detection tests for Deliverable D2.6 Proof-Carrying Trade (PCT)."""

from __future__ import annotations

import ast
from pathlib import Path
from uuid import uuid4

import pytest

from apms.deliberation.schemas import AdjudicationResult, InvestmentProposal, StructuredClaim
from apms.financial.schemas import Instrument, InstrumentQuote, PortfolioState
from apms.governance.counterfactual import CounterfactualEvaluator
from apms.governance.proof_carrying_trade import (
    PCTIntegrityError,
    ProofCarryingTradeAssembler,
    apply_governance_verdict_to_pct,
    assert_pct_integrity,
    verify_pct_integrity,
)
from apms.governance.schemas import PolicyEvaluationRecord


def _fixture_inputs() -> tuple[
    InvestmentProposal, AdjudicationResult, PortfolioState, dict[str, Instrument], dict[str, InstrumentQuote]
]:
    claim = StructuredClaim(
        claim_id="CLM-001",
        assertion="Corporate bond purchase improves net yield within issuer limits.",
        evidence_ids=["MKT-010", "CF-001"],
        source_agent="portfolio_manager",
    )
    prop_id = uuid4()
    delib_id = uuid4()
    proposal = InvestmentProposal(
        proposal_id=prop_id,
        version=2,
        client_id="CLT-005",
        mandate_version=1,
        portfolio_version=3,
        market_snapshot_id="MKT-010",
        action="BUY",
        instrument_id="INS-CORP-01",
        quantity=50.0,
        estimated_price=990.0,
        objective="Rebalance toward target corporate credit weight.",
        supporting_claims=[claim],
        assumptions=["Liquidity remains stable"],
        alternatives_considered=[{"instrument_id": "INS-GOV-01", "reason": "Lower yield"}],
        evidence_ids=["MKT-010"],
    )
    adjudication = AdjudicationResult(
        deliberation_id=delib_id,
        proposal_id=prop_id,
        outcome="ACCEPT_MODIFIED",
        accepted_claim_ids=["CLM-001"],
        selected_proposal_version=2,
        decision_rationale="Reduced quantity resolves Challenger concentration concern.",
        claim_scores={"CLM-001": 0.91},
        evidence_ids=["CF-001", "MKT-010"],
        requires_governance_review=True,
    )
    inst = Instrument(
        instrument_id="INS-CORP-01",
        name="Alpha Bond",
        asset_class="CORP_BOND",
        issuer_id="ISS-FIN-A",
        sector="FINANCE",
        par_value=1000.0,
        credit_rating="AA",
        credit_tier=2,
        maturity_session=240,
        maturity_months_remaining=12.0,
        coupon_rate=0.08,
        coupon_frequency=2,
        coupon_sessions=[125, 240],
        modified_duration=1.5,
        convexity=2.4,
        liquidity_tier="TIER_2_MODERATE",
        base_liquidity_haircut=0.86,
        base_spread_bps=20.0,
        transaction_fee_bps=5.0,
    )
    quote = InstrumentQuote(
        snapshot_id="MKT-010",
        sim_session=10,
        instrument_id="INS-CORP-01",
        clean_price=980.0,
        accrued_interest=10.0,
        dirty_price=990.0,
        daily_return=0.001,
        yield_to_maturity=0.085,
        credit_rating="AA",
        credit_tier=2,
        credit_spread_bps=55.0,
        modified_duration=1.5,
        convexity=2.4,
        effective_spread_bps=20.0,
        liquidity_factor=0.86,
        quote_as_of_session=10,
        quote_age_sessions=0,
        is_tradable=True,
        defaulted=False,
        is_stale=False,
    )
    portfolio = PortfolioState(
        client_id="CLT-005",
        portfolio_version=3,
        sim_session=10,
        cash_balance=1_000_000.0,
        accrued_interest_breakdown=0.0,
        holdings={},
        cost_basis={},
        nav=1_000_000.0,
        peak_nav=1_000_000.0,
    )
    return proposal, adjudication, portfolio, {"INS-CORP-01": inst}, {"INS-CORP-01": quote}


def test_pct_assembly_canonical_hash_and_governance_verdict_preservation() -> None:
    proposal, adjudication, portfolio, instruments, quotes = _fixture_inputs()
    cf = CounterfactualEvaluator.evaluate(
        portfolio, "BUY", "INS-CORP-01", 50.0, instruments, quotes, market_snapshot_id="MKT-010"
    )

    suitability_id = uuid4()
    pct_l2 = ProofCarryingTradeAssembler.assemble(
        selected_proposal=proposal,
        adjudication=adjudication,
        counterfactual=cf,
        simulation_run_id="RUN-TEST",
        simulation_date="2025-01-15",
        deliberation_level=2,
        suitability_report_id=suitability_id,
    )
    assert pct_l2.suitability_verification_mode == "ANALYST_LEVEL_2"
    assert pct_l2.suitability_report_id == suitability_id
    assert pct_l2.evidence_ids == ["MKT-010", "CF-001"]  # Deduplicated preserving order
    assert len(pct_l2.payload_sha256) == 64
    assert verify_pct_integrity(pct_l2).valid is True

    # Mutating ONLY governance verdict fields preserves payload_sha256 integrity.
    verdict_pct = apply_governance_verdict_to_pct(
        pct_l2,
        compliance_status="APPROVED",
        policy_check_results=[
            PolicyEvaluationRecord(
                policy_code="POL-001",
                policy_name="Restricted Asset / Category Prohibition",
                status="PASS",
            )
        ],
        authorization_token="a" * 64,
    )
    assert verdict_pct.compliance_status == "APPROVED"
    assert verdict_pct.payload_sha256 == pct_l2.payload_sha256
    assert verify_pct_integrity(verdict_pct).valid is True


def test_pct_detects_tampering_across_all_immutable_fields() -> None:
    proposal, adjudication, portfolio, instruments, quotes = _fixture_inputs()
    cf = CounterfactualEvaluator.evaluate(
        portfolio, "BUY", "INS-CORP-01", 50.0, instruments, quotes, market_snapshot_id="MKT-010"
    )
    pct = ProofCarryingTradeAssembler.assemble(
        selected_proposal=proposal,
        adjudication=adjudication,
        counterfactual=cf,
        simulation_run_id="RUN-TEST",
        simulation_date="2025-01-15",
        deliberation_level=1,
        suitability_report_id=None,
    )
    assert_pct_integrity(pct)

    tampered_cf = dict(pct.counterfactual)
    tampered_cf["post_issuer_weights"] = {"ISS-FIN-A": 0.01}

    tampered_variants = [
        pct.model_copy(update={"quantity": 75.0}),
        pct.model_copy(update={"instrument_id": "INS-GOV-01"}),
        pct.model_copy(update={"counterfactual": tampered_cf}),
        pct.model_copy(update={"evidence_ids": ["MKT-010", "FAKE-EV"]}),
        pct.model_copy(
            update={
                "suitability_verification_mode": "ANALYST_LEVEL_2",
                "suitability_report_id": uuid4(),
            }
        ),
        pct.model_copy(update={"portfolio_version": 99}),
    ]

    for bad_pct in tampered_variants:
        rep = verify_pct_integrity(bad_pct)
        assert rep.valid is False
        assert "PCT_DIGEST_MISMATCH" in rep.reason_codes
        with pytest.raises(PCTIntegrityError, match="PCT_DIGEST_MISMATCH"):
            assert_pct_integrity(bad_pct)


def test_pct_assembler_rejects_invalid_outcomes_and_mode_mismatches() -> None:
    proposal, adjudication, portfolio, instruments, quotes = _fixture_inputs()
    cf = CounterfactualEvaluator.evaluate(
        portfolio, "BUY", "INS-CORP-01", 50.0, instruments, quotes, market_snapshot_id="MKT-010"
    )

    with pytest.raises(PCTIntegrityError, match="adjudication outcome"):
        ProofCarryingTradeAssembler.assemble(
            selected_proposal=proposal,
            adjudication=adjudication.model_copy(update={"outcome": "REJECT"}),
            counterfactual=cf,
            simulation_run_id="RUN-TEST",
            simulation_date="2025-01-15",
            deliberation_level=1,
        )

    with pytest.raises(PCTIntegrityError, match="ANALYST_LEVEL_2 deliberation requires non-null"):
        ProofCarryingTradeAssembler.assemble(
            selected_proposal=proposal,
            adjudication=adjudication,
            counterfactual=cf,
            simulation_run_id="RUN-TEST",
            simulation_date="2025-01-15",
            deliberation_level=2,
            suitability_report_id=None,
        )

    with pytest.raises(
        PCTIntegrityError, match="COUNTERFACTUAL_BASELINE deliberation requires suitability_report_id=None"
    ):
        ProofCarryingTradeAssembler.assemble(
            selected_proposal=proposal,
            adjudication=adjudication,
            counterfactual=cf,
            simulation_run_id="RUN-TEST",
            simulation_date="2025-01-15",
            deliberation_level=1,
            suitability_report_id=uuid4(),
        )


def test_d2_6_has_no_generator_dependency() -> None:
    tree = ast.parse(Path("src/apms/governance/proof_carrying_trade.py").read_text(encoding="utf-8"))
    mods = [
        *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
        *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
    ]
    assert not any(m.startswith("apms.data.generator") for m in mods)
