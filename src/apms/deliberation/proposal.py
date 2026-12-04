"""PCAP Stage 1 proposal validation and revision diff helpers (Deliverable D2.11)."""

from __future__ import annotations

from typing import Any

from apms.deliberation.evidence import EvidenceRegistry
from apms.deliberation.schemas import InvestmentProposal


def validate_proposal_evidence(
    proposal: InvestmentProposal,
    registry: EvidenceRegistry,
    *,
    max_staleness_sessions: int = 0,
) -> list[str]:
    """Return missing/invalid evidence reason strings for proposal & supporting claims."""
    issues: list[str] = []
    if proposal.action != "HOLD" and not proposal.supporting_claims:
        issues.append("PROPOSAL_MISSING_SUPPORTING_CLAIMS")

    checked_ids = list(
        dict.fromkeys([*proposal.evidence_ids, *(eid for c in proposal.supporting_claims for eid in c.evidence_ids)])
    )
    for eid in checked_ids:
        ok, err = registry.verify_evidence(eid, max_staleness_sessions=max_staleness_sessions)
        if not ok:
            issues.append(f"{eid}:{err}")
    return issues


def diff_proposals(v1: InvestmentProposal, v2: InvestmentProposal) -> dict[str, Any]:
    """Summarize exact action, instrument, and quantity revisions between proposal versions."""
    return {
        "client_id": v2.client_id,
        "from_version": v1.version,
        "to_version": v2.version,
        "action_changed": v1.action != v2.action,
        "instrument_changed": v1.instrument_id != v2.instrument_id,
        "quantity_delta": v2.quantity - v1.quantity,
    }


__all__ = ["diff_proposals", "validate_proposal_evidence"]
