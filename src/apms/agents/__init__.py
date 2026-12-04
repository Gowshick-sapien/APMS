"""Six logical APMS agents and strict least-privilege tool registries."""

from apms.agents.adjudicator import ALLOWED_TOOLS as ADJUDICATOR_TOOLS
from apms.agents.adjudicator import DecisionAdjudicatorAgent
from apms.agents.challenger import ALLOWED_TOOLS as CHALLENGER_TOOLS
from apms.agents.challenger import ChallengerAgent
from apms.agents.client_agent import ALLOWED_TOOLS as CLIENT_AGENT_TOOLS
from apms.agents.client_agent import ClientIntelligenceAgent
from apms.agents.market_analyst import ALLOWED_TOOLS as MARKET_ANALYST_TOOLS
from apms.agents.market_analyst import MarketAnalystAgent
from apms.agents.portfolio_manager import ALLOWED_TOOLS as PORTFOLIO_MANAGER_TOOLS
from apms.agents.portfolio_manager import PortfolioManagerAgent
from apms.agents.risk_suitability import ALLOWED_TOOLS as RISK_SUITABILITY_TOOLS
from apms.agents.risk_suitability import RiskSuitabilityAnalyst

FORBIDDEN_GOVERNANCE_EXECUTION_TOOLS: frozenset[str] = frozenset(
    {
        "execute_order",
        "execute_authorized_order",
        "approve_compliance",
        "issue_token",
        "alter_cash",
        "override_mandate",
    }
)

AGENT_TOOL_REGISTRY: dict[str, tuple[str, ...]] = {
    "client_agent": CLIENT_AGENT_TOOLS,
    "market_analyst": MARKET_ANALYST_TOOLS,
    "portfolio_manager": PORTFOLIO_MANAGER_TOOLS,
    "risk_suitability": RISK_SUITABILITY_TOOLS,
    "challenger": CHALLENGER_TOOLS,
    "adjudicator": ADJUDICATOR_TOOLS,
}

__all__ = [
    "AGENT_TOOL_REGISTRY",
    "ChallengerAgent",
    "ClientIntelligenceAgent",
    "DecisionAdjudicatorAgent",
    "FORBIDDEN_GOVERNANCE_EXECUTION_TOOLS",
    "MarketAnalystAgent",
    "PortfolioManagerAgent",
    "RiskSuitabilityAnalyst",
]
