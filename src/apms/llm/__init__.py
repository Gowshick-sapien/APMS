"""Future-compatible ReasoningProvider protocols and deterministic MVP bindings."""

from apms.llm.deterministic import (
    DeterministicRegimeNarrator,
    DeterministicRuleMandateParser,
    TemplateAuditExplainer,
    build_default_reasoning_providers,
)
from apms.llm.interface import (
    DecisionExplainerProtocol,
    MandateExtractorProtocol,
    MarketNarrativeProviderProtocol,
    ReasoningProviderBundle,
)

__all__ = [
    "DecisionExplainerProtocol",
    "DeterministicRegimeNarrator",
    "DeterministicRuleMandateParser",
    "MandateExtractorProtocol",
    "MarketNarrativeProviderProtocol",
    "ReasoningProviderBundle",
    "TemplateAuditExplainer",
    "build_default_reasoning_providers",
]
