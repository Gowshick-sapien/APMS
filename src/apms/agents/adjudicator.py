"""Decision Adjudicator delegating scoring & safety resolution to PCAP D2.11 engine (D2.10/D2.11)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

from apms.deliberation.evidence import EvidenceRegistry
from apms.deliberation.resolution import NonCompensatoryResolver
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
    """Stateless PCAP Stage 4 adjudicator applying evidence scoring and non-compensatory vetoes."""

    role_name: str = "adjudicator"
    allowed_tools: tuple[str, ...] = ALLOWED_TOOLS

    def __init__(self, *, resolver: NonCompensatoryResolver | None = None) -> None:
        self._resolver = NonCompensatoryResolver() if resolver is None else resolver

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
        evidence_records: Mapping[str, EvidenceRecord] | EvidenceRegistry | None = None,
        max_staleness_sessions: int = 0,
    ) -> AdjudicationResult:
        """Select final PCAP resolution across original/revised proposals without averaging vetoes."""
        return self._resolver.resolve(
            deliberation_id=deliberation_id,
            original_proposal=original_proposal,
            revised_proposal=revised_proposal,
            challenges=challenges,
            responses=responses,
            suitability_report=suitability_report,
            original_counterfactual=original_counterfactual,
            revised_counterfactual=revised_counterfactual,
            evidence_records=evidence_records,
            max_staleness_sessions=max_staleness_sessions,
        )


__all__ = ["ALLOWED_TOOLS", "DecisionAdjudicatorAgent"]
