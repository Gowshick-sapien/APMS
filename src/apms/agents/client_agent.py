"""Client Intelligence Agent resolving versioned mandates into session MandateContext (D2.10)."""

from __future__ import annotations

from typing import Any

from apms.financial.schemas import ClientMandate, ClientProfile, MandateContext, MarketEvent, PortfolioState
from apms.llm.interface import MandateExtractorProtocol

ALLOWED_TOOLS: tuple[str, ...] = (
    "get_client_profile",
    "get_active_mandate",
    "compute_horizon_bounds",
)


class ClientIntelligenceAgent:
    """Stateless client-mandate interpreter producing session-scoped MandateContext."""

    role_name: str = "client_agent"
    allowed_tools: tuple[str, ...] = ALLOWED_TOOLS

    def __init__(self, *, mandate_extractor: MandateExtractorProtocol | None = None) -> None:
        self._mandate_extractor = mandate_extractor

    def resolve_mandate_context(
        self,
        *,
        client: ClientProfile,
        mandate: ClientMandate,
        portfolio: PortfolioState,
        sim_session: int,
        recent_events: list[MarketEvent] | None = None,
        policy_notes: str | None = None,
        drawdown_warning_ratio: float = 0.85,
    ) -> MandateContext:
        """Resolve active mandate and portfolio drawdown into an unambiguous MandateContext."""
        if client.client_id != mandate.client_id or portfolio.client_id != mandate.client_id:
            raise ValueError("Client identity mismatch across client, mandate, and portfolio.")

        if policy_notes and self._mandate_extractor is not None:
            # Optional protocol hook for policy notes; hard numeric limits remain anchored in ClientMandate.
            _ = self._mandate_extractor.extract_mandate_candidates(policy_notes, mandate.client_id)

        elapsed_months = sim_session / 21.0
        remaining_horizon = max(1.0, float(mandate.investment_horizon_months) - elapsed_months)
        effective_max_duration = min(mandate.max_duration, max(0.5, remaining_horizon / 12.0))

        rolling_dd = max(0.0, 1.0 - (portfolio.nav / max(portfolio.peak_nav, portfolio.nav)))
        prioritized: list[str] = []
        if rolling_dd >= drawdown_warning_ratio * mandate.max_drawdown_tolerance:
            prioritized.append("DE_RISKING")
        if mandate.min_liquidity_ratio >= 0.25 or mandate.primary_objective == "LIQUIDITY":
            prioritized.append("LIQUIDITY_PRESERVATION")
        if mandate.primary_objective in {"PRESERVATION", "INCOME"}:
            prioritized.append("INCOME_STABILITY")
        if mandate.primary_objective in {"BALANCED", "GROWTH"} and "DE_RISKING" not in prioritized:
            prioritized.append("RETURN_SEEKING")
        if recent_events and any(ev.event_type == "MANDATE_UPDATE" for ev in recent_events):
            prioritized.append("MANDATE_REVALIDATION")
        if not prioritized:
            prioritized.append("CAPITAL_PRESERVATION")

        return MandateContext(
            client_id=mandate.client_id,
            mandate_version=mandate.mandate_version,
            sim_session=sim_session,
            remaining_horizon_months=round(remaining_horizon, 4),
            effective_max_duration=round(effective_max_duration, 4),
            prioritized_objectives=prioritized,
            mandate=mandate,
        )

    @staticmethod
    def summarize_tools() -> dict[str, Any]:
        return {"role": "client_agent", "allowed_tools": ALLOWED_TOOLS}


__all__ = ["ALLOWED_TOOLS", "ClientIntelligenceAgent"]
