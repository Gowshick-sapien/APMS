"""Accounting conservation assertions and ledger mutation helpers (Deliverable D2.2)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Literal

from apms.financial.pricing import CorporateActionSettlement, ExecutionQuoteBreakdown
from apms.financial.schemas import (
    OPERATING_CASH_INSTRUMENT_ID,
    PortfolioState,
)

ACCOUNTING_NAV_TOLERANCE = 1e-6
RETURN_RECONCILIATION_TOLERANCE = 1e-5
_QTY_DUST_TOLERANCE = 1e-9


class AccountingConservationError(ValueError):
    """Raised when cash, position non-negativity, or NAV conservation invariants fail."""


def compute_holdings_market_value(
    holdings: Mapping[str, float],
    dirty_prices: Mapping[str, float],
) -> float:
    """Compute mark-to-market dirty value across all non-cash holdings."""
    total = 0.0
    for iid, qty in holdings.items():
        if iid == OPERATING_CASH_INSTRUMENT_ID:
            raise AccountingConservationError(f"{OPERATING_CASH_INSTRUMENT_ID} must never appear inside holdings.")
        if not math.isfinite(qty) or qty < 0.0:
            raise AccountingConservationError(f"Invalid holding quantity for {iid}: {qty}.")
        if qty == 0.0:
            continue
        if iid not in dirty_prices:
            raise AccountingConservationError(f"Missing dirty price for active holding {iid}.")
        price = dirty_prices[iid]
        if not math.isfinite(price) or price < 0.0:
            raise AccountingConservationError(f"Invalid dirty price for {iid}: {price}.")
        total += qty * price
    return total


def assert_nav_conservation(
    nav: float,
    cash_balance: float,
    holdings: Mapping[str, float],
    dirty_prices: Mapping[str, float],
    *,
    tolerance: float = ACCOUNTING_NAV_TOLERANCE,
) -> float:
    """Assert Cash >= 0, Q >= 0, and |NAV - (Cash + Sum(Q * P_dirty))| < tolerance."""
    if not math.isfinite(cash_balance) or cash_balance < 0.0:
        raise AccountingConservationError(f"Negative or non-finite cash_balance: {cash_balance}.")
    if not math.isfinite(nav) or nav <= 0.0:
        raise AccountingConservationError(f"Non-positive or non-finite NAV: {nav}.")

    expected_nav = cash_balance + compute_holdings_market_value(holdings, dirty_prices)
    drift = abs(nav - expected_nav)
    if drift >= tolerance:
        raise AccountingConservationError(
            f"NAV conservation violated: nav={nav:.8f}, expected={expected_nav:.8f}, drift={drift:.3e}."
        )
    return expected_nav


def assert_portfolio_conservation(
    portfolio: PortfolioState,
    dirty_prices: Mapping[str, float],
    *,
    tolerance: float = ACCOUNTING_NAV_TOLERANCE,
) -> float:
    """Assert accounting conservation invariants on an immutable PortfolioState snapshot."""
    if portfolio.peak_nav + tolerance < portfolio.nav:
        raise AccountingConservationError(f"peak_nav ({portfolio.peak_nav}) cannot trail nav ({portfolio.nav}).")
    return assert_nav_conservation(
        portfolio.nav,
        portfolio.cash_balance,
        portfolio.holdings,
        dirty_prices,
        tolerance=tolerance,
    )


def assert_universal_return_reconciliation(
    nav_before: float,
    holdings_before: Mapping[str, float],
    dirty_prices_before: Mapping[str, float],
    dirty_prices_now: Mapping[str, float],
    coupon_cash_paid: Mapping[str, float],
    principal_or_recovery_paid: Mapping[str, float],
    nav_after_actions: float,
    *,
    tolerance: float = RETURN_RECONCILIATION_TOLERANCE,
) -> float:
    """Verify NAV transition matches universal CashFlowPaid identity before trades."""
    total_pnl = 0.0
    for iid, qty in holdings_before.items():
        if qty <= 0.0:
            continue
        if iid not in dirty_prices_before or iid not in dirty_prices_now:
            raise AccountingConservationError(f"Missing price pair for return reconciliation on {iid}.")
        d_prev = dirty_prices_before[iid]
        d_now = dirty_prices_now[iid]
        cf = coupon_cash_paid.get(iid, 0.0) + principal_or_recovery_paid.get(iid, 0.0)
        total_pnl += qty * (d_now - d_prev + cf)

    expected_nav = nav_before + total_pnl
    err = abs(nav_after_actions - expected_nav)
    if err >= tolerance:
        raise AccountingConservationError(
            f"Universal return reconciliation drift: actual={nav_after_actions:.8f}, "
            f"expected={expected_nav:.8f}, err={err:.3e}."
        )
    return total_pnl


def _compute_accrued_breakdown(
    holdings: Mapping[str, float],
    accrued_interests: Mapping[str, float] | None,
) -> float:
    if not accrued_interests:
        return 0.0
    return sum(max(0.0, accrued_interests.get(iid, 0.0)) * qty for iid, qty in holdings.items() if qty > 0.0)


def apply_trade_to_ledger(
    state: PortfolioState,
    action: Literal["BUY", "SELL"],
    instrument_id: str,
    quantity: float,
    quote_breakdown: ExecutionQuoteBreakdown,
    dirty_prices: Mapping[str, float],
    *,
    accrued_interests: Mapping[str, float] | None = None,
    next_version: int | None = None,
    sim_session: int | None = None,
) -> tuple[PortfolioState, float]:
    """Apply an authorized BUY/SELL execution to a PortfolioState with conservation checks.

    Returns (updated_state, signed_realized_pnl).
    """
    if instrument_id == OPERATING_CASH_INSTRUMENT_ID:
        raise AccountingConservationError(f"Cannot directly execute trades on {OPERATING_CASH_INSTRUMENT_ID}.")
    if quantity <= 0.0 or not math.isfinite(quantity):
        raise AccountingConservationError(f"Trade quantity must be positive and finite, got {quantity}.")

    cash_after = state.cash_balance + quote_breakdown.cash_delta
    if cash_after < 0.0:
        raise AccountingConservationError(
            f"Insufficient operating cash for {action} {quantity} {instrument_id}: cash_after={cash_after:.6f} < 0."
        )

    new_holdings = {k: v for k, v in state.holdings.items() if v > 0.0}
    new_cost_basis = dict(state.cost_basis)
    prev_qty = new_holdings.get(instrument_id, 0.0)

    if action == "BUY":
        new_qty = prev_qty + quantity
        prev_basis = new_cost_basis.get(instrument_id, quote_breakdown.fill_price)
        weighted_basis = ((prev_qty * prev_basis) + (quantity * quote_breakdown.fill_price)) / new_qty
        new_holdings[instrument_id] = new_qty
        new_cost_basis[instrument_id] = weighted_basis
        realized_pnl = 0.0
    else:
        if quantity > prev_qty + _QTY_DUST_TOLERANCE:
            raise AccountingConservationError(
                f"Cannot SELL {quantity} units of {instrument_id}; held quantity is {prev_qty}."
            )
        remaining = prev_qty - quantity
        cost_basis_price = new_cost_basis.get(instrument_id, quote_breakdown.ref_dirty_price)
        net_settlement_per_unit = quote_breakdown.fill_price - (quote_breakdown.fee / quantity)
        realized_pnl = quantity * (net_settlement_per_unit - cost_basis_price)
        if remaining <= _QTY_DUST_TOLERANCE:
            new_holdings.pop(instrument_id, None)
            new_cost_basis.pop(instrument_id, None)
        else:
            new_holdings[instrument_id] = remaining

    effective_prices = dict(dirty_prices)
    effective_prices.setdefault(instrument_id, quote_breakdown.ref_dirty_price)
    new_nav = cash_after + compute_holdings_market_value(new_holdings, effective_prices)
    assert_nav_conservation(new_nav, cash_after, new_holdings, effective_prices)

    ai_breakdown = (
        _compute_accrued_breakdown(new_holdings, accrued_interests)
        if accrued_interests is not None
        else state.accrued_interest_breakdown
    )

    updated = PortfolioState(
        client_id=state.client_id,
        portfolio_version=state.portfolio_version + 1 if next_version is None else next_version,
        sim_session=state.sim_session if sim_session is None else sim_session,
        cash_balance=cash_after,
        accrued_interest_breakdown=ai_breakdown,
        holdings=new_holdings,
        cost_basis=new_cost_basis,
        nav=new_nav,
        peak_nav=max(state.peak_nav, new_nav),
    )
    return updated, realized_pnl


def apply_corporate_action_to_ledger(
    state: PortfolioState,
    settlement: CorporateActionSettlement,
    dirty_prices: Mapping[str, float],
    *,
    accrued_interests: Mapping[str, float] | None = None,
) -> PortfolioState:
    """Apply a coupon, maturity, or default corporate action settlement to PortfolioState."""
    cash_after = state.cash_balance + settlement.total_cash_credit
    if cash_after < 0.0:
        raise AccountingConservationError(f"Negative cash balance after corporate action: {cash_after:.6f}.")

    new_holdings = {k: v for k, v in state.holdings.items() if v > 0.0}
    new_cost_basis = dict(state.cost_basis)

    if settlement.action_type in {"MATURITY", "DEFAULT_RECOVERY"} or settlement.units_after <= _QTY_DUST_TOLERANCE:
        if settlement.units_after <= _QTY_DUST_TOLERANCE:
            new_holdings.pop(settlement.instrument_id, None)
            new_cost_basis.pop(settlement.instrument_id, None)
        else:
            new_holdings[settlement.instrument_id] = settlement.units_after

    new_nav = cash_after + compute_holdings_market_value(new_holdings, dirty_prices)
    assert_nav_conservation(new_nav, cash_after, new_holdings, dirty_prices)

    ai_breakdown = (
        _compute_accrued_breakdown(new_holdings, accrued_interests)
        if accrued_interests is not None
        else state.accrued_interest_breakdown
    )

    return PortfolioState(
        client_id=state.client_id,
        portfolio_version=state.portfolio_version,
        sim_session=settlement.sim_session,
        cash_balance=cash_after,
        accrued_interest_breakdown=ai_breakdown,
        holdings=new_holdings,
        cost_basis=new_cost_basis,
        nav=new_nav,
        peak_nav=max(state.peak_nav, new_nav),
    )


__all__ = [
    "ACCOUNTING_NAV_TOLERANCE",
    "AccountingConservationError",
    "RETURN_RECONCILIATION_TOLERANCE",
    "apply_corporate_action_to_ledger",
    "apply_trade_to_ledger",
    "assert_nav_conservation",
    "assert_portfolio_conservation",
    "assert_universal_return_reconciliation",
    "compute_holdings_market_value",
]
