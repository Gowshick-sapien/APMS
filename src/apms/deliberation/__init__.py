"""Proposition-Challenge-Adjudication Protocol (PCAP v1.0) contracts and resolution modules."""

from apms.deliberation.challenge import (
    challenge_dedup_key,
    deduplicate_challenges,
    summarize_challenge_severities,
)
from apms.deliberation.evidence import EvidenceRegistry, compute_evidence_digest
from apms.deliberation.proposal import diff_proposals, validate_proposal_evidence
from apms.deliberation.resolution import INSUFFICIENT_EVIDENCE_REASON, NonCompensatoryResolver
from apms.deliberation.response import reconcile_challenge_responses
from apms.deliberation.scoring import (
    ClaimEvidenceScorer,
    ClaimScoreBreakdown,
    ClaimScoringReport,
    claim_dedup_key,
)
from apms.deliberation.state import DeliberationState
from apms.deliberation.triggers import TRIGGER_LEVEL2_SET, TriggerEvaluationResult, TriggerEvaluator

__all__ = [
    "ClaimEvidenceScorer",
    "ClaimScoreBreakdown",
    "ClaimScoringReport",
    "DeliberationState",
    "EvidenceRegistry",
    "INSUFFICIENT_EVIDENCE_REASON",
    "NonCompensatoryResolver",
    "TRIGGER_LEVEL2_SET",
    "TriggerEvaluationResult",
    "TriggerEvaluator",
    "challenge_dedup_key",
    "claim_dedup_key",
    "compute_evidence_digest",
    "deduplicate_challenges",
    "diff_proposals",
    "reconcile_challenge_responses",
    "summarize_challenge_severities",
    "validate_proposal_evidence",
]
