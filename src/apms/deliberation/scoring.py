"""6-dimension evidence-weighted claim scoring with echo-chamber deduplication (D2.11)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from apms.deliberation.evidence import EvidenceRegistry
from apms.deliberation.schemas import EvidenceRecord, StructuredClaim
from apms.governance.schemas import CounterfactualResult


@dataclass(frozen=True)
class ClaimScoreBreakdown:
    """Normalized 5-factor (plus deduplication) score breakdown E = 0.25V+0.20R+0.15F+0.20A+0.20M."""

    claim_id: str
    dedup_key: tuple[str, tuple[str, ...]]
    validity_v: float
    relevance_r: float
    freshness_f: float
    analytical_a: float
    materiality_m: float
    composite_e: float
    duplicate_suppressed: bool
    accepted: bool


@dataclass(frozen=True)
class ClaimScoringReport:
    """Aggregate claim scoring, deduplication, and missing-evidence findings."""

    claim_scores: dict[str, float]
    accepted_claim_ids: list[str]
    rejected_claim_ids: list[str]
    suppressed_duplicate_ids: list[str]
    missing_or_stale_evidence_ids: list[str]
    breakdowns: list[ClaimScoreBreakdown]


def claim_dedup_key(
    claim: StructuredClaim,
    affected_constraints: Sequence[str] = (),
) -> tuple[str, tuple[str, ...]]:
    """Build canonical deduplication key (source_metric, sorted affected_constraints)."""
    if claim.quantified_effect:
        source_metric = ",".join(sorted(claim.quantified_effect.keys()))
    else:
        source_metric = claim.assertion.strip().lower()
    constraints = tuple(sorted(set(affected_constraints) | set(claim.assumption_dependencies)))
    return (source_metric, constraints)


class ClaimEvidenceScorer:
    """Computes E = 0.25V + 0.20R + 0.15F + 0.20A + 0.20M with claim deduplication."""

    def __init__(self, *, acceptance_threshold: float = 0.50) -> None:
        self._acceptance_threshold = acceptance_threshold

    def score_claims(
        self,
        claims: Sequence[StructuredClaim],
        *,
        evidence_records: Mapping[str, EvidenceRecord] | EvidenceRegistry | None = None,
        counterfactual: CounterfactualResult | None = None,
        affected_constraints_by_claim: Mapping[str, Sequence[str]] | None = None,
        max_staleness_sessions: int = 0,
    ) -> ClaimScoringReport:
        """Score claims deterministically while suppressing repeated echo-chamber claims."""
        registry = self._coerce_registry(evidence_records)

        claim_scores: dict[str, float] = {}
        accepted: list[str] = []
        rejected: list[str] = []
        suppressed_dups: list[str] = []
        missing_or_stale: list[str] = []
        breakdowns: list[ClaimScoreBreakdown] = []
        seen_keys: set[tuple[str, tuple[str, ...]]] = set()

        for claim in claims:
            extra_cons = (
                affected_constraints_by_claim.get(claim.claim_id, ())
                if affected_constraints_by_claim is not None
                else ()
            )
            d_key = claim_dedup_key(claim, extra_cons)
            if d_key in seen_keys:
                claim_scores[claim.claim_id] = 0.0
                rejected.append(claim.claim_id)
                suppressed_dups.append(claim.claim_id)
                breakdowns.append(
                    ClaimScoreBreakdown(
                        claim_id=claim.claim_id,
                        dedup_key=d_key,
                        validity_v=0.0,
                        relevance_r=0.0,
                        freshness_f=0.0,
                        analytical_a=0.0,
                        materiality_m=0.0,
                        composite_e=0.0,
                        duplicate_suppressed=True,
                        accepted=False,
                    )
                )
                continue
            seen_keys.add(d_key)

            # V (Validity) & F (Freshness) from EvidenceRegistry.
            if registry is not None:
                valid_count = 0
                worst_age = 0
                has_missing_or_stale = False
                for eid in claim.evidence_ids:
                    ok, reason = registry.verify_evidence(eid, max_staleness_sessions=max_staleness_sessions)
                    rec = registry.get(eid)
                    if ok and rec is not None:
                        valid_count += 1
                        worst_age = max(worst_age, rec.freshness_age_sessions)
                    else:
                        has_missing_or_stale = True
                        if eid not in missing_or_stale:
                            missing_or_stale.append(eid)
                        if reason == "EVIDENCE_STALE" and rec is not None:
                            worst_age = max(worst_age, rec.freshness_age_sessions)
                v_score = valid_count / len(claim.evidence_ids)
                f_score = (
                    0.0 if has_missing_or_stale else max(0.0, 1.0 - 0.25 * max(0, worst_age - max_staleness_sessions))
                )
            else:
                v_score = 1.0 if claim.evidence_ids else 0.0
                f_score = 1.0 if claim.evidence_ids else 0.0

            # R (Relevance): grounded in counterfactual / market / portfolio records.
            if registry is not None:
                relevant_types = {
                    "MARKET_SNAPSHOT",
                    "PORTFOLIO_STATE",
                    "COUNTERFACTUAL",
                    "MARKET_EVENT",
                    "RISK_CALCULATION",
                    "MANDATE_RULE",
                }
                rel_hits = sum(
                    1
                    for eid in claim.evidence_ids
                    if (r := registry.get(eid)) is not None and r.source_type in relevant_types
                )
                r_score = rel_hits / len(claim.evidence_ids)
            else:
                r_score = 0.90

            # A (Analytical Validity): verify numerical claim vs independent CounterfactualResult.
            a_score = self._compute_analytical_validity(claim, counterfactual)

            # M (Materiality): portfolio delta magnitude.
            m_score = self._compute_materiality(claim, counterfactual)

            composite = round(
                0.25 * v_score + 0.20 * r_score + 0.15 * f_score + 0.20 * a_score + 0.20 * m_score,
                4,
            )
            is_accepted = composite >= self._acceptance_threshold and v_score > 0.0 and f_score > 0.0
            claim_scores[claim.claim_id] = composite
            if is_accepted:
                accepted.append(claim.claim_id)
            else:
                rejected.append(claim.claim_id)

            breakdowns.append(
                ClaimScoreBreakdown(
                    claim_id=claim.claim_id,
                    dedup_key=d_key,
                    validity_v=round(v_score, 4),
                    relevance_r=round(r_score, 4),
                    freshness_f=round(f_score, 4),
                    analytical_a=round(a_score, 4),
                    materiality_m=round(m_score, 4),
                    composite_e=composite,
                    duplicate_suppressed=False,
                    accepted=is_accepted,
                )
            )

        return ClaimScoringReport(
            claim_scores=claim_scores,
            accepted_claim_ids=accepted,
            rejected_claim_ids=rejected,
            suppressed_duplicate_ids=suppressed_dups,
            missing_or_stale_evidence_ids=missing_or_stale,
            breakdowns=breakdowns,
        )

    @staticmethod
    def _coerce_registry(
        evidence_records: Mapping[str, EvidenceRecord] | EvidenceRegistry | None,
    ) -> EvidenceRegistry | None:
        if evidence_records is None:
            return None
        if isinstance(evidence_records, EvidenceRegistry):
            return evidence_records
        reg = EvidenceRegistry()
        for rec in evidence_records.values():
            reg.add_record(rec)
        return reg

    @staticmethod
    def _compute_analytical_validity(
        claim: StructuredClaim,
        counterfactual: CounterfactualResult | None,
    ) -> float:
        if counterfactual is None or not claim.quantified_effect:
            return 0.85
        checks: list[float] = []
        cf_map = {
            "post_duration": counterfactual.post_duration,
            "post_liquidity_ratio": counterfactual.post_liquidity_ratio,
            "post_cash": counterfactual.post_cash,
            "post_hhi": counterfactual.post_hhi,
            "estimated_fee_and_slippage": counterfactual.estimated_fee_and_slippage,
        }
        for key, actual in cf_map.items():
            if key in claim.quantified_effect:
                denom = max(1.0, abs(actual))
                rel_err = abs(claim.quantified_effect[key] - actual) / denom
                checks.append(max(0.0, 1.0 - min(1.0, rel_err)))
        return sum(checks) / len(checks) if checks else 0.90

    @staticmethod
    def _compute_materiality(
        claim: StructuredClaim,
        counterfactual: CounterfactualResult | None,
    ) -> float:
        if counterfactual is not None:
            dur_delta = abs(counterfactual.post_duration - counterfactual.pre_duration)
            liq_delta = abs(counterfactual.post_liquidity_ratio - counterfactual.pre_liquidity_ratio)
            cash_delta_pct = abs(counterfactual.post_cash - counterfactual.pre_cash) / counterfactual.pre_nav
            return min(1.0, max(0.35, max(dur_delta / 0.5, liq_delta / 0.05, cash_delta_pct / 0.05)))
        if claim.quantified_effect:
            return 0.80
        return 0.65


__all__ = [
    "ClaimEvidenceScorer",
    "ClaimScoreBreakdown",
    "ClaimScoringReport",
    "claim_dedup_key",
]
