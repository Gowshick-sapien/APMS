"""Proof-Carrying Trade (PCT) assembler and canonical SHA-256 verifier (Deliverable D2.6)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID, uuid4

from apms.deliberation.schemas import AdjudicationResult, InvestmentProposal
from apms.governance.policies import POLICY_VERSION
from apms.governance.schemas import (
    CounterfactualResult,
    GovernanceComplianceStatus,
    PolicyEvaluationRecord,
    ProofCarryingTrade,
    SuitabilityVerificationMode,
)


class PCTIntegrityError(ValueError):
    """Raised when PCT preconditions or canonical SHA-256 integrity verification fail."""


@dataclass(frozen=True)
class PCTIntegrityReport:
    """Detailed verification outcome produced at Governance Gate entry."""

    valid: bool
    expected_sha256: str
    observed_sha256: str
    reason_codes: list[str]


def compute_trade_idempotency_key(
    simulation_run_id: str,
    client_id: str,
    simulation_date: str,
    trade_id: UUID,
) -> str:
    """Compute deterministic idempotency_key = SHA256(run_id | client_id | sim_date | trade_id)."""
    material = f"{simulation_run_id}|{client_id}|{simulation_date}|{trade_id}".encode()
    return hashlib.sha256(material).hexdigest()


def suitability_mode_for_level(deliberation_level: Literal[1, 2]) -> SuitabilityVerificationMode:
    """Map PCAP deliberation level to canonical PCT suitability_verification_mode."""
    return "ANALYST_LEVEL_2" if deliberation_level == 2 else "COUNTERFACTUAL_BASELINE"


class ProofCarryingTradeAssembler:
    """Packages adjudicated deliberation outputs into tamper-evident ProofCarryingTrade objects."""

    @staticmethod
    def assemble(
        *,
        selected_proposal: InvestmentProposal,
        adjudication: AdjudicationResult,
        counterfactual: CounterfactualResult,
        simulation_run_id: str,
        simulation_date: str,
        deliberation_level: Literal[1, 2],
        suitability_report_id: UUID | None = None,
        original_proposal_version: int = 1,
        policy_version: str = POLICY_VERSION,
        extra_evidence_ids: Sequence[str] = (),
        deliberation_summary: dict[str, Any] | None = None,
        pct_id: UUID | None = None,
        trade_id: UUID | None = None,
        expected_execution_price: float | None = None,
    ) -> ProofCarryingTrade:
        """Assemble and SHA-256-seal a pending ProofCarryingTrade from an accepted proposal."""
        if adjudication.outcome not in {"ACCEPT", "ACCEPT_MODIFIED"}:
            raise PCTIntegrityError(
                f"Cannot assemble PCT from adjudication outcome={adjudication.outcome!r}; "
                "requires ACCEPT or ACCEPT_MODIFIED."
            )
        if selected_proposal.action not in {"BUY", "SELL"}:
            raise PCTIntegrityError(f"Cannot assemble PCT for non-trade proposal action={selected_proposal.action!r}.")
        if not selected_proposal.instrument_id:
            raise PCTIntegrityError("Selected proposal must define a non-null instrument_id.")
        if selected_proposal.client_id != counterfactual.client_id:
            raise PCTIntegrityError(
                f"Client mismatch: proposal={selected_proposal.client_id}, counterfactual={counterfactual.client_id}."
            )
        if selected_proposal.portfolio_version != counterfactual.portfolio_version:
            raise PCTIntegrityError(
                f"Portfolio version mismatch: proposal={selected_proposal.portfolio_version}, "
                f"counterfactual={counterfactual.portfolio_version}."
            )
        if selected_proposal.market_snapshot_id != counterfactual.market_snapshot_id:
            raise PCTIntegrityError(
                f"Snapshot mismatch: proposal={selected_proposal.market_snapshot_id}, "
                f"counterfactual={counterfactual.market_snapshot_id}."
            )

        mode = suitability_mode_for_level(deliberation_level)
        if mode == "ANALYST_LEVEL_2" and suitability_report_id is None:
            raise PCTIntegrityError("ANALYST_LEVEL_2 deliberation requires non-null suitability_report_id.")
        if mode == "COUNTERFACTUAL_BASELINE" and suitability_report_id is not None:
            raise PCTIntegrityError("COUNTERFACTUAL_BASELINE deliberation requires suitability_report_id=None.")

        resolved_trade_id = uuid4() if trade_id is None else trade_id
        resolved_pct_id = uuid4() if pct_id is None else pct_id
        idemp_key = compute_trade_idempotency_key(
            simulation_run_id=simulation_run_id,
            client_id=selected_proposal.client_id,
            simulation_date=simulation_date,
            trade_id=resolved_trade_id,
        )

        # Deterministic deduplicated evidence lineage preserving insertion order.
        merged_evidence: list[str] = []
        seen: set[str] = set()
        for ev_id in (*selected_proposal.evidence_ids, *adjudication.evidence_ids, *extra_evidence_ids):
            if ev_id not in seen:
                seen.add(ev_id)
                merged_evidence.append(ev_id)
        if not merged_evidence:
            raise PCTIntegrityError("PCT requires at least one verified evidence_id.")

        summary: dict[str, Any] = (
            dict(deliberation_summary)
            if deliberation_summary is not None
            else {
                "decision_rationale": adjudication.decision_rationale,
                "accepted_claim_ids": list(adjudication.accepted_claim_ids),
                "rejected_claim_ids": list(adjudication.rejected_claim_ids),
                "unresolved_challenge_ids": list(adjudication.unresolved_challenge_ids),
                "claim_scores": dict(adjudication.claim_scores),
            }
        )

        est_price = selected_proposal.estimated_price if expected_execution_price is None else expected_execution_price
        if est_price <= 0.0:
            raise PCTIntegrityError(f"expected_execution_price must be strictly positive, got {est_price}.")

        selected_ver = (
            adjudication.selected_proposal_version
            if adjudication.selected_proposal_version is not None
            else selected_proposal.version
        )
        outcome_lit: Literal["ACCEPT", "ACCEPT_MODIFIED"] = (
            "ACCEPT_MODIFIED" if adjudication.outcome == "ACCEPT_MODIFIED" else "ACCEPT"
        )

        return ProofCarryingTrade(
            pct_id=resolved_pct_id,
            trade_id=resolved_trade_id,
            idempotency_key=idemp_key,
            client_id=selected_proposal.client_id,
            mandate_version=selected_proposal.mandate_version,
            portfolio_version=selected_proposal.portfolio_version,
            market_snapshot_id=selected_proposal.market_snapshot_id,
            policy_version=policy_version,
            deliberation_id=adjudication.deliberation_id,
            original_proposal_version=original_proposal_version,
            selected_proposal_version=selected_ver,
            adjudication_outcome=outcome_lit,
            evidence_ids=merged_evidence,
            deliberation_summary=summary,
            action=selected_proposal.action,
            instrument_id=selected_proposal.instrument_id,
            quantity=selected_proposal.quantity,
            expected_execution_price=est_price,
            estimated_total_cost=counterfactual.estimated_fee_and_slippage,
            counterfactual=counterfactual.model_dump(mode="json"),
            suitability_verification_mode=mode,
            suitability_report_id=suitability_report_id,
        )


def verify_pct_integrity(pct: ProofCarryingTrade) -> PCTIntegrityReport:
    """Independently verify PCT immutable SHA-256 digest, suitability mode, and embedded locks."""
    reason_codes: list[str] = []
    expected_sha256 = pct.compute_payload_sha256()
    observed_sha256 = pct.payload_sha256

    if len(observed_sha256) != 64 or observed_sha256 != expected_sha256:
        reason_codes.append("PCT_DIGEST_MISMATCH")

    if pct.suitability_verification_mode == "ANALYST_LEVEL_2" and pct.suitability_report_id is None:
        reason_codes.append("PCT_SUITABILITY_MODE_INCONSISTENT")
    elif pct.suitability_verification_mode == "COUNTERFACTUAL_BASELINE" and pct.suitability_report_id is not None:
        reason_codes.append("PCT_SUITABILITY_MODE_INCONSISTENT")

    try:
        cf = CounterfactualResult.model_validate(pct.counterfactual)
    except Exception:
        reason_codes.append("PCT_COUNTERFACTUAL_MALFORMED")
    else:
        if (
            cf.client_id != pct.client_id
            or cf.portfolio_version != pct.portfolio_version
            or cf.market_snapshot_id != pct.market_snapshot_id
        ):
            reason_codes.append("PCT_COUNTERFACTUAL_LOCK_MISMATCH")

    return PCTIntegrityReport(
        valid=not reason_codes,
        expected_sha256=expected_sha256,
        observed_sha256=observed_sha256,
        reason_codes=reason_codes,
    )


def assert_pct_integrity(pct: ProofCarryingTrade) -> None:
    """Assert valid PCT digest and consistency, raising PCTIntegrityError on any tampering."""
    report = verify_pct_integrity(pct)
    if not report.valid:
        raise PCTIntegrityError(
            f"PCT {pct.pct_id} failed cryptographic integrity check: {', '.join(report.reason_codes)}."
        )


def apply_governance_verdict_to_pct(
    pct: ProofCarryingTrade,
    *,
    compliance_status: GovernanceComplianceStatus,
    policy_check_results: Sequence[PolicyEvaluationRecord | dict[str, Any]],
    authorization_token: str | None = None,
) -> ProofCarryingTrade:
    """Return updated PCT with ONLY downstream Governance verdict/token fields modified."""
    serialized_checks = [
        item.model_dump(mode="json") if isinstance(item, PolicyEvaluationRecord) else dict(item)
        for item in policy_check_results
    ]
    return pct.model_copy(
        update={
            "compliance_status": compliance_status,
            "policy_check_results": serialized_checks,
            "authorization_token": authorization_token,
        }
    )


__all__ = [
    "PCTIntegrityError",
    "PCTIntegrityReport",
    "ProofCarryingTradeAssembler",
    "apply_governance_verdict_to_pct",
    "assert_pct_integrity",
    "compute_trade_idempotency_key",
    "suitability_mode_for_level",
    "verify_pct_integrity",
]
