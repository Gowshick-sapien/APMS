"""Canonical Pydantic v2 governance contracts: Counterfactual, PCT, Compliance, Auth & Audit."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

PolicyStatus = Literal["PASS", "FAIL", "DEFER", "REQUIRES_REVISION"]
GovernanceComplianceStatus = Literal["PENDING", "APPROVED", "REJECTED", "DEFERRED", "REQUIRES_REVISION"]
SuitabilityVerificationMode = Literal["COUNTERFACTUAL_BASELINE", "ANALYST_LEVEL_2"]

PCT_IMMUTABLE_HASH_FIELDS: tuple[str, ...] = (
    "pct_id",
    "trade_id",
    "idempotency_key",
    "client_id",
    "mandate_version",
    "portfolio_version",
    "market_snapshot_id",
    "policy_version",
    "deliberation_id",
    "original_proposal_version",
    "selected_proposal_version",
    "adjudication_outcome",
    "evidence_ids",
    "deliberation_summary",
    "action",
    "instrument_id",
    "quantity",
    "expected_execution_price",
    "estimated_total_cost",
    "counterfactual",
    "suitability_verification_mode",
    "suitability_report_id",
)


def canonicalize_json_value(value: Any) -> Any:
    """Normalize scalars and nested structures for deterministic SHA-256 hashing."""
    if isinstance(value, bool):
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, float):
        # Round to 1e-8 and eliminate negative zero so canonical digests are cross-platform identical.
        rounded = round(value, 8)
        return 0.0 if rounded == 0.0 else rounded
    if isinstance(value, dict):
        return {str(k): canonicalize_json_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [canonicalize_json_value(item) for item in value]
    return value


def canonical_json_dumps(data: Any) -> str:
    """Serialize payload into ASCII-only sorted canonical JSON without insignificant whitespace."""
    return json.dumps(canonicalize_json_value(data), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_audit_record_hash(prev_hash: str, event_payload: dict[str, Any]) -> str:
    """Compute chained SHA-256 audit hash matching APMS_Solution_Specification Section 9.3."""
    material = f"{prev_hash}|{canonical_json_dumps(event_payload)}".encode()
    return hashlib.sha256(material).hexdigest()


def compute_authorization_hmac(
    *,
    secret: str,
    token_id: UUID,
    pct_id: UUID,
    payload_sha256: str,
    trade_id: UUID,
    client_id: str,
    portfolio_version: int,
    mandate_version: int,
    market_snapshot_id: str,
    expires_at_session: int,
) -> str:
    """Compute canonical HMAC-SHA256 signature binding an AuthorizationToken to state claims."""
    claims = {
        "token_id": str(token_id),
        "pct_id": str(pct_id),
        "payload_sha256": payload_sha256,
        "trade_id": str(trade_id),
        "client_id": client_id,
        "portfolio_version": portfolio_version,
        "mandate_version": mandate_version,
        "market_snapshot_id": market_snapshot_id,
        "expires_at_session": expires_at_session,
    }
    message = canonical_json_dumps(claims).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_authorization_hmac(token: AuthorizationToken, secret: str) -> bool:
    """Constant-time verification of AuthorizationToken HMAC-SHA256 signature."""
    expected = compute_authorization_hmac(
        secret=secret,
        token_id=token.token_id,
        pct_id=token.pct_id,
        payload_sha256=token.payload_sha256,
        trade_id=token.trade_id,
        client_id=token.client_id,
        portfolio_version=token.portfolio_version,
        mandate_version=token.mandate_version,
        market_snapshot_id=token.market_snapshot_id,
        expires_at_session=token.expires_at_session,
    )
    return hmac.compare_digest(token.hmac_signature, expected)


class PolicyEvaluationRecord(BaseModel):
    """Structured result for a single POL-001..POL-012 compliance policy check."""

    model_config = ConfigDict(frozen=True)

    policy_code: str = Field(pattern=r"^POL-[0-9]{3}$")
    policy_name: str = Field(min_length=1)
    policy_version: str = Field(default="1.0.0")
    status: PolicyStatus
    reason_code: str | None = None
    measured_value: float | str | None = None
    threshold_value: float | str | None = None
    details: str = ""


class CounterfactualResult(BaseModel):
    """Side-effect-free pre/post portfolio simulation metrics for Governance & MPI checks."""

    model_config = ConfigDict(frozen=True)

    client_id: str = Field(pattern=r"^CLT-[0-9]{3}$")
    portfolio_version: int = Field(ge=1)
    market_snapshot_id: str = Field(pattern=r"^MKT-[0-9]{3}$")
    pre_nav: float = Field(gt=0.0)
    post_nav: float = Field(gt=0.0)
    pre_cash: float = Field(ge=0.0)
    post_cash: float
    estimated_fee_and_slippage: float = Field(ge=0.0)
    estimated_spread_cost_bps: float = Field(default=0.0, ge=0.0)
    estimated_net_yield: float = 0.0
    pre_liquidity_ratio: float = Field(ge=0.0, le=1.0)
    post_liquidity_ratio: float = Field(ge=0.0, le=1.0)
    pre_duration: float = Field(ge=0.0)
    post_duration: float = Field(ge=0.0)
    pre_hhi: float = Field(ge=0.0, le=1.0)
    post_hhi: float = Field(ge=0.0, le=1.0)
    pre_drawdown: float = Field(ge=0.0, le=1.0)
    post_stressed_drawdown: float = Field(ge=0.0, le=1.0)
    pre_issuer_weights: dict[str, float] = Field(default_factory=dict)
    pre_sector_weights: dict[str, float] = Field(default_factory=dict)
    post_asset_class_weights: dict[str, float] = Field(default_factory=dict)
    post_issuer_weights: dict[str, float] = Field(default_factory=dict)
    post_sector_weights: dict[str, float] = Field(default_factory=dict)
    stress_drawdown_100bps_rate: float = Field(ge=0.0, le=1.0)
    stress_drawdown_150bps_spread: float = Field(ge=0.0, le=1.0)


class ProofCarryingTrade(BaseModel):
    """Self-contained evidentiary package verified cryptographically at Compliance Gate entry."""

    pct_id: UUID
    trade_id: UUID
    idempotency_key: str = Field(min_length=16)
    client_id: str = Field(pattern=r"^CLT-[0-9]{3}$")

    # Authoritative State Locks
    mandate_version: int = Field(ge=1)
    portfolio_version: int = Field(ge=1)
    market_snapshot_id: str = Field(pattern=r"^MKT-[0-9]{3}$")
    policy_version: str = Field(default="1.0.0")

    # Deliberation Lineage
    deliberation_id: UUID
    original_proposal_version: int = Field(ge=1)
    selected_proposal_version: int = Field(ge=1)
    adjudication_outcome: Literal["ACCEPT", "ACCEPT_MODIFIED"]
    evidence_ids: list[str] = Field(min_length=1)
    deliberation_summary: dict[str, Any] = Field(default_factory=dict)

    # Trade Specification
    action: Literal["BUY", "SELL"]
    instrument_id: str = Field(pattern=r"^INS-[A-Z]+-[0-9]{2}$")
    quantity: float = Field(gt=0.0)
    expected_execution_price: float = Field(gt=0.0)
    estimated_total_cost: float = Field(ge=0.0)

    # Deterministic Counterfactual Snapshot & Suitability Mode
    counterfactual: dict[str, Any]
    suitability_verification_mode: SuitabilityVerificationMode
    suitability_report_id: UUID | None = None

    # Tamper-Evident Integrity Digest
    payload_sha256: str = ""

    # Mutated ONLY by Deterministic Governance Engine
    compliance_status: GovernanceComplianceStatus = "PENDING"
    policy_check_results: list[dict[str, Any]] = Field(default_factory=list)
    authorization_token: str | None = None

    @model_validator(mode="after")
    def validate_suitability_mode_and_digest(self) -> ProofCarryingTrade:
        if self.suitability_verification_mode == "ANALYST_LEVEL_2" and self.suitability_report_id is None:
            raise ValueError("ANALYST_LEVEL_2 requires a non-null suitability_report_id.")
        if self.suitability_verification_mode == "COUNTERFACTUAL_BASELINE" and self.suitability_report_id is not None:
            raise ValueError("COUNTERFACTUAL_BASELINE must set suitability_report_id to None.")
        if not self.payload_sha256:
            self.payload_sha256 = self.compute_payload_sha256()
        return self

    def canonical_immutable_payload(self) -> dict[str, Any]:
        """Extract immutable pre-governance body fields matching PCT_IMMUTABLE_HASH_FIELDS."""
        return {field: getattr(self, field) for field in PCT_IMMUTABLE_HASH_FIELDS}

    def compute_payload_sha256(self) -> str:
        """Compute canonical SHA-256 digest excluding mutable governance and hash fields."""
        encoded = canonical_json_dumps(self.canonical_immutable_payload()).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def verify_payload_sha256(self) -> bool:
        """Return True iff stored payload_sha256 matches freshly recomputed immutable body hash."""
        return self.payload_sha256 == self.compute_payload_sha256()


class ComplianceCheck(BaseModel):
    """Persisted Governance Gate verdict and deterministic rule evaluation matrix."""

    model_config = ConfigDict(frozen=True)

    check_id: UUID
    pct_id: UUID
    trade_id: UUID
    client_id: str = Field(pattern=r"^CLT-[0-9]{3}$")
    policy_version: str
    compliance_status: GovernanceComplianceStatus
    digest_valid: bool
    policy_check_results: list[PolicyEvaluationRecord]
    reason_codes: list[str] = Field(default_factory=list)
    recomputed_counterfactual: CounterfactualResult | None = None
    checked_utc: datetime


class AuthorizationToken(BaseModel):
    """Single-use Governance-signed execution capability persisted in PostgreSQL."""

    model_config = ConfigDict(frozen=True)

    token_id: UUID
    pct_id: UUID
    payload_sha256: str = Field(min_length=64, max_length=64)
    trade_id: UUID
    client_id: str = Field(pattern=r"^CLT-[0-9]{3}$")
    portfolio_version: int = Field(ge=1)
    mandate_version: int = Field(ge=1)
    market_snapshot_id: str = Field(pattern=r"^MKT-[0-9]{3}$")
    expires_at_session: int = Field(ge=0)
    hmac_signature: str = Field(min_length=64, max_length=64)
    consumed_at: datetime | None = None


class AuditLedgerRecord(BaseModel):
    """Append-only hash-chained audit trail record."""

    model_config = ConfigDict(frozen=True)

    sequence_no: int | None = Field(default=None, ge=1)
    event_id: UUID
    simulation_run_id: str = Field(min_length=1)
    sim_session: int = Field(ge=0)
    sim_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    client_id: str | None = None
    actor: str = Field(min_length=1)
    event_type: str = Field(min_length=1)
    event_payload: dict[str, Any]
    prev_hash: str = Field(min_length=64, max_length=64)
    record_hash: str = Field(min_length=64, max_length=64)
    created_utc: datetime
