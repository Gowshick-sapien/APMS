"""Pure, side-effect-free Counterfactual Portfolio Evaluator (Deliverable D2.5)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from apms.financial.portfolio import PortfolioValuationMetrics, PortfolioValuator
from apms.financial.pricing import compute_execution_quote
from apms.financial.risk import compute_portfolio_stress_losses
from apms.financial.schemas import (
    OPERATING_CASH_INSTRUMENT_ID,
    Instrument,
    InstrumentQuote,
    PortfolioState,
)
from apms.governance.policies import is_issuer_cap_applicable, is_sector_cap_applicable
from apms.governance.schemas import CounterfactualResult


def _compute_metrics_allowing_negative_cash(
    client_id: str,
    cash_balance: float,
    peak_nav: float,
    holdings: Mapping[str, float],
    instruments: Mapping[str, Instrument],
    quotes: Mapping[str, InstrumentQuote],
) -> PortfolioValuationMetrics:
    """Fallback metric calculator when a hypothetical BUY causes negative post_cash (POL-007).

    Shares identical valuation rules with PortfolioValuator while bypassing PortfolioState's
    cash >= 0 schema validator so Governance can evaluate all 12 rules cleanly.
    """
    if cash_balance >= 0.0:
        tmp_state = PortfolioState(
            client_id=client_id,
            portfolio_version=1,
            sim_session=0,
            cash_balance=cash_balance,
            accrued_interest_breakdown=0.0,
            holdings={k: v for k, v in holdings.items() if v > 0.0},
            cost_basis={k: quotes[k].dirty_price for k, v in holdings.items() if v > 0.0},
            nav=max(1e-6, cash_balance + sum(v * quotes[k].dirty_price for k, v in holdings.items() if v > 0.0)),
            peak_nav=max(
                peak_nav,
                cash_balance + sum(v * quotes[k].dirty_price for k, v in holdings.items() if v > 0.0),
            ),
        )
        return PortfolioValuator.valuate_single(tmp_state, instruments, quotes)

    holdings_val = sum(qty * quotes[iid].dirty_price for iid, qty in holdings.items() if qty > 0.0)
    raw_nav = cash_balance + holdings_val
    nav = max(1e-6, raw_nav)
    eff_peak = max(peak_nav, nav)

    class_weights: dict[str, float] = {}
    if cash_balance != 0.0:
        class_weights["CASH"] = cash_balance / nav
    issuer_weights: dict[str, float] = {}
    sector_weights: dict[str, float] = {}
    instrument_weights: dict[str, float] = {}
    liq_num = cash_balance
    duration = 0.0
    hhi = 0.0
    ai_total = 0.0

    for iid, qty in holdings.items():
        if qty <= 0.0:
            continue
        inst = instruments[iid]
        q = quotes[iid]
        val = qty * q.dirty_price
        w = val / nav
        instrument_weights[iid] = w
        class_weights[inst.asset_class] = class_weights.get(inst.asset_class, 0.0) + w
        if is_issuer_cap_applicable(inst):
            issuer_weights[inst.issuer_id] = issuer_weights.get(inst.issuer_id, 0.0) + w
        if is_sector_cap_applicable(inst):
            sector_weights[inst.sector] = sector_weights.get(inst.sector, 0.0) + w
        liq_fac = 1.0 if inst.asset_class == "CASH" else q.liquidity_factor
        liq_num += val * liq_fac
        duration += w * q.modified_duration
        ai_total += qty * q.accrued_interest
        if inst.asset_class != "CASH":
            hhi += w * w

    return PortfolioValuationMetrics(
        client_id=client_id,
        nav=nav,
        peak_nav=eff_peak,
        cash_balance=cash_balance,
        holdings_value=holdings_val,
        accrued_interest_breakdown=ai_total,
        rolling_drawdown=min(1.0, max(0.0, 1.0 - (nav / eff_peak))),
        liquidity_ratio=min(1.0, max(0.0, liq_num / nav)),
        duration=max(0.0, duration),
        hhi=min(1.0, max(0.0, hhi)),
        asset_class_weights=class_weights,
        issuer_weights=issuer_weights,
        sector_weights=sector_weights,
        instrument_weights=instrument_weights,
    )


class CounterfactualEvaluator:
    """Side-effect-free pre/post portfolio counterfactual engine for PCAP and Governance."""

    @staticmethod
    def evaluate(
        portfolio: PortfolioState,
        action: Literal["BUY", "SELL"],
        instrument_id: str,
        quantity: float,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
        *,
        market_snapshot_id: str | None = None,
        rate_shock_bps: int = 100,
        spread_shock_bps: int = 150,
    ) -> CounterfactualResult:
        """Simulate trade impact on a deep copy of PortfolioState and return 25-field CounterfactualResult."""
        if instrument_id == OPERATING_CASH_INSTRUMENT_ID:
            raise ValueError(f"Cannot execute counterfactual trade directly on {OPERATING_CASH_INSTRUMENT_ID}.")
        if instrument_id not in instruments:
            raise KeyError(f"Unknown instrument_id={instrument_id}")
        if instrument_id not in quotes:
            raise KeyError(f"Missing quote for instrument_id={instrument_id}")

        isolated = portfolio.model_copy(deep=True)
        pre_metrics = PortfolioValuator.valuate_single(isolated, instruments, quotes)

        inst = instruments[instrument_id]
        quote = quotes[instrument_id]
        snap_id = quote.snapshot_id if market_snapshot_id is None else market_snapshot_id

        if quote.dirty_price > 0.0 and quantity > 0.0:
            q_brk = compute_execution_quote(
                action=action,
                quantity=quantity,
                ref_dirty_price=quote.dirty_price,
                effective_spread_bps=quote.effective_spread_bps,
                transaction_fee_bps=inst.transaction_fee_bps,
            )
            fee_and_slippage = q_brk.fee + q_brk.slippage_cost
            spread_cost_bps = quote.effective_spread_bps / 2.0
            cash_delta = q_brk.cash_delta
        else:
            fee_and_slippage = 0.0
            spread_cost_bps = 0.0
            cash_delta = 0.0

        post_cash = isolated.cash_balance + cash_delta
        post_holdings = {k: v for k, v in isolated.holdings.items() if v > 0.0}
        if action == "BUY":
            post_holdings[instrument_id] = post_holdings.get(instrument_id, 0.0) + max(0.0, quantity)
        else:
            remaining = post_holdings.get(instrument_id, 0.0) - max(0.0, quantity)
            if remaining <= 1e-9:
                post_holdings.pop(instrument_id, None)
            else:
                post_holdings[instrument_id] = remaining

        post_metrics = _compute_metrics_allowing_negative_cash(
            client_id=isolated.client_id,
            cash_balance=post_cash,
            peak_nav=isolated.peak_nav,
            holdings=post_holdings,
            instruments=instruments,
            quotes=quotes,
        )

        stress_rate, stress_spread = compute_portfolio_stress_losses(
            post_metrics.instrument_weights,
            instruments,
            quotes,
            rate_shock_bps=rate_shock_bps,
            spread_shock_bps=spread_shock_bps,
        )
        worst_stress = max(stress_rate, stress_spread)
        stressed_nav = post_metrics.nav * (1.0 - worst_stress)
        eff_peak = max(isolated.peak_nav, post_metrics.nav)
        post_stressed_dd = min(1.0, max(post_metrics.rolling_drawdown, 1.0 - (stressed_nav / eff_peak)))

        weighted_yield = sum(
            w * quotes[iid].yield_to_maturity for iid, w in post_metrics.instrument_weights.items() if iid in quotes
        )
        cost_drag = fee_and_slippage / post_metrics.nav
        est_net_yield = weighted_yield - cost_drag

        return CounterfactualResult(
            client_id=isolated.client_id,
            portfolio_version=isolated.portfolio_version,
            market_snapshot_id=snap_id,
            pre_nav=pre_metrics.nav,
            post_nav=post_metrics.nav,
            pre_cash=pre_metrics.cash_balance,
            post_cash=post_cash,
            estimated_fee_and_slippage=fee_and_slippage,
            estimated_spread_cost_bps=spread_cost_bps,
            estimated_net_yield=est_net_yield,
            pre_liquidity_ratio=pre_metrics.liquidity_ratio,
            post_liquidity_ratio=post_metrics.liquidity_ratio,
            pre_duration=pre_metrics.duration,
            post_duration=post_metrics.duration,
            pre_hhi=pre_metrics.hhi,
            post_hhi=min(1.0, max(0.0, post_metrics.hhi)),
            pre_drawdown=pre_metrics.rolling_drawdown,
            post_stressed_drawdown=post_stressed_dd,
            pre_issuer_weights=pre_metrics.issuer_weights,
            pre_sector_weights=pre_metrics.sector_weights,
            post_asset_class_weights=post_metrics.asset_class_weights,
            post_issuer_weights=post_metrics.issuer_weights,
            post_sector_weights=post_metrics.sector_weights,
            stress_drawdown_100bps_rate=stress_rate,
            stress_drawdown_150bps_spread=stress_spread,
        )

    @staticmethod
    def evaluate_static_portfolio(
        portfolio: PortfolioState,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
        *,
        market_snapshot_id: str,
        rate_shock_bps: int = 100,
        spread_shock_bps: int = 150,
    ) -> CounterfactualResult:
        """Compute counterfactual baseline snapshot for an unchanged portfolio (HOLD / Day-0 checks)."""
        isolated = portfolio.model_copy(deep=True)
        metrics = PortfolioValuator.valuate_single(isolated, instruments, quotes)
        stress_rate, stress_spread = compute_portfolio_stress_losses(
            metrics.instrument_weights,
            instruments,
            quotes,
            rate_shock_bps=rate_shock_bps,
            spread_shock_bps=spread_shock_bps,
        )
        worst_stress = max(stress_rate, stress_spread)
        stressed_nav = metrics.nav * (1.0 - worst_stress)
        eff_peak = max(isolated.peak_nav, metrics.nav)
        stressed_dd = min(1.0, max(metrics.rolling_drawdown, 1.0 - (stressed_nav / eff_peak)))
        weighted_yield = sum(
            w * quotes[iid].yield_to_maturity for iid, w in metrics.instrument_weights.items() if iid in quotes
        )

        return CounterfactualResult(
            client_id=isolated.client_id,
            portfolio_version=isolated.portfolio_version,
            market_snapshot_id=market_snapshot_id,
            pre_nav=metrics.nav,
            post_nav=metrics.nav,
            pre_cash=metrics.cash_balance,
            post_cash=metrics.cash_balance,
            estimated_fee_and_slippage=0.0,
            estimated_spread_cost_bps=0.0,
            estimated_net_yield=weighted_yield,
            pre_liquidity_ratio=metrics.liquidity_ratio,
            post_liquidity_ratio=metrics.liquidity_ratio,
            pre_duration=metrics.duration,
            post_duration=metrics.duration,
            pre_hhi=metrics.hhi,
            post_hhi=metrics.hhi,
            pre_drawdown=metrics.rolling_drawdown,
            post_stressed_drawdown=stressed_dd,
            pre_issuer_weights=metrics.issuer_weights,
            pre_sector_weights=metrics.sector_weights,
            post_asset_class_weights=metrics.asset_class_weights,
            post_issuer_weights=metrics.issuer_weights,
            post_sector_weights=metrics.sector_weights,
            stress_drawdown_100bps_rate=stress_rate,
            stress_drawdown_150bps_spread=stress_spread,
        )


__all__ = ["CounterfactualEvaluator"]
