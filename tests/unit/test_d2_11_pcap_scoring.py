"""Unit tests for Deliverable D2.11 PCAP evidence, scoring, and non-compensatory resolution."""

from __future__ import annotations

import ast
from pathlib import Path
from uuid import uuid4

import pytest

from apms.deliberation import (
    INSUFFICIENT_EVIDENCE_REASON,
    ClaimEvidenceScorer,
    EvidenceRegistry,
    NonCompensatoryResolver,
    compute_evidence_digest,
    deduplicate_challenges,
    diff_proposals,
    validate_proposal_evidence,
)
from apms.deliberation.schemas import (
    Challenge,
    ChallengeResponse,
    InvestmentProposal,
    StructuredClaim,
)
from apms.governance.schemas import CounterfactualResult


def _make_cf(
    *,
    post_dur: float = 2.0,
    post_liq: float = 0.45,
    post_stress_dd: float = 0.05,
) -> CounterfactualResult:
    return CounterfactualResult(
        client_id="CLT-001",
        portfolio_version=1,
        market_snapshot_id="MKT-010",
        pre_nav=2_000_000.0,
        post_nav=1_999_800.0,
        pre_cash=800_000.0,
        post_cash=700_000.0,
        estimated_fee_and_slippage=200.0,
        pre_liquidity_ratio=0.50,
        post_liquidity_ratio=post_liq,
        pre_duration=1.8,
        post_duration=post_dur,
        pre_hhi=0.10,
        post_hhi=0.12,
        pre_drawdown=0.01,
        post_stressed_drawdown=post_stress_dd,
        stress_drawdown_100bps_rate=0.02,
        stress_drawdown_150bps_spread=0.02,
    )


def _make_proposal(
    *,
    version: int = 1,
    quantity: float = 100.0,
    claims: list[StructuredClaim] | None = None,
    evidence_ids: list[str] | None = None,
) -> InvestmentProposal:
    return InvestmentProposal(
        proposal_id=uuid4(),
        version=version,
        client_id="CLT-001",
        mandate_version=1,
        portfolio_version=1,
        market_snapshot_id="MKT-010",
        action="BUY",
        instrument_id="INS-CORP-01",
        quantity=quantity,
        estimated_price=1000.0,
        objective="Rebalance corporate sleeve.",
        supporting_claims=claims
        if claims is not None
        else [
            StructuredClaim(
                claim_id="C1",
                assertion="Improves income within bounds.",
                evidence_ids=["MKT-010", "CF-010"],
                source_agent="portfolio_manager",
                assumption_dependencies=["LIQUIDITY"],
                quantified_effect={"post_duration": 2.0, "post_liquidity_ratio": 0.45},
            )
        ],
        evidence_ids=evidence_ids or ["MKT-010", "CF-010"],
    )


def test_evidence_registry_digest_verification_and_freshness() -> None:
    reg = EvidenceRegistry()
    rec = reg.register(
        evidence_id="MKT-010",
        source_type="MARKET_SNAPSHOT",
        reference_timestamp="2025-01-15",
        freshness_age_sessions=0,
        metrics={"policy_rate_pct": 0.0625, "market_stress_index": 0.12},
    )
    assert reg.verify_evidence("MKT-010") == (True, None)
    assert reg.verify_evidence("MISSING-ID") == (False, "EVIDENCE_MISSING")

    stale = reg.register(
        evidence_id="MKT-008",
        source_type="MARKET_SNAPSHOT",
        reference_timestamp="2025-01-13",
        freshness_age_sessions=2,
        metrics={"policy_rate_pct": 0.0625},
    )
    assert stale.freshness_age_sessions == 2
    assert reg.verify_evidence("MKT-008", max_staleness_sessions=0) == (False, "EVIDENCE_STALE")
    assert reg.verify_evidence("MKT-008", max_staleness_sessions=2) == (True, None)

    tampered = rec.model_copy(update={"metrics": {"policy_rate_pct": 0.9999}})
    assert compute_evidence_digest(tampered.metrics) != tampered.payload_digest
    with pytest.raises(ValueError, match="payload_digest check"):
        reg.add_record(tampered)


def test_claim_scoring_formula_and_echo_chamber_deduplication() -> None:
    reg = EvidenceRegistry()
    reg.register(
        evidence_id="MKT-010",
        source_type="MARKET_SNAPSHOT",
        reference_timestamp="2025-01-15",
        freshness_age_sessions=0,
        metrics={"regime": "NORMAL"},
    )
    reg.register(
        evidence_id="CF-010",
        source_type="COUNTERFACTUAL",
        reference_timestamp="2025-01-15",
        freshness_age_sessions=0,
        metrics={"post_duration": 2.0, "post_liquidity_ratio": 0.45},
    )
    cf = _make_cf(post_dur=2.0, post_liq=0.45)

    c1 = StructuredClaim(
        claim_id="C1",
        assertion="Primary duration claim",
        evidence_ids=["MKT-010", "CF-010"],
        source_agent="portfolio_manager",
        assumption_dependencies=["DURATION_BOUND"],
        quantified_effect={"post_duration": 2.0, "post_liquidity_ratio": 0.45},
    )
    # Duplicate echo-chamber claim repeating same (source_metric, affected_constraints).
    c_dup = StructuredClaim(
        claim_id="C2_ECHO",
        assertion="Echo repeating exact same metric and assumption",
        evidence_ids=["MKT-010", "CF-010"],
        source_agent="market_analyst",
        assumption_dependencies=["DURATION_BOUND"],
        quantified_effect={"post_duration": 2.0, "post_liquidity_ratio": 0.45},
    )
    scorer = ClaimEvidenceScorer()
    report = scorer.score_claims([c1, c_dup], evidence_records=reg, counterfactual=cf)

    assert report.accepted_claim_ids == ["C1"]
    assert report.suppressed_duplicate_ids == ["C2_ECHO"]
    assert report.claim_scores["C2_ECHO"] == 0.0
    # E = 0.25*1 + 0.20*1 + 0.15*1 + 0.20*1 + 0.20*M
    b0 = report.breakdowns[0]
    expected_e = round(
        0.25 * b0.validity_v
        + 0.20 * b0.relevance_r
        + 0.15 * b0.freshness_f
        + 0.20 * b0.analytical_a
        + 0.20 * b0.materiality_m,
        4,
    )
    assert report.claim_scores["C1"] == pytest.approx(expected_e)


def test_non_compensatory_critical_reject_missing_defer_and_accept_modified() -> None:
    reg = EvidenceRegistry()
    reg.register(
        evidence_id="MKT-010",
        source_type="MARKET_SNAPSHOT",
        reference_timestamp="2025-01-15",
        freshness_age_sessions=0,
        metrics={"regime": "NORMAL"},
    )
    reg.register(
        evidence_id="CF-010",
        source_type="COUNTERFACTUAL",
        reference_timestamp="2025-01-15",
        freshness_age_sessions=0,
        metrics={"post_duration": 2.0},
    )

    resolver = NonCompensatoryResolver()
    delib_id = uuid4()
    cf_orig = _make_cf(post_dur=2.4, post_liq=0.41, post_stress_dd=0.07)
    cf_rev = _make_cf(post_dur=2.0, post_liq=0.45, post_stress_dd=0.04)
    prop_v1 = _make_proposal(version=1, quantity=100.0)
    prop_v2 = _make_proposal(version=2, quantity=50.0)

    # 1. CRITICAL unresolved challenge forces immediate REJECT regardless of high proposer E scores.
    crit_ch = Challenge(
        challenge_id=uuid4(),
        proposal_id=prop_v1.proposal_id,
        category="SUITABILITY",
        severity="CRITICAL",
        claim="Exceeds hard issuer cap.",
        explanation="18% > 15%",
        evidence_ids=["MKT-010"],
        affected_constraints=["POL-004"],
        recommended_action="REJECT",
    )
    res_crit = resolver.resolve(
        deliberation_id=delib_id,
        original_proposal=prop_v1,
        challenges=[crit_ch],
        responses=[],
        original_counterfactual=cf_orig,
        evidence_records=reg,
    )
    assert res_crit.outcome == "REJECT"
    assert res_crit.requires_governance_review is False

    # 2. Missing/stale decision-critical evidence forces immediate DEFER (PCAP_INSUFFICIENT_EVIDENCE).
    prop_missing_ev = _make_proposal(
        version=1,
        claims=[
            StructuredClaim(
                claim_id="C_MISS",
                assertion="Relies on missing quote record",
                evidence_ids=["MKT-MISSING"],
                source_agent="portfolio_manager",
            )
        ],
        evidence_ids=["MKT-MISSING"],
    )
    res_defer = resolver.resolve(
        deliberation_id=delib_id,
        original_proposal=prop_missing_ev,
        original_counterfactual=cf_orig,
        evidence_records=reg,
    )
    assert res_defer.outcome == "DEFER"
    assert INSUFFICIENT_EVIDENCE_REASON in res_defer.decision_rationale
    assert validate_proposal_evidence(prop_missing_ev, reg) == ["MKT-MISSING:EVIDENCE_MISSING"]

    # 3. Valid HIGH objection resolved via v2 revision with improved counterfactual -> ACCEPT_MODIFIED.
    high_ch = Challenge(
        challenge_id=uuid4(),
        proposal_id=prop_v1.proposal_id,
        category="PORTFOLIO",
        severity="HIGH",
        claim="Quantity enters issuer approach band.",
        explanation="Trim from 100 to 50.",
        evidence_ids=["CF-010"],
        affected_constraints=["POL-004_APPROACH"],
        recommended_action="REDUCE_QUANTITY",
        alternative_quantity=50.0,
    )
    resp_ok = ChallengeResponse(
        challenge_id=high_ch.challenge_id,
        response_type="ACCEPT",
        explanation="Trimmed quantity to 50 units.",
        evidence_ids=["CF-010"],
        revised_quantity=50.0,
        unresolved=False,
    )
    res_mod = resolver.resolve(
        deliberation_id=delib_id,
        original_proposal=prop_v1,
        revised_proposal=prop_v2,
        challenges=[high_ch],
        responses=[resp_ok],
        original_counterfactual=cf_orig,
        revised_counterfactual=cf_rev,
        evidence_records=reg,
    )
    assert res_mod.outcome == "ACCEPT_MODIFIED"
    assert res_mod.selected_proposal_version == 2
    assert res_mod.requires_governance_review is True
    assert diff_proposals(prop_v1, prop_v2)["quantity_delta"] == -50.0

    # 4. v2 regression in stressed drawdown gets rejected rather than blindly accepted.
    cf_regressed = _make_cf(post_dur=3.1, post_liq=0.35, post_stress_dd=0.14)
    res_bad_v2 = resolver.resolve(
        deliberation_id=delib_id,
        original_proposal=prop_v1,
        revised_proposal=prop_v2,
        challenges=[high_ch],
        responses=[resp_ok],
        original_counterfactual=cf_orig,
        revised_counterfactual=cf_regressed,
        evidence_records=reg,
    )
    assert res_bad_v2.outcome == "REJECT"


def test_challenge_dedup_keeps_max_severity_and_no_generator_dependency() -> None:
    p_id = uuid4()
    low = Challenge(
        challenge_id=uuid4(),
        proposal_id=p_id,
        category="PORTFOLIO",
        severity="LOW",
        claim="Minor weight uptick",
        explanation="Low",
        evidence_ids=["MKT-010"],
        affected_constraints=["POL-004"],
        recommended_action="RETAIN",
    )
    high = low.model_copy(update={"challenge_id": uuid4(), "severity": "HIGH", "recommended_action": "REDUCE_QUANTITY"})
    deduped = deduplicate_challenges([low, high])
    assert len(deduped) == 1
    assert deduped[0].severity == "HIGH"

    for py_file in Path("src/apms/deliberation").glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        mods = [
            *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
            *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
        ]
        assert not any(m.startswith("apms.data.generator") for m in mods)
