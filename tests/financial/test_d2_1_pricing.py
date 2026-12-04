"""Unit and financial verification tests for Deliverable D2.1 pricing and corporate actions."""

from __future__ import annotations

import ast
import math
from datetime import date, timedelta
from pathlib import Path

import pytest

from apms.financial.pricing import (
    CorporateActionProcessor,
    compound_fund_price,
    compute_accrued_interest,
    compute_effective_spread_bps,
    compute_execution_quote,
    compute_liquidity_factor,
    compute_total_asset_return,
    generate_bond_cashflow_schedule,
    interpolate_yield_curve,
    price_fixed_income_dcf,
    price_money_market,
    solve_bond_ytm_brentq,
    year_fraction_act365f,
)
from apms.financial.schemas import Instrument


def _build_session_dates(num_sessions: int = 250) -> dict[int, str]:
    """Generate a monotonic weekday calendar without external dataset dependencies."""
    cur = date(2025, 1, 1)
    dates: dict[int, str] = {}
    idx = 0
    while idx <= num_sessions:
        if cur.weekday() < 5:
            dates[idx] = cur.isoformat()
            idx += 1
        cur += timedelta(days=1)
    return dates


def _sample_corp_bond(
    *,
    maturity_session: int = 240,
    coupon_rate: float = 0.08,
    coupon_sessions: list[int] | None = None,
    defaulted: bool = False,
) -> Instrument:
    return Instrument(
        instrument_id="INS-CORP-99",
        name="Synthetic Test Corp Bond",
        asset_class="CORP_BOND",
        issuer_id="ISS-CORP-TEST",
        sector="FINANCE",
        par_value=1000.0,
        credit_rating="D" if defaulted else "BBB",
        credit_tier=10 if defaulted else 4,
        maturity_session=maturity_session,
        maturity_months_remaining=12.0,
        coupon_rate=coupon_rate,
        coupon_frequency=2,
        coupon_sessions=[125, 240] if coupon_sessions is None else coupon_sessions,
        modified_duration=0.9,
        convexity=1.5,
        liquidity_tier="TIER_3_LOW",
        base_liquidity_haircut=0.80,
        base_spread_bps=40.0,
        transaction_fee_bps=5.0,
        min_lot_size=1.0,
        is_tradable=not defaulted,
        defaulted=defaulted,
    )


def test_yield_curve_interpolation_and_act365f() -> None:
    assert interpolate_yield_curve(0.0, 0.06, 0.065, 0.073) == pytest.approx(0.06)
    assert interpolate_yield_curve(1.0, 0.06, 0.065, 0.073) == pytest.approx(0.0625)
    assert interpolate_yield_curve(2.0, 0.06, 0.065, 0.073) == pytest.approx(0.065)
    assert interpolate_yield_curve(6.0, 0.06, 0.065, 0.073) == pytest.approx(0.069)
    assert interpolate_yield_curve(15.0, 0.06, 0.065, 0.073) == pytest.approx(0.073)

    assert year_fraction_act365f("2025-01-01", "2026-01-01") == pytest.approx(1.0)
    with pytest.raises(ValueError, match="precedes start_date"):
        year_fraction_act365f("2025-02-01", "2025-01-01")


def test_dcf_clean_dirty_accrual_and_rate_shock_sensitivity() -> None:
    dates = _build_session_dates(250)
    bond = _sample_corp_bond()
    schedule = generate_bond_cashflow_schedule(
        par_value=bond.par_value,
        coupon_rate=bond.coupon_rate,
        coupon_sessions=bond.coupon_sessions,
        maturity_session=bond.maturity_session or 240,
        session_dates=dates,
    )

    # Non-coupon session 40: clean + AI == dirty parity
    cp_0, ai_40 = compute_accrued_interest(
        bond.par_value,
        bond.coupon_rate,
        dates[0],
        dates[40],
        is_coupon_session=False,
    )
    assert cp_0 == 0.0
    assert ai_40 > 0.0

    val_base = price_fixed_income_dcf(
        schedule,
        40,
        dates,
        policy_rate_pct=0.0625,
        yield_2y_pct=0.0660,
        yield_10y_pct=0.0715,
        credit_spread_bps=120.0,
        accrued_interest=ai_40,
    )
    assert val_base.dirty_price > 0.0
    assert val_base.dirty_price == pytest.approx(val_base.clean_price + val_base.accrued_interest, abs=1e-6)
    assert val_base.modified_duration > 0.0
    assert val_base.convexity > 0.0

    # +100 bps parallel shock aligns with analytical modified duration and convexity.
    val_shock = price_fixed_income_dcf(
        schedule,
        40,
        dates,
        policy_rate_pct=0.0725,
        yield_2y_pct=0.0760,
        yield_10y_pct=0.0815,
        credit_spread_bps=120.0,
        accrued_interest=ai_40,
    )
    actual_pct_change = (val_shock.dirty_price - val_base.dirty_price) / val_base.dirty_price
    dy = 0.01
    taylor_est = -val_base.modified_duration * dy + 0.5 * val_base.convexity * (dy**2)
    assert actual_pct_change == pytest.approx(taylor_est, abs=5e-4)

    # Coupon session 125 distributes period cash and resets end-of-session AI to 0.0.
    coupon_cash, ai_125 = compute_accrued_interest(
        bond.par_value,
        bond.coupon_rate,
        dates[0],
        dates[125],
        is_coupon_session=True,
    )
    expected_coupon = round(
        1000.0 * 0.08 * ((date.fromisoformat(dates[125]) - date.fromisoformat(dates[0])).days / 365.0), 6
    )
    assert coupon_cash == expected_coupon
    assert ai_125 == 0.0


def test_ytm_brentq_solver_brackets_and_error() -> None:
    # Single cash flow at tau = 1.0 discounted at exactly 8.50%.
    assert solve_bond_ytm_brentq(1000.0 / 1.085, [(1.0, 1000.0)]) == pytest.approx(0.085, abs=1e-9)

    # Secondary widened bracket [-0.05, 5.00] recovers negative yields (-2.0%).
    assert solve_bond_ytm_brentq(1000.0 / 0.98, [(1.0, 1000.0)]) == pytest.approx(-0.02, abs=1e-9)

    # Secondary bracket also recovers extreme high yields (250%).
    assert solve_bond_ytm_brentq(1000.0 / 3.5, [(1.0, 1000.0)]) == pytest.approx(2.50, abs=1e-9)

    # Yield below -5% fails widening cleanly with ValueError.
    with pytest.raises(ValueError, match="failed to bracket root"):
        solve_bond_ytm_brentq(1500.0, [(1.0, 1000.0)])


def test_fund_compounding_and_money_market_pricing() -> None:
    dates = _build_session_dates(100)
    # Exponential compounding remains strictly positive even under severe negative log shocks.
    p_shocked = compound_fund_price(100.0, -5.0)
    assert p_shocked == pytest.approx(100.0 * math.exp(-5.0), abs=1e-6)
    assert p_shocked > 0.0

    mm = price_money_market(
        par_value=1000.0,
        maturity_session=90,
        session=0,
        session_dates=dates,
        policy_rate_pct=0.06,
        yield_2y_pct=0.065,
        yield_10y_pct=0.07,
        credit_spread_bps=30.0,
    )
    tau = year_fraction_act365f(dates[0], dates[90])
    expected_y = interpolate_yield_curve(tau, 0.06, 0.065, 0.07) + 0.003
    assert mm.dirty_price == pytest.approx(1000.0 / (1.0 + expected_y * tau), abs=1e-6)
    assert mm.clean_price == mm.dirty_price
    assert mm.accrued_interest == 0.0


def test_regime_spreads_liquidity_and_execution_slippage() -> None:
    normal_eff = compute_effective_spread_bps(40.0, "CORP_BOND", "TIER_3_LOW", "NORMAL")
    stress_eff = compute_effective_spread_bps(40.0, "CORP_BOND", "TIER_3_LOW", "CREDIT_LIQUIDITY_STRESS")
    assert normal_eff == pytest.approx(40.0)
    # Stress liq_mult (2.1) * tier_stress_mult (1.40) = 2.94x base spread
    assert stress_eff == pytest.approx(40.0 * 2.1 * 1.40, abs=1e-4)

    liq_ok = compute_liquidity_factor(0.80, 40.0, stress_eff, "CORP_BOND")
    assert 0.05 <= liq_ok < 0.80
    assert compute_liquidity_factor(0.80, 40.0, stress_eff, "CORP_BOND", is_tradable=False) == 0.0
    assert compute_liquidity_factor(0.80, 40.0, stress_eff, "CORP_BOND", defaulted=True) == 0.0
    assert compute_liquidity_factor(1.0, 0.0, 0.0, "CASH") == 1.0

    buy_exec = compute_execution_quote("BUY", 10.0, 1000.0, effective_spread_bps=20.0, transaction_fee_bps=5.0)
    assert buy_exec.fill_price == pytest.approx(1000.0 * (1.0 + 20.0 / 20_000.0))
    assert buy_exec.slippage_cost == pytest.approx(10.0 * (buy_exec.fill_price - 1000.0))
    assert buy_exec.fee == pytest.approx(10.0 * buy_exec.fill_price * 5.0 / 10_000.0)
    assert buy_exec.cash_delta == pytest.approx(-(10.0 * buy_exec.fill_price + buy_exec.fee))

    sell_exec = compute_execution_quote("SELL", 10.0, 1000.0, effective_spread_bps=20.0, transaction_fee_bps=5.0)
    assert sell_exec.fill_price == pytest.approx(1000.0 * (1.0 - 20.0 / 20_000.0))
    assert sell_exec.cash_delta == pytest.approx((10.0 * sell_exec.fill_price) - sell_exec.fee)


def test_corporate_action_coupon_maturity_and_default_settlement() -> None:
    dates = _build_session_dates(250)
    bond = _sample_corp_bond()

    coupon_settle = CorporateActionProcessor.process_coupon_payment(
        bond,
        sim_session=125,
        units_held=10.0,
        last_coupon_date=dates[0],
        current_date=dates[125],
    )
    assert coupon_settle.action_type == "COUPON"
    assert coupon_settle.units_after == 10.0
    assert coupon_settle.end_accrued_interest == 0.0
    assert coupon_settle.realized_pnl == 0.0
    assert coupon_settle.total_cash_credit == pytest.approx(10.0 * coupon_settle.coupon_cash_per_unit)

    mat_settle = CorporateActionProcessor.process_maturity_settlement(
        bond,
        sim_session=240,
        units_held=10.0,
        cost_basis_dirty_price=980.0,
        last_coupon_date=dates[125],
        current_date=dates[240],
    )
    assert mat_settle.action_type == "MATURITY"
    assert mat_settle.units_after == 0.0
    assert mat_settle.principal_or_recovery_per_unit == 1000.0
    assert mat_settle.coupon_cash_per_unit > 0.0
    assert mat_settle.total_cash_credit == pytest.approx(10.0 * (1000.0 + mat_settle.coupon_cash_per_unit))
    assert mat_settle.realized_pnl == pytest.approx(10.0 * (1000.0 - 980.0))

    defaulted_bond = _sample_corp_bond(defaulted=True)
    def_settle = CorporateActionProcessor.process_default_settlement(
        defaulted_bond,
        sim_session=180,
        units_held=10.0,
        cost_basis_dirty_price=990.0,
    )
    assert def_settle.action_type == "DEFAULT_RECOVERY"
    assert def_settle.units_after == 0.0
    assert def_settle.principal_or_recovery_per_unit == 450.0
    assert def_settle.default_recovery_ref_price == 450.0
    assert def_settle.total_cash_credit == pytest.approx(4500.0)
    assert def_settle.realized_pnl == pytest.approx(10.0 * (450.0 - 990.0))
    assert def_settle.realized_pnl < 0.0

    # Default recovery universal return identity across default transition.
    assert compute_total_asset_return(
        dirty_price_now=0.0,
        dirty_price_prev=950.0,
        coupon_cash_paid=0.0,
        principal_or_recovery_paid=450.0,
    ) == pytest.approx((0.0 - 950.0 + 450.0) / 950.0)

    # Defaulted bonds cannot distribute coupons or mature normally.
    with pytest.raises(ValueError, match="cannot distribute coupons"):
        CorporateActionProcessor.process_coupon_payment(defaulted_bond, 125, 10.0, dates[0], dates[125])
    with pytest.raises(ValueError, match="cannot settle at maturity"):
        CorporateActionProcessor.process_maturity_settlement(defaulted_bond, 240, 10.0, 990.0, dates[125], dates[240])


def test_pricing_module_has_no_generator_dependency() -> None:
    pricing_path = Path("src/apms/financial/pricing.py")
    tree = ast.parse(pricing_path.read_text(encoding="utf-8"))
    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_modules.append(node.module)
    assert not any(mod.startswith("apms.data.generator") for mod in imported_modules)
