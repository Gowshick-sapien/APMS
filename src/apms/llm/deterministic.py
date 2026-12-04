"""Zero-LLM deterministic MVP bindings for ReasoningProvider protocols (Deliverable D2.9)."""

from __future__ import annotations

import re
from typing import Any

from apms.financial.schemas import CREDIT_RATING_TO_TIER
from apms.llm.interface import ReasoningProviderBundle

_RISK_KEYWORDS: dict[str, str] = {
    "conservative": "CONSERVATIVE",
    "preservation": "CONSERVATIVE",
    "liquidity": "CONSERVATIVE",
    "moderate": "MODERATE",
    "balanced": "MODERATE",
    "aggressive": "AGGRESSIVE",
    "growth": "AGGRESSIVE",
}


class DeterministicRuleMandateParser:
    """Deterministic regex/rule normalizer implementing MandateExtractorProtocol."""

    def extract_mandate_candidates(
        self,
        raw_policy_text: str,
        client_id: str,
    ) -> dict[str, Any]:
        """Extract numeric policy caps, restrictions, and risk profile via deterministic regex rules."""
        lower = raw_policy_text.lower()
        result: dict[str, Any] = {
            "client_id": client_id,
            "risk_profile": "MODERATE",
            "restricted_classes": [],
            "restricted_instruments": [],
            "restricted_sectors": [],
            "evidence_ids": [f"MND-{client_id}-RAW"],
        }

        for keyword, profile in _RISK_KEYWORDS.items():
            if keyword in lower:
                result["risk_profile"] = profile
                break

        patterns: tuple[tuple[str, str, float], ...] = (
            (
                r"max(?:imum)?\s+equity(?:\s+exposure)?\s*(?:of|<=|:|=)?\s*(\d+(?:\.\d+)?)\s*%",
                "max_equity_exposure",
                0.01,
            ),
            (
                r"max(?:imum)?\s+credit(?:\s+exposure)?\s*(?:of|<=|:|=)?\s*(\d+(?:\.\d+)?)\s*%",
                "max_credit_exposure",
                0.01,
            ),
            (
                r"max(?:imum)?\s+issuer(?:\s+exposure)?\s*(?:of|<=|:|=)?\s*(\d+(?:\.\d+)?)\s*%",
                "max_issuer_exposure",
                0.01,
            ),
            (
                r"max(?:imum)?\s+sector(?:\s+exposure)?\s*(?:of|<=|:|=)?\s*(\d+(?:\.\d+)?)\s*%",
                "max_sector_exposure",
                0.01,
            ),
            (
                r"min(?:imum)?\s+liquidity(?:\s+ratio|\s+reserve)?\s*(?:of|>=|:|=)?\s*(\d+(?:\.\d+)?)\s*%",
                "min_liquidity_ratio",
                0.01,
            ),
            (
                r"max(?:imum)?\s+drawdown(?:\s+tolerance)?\s*(?:of|<=|:|=)?\s*(\d+(?:\.\d+)?)\s*%",
                "max_drawdown_tolerance",
                0.01,
            ),
            (r"max(?:imum)?\s+duration\s*(?:of|<=|:|=)?\s*(\d+(?:\.\d+)?)\s*(?:y|yr|yrs|years)?", "max_duration", 1.0),
            (r"horizon\s*(?:of|:|=)?\s*(\d+)\s*months?", "investment_horizon_months", 1.0),
        )
        for regex, key, scale in patterns:
            m = re.search(regex, lower)
            if m:
                val = float(m.group(1)) * scale
                result[key] = int(round(val)) if key == "investment_horizon_months" else round(val, 6)

        if "no equity" in lower or "prohibit equity" in lower or "zero equity" in lower:
            result["restricted_classes"] = ["EQUITY_ETF"]
            result["max_equity_exposure"] = 0.0

        rating_match = re.search(
            r"min(?:imum)?\s+(?:credit\s+)?rating\s*(?:of|>=|:|=)?\s*(aaa|aa|bbb|bb|ccc|cc|a|b|c)\b", lower
        )
        if rating_match:
            rating_str = rating_match.group(1).upper()
            if rating_str in CREDIT_RATING_TO_TIER:
                result["max_credit_tier"] = CREDIT_RATING_TO_TIER[rating_str]

        inst_ids = sorted(set(re.findall(r"\bINS-[A-Z]+-[0-9]{2}\b", raw_policy_text.upper())))
        if inst_ids:
            result["restricted_instruments"] = inst_ids

        return result


class DeterministicRegimeNarrator:
    """Deterministic statistical/event market narrator implementing MarketNarrativeProviderProtocol."""

    def synthesize_assessment(
        self,
        market_snapshot_id: str,
        indicators: dict[str, Any],
        events: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Generate grounded market regime commentary referencing only verified indicator & event IDs."""
        regime = str(indicators.get("regime", "NORMAL"))
        stress_idx = float(indicators.get("market_stress_index", 0.0))
        bbb_spread = float(indicators.get("credit_spread_bbb_bps", 0.0))
        policy_rate = float(indicators.get("policy_rate_pct", 0.0))
        yield_10y = float(indicators.get("yield_10y_pct", 0.0))

        verified_evidence: list[str] = [market_snapshot_id]
        event_summaries: list[str] = []
        for ev in events:
            ev_id = ev.get("event_id")
            if isinstance(ev_id, str) and ev_id and ev_id not in verified_evidence:
                verified_evidence.append(ev_id)
            ev_type = str(ev.get("event_type", "EVENT"))
            target_id = str(ev.get("target_id", "MARKET"))
            severity = str(ev.get("severity", "INFO"))
            event_summaries.append(f"{ev_id}:{ev_type}({target_id},{severity})")

        stress_tone = "elevated stress" if stress_idx >= 0.45 else "contained stress"
        narrative = (
            f"[{market_snapshot_id}] Regime={regime}; policy_rate={policy_rate:.4f}; "
            f"yield_10y={yield_10y:.4f}; bbb_spread_bps={bbb_spread:.1f}; "
            f"market_stress_index={stress_idx:.2f} ({stress_tone})."
        )
        if event_summaries:
            narrative = f"{narrative} Active events: {', '.join(event_summaries)}."

        return {
            "market_snapshot_id": market_snapshot_id,
            "regime": regime,
            "stress_assessment": "HIGH" if stress_idx >= 0.45 else "NORMAL",
            "commentary": narrative,
            "evidence_ids": verified_evidence,
            "event_count": len(events),
        }


class TemplateAuditExplainer:
    """Deterministic audit explainer implementing DecisionExplainerProtocol."""

    def explain_decision(
        self,
        proof_carrying_trade: dict[str, Any],
        adjudication: dict[str, Any],
    ) -> str:
        """Render deterministic human-readable rationale strictly from verified PCT & adjudication fields."""
        pct_id = str(proof_carrying_trade.get("pct_id", "UNKNOWN_PCT"))
        client_id = str(proof_carrying_trade.get("client_id", "UNKNOWN_CLIENT"))
        action = str(proof_carrying_trade.get("action", "HOLD"))
        quantity = float(proof_carrying_trade.get("quantity", 0.0))
        instrument_id = str(proof_carrying_trade.get("instrument_id", "NONE"))
        snapshot_id = str(proof_carrying_trade.get("market_snapshot_id", "MKT-000"))
        mode = str(proof_carrying_trade.get("suitability_verification_mode", "COUNTERFACTUAL_BASELINE"))
        compliance_status = str(proof_carrying_trade.get("compliance_status", "PENDING"))
        evidence_ids = [str(ev) for ev in proof_carrying_trade.get("evidence_ids", [])]

        outcome = str(adjudication.get("outcome", proof_carrying_trade.get("adjudication_outcome", "UNKNOWN")))
        rationale = str(adjudication.get("decision_rationale", ""))

        cf = proof_carrying_trade.get("counterfactual") or {}
        pre_nav = float(cf.get("pre_nav", 0.0))
        post_nav = float(cf.get("post_nav", 0.0))
        pre_dur = float(cf.get("pre_duration", 0.0))
        post_dur = float(cf.get("post_duration", 0.0))

        ev_str = ", ".join(evidence_ids) if evidence_ids else snapshot_id
        return (
            f"Decision Summary [{pct_id}] Client={client_id} | Action={action} {quantity:.4f} {instrument_id} | "
            f"Snapshot={snapshot_id} | Outcome={outcome} | Mode={mode} | Compliance={compliance_status} | "
            f"Counterfactual(pre_nav={pre_nav:.2f}, post_nav={post_nav:.2f}, "
            f"pre_dur={pre_dur:.4f}, post_dur={post_dur:.4f}) | "
            f"Evidence=[{ev_str}] | Rationale: {rationale}"
        )


def build_default_reasoning_providers() -> ReasoningProviderBundle:
    """Return the offline zero-LLM deterministic ReasoningProvider bundle."""
    return ReasoningProviderBundle(
        mandate_extractor=DeterministicRuleMandateParser(),
        market_narrator=DeterministicRegimeNarrator(),
        decision_explainer=TemplateAuditExplainer(),
    )


__all__ = [
    "DeterministicRegimeNarrator",
    "DeterministicRuleMandateParser",
    "TemplateAuditExplainer",
    "build_default_reasoning_providers",
]
