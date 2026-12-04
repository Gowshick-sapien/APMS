"""Deterministic pricing, yield curve, ACT/365F accrual, and corporate-action processor (Deliverable D2.1)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from scipy.optimize import brentq  # type: ignore[import-untyped]

from apms.financial.schemas import AssetClass, Instrument, LiquidityTier, RegimeType

DEFAULT_RECOVERY_RATE = 0.45
BPS_TO_DECIMAL = 1e-4
SLIPPAGE_DIVISOR = 20_000.0
FEE_DIVISOR = 10_000.0
TIER_3_STRESS_LIQ_MULT = 1.40

REGIME_LIQUIDITY_MULTIPLIERS: dict[RegimeType, float] = {
    "NORMAL": 1.0,
    "BULLISH": 0.9,
    "HIGH_INFLATION_RATE_HIKE": 1.45,
    "CREDIT_LIQUIDITY_STRESS": 2.1,
    "RECOVERY": 1.25,
}


@dataclass(frozen=True)
class BondValuationResult:
    """Deterministic DCF or money-market valuation snapshot for one fixed-income instrument."""

    dirty_price: float
    clean_price: float
    accrued_interest: float
    coupon_cash_paid: float
    modified_duration: float
    convexity: float
    yield_to_maturity: float


@dataclass(frozen=True)
class ExecutionQuoteBreakdown:
    """Slippage-adjusted execution fill price, fee, and signed cash delta."""

    action: Literal["BUY", "SELL"]
    quantity: float
    ref_dirty_price: float
    effective_spread_bps: float
    fill_price: float
    gross_notional: float
    slippage_cost: float
    fee: float
    cash_delta: float


@dataclass(frozen=True)
class CorporateActionSettlement:
    """Cash, position-unit, accrual, and signed PnL impact of a corporate action."""

    action_type: Literal["COUPON", "MATURITY", "DEFAULT_RECOVERY", "NONE"]
    instrument_id: str
    sim_session: int
    units_before: float
    units_after: float
    coupon_cash_per_unit: float
    principal_or_recovery_per_unit: float
    total_cash_credit: float
    realized_pnl: float
    end_accrued_interest: float
    default_recovery_ref_price: float | None = None


def _coerce_date(value: date | str) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(value)


def calendar_days_between(start_date: date | str, end_date: date | str) -> int:
    """Return exact calendar day count between two dates, rejecting backwards intervals."""
    d0 = _coerce_date(start_date)
    d1 = _coerce_date(end_date)
    delta = (d1 - d0).days
    if delta < 0:
        raise ValueError(f"end_date {d1.isoformat()} precedes start_date {d0.isoformat()}.")
    return delta


def year_fraction_act365f(start_date: date | str, end_date: date | str) -> float:
    """Compute ACT/365F year fraction between start_date and end_date."""
    return calendar_days_between(start_date, end_date) / 365.0


def interpolate_yield_curve(
    tau_years: float,
    policy_rate_pct: float,
    yield_2y_pct: float,
    yield_10y_pct: float,
) -> float:
    """Piecewise-linear sovereign yield curve interpolation across 0Y, 2Y, and 10Y nodes."""
    if tau_years <= 0.0:
        return policy_rate_pct
    if tau_years <= 2.0:
        return policy_rate_pct + (tau_years / 2.0) * (yield_2y_pct - policy_rate_pct)
    if tau_years <= 10.0:
        return yield_2y_pct + ((tau_years - 2.0) / 8.0) * (yield_10y_pct - yield_2y_pct)
    return yield_10y_pct


def generate_bond_cashflow_schedule(
    par_value: float,
    coupon_rate: float,
    coupon_sessions: Sequence[int],
    maturity_session: int,
    session_dates: Mapping[int, date | str],
    issue_session: int = 0,
) -> list[tuple[int, float]]:
    """Build deterministic (session, cash_flow_amount) pairs using ACT/365F coupon days."""
    if par_value <= 0.0:
        raise ValueError(f"par_value must be strictly positive, got {par_value}.")
    if coupon_rate < 0.0:
        raise ValueError(f"coupon_rate cannot be negative, got {coupon_rate}.")
    if maturity_session <= issue_session:
        raise ValueError(f"maturity_session ({maturity_session}) must exceed issue_session ({issue_session}).")

    sorted_coupons = sorted(set(coupon_sessions))
    if any(s <= issue_session or s > maturity_session for s in sorted_coupons):
        raise ValueError("All coupon_sessions must fall strictly within (issue_session, maturity_session].")

    if coupon_rate == 0.0 or not sorted_coupons:
        return [(maturity_session, float(par_value))]

    payment_sessions = list(sorted_coupons)
    if payment_sessions[-1] != maturity_session:
        payment_sessions.append(maturity_session)

    schedule: list[tuple[int, float]] = []
    prev_date = session_dates[issue_session]
    for idx, sess in enumerate(payment_sessions):
        cur_date = session_dates[sess]
        coupon_cash = par_value * coupon_rate * year_fraction_act365f(prev_date, cur_date)
        principal = par_value if idx == len(payment_sessions) - 1 else 0.0
        schedule.append((sess, coupon_cash + principal))
        prev_date = cur_date
    return schedule


def compute_accrued_interest(
    par_value: float,
    coupon_rate: float,
    last_coupon_date: date | str,
    current_date: date | str,
    *,
    is_coupon_session: bool = False,
) -> tuple[float, float]:
    """Compute (coupon_cash_paid, end_of_session_accrued_interest) under ACT/365F.

    On scheduled coupon sessions, the full period coupon is paid into cash and
    end-of-session accrued interest resets cleanly to 0.0.
    """
    if par_value <= 0.0:
        raise ValueError(f"par_value must be strictly positive, got {par_value}.")
    if coupon_rate <= 0.0:
        return 0.0, 0.0

    period_coupon = round(par_value * coupon_rate * year_fraction_act365f(last_coupon_date, current_date), 6)
    if is_coupon_session:
        return period_coupon, 0.0
    return 0.0, period_coupon


def solve_bond_ytm_brentq(
    dirty_price: float,
    future_cashflows: Sequence[tuple[float, float]],
) -> float:
    """Solve annualized bond yield-to-maturity via frozen scipy.optimize.brentq contract (F-03).

    Primary bracket is [0.0001, 1.0000] (xtol=1e-10, maxiter=100), widening once to
    [-0.05, 5.00] before raising ValueError.
    """
    if dirty_price <= 0.0 or not future_cashflows:
        return 0.0

    def pv_diff(y: float) -> float:
        base = 1.0 + y
        if base <= 0.0:
            return float("inf")
        return float(sum(cf / (base**tau) for tau, cf in future_cashflows) - dirty_price)

    for lo, hi in ((0.0001, 1.0000), (-0.05, 5.00)):
        f_lo = pv_diff(lo)
        f_hi = pv_diff(hi)
        if f_lo == 0.0:
            return lo
        if f_hi == 0.0:
            return hi
        if f_lo * f_hi < 0.0:
            return float(brentq(pv_diff, lo, hi, xtol=1e-10, maxiter=100))

    raise ValueError(f"Brent YTM solver failed to bracket root for dirty_price={dirty_price}.")


def price_fixed_income_dcf(
    cashflow_schedule: Sequence[tuple[int, float]],
    session: int,
    session_dates: Mapping[int, date | str],
    policy_rate_pct: float,
    yield_2y_pct: float,
    yield_10y_pct: float,
    credit_spread_bps: float = 0.0,
    *,
    accrued_interest: float = 0.0,
    coupon_cash_paid: float = 0.0,
) -> BondValuationResult:
    """Price an active fixed-income bond via ACT/365F discounted cash flows."""
    spread_dec = credit_spread_bps * BPS_TO_DECIMAL
    d_t = session_dates[session]

    future_taus: list[tuple[float, float]] = []
    pv_sum = 0.0
    dur_num = 0.0
    conv_num = 0.0

    for cf_sess, cf in cashflow_schedule:
        if cf_sess <= session:
            continue
        tau = year_fraction_act365f(d_t, session_dates[cf_sess])
        discount_yield = interpolate_yield_curve(tau, policy_rate_pct, yield_2y_pct, yield_10y_pct) + spread_dec
        base = 1.0 + discount_yield
        if base <= 0.0:
            raise ValueError(f"Invalid total yield {discount_yield} produces non-positive discount base.")
        pv = cf / (base**tau)
        pv_sum += pv
        dur_num += (tau / base) * pv
        conv_num += (tau * (tau + 1.0) / (base**2)) * pv
        future_taus.append((tau, cf))

    if pv_sum <= 0.0 or not future_taus:
        return BondValuationResult(
            dirty_price=0.0,
            clean_price=0.0,
            accrued_interest=0.0,
            coupon_cash_paid=coupon_cash_paid,
            modified_duration=0.0,
            convexity=0.0,
            yield_to_maturity=0.0,
        )

    dirty_rounded = round(pv_sum, 6)
    ai_rounded = round(accrued_interest, 6)
    clean_rounded = round(dirty_rounded - ai_rounded, 6)
    mod_dur = round(dur_num / pv_sum, 6)
    conv = round(conv_num / pv_sum, 6)
    ytm = round(solve_bond_ytm_brentq(pv_sum, future_taus), 8)

    return BondValuationResult(
        dirty_price=dirty_rounded,
        clean_price=clean_rounded,
        accrued_interest=ai_rounded,
        coupon_cash_paid=round(coupon_cash_paid, 6),
        modified_duration=mod_dur,
        convexity=conv,
        yield_to_maturity=ytm,
    )


def price_money_market(
    par_value: float,
    maturity_session: int,
    session: int,
    session_dates: Mapping[int, date | str],
    policy_rate_pct: float,
    yield_2y_pct: float,
    yield_10y_pct: float,
    credit_spread_bps: float = 0.0,
) -> BondValuationResult:
    """Price an active money-market instrument via simple short-rate discounting."""
    if session >= maturity_session:
        return BondValuationResult(
            dirty_price=0.0,
            clean_price=0.0,
            accrued_interest=0.0,
            coupon_cash_paid=0.0,
            modified_duration=0.0,
            convexity=0.0,
            yield_to_maturity=0.0,
        )

    tau = year_fraction_act365f(session_dates[session], session_dates[maturity_session])
    spread_dec = credit_spread_bps * BPS_TO_DECIMAL
    ytm = interpolate_yield_curve(tau, policy_rate_pct, yield_2y_pct, yield_10y_pct) + spread_dec
    dirty = round(par_value / (1.0 + ytm * tau), 6)
    mod_dur = round(tau / (1.0 + ytm * tau), 6)
    return BondValuationResult(
        dirty_price=dirty,
        clean_price=dirty,
        accrued_interest=0.0,
        coupon_cash_paid=0.0,
        modified_duration=mod_dur,
        convexity=0.0,
        yield_to_maturity=round(ytm, 8),
    )


def compound_fund_price(prev_price: float, log_return: float) -> float:
    """Evolve a perpetual ETF price via positivity-preserving exponential compounding (F-01)."""
    if prev_price <= 0.0 or not math.isfinite(prev_price):
        raise ValueError(f"prev_price must be finite and strictly positive, got {prev_price}.")
    if not math.isfinite(log_return):
        raise ValueError(f"log_return must be finite, got {log_return}.")
    return round(prev_price * math.exp(log_return), 6)


def compute_effective_spread_bps(
    base_spread_bps: float,
    asset_class: AssetClass,
    liquidity_tier: LiquidityTier,
    regime: RegimeType,
    *,
    regime_liq_mult: float | None = None,
    liquidity_shock_z: float = 0.0,
    event_liq_mult: float = 1.0,
) -> float:
    """Compute regime- and tier-adjusted effective bid-ask spread in bps."""
    if asset_class == "CASH":
        return 0.0
    liq_mult = REGIME_LIQUIDITY_MULTIPLIERS[regime] if regime_liq_mult is None else regime_liq_mult
    tier_stress_mult = (
        TIER_3_STRESS_LIQ_MULT if (liquidity_tier == "TIER_3_LOW" and regime == "CREDIT_LIQUIDITY_STRESS") else 1.0
    )
    eff_spread = (
        base_spread_bps * liq_mult * tier_stress_mult * (1.0 + 0.35 * max(0.0, liquidity_shock_z)) * event_liq_mult
    )
    return round(max(0.0, eff_spread), 4)


def compute_liquidity_factor(
    base_liquidity_haircut: float,
    base_spread_bps: float,
    effective_spread_bps: float,
    asset_class: AssetClass,
    *,
    is_tradable: bool = True,
    defaulted: bool = False,
) -> float:
    """Compute dynamic session liquidity reserve factor h_{i,t} in [0.0, 1.0]."""
    if defaulted or not is_tradable:
        return 0.0
    if asset_class == "CASH":
        return 1.0
    degraded = base_liquidity_haircut - 0.001 * max(0.0, effective_spread_bps - base_spread_bps)
    return round(max(0.05, min(1.0, degraded)), 6)


def compute_execution_quote(
    action: Literal["BUY", "SELL"],
    quantity: float,
    ref_dirty_price: float,
    effective_spread_bps: float,
    transaction_fee_bps: float,
) -> ExecutionQuoteBreakdown:
    """Compute half-spread slippage fill price, explicit fee, and signed cash delta."""
    if quantity <= 0.0:
        raise ValueError(f"Execution quantity must be strictly positive, got {quantity}.")
    if ref_dirty_price <= 0.0:
        raise ValueError(f"ref_dirty_price must be strictly positive, got {ref_dirty_price}.")
    if effective_spread_bps < 0.0 or transaction_fee_bps < 0.0:
        raise ValueError("Spread and fee bps must be non-negative.")

    sign = 1.0 if action == "BUY" else -1.0
    fill_price = ref_dirty_price * (1.0 + sign * effective_spread_bps / SLIPPAGE_DIVISOR)
    gross_notional = quantity * fill_price
    slippage_cost = quantity * abs(fill_price - ref_dirty_price)
    fee = gross_notional * (transaction_fee_bps / FEE_DIVISOR)
    cash_delta = -sign * gross_notional - fee
    return ExecutionQuoteBreakdown(
        action=action,
        quantity=quantity,
        ref_dirty_price=ref_dirty_price,
        effective_spread_bps=effective_spread_bps,
        fill_price=fill_price,
        gross_notional=gross_notional,
        slippage_cost=slippage_cost,
        fee=fee,
        cash_delta=cash_delta,
    )


def compute_total_asset_return(
    dirty_price_now: float,
    dirty_price_prev: float,
    coupon_cash_paid: float = 0.0,
    principal_or_recovery_paid: float = 0.0,
) -> float:
    """Evaluate the universal total-return identity across ordinary days and corporate actions."""
    if dirty_price_prev <= 0.0:
        return 0.0
    return (dirty_price_now - dirty_price_prev + coupon_cash_paid + principal_or_recovery_paid) / dirty_price_prev


class CorporateActionProcessor:
    """Stateless processor for ACT/365F coupons, bond maturities, and immediate default recovery."""

    @staticmethod
    def process_coupon_payment(
        instrument: Instrument,
        sim_session: int,
        units_held: float,
        last_coupon_date: date | str,
        current_date: date | str,
    ) -> CorporateActionSettlement:
        """Compute scheduled period coupon credit and reset end-of-session accrued interest to 0.0."""
        if units_held < 0.0:
            raise ValueError(f"units_held cannot be negative, got {units_held}.")
        if instrument.defaulted:
            raise ValueError(f"Defaulted instrument {instrument.instrument_id} cannot distribute coupons.")
        if instrument.maturity_session is not None and sim_session > instrument.maturity_session:
            raise ValueError(
                f"Instrument {instrument.instrument_id} exceeded maturity session {instrument.maturity_session}."
            )
        if sim_session not in instrument.coupon_sessions:
            raise ValueError(f"Session {sim_session} is not a scheduled coupon session for {instrument.instrument_id}.")

        coupon_per_unit, end_ai = compute_accrued_interest(
            instrument.par_value,
            instrument.coupon_rate,
            last_coupon_date,
            current_date,
            is_coupon_session=True,
        )
        return CorporateActionSettlement(
            action_type="COUPON",
            instrument_id=instrument.instrument_id,
            sim_session=sim_session,
            units_before=units_held,
            units_after=units_held,
            coupon_cash_per_unit=coupon_per_unit,
            principal_or_recovery_per_unit=0.0,
            total_cash_credit=units_held * coupon_per_unit,
            realized_pnl=0.0,
            end_accrued_interest=end_ai,
        )

    @staticmethod
    def process_maturity_settlement(
        instrument: Instrument,
        sim_session: int,
        units_held: float,
        cost_basis_dirty_price: float,
        last_coupon_date: date | str | None = None,
        current_date: date | str | None = None,
    ) -> CorporateActionSettlement:
        """Settle maturing principal plus any final scheduled coupon into cash and zero holdings."""
        if units_held < 0.0:
            raise ValueError(f"units_held cannot be negative, got {units_held}.")
        if instrument.maturity_session is None or sim_session != instrument.maturity_session:
            raise ValueError(
                f"Session {sim_session} does not match maturity_session {instrument.maturity_session} "
                f"for {instrument.instrument_id}."
            )
        if instrument.defaulted:
            raise ValueError(f"Defaulted instrument {instrument.instrument_id} cannot settle at maturity.")

        coupon_per_unit = 0.0
        if sim_session in instrument.coupon_sessions and instrument.coupon_rate > 0.0:
            if last_coupon_date is None or current_date is None:
                raise ValueError("last_coupon_date and current_date are required when final coupon falls on maturity.")
            coupon_per_unit, _ = compute_accrued_interest(
                instrument.par_value,
                instrument.coupon_rate,
                last_coupon_date,
                current_date,
                is_coupon_session=True,
            )

        principal_per_unit = float(instrument.par_value)
        total_credit = units_held * (coupon_per_unit + principal_per_unit)
        realized_pnl = units_held * (principal_per_unit - cost_basis_dirty_price)
        return CorporateActionSettlement(
            action_type="MATURITY",
            instrument_id=instrument.instrument_id,
            sim_session=sim_session,
            units_before=units_held,
            units_after=0.0,
            coupon_cash_per_unit=coupon_per_unit,
            principal_or_recovery_per_unit=principal_per_unit,
            total_cash_credit=total_credit,
            realized_pnl=realized_pnl,
            end_accrued_interest=0.0,
        )

    @staticmethod
    def process_default_settlement(
        instrument: Instrument,
        sim_session: int,
        units_held: float,
        cost_basis_dirty_price: float,
        *,
        recovery_rate: float = DEFAULT_RECOVERY_RATE,
        credit_tier_override: int | None = None,
    ) -> CorporateActionSettlement:
        """Settle immediate issuer default recovery cash (0.45 * Par) and zero position units (F-10)."""
        if units_held < 0.0:
            raise ValueError(f"units_held cannot be negative, got {units_held}.")
        if not 0.0 <= recovery_rate <= 1.0:
            raise ValueError(f"recovery_rate must lie in [0.0, 1.0], got {recovery_rate}.")

        effective_tier = credit_tier_override if credit_tier_override is not None else instrument.credit_tier
        if effective_tier != 10 and not instrument.defaulted:
            raise ValueError(
                f"Default settlement requires credit_tier == 10 or defaulted=True on {instrument.instrument_id}."
            )

        recovery_per_unit = round(recovery_rate * instrument.par_value, 6)
        total_credit = units_held * recovery_per_unit
        realized_pnl = units_held * (recovery_per_unit - cost_basis_dirty_price)
        return CorporateActionSettlement(
            action_type="DEFAULT_RECOVERY",
            instrument_id=instrument.instrument_id,
            sim_session=sim_session,
            units_before=units_held,
            units_after=0.0,
            coupon_cash_per_unit=0.0,
            principal_or_recovery_per_unit=recovery_per_unit,
            total_cash_credit=total_credit,
            realized_pnl=realized_pnl,
            end_accrued_interest=0.0,
            default_recovery_ref_price=recovery_per_unit,
        )


__all__ = [
    "BPS_TO_DECIMAL",
    "BondValuationResult",
    "CorporateActionProcessor",
    "CorporateActionSettlement",
    "DEFAULT_RECOVERY_RATE",
    "ExecutionQuoteBreakdown",
    "FEE_DIVISOR",
    "REGIME_LIQUIDITY_MULTIPLIERS",
    "SLIPPAGE_DIVISOR",
    "TIER_3_STRESS_LIQ_MULT",
    "calendar_days_between",
    "compound_fund_price",
    "compute_accrued_interest",
    "compute_effective_spread_bps",
    "compute_execution_quote",
    "compute_liquidity_factor",
    "compute_total_asset_return",
    "generate_bond_cashflow_schedule",
    "interpolate_yield_curve",
    "price_fixed_income_dcf",
    "price_money_market",
    "solve_bond_ytm_brentq",
    "year_fraction_act365f",
]
