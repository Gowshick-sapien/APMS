"""Future-compatible ReasoningProvider protocols (Deliverable D2.9)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class MandateExtractorProtocol(Protocol):
    """Protocol for parsing unstructured policy statements into ClientMandate candidate dicts."""

    def extract_mandate_candidates(
        self,
        raw_policy_text: str,
        client_id: str,
    ) -> dict[str, Any]:
        """Parse unstructured policy text into a candidate schema validated before activation."""
        ...


@runtime_checkable
class MarketNarrativeProviderProtocol(Protocol):
    """Protocol for producing grounded qualitative market regime commentary."""

    def synthesize_assessment(
        self,
        market_snapshot_id: str,
        indicators: dict[str, Any],
        events: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Synthesize market assessment strictly citing verified snapshot and event IDs."""
        ...


@runtime_checkable
class DecisionExplainerProtocol(Protocol):
    """Protocol for rendering audit-ready narratives strictly from verified PCT & adjudication data."""

    def explain_decision(
        self,
        proof_carrying_trade: dict[str, Any],
        adjudication: dict[str, Any],
    ) -> str:
        """Render audit rationale strictly grounded in ProofCarryingTrade and AdjudicationResult."""
        ...


@dataclass(frozen=True)
class ReasoningProviderBundle:
    """Injected provider bundle decoupling intelligence agents from concrete implementations."""

    mandate_extractor: MandateExtractorProtocol
    market_narrator: MarketNarrativeProviderProtocol
    decision_explainer: DecisionExplainerProtocol


__all__ = [
    "DecisionExplainerProtocol",
    "MandateExtractorProtocol",
    "MarketNarrativeProviderProtocol",
    "ReasoningProviderBundle",
]
