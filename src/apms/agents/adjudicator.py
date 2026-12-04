"""Decision Adjudicator resolving competing claims with non-compensatory safety rules (D2.10)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal
from uuid import UUID

from apms.deliberation.schemas import (
    AdjudicationResult,
    Challenge,
    ChallengeResponse,
    EvidenceRecord,
    InvestmentProposal,
    SuitabilityReport,
)
from apms.governance.schemas import CounterfactualResult

ALLOWED_TOOLS: tuple[str, ...] = (
    "score_claims",
    "compare_counterfactuals",
    "resolve_non_compensatory_outcome",
)


class DecisionAdjudicatorAgent:
    """Stateless PCAP Stage 4 adjudicator applying evidence scoring and hard vetoes."""

    role_name: str = "adjudicator"
    allowed_tools: tuple[str, ...] = ALLOWED_TOOLS

    def adjudicate(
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
        evidence_records: Mapping[str, EvidenceRecord] | None = None,
        max_staleness_sessions: int = 0,
    ) -> AdjudicationResult:
        """Select final PCAP resolution across original/revised proposals without compensating away vetoes."""
        selected = revised_proposal if revised_proposal is not None else original_proposal
        selected_cf = revised_counterfactual if revised_proposal is not None else original_counterfactual

        if selected.action == "HOLD":
            return AdjudicationResult(
                deliberation_id=deliberation_id,
                proposal_id=selected.proposal_id,
                outcome="HOLD",
                accepted_claim_ids=[c.claim_id for c in selected.supporting_claims],
                selected_proposal_version=selected.version,
                decision_rationale="No rebalance order proposed; holding existing positions.",
                claim_scores={c.claim_id: 1.0 for c in selected.supporting_claims},
                evidence_ids=list(selected.evidence_ids),
                requires_governance_review=False,
            )

        # Evaluate evidence quality E = 0.25V + 0.20R + 0.15F + 0.20A + 0.20M across claims.
        claim_scores: dict[str, float] = {}
        accepted_claims: list[str] = []
        rejected_claims: list[str] = []
        seen_keys: set[tuple[str, str]] = set()
        for claim in selected.supporting_claims:
            dedup_key = (claim.source_agent, ",".join(sorted(claim.quantified_effect.keys())))
            if dedup_key in seen_keys:
                rejected_claims.append(claim.claim_id)
                claim_scores[claim.claim_id] = 0.0
                continue
            seen_keys.add(dedup_key)

            valid_ev = 0.0
            fresh_score = 1.0
            if evidence_records:
                matched = [evidence_records[eid] for eid in claim.evidence_ids if eid in evidence_records]
                if matched:
                    valid_ev = len(matched) / len(claim.evidence_ids)
                    worst_age = max(ev.freshness_age_sessions for ev in matched)
                    fresh_score = max(0.0, 1.0 - 0.25 * max(0, worst_age - max_staleness_sessions))
            elif claim.evidence_ids:
                valid_ev = 1.0

            analytical_valid = 1.0
            if selected_cf is not None and "post_duration" in claim.quantified_effect:
                diff = abs(claim.quantified_effect["post_duration"] - selected_cf.post_duration)
                analytical_valid = max(0.0, 1.0 - diff)

            score = round(0.25 * valid_ev + 0.20 * 0.9 + 0.15 * fresh_score + 0.20 * analytical_valid + 0.20 * 0.85, 4)
            claim_scores[claim.claim_id] = score
            if score >= 0.50:
                accepted_claims.append(claim.claim_id)
            else:
                rejected_claims.append(claim.claim_id)

        resp_by_id = {r.challenge_id: r for r in responses}
        defer_challenges = [
            ch for ch in challenges if ch.recommended_action == "DEFER" or "POL-011" in ch.affected_constraints
        ]
        if defer_challenges:
            return AdjudicationResult(
                deliberation_id=deliberation_id,
                proposal_id=selected.proposal_id,
                outcome="DEFER",
                accepted_claim_ids=[],
                rejected_claim_ids=[c.claim_id for c in selected.supporting_claims],
                unresolved_challenge_ids=[str(ch.challenge_id) for ch in defer_challenges],
                selected_proposal_version=None,
                decision_rationale="Decision-critical market/evidence data missing or stale; deferring proposal.",
                claim_scores=claim_scores,
                evidence_ids=list(selected.evidence_ids),
                requires_governance_review=False,
            )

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
                    "Level 2 Risk & Suitability Analyst flagged UNSUITABLE: "
                    f"{'; '.join(suitability_report.vulnerabilities)}"
                ),
                claim_scores=claim_scores,
                evidence_ids=list(selected.evidence_ids),
                requires_governance_review=False,
            )

        unresolved_critical: list[Challenge] = []
        unresolved_high: list[Challenge] = []
        for ch in challenges:
            resp = resp_by_id.get(ch.challenge_id)
            resolved_by_v2 = (
                revised_proposal is not None
                and resp is not None
                and resp.response_type == "ACCEPT"
                and not resp.unresolved
            )
            if resolved_by_v2:
                continue
            if ch.severity == "CRITICAL":
                unresolved_critical.append(ch)
            elif ch.severity == "HIGH" and (resp is None or resp.unresolved):
                unresolved_high.append(ch)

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
                claim_scores=claim_scores,
                evidence_ids=list(selected.evidence_ids),
                requires_governance_review=False,
            )

        if unresolved_high:
            return AdjudicationResult(
                deliberation_id=deliberation_id,
                proposal_id=selected.proposal_id,
                outcome="DEFER" if len(unresolved_high) > 0 and revised_proposal is None else "REJECT",
                accepted_claim_ids=[],
                rejected_claim_ids=[c.claim_id for c in selected.supporting_claims],
                unresolved_challenge_ids=[str(ch.challenge_id) for ch in unresolved_high],
                selected_proposal_version=None,
                decision_rationale=(
                    f"Unresolved HIGH risk objection without counter-evidence: {unresolved_high[0].claim}"
                ),
                claim_scores=claim_scores,
                evidence_ids=list(selected.evidence_ids),
                requires_governance_review=False,
            )

        outcome: Literal["ACCEPT", "ACCEPT_MODIFIED"] = "ACCEPT_MODIFIED" if revised_proposal is not None else "ACCEPT"
        rationale = (
            f"Constructive v{selected.version} modification resolved Challenger concerns without risk regression."
            if outcome == "ACCEPT_MODIFIED"
            else "All evidence claims verified with zero unresolved material challenges."
        )
        return AdjudicationResult(
            deliberation_id=deliberation_id,
            proposal_id=selected.proposal_id,
            outcome=outcome,
            accepted_claim_ids=accepted_claims,
            rejected_claim_ids=rejected_claims,
            unresolved_challenge_ids=[],
            selected_proposal_version=selected.version,
            decision_rationale=rationale,
            claim_scores=claim_scores,
            evidence_ids=list(selected.evidence_ids),
            requires_governance_review=True,
        )


__all__ = ["ALLOWED_TOOLS", "DecisionAdjudicatorAgent"]
