"""Vectorized batch valuation and 1,200+ event accounting conservation tests (Deliverable D2.2)."""

from __future__ import annotations

import ast
import random
from pathlib import Path

import pytest

from apms.financial.accounting import (
    AccountingConservationError,
    apply_corporate_action_to_ledger,
    apply_trade_to_ledger,
    assert_nav_conservation,
    assert_portfolio_conservation,
    assert_universal_return_reconciliation,
)
from apms.financial.portfolio import PortfolioValuator
from apms.financial.pricing import CorporateActionProcessor, compute_execution_quote
from apms.financial.schemas import (
    OPERATING_CASH_INSTRUMENT_ID,
    OVERNIGHT_SWEEP_INSTRUMENT_ID,
    Instrument,
    InstrumentQuote,
    PortfolioState,
)


def _make_instruments() -> dict[str, Instrument]:
    return {
        OVERNIGHT_SWEEP_INSTRUMENT_ID: Instrument(
            instrument_id=OVERNIGHT_SWEEP_INSTRUMENT_ID,
            name="Overnight Sweep",
            asset_class="CASH",
            issuer_id="ISS-CASH-SWEEP",
            sector="CASH_EQUIVALENT",
            par_value=1.0,
            credit_rating="AAA",
            credit_tier=1,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=1.0,
            base_spread_bps=0.0,
            transaction_fee_bps=0.0,
        ),
        "INS-GOV-01": Instrument(
            instrument_id="INS-GOV-01",
            name="Sovereign 2Y Bond",
            asset_class="GOV_BOND",
            issuer_id="ISS-SOV-IN",
            sector="SOVEREIGN",
            par_value=1000.0,
            credit_rating="AAA",
            credit_tier=1,
            maturity_session=360,
            maturity_months_remaining=18.0,
            coupon_rate=0.07,
            coupon_frequency=2,
            coupon_sessions=[125, 250, 360],
            modified_duration=1.8,
            convexity=3.6,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.98,
            base_spread_bps=4.0,
            transaction_fee_bps=2.0,
        ),
        "INS-CORP-01": Instrument(
            instrument_id="INS-CORP-01",
            name="Alpha Finance Bond",
            asset_class="CORP_BOND",
            issuer_id="ISS-FIN-A",
            sector="FINANCE",
            par_value=1000.0,
            credit_rating="AA",
            credit_tier=2,
            maturity_session=240,
            maturity_months_remaining=12.0,
            coupon_rate=0.08,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.1,
            convexity=1.8,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.88,
            base_spread_bps=18.0,
            transaction_fee_bps=5.0,
        ),
        "INS-CORP-02": Instrument(
            instrument_id="INS-CORP-02",
            name="Beta Infra Bond",
            asset_class="CORP_BOND",
            issuer_id="ISS-INF-B",
            sector="INFRASTRUCTURE",
            par_value=1000.0,
            credit_rating="BBB",
            credit_tier=4,
            maturity_session=240,
            maturity_months_remaining=12.0,
            coupon_rate=0.09,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.2,
            convexity=2.0,
            liquidity_tier="TIER_3_LOW",
            base_liquidity_haircut=0.75,
            base_spread_bps=35.0,
            transaction_fee_bps=5.0,
        ),
        "INS-EQ-01": Instrument(
            instrument_id="INS-EQ-01",
            name="Broad Equity ETF",
            asset_class="EQUITY_ETF",
            issuer_id="ISS-ETF-EQ",
            sector="DIVERSIFIED_ETF",
            is_diversified_fund=True,
            par_value=100.0,
            credit_rating=None,
            credit_tier=None,
            modified_duration=0.0,
            convexity=0.0,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.95,
            base_spread_bps=6.0,
            transaction_fee_bps=3.0,
            equity_beta=1.0,
        ),
    }


def _make_quote(
    inst: Instrument,
    session: int,
    dirty_price: float,
    *,
    accrued_interest: float = 0.0,
    liquidity_factor: float | None = None,
    coupon_cash_paid: float = 0.0,
    principal_or_recovery_paid: float = 0.0,
    defaulted: bool = False,
) -> InstrumentQuote:
    clean = round(max(0.0, dirty_price - accrued_interest), 6)
    dirty = round(clean + accrued_interest, 6)
    liq = 0.0 if defaulted else (inst.base_liquidity_haircut if liquidity_factor is None else liquidity_factor)
    return InstrumentQuote(
        snapshot_id=f"MKT-{session:03d}",
        sim_session=session,
        instrument_id=inst.instrument_id,
        clean_price=clean,
        accrued_interest=round(accrued_interest, 6),
        dirty_price=dirty,
        coupon_cash_paid=coupon_cash_paid,
        principal_or_recovery_paid=principal_or_recovery_paid,
        default_recovery_ref_price=round(0.45 * inst.par_value, 6) if defaulted else None,
        daily_return=0.0,
        yield_to_maturity=0.07 if inst.asset_class != "EQUITY_ETF" else 0.0,
        credit_rating="D" if defaulted else inst.credit_rating,
        credit_tier=10 if defaulted else inst.credit_tier,
        credit_spread_bps=0.0 if inst.asset_class in {"CASH", "GOV_BOND", "EQUITY_ETF"} or defaulted else 85.0,
        modified_duration=0.0 if defaulted else inst.modified_duration,
        convexity=0.0 if defaulted else inst.convexity,
        effective_spread_bps=0.0 if defaulted else inst.base_spread_bps,
        liquidity_factor=liq,
        quote_as_of_session=session,
        quote_age_sessions=0,
        is_tradable=not defaulted,
        defaulted=defaulted,
        is_stale=False,
    )


def test_batch_valuation_exemptions_sweep_hhi_and_drawdown() -> None:
    instruments = _make_instruments()
    quotes = {
        OVERNIGHT_SWEEP_INSTRUMENT_ID: _make_quote(instruments[OVERNIGHT_SWEEP_INSTRUMENT_ID], 10, 1.005),
        "INS-GOV-01": _make_quote(instruments["INS-GOV-01"], 10, 1020.0, accrued_interest=10.0),
        "INS-CORP-01": _make_quote(
            instruments["INS-CORP-01"], 10, 1000.0, accrued_interest=15.0, liquidity_factor=0.80
        ),
        "INS-EQ-01": _make_quote(instruments["INS-EQ-01"], 10, 100.0, liquidity_factor=0.92),
    }

    p1 = PortfolioState(
        client_id="CLT-001",
        portfolio_version=1,
        sim_session=10,
        cash_balance=100_000.0,
        accrued_interest_breakdown=0.0,
        holdings={
            OVERNIGHT_SWEEP_INSTRUMENT_ID: 100_000.0,  # 100,500
            "INS-GOV-01": 100.0,  # 102,000 (exempt from issuer & sector cap)
            "INS-CORP-01": 200.0,  # 200,000 (issuer ISS-FIN-A, sector FINANCE)
            "INS-EQ-01": 1_000.0,  # 100,000 (exempt from issuer & sector cap)
        },
        cost_basis={
            OVERNIGHT_SWEEP_INSTRUMENT_ID: 1.0,
            "INS-GOV-01": 1000.0,
            "INS-CORP-01": 1000.0,
            "INS-EQ-01": 100.0,
        },
        nav=602_500.0,
        peak_nav=650_000.0,
    )
    p2 = PortfolioState(
        client_id="CLT-002",
        portfolio_version=2,
        sim_session=10,
        cash_balance=500_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-CORP-01": 500.0},
        cost_basis={"INS-CORP-01": 990.0},
        nav=1_000_000.0,
        peak_nav=1_000_000.0,
    )

    metrics = PortfolioValuator.batch_valuate([p1, p2], instruments, quotes)
    assert len(metrics) == 2

    m1 = metrics[0]
    expected_nav_1 = 100_000.0 + 100_500.0 + 102_000.0 + 200_000.0 + 100_000.0
    assert m1.nav == pytest.approx(expected_nav_1, abs=1e-6)
    assert m1.rolling_drawdown == pytest.approx(1.0 - expected_nav_1 / 650_000.0, abs=1e-8)
    assert m1.accrued_interest_breakdown == pytest.approx(100.0 * 10.0 + 200.0 * 15.0, abs=1e-6)
    # Only corporate bond contributes to issuer & sector weights.
    assert list(m1.issuer_weights.keys()) == ["ISS-FIN-A"]
    assert m1.issuer_weights["ISS-FIN-A"] == pytest.approx(200_000.0 / expected_nav_1, abs=1e-8)
    assert list(m1.sector_weights.keys()) == ["FINANCE"]
    assert m1.asset_class_weights["CASH"] == pytest.approx((100_000.0 + 100_500.0) / expected_nav_1, abs=1e-8)

    # HHI must exclude CASH (both operating cash and INS-CASH-02 sweep).
    w_gov = 102_000.0 / expected_nav_1
    w_corp = 200_000.0 / expected_nav_1
    w_eq = 100_000.0 / expected_nav_1
    assert m1.hhi == pytest.approx(w_gov**2 + w_corp**2 + w_eq**2, abs=1e-9)

    # Dynamic liquidity reserve credits sweep (1.0) + discounted non-cash holdings.
    liq_num = 100_000.0 + 100_500.0 * 1.0 + 102_000.0 * 0.98 + 200_000.0 * 0.80 + 100_000.0 * 0.92
    assert m1.liquidity_ratio == pytest.approx(liq_num / expected_nav_1, abs=1e-8)
    assert metrics[1] == PortfolioValuator.valuate_single(p2, instruments, quotes)

    refreshed, _ = PortfolioValuator.valuate_and_refresh_states([p1, p2], instruments, quotes, sim_session=11)
    assert refreshed[0].sim_session == 11
    assert refreshed[0].nav == pytest.approx(expected_nav_1, abs=1e-6)
    assert refreshed[0].accrued_interest_breakdown == pytest.approx(4000.0, abs=1e-6)


def test_conservation_guards_reject_drift_overdraft_and_shorting() -> None:
    with pytest.raises(AccountingConservationError, match="NAV conservation violated"):
        assert_nav_conservation(105_000.0, 50_000.0, {"INS-EQ-01": 500.0}, {"INS-EQ-01": 100.0})

    with pytest.raises(AccountingConservationError, match="Negative or non-finite cash_balance"):
        assert_nav_conservation(50_000.0, -1.0, {"INS-EQ-01": 500.0}, {"INS-EQ-01": 100.0})

    with pytest.raises(AccountingConservationError, match="never appear inside holdings"):
        assert_nav_conservation(100_000.0, 50_000.0, {OPERATING_CASH_INSTRUMENT_ID: 50_000.0}, {})

    state = PortfolioState(
        client_id="CLT-003",
        portfolio_version=1,
        sim_session=5,
        cash_balance=10_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-EQ-01": 50.0},
        cost_basis={"INS-EQ-01": 100.0},
        nav=15_000.0,
        peak_nav=15_000.0,
    )
    buy_over = compute_execution_quote("BUY", 200.0, 100.0, 10.0, 5.0)
    with pytest.raises(AccountingConservationError, match="Insufficient operating cash"):
        apply_trade_to_ledger(state, "BUY", "INS-EQ-01", 200.0, buy_over, {"INS-EQ-01": 100.0})

    sell_short = compute_execution_quote("SELL", 75.0, 100.0, 10.0, 5.0)
    with pytest.raises(AccountingConservationError, match="Cannot SELL 75.0 units"):
        apply_trade_to_ledger(state, "SELL", "INS-EQ-01", 75.0, sell_short, {"INS-EQ-01": 100.0})

    cash_trade = compute_execution_quote("BUY", 100.0, 1.0, 0.0, 0.0)
    with pytest.raises(AccountingConservationError, match=OPERATING_CASH_INSTRUMENT_ID):
        apply_trade_to_ledger(state, "BUY", OPERATING_CASH_INSTRUMENT_ID, 100.0, cash_trade, {})


def test_randomized_1200_step_trade_and_corporate_action_conservation() -> None:
    """Property-style test across 1,200+ random trades, marks, coupons, maturities, and defaults."""
    rng = random.Random(20261204)
    instruments = _make_instruments()
    active_ids = ["INS-GOV-01", "INS-CORP-01", "INS-CORP-02", "INS-EQ-01"]
    dirty_prices: dict[str, float] = {
        "INS-GOV-01": 1010.0,
        "INS-CORP-01": 1000.0,
        "INS-CORP-02": 985.0,
        "INS-EQ-01": 100.0,
    }
    state = PortfolioState(
        client_id="CLT-010",
        portfolio_version=1,
        sim_session=0,
        cash_balance=2_000_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-GOV-01": 200.0, "INS-CORP-01": 150.0, "INS-CORP-02": 100.0, "INS-EQ-01": 1000.0},
        cost_basis=dict(dirty_prices),
        nav=2_000_000.0 + 200 * 1010.0 + 150 * 1000.0 + 100 * 985.0 + 1000 * 100.0,
        peak_nav=2_000_000.0 + 200 * 1010.0 + 150 * 1000.0 + 100 * 985.0 + 1000 * 100.0,
    )

    matured = False
    defaulted = False
    events_executed = 0

    for step in range(1, 1251):
        # 1. Mark-to-market price move on live instruments + universal return check.
        prev_prices = dict(dirty_prices)
        nav_before_mark = state.nav
        for iid in list(state.holdings.keys()):
            shock = rng.uniform(-0.015, 0.015)
            dirty_prices[iid] = round(max(10.0, dirty_prices[iid] * (1.0 + shock)), 6)

        quotes = {iid: _make_quote(instruments[iid], min(step, 500), dirty_prices[iid]) for iid in active_ids}
        if not state.holdings:
            quotes["INS-EQ-01"] = _make_quote(instruments["INS-EQ-01"], min(step, 500), dirty_prices["INS-EQ-01"])

        refreshed, _ = PortfolioValuator.valuate_and_refresh_states(
            [state],
            instruments,
            quotes,
            sim_session=step,
        )
        state = refreshed[0]
        assert_universal_return_reconciliation(
            nav_before=nav_before_mark,
            holdings_before=state.holdings,
            dirty_prices_before=prev_prices,
            dirty_prices_now=dirty_prices,
            coupon_cash_paid={},
            principal_or_recovery_paid={},
            nav_after_actions=state.nav,
        )

        # 2. Periodic coupon on step % 150 == 0 for INS-GOV-01.
        if step % 150 == 0 and state.holdings.get("INS-GOV-01", 0.0) > 0.0:
            qty_gov = state.holdings["INS-GOV-01"]
            nav_pre_cp = state.nav
            cp_settle = CorporateActionProcessor.process_coupon_payment(
                instruments["INS-GOV-01"],
                sim_session=125,
                units_held=qty_gov,
                last_coupon_date="2025-01-01",
                current_date="2025-06-30",
            )
            state = apply_corporate_action_to_ledger(state, cp_settle, dirty_prices)
            assert_universal_return_reconciliation(
                nav_before=nav_pre_cp,
                holdings_before=state.holdings,
                dirty_prices_before=dirty_prices,
                dirty_prices_now=dirty_prices,
                coupon_cash_paid={"INS-GOV-01": cp_settle.coupon_cash_per_unit},
                principal_or_recovery_paid={},
                nav_after_actions=state.nav,
            )
            events_executed += 1

        # 3. Deterministic maturity for INS-CORP-01 at step == 600.
        if step == 600 and not matured and state.holdings.get("INS-CORP-01", 0.0) > 0.0:
            qty_c1 = state.holdings["INS-CORP-01"]
            holdings_pre = dict(state.holdings)
            prev_p = dict(dirty_prices)
            nav_pre = state.nav
            mat_settle = CorporateActionProcessor.process_maturity_settlement(
                instruments["INS-CORP-01"],
                sim_session=240,
                units_held=qty_c1,
                cost_basis_dirty_price=state.cost_basis["INS-CORP-01"],
                last_coupon_date="2025-06-30",
                current_date="2025-12-05",
            )
            dirty_prices["INS-CORP-01"] = 0.0
            state = apply_corporate_action_to_ledger(state, mat_settle, dirty_prices)
            assert_universal_return_reconciliation(
                nav_before=nav_pre,
                holdings_before=holdings_pre,
                dirty_prices_before=prev_p,
                dirty_prices_now=dirty_prices,
                coupon_cash_paid={"INS-CORP-01": mat_settle.coupon_cash_per_unit},
                principal_or_recovery_paid={"INS-CORP-01": mat_settle.principal_or_recovery_per_unit},
                nav_after_actions=state.nav,
            )
            matured = True
            active_ids.remove("INS-CORP-01")
            events_executed += 1

        # 4. Deterministic default for INS-CORP-02 at step == 900.
        if step == 900 and not defaulted and state.holdings.get("INS-CORP-02", 0.0) > 0.0:
            qty_c2 = state.holdings["INS-CORP-02"]
            holdings_pre = dict(state.holdings)
            prev_p = dict(dirty_prices)
            nav_pre = state.nav
            def_settle = CorporateActionProcessor.process_default_settlement(
                instruments["INS-CORP-02"],
                sim_session=180,
                units_held=qty_c2,
                cost_basis_dirty_price=state.cost_basis["INS-CORP-02"],
                credit_tier_override=10,
            )
            dirty_prices["INS-CORP-02"] = 0.0
            state = apply_corporate_action_to_ledger(state, def_settle, dirty_prices)
            assert_universal_return_reconciliation(
                nav_before=nav_pre,
                holdings_before=holdings_pre,
                dirty_prices_before=prev_p,
                dirty_prices_now=dirty_prices,
                coupon_cash_paid={},
                principal_or_recovery_paid={"INS-CORP-02": def_settle.principal_or_recovery_per_unit},
                nav_after_actions=state.nav,
            )
            defaulted = True
            active_ids.remove("INS-CORP-02")
            events_executed += 1

        # 5. Random valid BUY or SELL trade on active instruments.
        iid = rng.choice(active_ids)
        inst = instruments[iid]
        held = state.holdings.get(iid, 0.0)
        do_buy = held < 5.0 or rng.random() < 0.55

        if do_buy:
            max_affordable = int(state.cash_balance // (dirty_prices[iid] * 1.05))
            if max_affordable >= 1:
                qty = float(rng.randint(1, min(40, max_affordable)))
                q_brk = compute_execution_quote(
                    "BUY", qty, dirty_prices[iid], inst.base_spread_bps, inst.transaction_fee_bps
                )
                state, realized = apply_trade_to_ledger(state, "BUY", iid, qty, q_brk, dirty_prices)
                assert realized == 0.0
                events_executed += 1
        elif held >= 1.0:
            max_sell = int(held)
            qty = float(rng.randint(1, min(35, max_sell)))
            q_brk = compute_execution_quote(
                "SELL", qty, dirty_prices[iid], inst.base_spread_bps, inst.transaction_fee_bps
            )
            state, _ = apply_trade_to_ledger(state, "SELL", iid, qty, q_brk, dirty_prices)
            events_executed += 1

        assert state.cash_balance >= 0.0
        assert all(q >= 0.0 for q in state.holdings.values())
        assert_portfolio_conservation(state, dirty_prices)

    assert events_executed >= 1200


def test_d2_2_modules_have_no_generator_dependency() -> None:
    for rel_path in ("src/apms/financial/accounting.py", "src/apms/financial/portfolio.py"):
        tree = ast.parse(Path(rel_path).read_text(encoding="utf-8"))
        mods = [
            *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
            *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
        ]
        assert not any(m.startswith("apms.data.generator") for m in mods)
