"""Canonical LangGraph DeliberationState TypedDict for bounded PCAP v1.0 execution (D2.12)."""

from __future__ import annotations

from typing import Any, TypedDict

from apms.deliberation.schemas import (
    AdjudicationResult,
    Challenge,
    ChallengeResponse,
    EvidenceRecord,
    InvestmentProposal,
    SuitabilityReport,
)
from apms.governance.schemas import AuthorizationToken, ProofCarryingTrade


class DeliberationState(TypedDict):
    """Strictly client-isolated LangGraph state dict passed through bounded PCAP nodes."""

    simulation_run_id: str
    simulation_date: str
    client_id: str
    sim_session: int
    deliberation_id: str
    deliberation_level: int  # 0=None, 1=COUNTERFACTUAL_BASELINE, 2=ANALYST_LEVEL_2
    trigger_codes: list[str]
    drawdown_defense_active: bool
    mandate_context: dict[str, Any]
    market_assessment: dict[str, Any]
    proposal: InvestmentProposal | None
    proposal_history: list[InvestmentProposal]
    challenges: list[Challenge]
    responses: list[ChallengeResponse]
    suitability_report: SuitabilityReport | None
    evidence: list[EvidenceRecord]
    counterfactual_results: list[dict[str, Any]]
    cycle_count: int
    revision_count: int
    probe_count: int
    pre_deliberation_hard_breach: bool
    adjudication: AdjudicationResult | None
    proof_carrying_trade: ProofCarryingTrade | None
    compliance_status: str
    authorization_token: AuthorizationToken | None
    reason_codes: list[str]
    status: str


__all__ = ["DeliberationState"]
