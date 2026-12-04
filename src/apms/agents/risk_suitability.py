"""Risk & Suitability Analyst evaluating quantitative risk dimensions on Level 2 PCAP (D2.10)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal
from uuid import uuid4

from apms.deliberation.schemas import (
    InvestmentProposal,
    MarketAssessment,
    SuitabilityCheckName,
    SuitabilityReport,
)
from apms.financial.schemas import Instrument, InstrumentQuote, MandateContext, PortfolioState
from apms.governance.schemas import CounterfactualResult

ALLOWED_TOOLS: tuple[str, ...] = (
    "run_stress_scenario",
    "compute_var_and_drawdown",
    "check_horizon_maturity_fit",
)

_EPS = 1e-6


class RiskSuitabilityAnalyst:
    """Level 2 Enhanced Challenge specialist producing multi-dimensional SuitabilityReport."""

    role_name: str = "risk_suitability"
    allowed_tools: tuple[str, ...] = ALLOWED_TOOLS

    def evaluate(
        self,
        *,
        proposal: InvestmentProposal,
        mandate_context: MandateContext,
        portfolio: PortfolioState,
        counterfactual: CounterfactualResult,
        market_assessment: MarketAssessment,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
    ) -> SuitabilityReport:
        """Evaluate 5 suitability dimensions and issue independent recommendation."""
        mandate = mandate_context.mandate
        checks: dict[SuitabilityCheckName, Literal["PASS", "WARN", "FAIL"]] = {}
        vulnerabilities: list[str] = []
        target_inst = instruments.get(proposal.instrument_id) if proposal.instrument_id else None
        target_quote = quotes.get(proposal.instrument_id) if proposal.instrument_id else None

        # 1. RISK_TOLERANCE
        risk_status: Literal["PASS", "WARN", "FAIL"] = "PASS"
        if proposal.action == "BUY" and target_inst is not None:
            eff_tier = target_quote.credit_tier if target_quote is not None else target_inst.credit_tier
            if target_inst.asset_class != "EQUITY_ETF" and (eff_tier is None or eff_tier > mandate.max_credit_tier):
                risk_status = "FAIL"
                vulnerabilities.append(
                    f"Target credit tier {eff_tier} exceeds mandate max_credit_tier {mandate.max_credit_tier}."
                )
            elif mandate.risk_profile == "CONSERVATIVE" and (
                (target_inst.asset_class == "EQUITY_ETF" and target_inst.equity_beta > 1.05)
                or (eff_tier is not None and eff_tier >= 5)
            ):
                risk_status = "FAIL"
                vulnerabilities.append("Asset risk attributes violate CONSERVATIVE risk profile ceiling.")
            elif counterfactual.post_hhi - counterfactual.pre_hhi > 0.08:
                risk_status = "WARN"
                vulnerabilities.append("Concentration HHI increases materially post-trade.")
        checks["RISK_TOLERANCE"] = risk_status

        # 2. HORIZON_ALIGNMENT
        horizon_status: Literal["PASS", "WARN", "FAIL"] = "PASS"
        if proposal.action == "BUY" and target_inst is not None and target_inst.maturity_months_remaining is not None:
            if target_inst.maturity_months_remaining > float(mandate.investment_horizon_months) + _EPS:
                horizon_status = "FAIL"
                vulnerabilities.append(
                    f"Instrument maturity {target_inst.maturity_months_remaining}m exceeds horizon "
                    f"{mandate.investment_horizon_months}m."
                )
            elif target_inst.maturity_months_remaining > mandate_context.remaining_horizon_months + _EPS:
                horizon_status = "WARN"
                vulnerabilities.append(
                    f"Instrument maturity {target_inst.maturity_months_remaining}m exceeds remaining horizon "
                    f"{mandate_context.remaining_horizon_months:.1f}m."
                )
        checks["HORIZON_ALIGNMENT"] = horizon_status

        # 3. DRAWDOWN_HEADROOM
        dd_status: Literal["PASS", "WARN", "FAIL"] = "PASS"
        worst_stress = max(counterfactual.stress_drawdown_100bps_rate, counterfactual.stress_drawdown_150bps_spread)
        in_defense = counterfactual.pre_drawdown >= 0.85 * mandate.max_drawdown_tolerance - _EPS
        if worst_stress > mandate.max_stress_loss_tolerance + _EPS and not (
            proposal.action == "SELL"
            and counterfactual.post_duration <= counterfactual.pre_duration + _EPS
            and counterfactual.post_liquidity_ratio >= counterfactual.pre_liquidity_ratio - _EPS
        ):
            dd_status = "FAIL"
            vulnerabilities.append(
                f"1-step stress loss {worst_stress:.4f} exceeds tolerance {mandate.max_stress_loss_tolerance:.4f}."
            )
        elif in_defense and proposal.action == "BUY":
            dd_status = "FAIL"
            vulnerabilities.append("Client in DRAWDOWN_DEFENSE headroom zone; risk-increasing BUY is unsuitable.")
        elif in_defense:
            dd_status = "WARN"
            vulnerabilities.append("Client drawdown remains near tolerance defense threshold.")
        checks["DRAWDOWN_HEADROOM"] = dd_status

        # 4. LIQUIDITY_STRESS
        liq_status: Literal["PASS", "WARN", "FAIL"] = "PASS"
        if counterfactual.post_liquidity_ratio + _EPS < mandate.min_liquidity_ratio and not (
            proposal.action == "SELL"
            and counterfactual.post_liquidity_ratio >= counterfactual.pre_liquidity_ratio - _EPS
        ):
            liq_status = "FAIL"
            vulnerabilities.append(
                f"Post-trade liquidity {counterfactual.post_liquidity_ratio:.4f} falls below "
                f"{mandate.min_liquidity_ratio:.4f}."
            )
        elif market_assessment.regime == "CREDIT_LIQUIDITY_STRESS" and target_quote is not None:
            if target_quote.liquidity_factor < 0.65 and proposal.action == "BUY":
                liq_status = "WARN"
                vulnerabilities.append("Low secondary-market liquidity factor during stress regime.")
        checks["LIQUIDITY_STRESS"] = liq_status

        # 5. DURATION_RISK
        dur_status: Literal["PASS", "WARN", "FAIL"] = "PASS"
        if counterfactual.post_duration > mandate.max_duration + _EPS and not (
            proposal.action == "SELL" and counterfactual.post_duration <= counterfactual.pre_duration + _EPS
        ):
            dur_status = "FAIL"
            vulnerabilities.append(
                f"Post-trade duration {counterfactual.post_duration:.4f} exceeds cap {mandate.max_duration:.4f}."
            )
        elif counterfactual.post_duration > mandate_context.effective_max_duration + _EPS and proposal.action == "BUY":
            dur_status = "WARN"
            vulnerabilities.append(
                f"Post-trade duration {counterfactual.post_duration:.4f} exceeds horizon-adjusted duration "
                f"{mandate_context.effective_max_duration:.4f}."
            )
        checks["DURATION_RISK"] = dur_status

        if "FAIL" in checks.values():
            recommendation: Literal["SUITABLE", "CONCERNS_IDENTIFIED", "UNSUITABLE"] = "UNSUITABLE"
        elif "WARN" in checks.values():
            recommendation = "CONCERNS_IDENTIFIED"
        else:
            recommendation = "SUITABLE"

        ev_ids = list(
            dict.fromkeys([proposal.market_snapshot_id, *proposal.evidence_ids, *market_assessment.evidence_ids])
        )
        return SuitabilityReport(
            suitability_report_id=uuid4(),
            proposal_id=proposal.proposal_id,
            client_id=portfolio.client_id,
            sim_session=mandate_context.sim_session,
            checks=checks,
            vulnerabilities=vulnerabilities,
            recommendation=recommendation,
            evidence_ids=ev_ids,
        )


__all__ = ["ALLOWED_TOOLS", "RiskSuitabilityAnalyst"]
