"""Canonical Pydantic v2 contracts for multi-agent PCAP v1.0 deliberation."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from apms.financial.schemas import RegimeType

EvidenceSourceType = Literal[
    "MARKET_SNAPSHOT",
    "PORTFOLIO_STATE",
    "MANDATE_RULE",
    "COUNTERFACTUAL",
    "MARKET_EVENT",
    "RISK_CALCULATION",
]

ChallengeCategory = Literal[
    "EVIDENCE",
    "ASSUMPTION",
    "MARKET",
    "PORTFOLIO",
    "SUITABILITY",
    "ALTERNATIVE",
]

ChallengeSeverity = Literal["CRITICAL", "HIGH", "MODERATE", "LOW"]

RecommendedAction = Literal[
    "RETAIN",
    "REDUCE_QUANTITY",
    "SUBSTITUTE_INSTRUMENT",
    "SPLIT_ORDER",
    "DEFER",
    "HOLD",
    "REJECT",
]

SuitabilityCheckName = Literal[
    "RISK_TOLERANCE",
    "HORIZON_ALIGNMENT",
    "DRAWDOWN_HEADROOM",
    "LIQUIDITY_STRESS",
    "DURATION_RISK",
]


class EvidenceRecord(BaseModel):
    """Hash-verified factual evidence item cited by PCAP claims and challenges."""

    model_config = ConfigDict(frozen=True)

    evidence_id: str = Field(min_length=1)
    source_type: EvidenceSourceType
    reference_timestamp: str = Field(min_length=1)
    freshness_age_sessions: int = Field(ge=0)
    payload_digest: str = Field(min_length=8)
    metrics: dict[str, float | str | bool] = Field(default_factory=dict)


class StructuredClaim(BaseModel):
    """Typed propositional claim grounded strictly in verified evidence records."""

    model_config = ConfigDict(frozen=True)

    claim_id: str = Field(min_length=1)
    assertion: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    source_agent: str = Field(min_length=1)
    assumption_dependencies: list[str] = Field(default_factory=list)
    quantified_effect: dict[str, float] = Field(default_factory=dict)


class MarketAssessment(BaseModel):
    """Structured market regime and event interpretation produced by Market Analyst."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str = Field(pattern=r"^MKT-[0-9]{3}$")
    sim_session: int = Field(ge=0, le=500)
    regime: RegimeType
    regime_transition_detected: bool = False
    yield_curve_shift_bps: dict[str, float] = Field(default_factory=dict)
    spread_alerts: list[str] = Field(default_factory=list)
    liquidity_flags: list[str] = Field(default_factory=list)
    impacted_instruments: list[str] = Field(default_factory=list)
    impacted_issuers: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    summary_metrics: dict[str, float | str] = Field(default_factory=dict)


class InvestmentProposal(BaseModel):
    """Proposed trade or HOLD submitted by Portfolio Manager for adversarial review."""

    model_config = ConfigDict(frozen=True)

    proposal_id: UUID
    version: int = Field(default=1, ge=1)
    client_id: str = Field(pattern=r"^CLT-[0-9]{3}$")
    mandate_version: int = Field(ge=1)
    portfolio_version: int = Field(ge=1)
    market_snapshot_id: str = Field(pattern=r"^MKT-[0-9]{3}$")
    action: Literal["BUY", "SELL", "HOLD"]
    instrument_id: str | None = None
    quantity: float = Field(ge=0.0)
    estimated_price: float = Field(ge=0.0)
    objective: str = Field(min_length=1)
    supporting_claims: list[StructuredClaim]
    assumptions: list[str] = Field(default_factory=list)
    alternatives_considered: list[dict[str, str]] = Field(default_factory=list)
    expected_impact: dict[str, float] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_action_fields(self) -> InvestmentProposal:
        if self.action == "HOLD":
            if self.quantity != 0.0:
                raise ValueError("HOLD proposals must specify quantity == 0.0.")
        else:
            if not self.instrument_id:
                raise ValueError(f"{self.action} proposals require a non-null instrument_id.")
            if self.quantity <= 0.0:
                raise ValueError(f"{self.action} proposals require quantity > 0.0.")
        return self


class SuitabilityReport(BaseModel):
    """Pre-adjudication quantitative risk and suitability evaluation (Level 2 PCAP)."""

    model_config = ConfigDict(frozen=True)

    suitability_report_id: UUID
    proposal_id: UUID
    client_id: str = Field(pattern=r"^CLT-[0-9]{3}$")
    sim_session: int = Field(ge=0)
    checks: dict[SuitabilityCheckName, Literal["PASS", "WARN", "FAIL"]]
    vulnerabilities: list[str] = Field(default_factory=list)
    recommendation: Literal["SUITABLE", "CONCERNS_IDENTIFIED", "UNSUITABLE"]
    evidence_ids: list[str] = Field(min_length=1)


class Challenge(BaseModel):
    """Adversarial objection grounded in independent recalculation by Challenger."""

    model_config = ConfigDict(frozen=True)

    challenge_id: UUID
    proposal_id: UUID
    category: ChallengeCategory
    severity: ChallengeSeverity
    claim: str = Field(min_length=1)
    explanation: str = Field(min_length=1)
    independently_computed_metrics: dict[str, float | str] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(min_length=1)
    affected_constraints: list[str] = Field(default_factory=list)
    recommended_action: RecommendedAction
    alternative_instrument_id: str | None = None
    alternative_quantity: float | None = Field(default=None, ge=0.0)


class ChallengeResponse(BaseModel):
    """Portfolio Manager rebuttal or revision in PCAP Stage 3."""

    model_config = ConfigDict(frozen=True)

    challenge_id: UUID
    response_type: Literal["ACCEPT", "CONTEST", "INVESTIGATE"]
    explanation: str = Field(min_length=1)
    evidence_ids: list[str] = Field(default_factory=list)
    revised_quantity: float | None = Field(default=None, ge=0.0)
    revised_instrument_id: str | None = None
    unresolved: bool = False


class AdjudicationResult(BaseModel):
    """Final non-compensatory resolution emitted by Decision Adjudicator."""

    model_config = ConfigDict(frozen=True)

    deliberation_id: UUID
    proposal_id: UUID
    outcome: Literal["ACCEPT", "ACCEPT_MODIFIED", "REJECT", "DEFER", "HOLD"]
    accepted_claim_ids: list[str] = Field(default_factory=list)
    rejected_claim_ids: list[str] = Field(default_factory=list)
    unresolved_challenge_ids: list[str] = Field(default_factory=list)
    selected_proposal_version: int | None = None
    decision_rationale: str = Field(min_length=1)
    claim_scores: dict[str, float] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    requires_governance_review: bool
