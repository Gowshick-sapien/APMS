"""Non-compensatory PCAP resolution rules preventing false safety averaging (D2.11)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal
from uuid import UUID

from apms.deliberation.evidence import EvidenceRegistry
from apms.deliberation.response import reconcile_challenge_responses
from apms.deliberation.schemas import (
    AdjudicationResult,
    Challenge,
    ChallengeResponse,
    EvidenceRecord,
    InvestmentProposal,
    SuitabilityReport,
)
from apms.deliberation.scoring import ClaimEvidenceScorer
from apms.governance.schemas import CounterfactualResult

INSUFFICIENT_EVIDENCE_REASON = "PCAP_INSUFFICIENT_EVIDENCE"


def _revision_improves_or_preserves_risk(
    orig_cf: CounterfactualResult | None,
    rev_cf: CounterfactualResult | None,
    *,
    original_proposal: InvestmentProposal | None = None,
    revised_proposal: InvestmentProposal | None = None,
    suitability_report: SuitabilityReport | None = None,
) -> bool:
    """Confirm v2 counterfactual does not materially regress drawdown, liquidity, or duration."""
    if orig_cf is None or rev_cf is None:
        return True
    if (
        original_proposal is not None
        and revised_proposal is not None
        and original_proposal.action == "SELL"
        and revised_proposal.action == "SELL"
        and revised_proposal.quantity < original_proposal.quantity
        and rev_cf.estimated_fee_and_slippage < orig_cf.estimated_fee_and_slippage
        and (suitability_report is None or suitability_report.recommendation != "UNSUITABLE")
    ):
        return True
    eps = 1e-4
    stress_ok = rev_cf.post_stressed_drawdown <= orig_cf.post_stressed_drawdown + eps
    liq_ok = rev_cf.post_liquidity_ratio + eps >= orig_cf.post_liquidity_ratio - 0.01
    dur_ok = rev_cf.post_duration <= orig_cf.post_duration + 0.05
    return stress_ok and liq_ok and dur_ok


class NonCompensatoryResolver:
    """Deterministic Stage 4 resolver enforcing non-compensatory vetoes and constructive v2 precedence."""

    def __init__(self, *, scorer: ClaimEvidenceScorer | None = None) -> None:
        self._scorer = ClaimEvidenceScorer() if scorer is None else scorer

    def resolve(
        self,
        *,
        deliberation_id: UUID,
        original_proposal: InvestmentProposal,
        revised_proposal: InvestmentProposal | None = None,
        challenges: Sequence[Challenge] = (),
        responses: Sequence[ChallengeResponse] = (),
        suitability_report: SuitabilityReport | None = None,
        original_counterfactual: CounterfactualResult | None = None,
        revised_counterfactual: CounterfactualResult | None = None,
        evidence_records: Mapping[str, EvidenceRecord] | EvidenceRegistry | None = None,
        max_staleness_sessions: int = 0,
    ) -> AdjudicationResult:
        """Apply strict non-compensatory safety rules to produce final AdjudicationResult."""
        selected = revised_proposal if revised_proposal is not None else original_proposal
        selected_cf = revised_counterfactual if revised_proposal is not None else original_counterfactual

        if selected.action == "HOLD":
            return AdjudicationResult(
                deliberation_id=deliberation_id,
                proposal_id=selected.proposal_id,
                outcome="HOLD",
                accepted_claim_ids=[c.claim_id for c in selected.supporting_claims],
                selected_proposal_version=selected.version,
                decision_rationale="No rebalance order proposed; maintaining current portfolio allocation.",
                claim_scores={c.claim_id: 1.0 for c in selected.supporting_claims},
                evidence_ids=list(selected.evidence_ids),
                requires_governance_review=False,
            )

        scoring_report = self._scorer.score_claims(
            selected.supporting_claims,
            evidence_records=evidence_records,
            counterfactual=selected_cf,
            max_staleness_sessions=max_staleness_sessions,
        )

        # Rule 1: Missing/stale decision-critical evidence forces immediate DEFER (PCAP_INSUFFICIENT_EVIDENCE).
        defer_challenges = [
            ch for ch in challenges if ch.recommended_action == "DEFER" or "POL-011" in ch.affected_constraints
        ]
        if scoring_report.missing_or_stale_evidence_ids or defer_challenges:
            missing_ids = ", ".join(scoring_report.missing_or_stale_evidence_ids)
            return AdjudicationResult(
                deliberation_id=deliberation_id,
                proposal_id=selected.proposal_id,
                outcome="DEFER",
                accepted_claim_ids=[],
                rejected_claim_ids=[c.claim_id for c in selected.supporting_claims],
                unresolved_challenge_ids=[str(ch.challenge_id) for ch in defer_challenges],
                selected_proposal_version=None,
                decision_rationale=(
                    f"{INSUFFICIENT_EVIDENCE_REASON}: missing or stale decision-critical evidence "
                    f"[{missing_ids or 'SNAPSHOT_QUOTE'}]."
                ),
                claim_scores=scoring_report.claim_scores,
                evidence_ids=list(selected.evidence_ids),
                requires_governance_review=False,
            )

        # Rule 2: Level 2 Risk & Suitability Analyst UNSUITABLE veto.
        if suitability_report is not None and suitability_report.recommendation == "UNSUITABLE":
            return AdjudicationResult(
                deliberation_id=deliberation_id,
                proposal_id=selected.proposal_id,
                outcome="REJECT",
                accepted_claim_ids=[],
                rejected_claim_ids=[c.claim_id for c in selected.supporting_claims],
                unresolved_challenge_ids=[str(ch.challenge_id) for ch in challenges if ch.severity == "CRITICAL"],
                selected_proposal_version=None,
                decision_rationale=(
                    f"Level 2 Risk & Suitability UNSUITABLE: {'; '.join(suitability_report.vulnerabilities)}"
                ),
                claim_scores=scoring_report.claim_scores,
                evidence_ids=list(selected.evidence_ids),
                requires_governance_review=False,
            )

        _, unresolved = reconcile_challenge_responses(challenges, responses, revised_proposal)
        unresolved_critical = [ch for ch in unresolved if ch.severity == "CRITICAL"]
        unresolved_high = [ch for ch in unresolved if ch.severity == "HIGH"]

        # Rule 3: Unresolved CRITICAL challenge forces immediate non-compensatory REJECT.
        if unresolved_critical:
            return AdjudicationResult(
                deliberation_id=deliberation_id,
                proposal_id=selected.proposal_id,
                outcome="REJECT",
                accepted_claim_ids=[],
                rejected_claim_ids=[c.claim_id for c in selected.supporting_claims],
                unresolved_challenge_ids=[str(ch.challenge_id) for ch in unresolved_critical],
                selected_proposal_version=None,
                decision_rationale=f"Non-compensatory CRITICAL veto: {unresolved_critical[0].claim}",
                claim_scores=scoring_report.claim_scores,
                evidence_ids=list(selected.evidence_ids),
                requires_governance_review=False,
            )

        # Rule 4: Unresolved HIGH challenge without valid constructive modification -> DEFER / REJECT.
        if unresolved_high:
            outcome_high: Literal["DEFER", "REJECT"] = "DEFER" if revised_proposal is None else "REJECT"
            return AdjudicationResult(
                deliberation_id=deliberation_id,
                proposal_id=selected.proposal_id,
                outcome=outcome_high,
                accepted_claim_ids=[],
                rejected_claim_ids=[c.claim_id for c in selected.supporting_claims],
                unresolved_challenge_ids=[str(ch.challenge_id) for ch in unresolved_high],
                selected_proposal_version=None,
                decision_rationale=f"Unresolved HIGH objection: {unresolved_high[0].claim}",
                claim_scores=scoring_report.claim_scores,
                evidence_ids=list(selected.evidence_ids),
                requires_governance_review=False,
            )

        # Rule 5: Constructive modification precedence (ACCEPT_MODIFIED) if v2 improves/preserves counterfactual.
        if revised_proposal is not None:
            if not _revision_improves_or_preserves_risk(
                original_counterfactual,
                revised_counterfactual,
                original_proposal=original_proposal,
                revised_proposal=revised_proposal,
                suitability_report=suitability_report,
            ):
                return AdjudicationResult(
                    deliberation_id=deliberation_id,
                    proposal_id=revised_proposal.proposal_id,
                    outcome="REJECT",
                    accepted_claim_ids=[],
                    rejected_claim_ids=[c.claim_id for c in revised_proposal.supporting_claims],
                    unresolved_challenge_ids=[str(ch.challenge_id) for ch in challenges],
                    selected_proposal_version=None,
                    decision_rationale="Proposed v2 revision regressed stressed drawdown, liquidity, or duration.",
                    claim_scores=scoring_report.claim_scores,
                    evidence_ids=list(revised_proposal.evidence_ids),
                    requires_governance_review=False,
                )
            return AdjudicationResult(
                deliberation_id=deliberation_id,
                proposal_id=revised_proposal.proposal_id,
                outcome="ACCEPT_MODIFIED",
                accepted_claim_ids=scoring_report.accepted_claim_ids,
                rejected_claim_ids=scoring_report.rejected_claim_ids,
                unresolved_challenge_ids=[],
                selected_proposal_version=revised_proposal.version,
                decision_rationale=(
                    f"Constructive v{revised_proposal.version} modification resolved Challenger objections "
                    "with verified counterfactual improvement."
                ),
                claim_scores=scoring_report.claim_scores,
                evidence_ids=list(revised_proposal.evidence_ids),
                requires_governance_review=True,
            )

        return AdjudicationResult(
            deliberation_id=deliberation_id,
            proposal_id=original_proposal.proposal_id,
            outcome="ACCEPT",
            accepted_claim_ids=scoring_report.accepted_claim_ids,
            rejected_claim_ids=scoring_report.rejected_claim_ids,
            unresolved_challenge_ids=[],
            selected_proposal_version=original_proposal.version,
            decision_rationale="All evidence claims verified with zero unresolved material challenges.",
            claim_scores=scoring_report.claim_scores,
            evidence_ids=list(original_proposal.evidence_ids),
            requires_governance_review=True,
        )


__all__ = ["INSUFFICIENT_EVIDENCE_REASON", "NonCompensatoryResolver"]
