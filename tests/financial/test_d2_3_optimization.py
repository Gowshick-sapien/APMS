"""Unit and financial verification tests for Deliverable D2.3 risk engine and CVXPY optimizer."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

from apms.financial.optimization import OptimizationService
from apms.financial.risk import (
    MIN_COV_EIGENVALUE,
    RiskEngine,
    compute_portfolio_performance_metrics,
    compute_portfolio_stress_losses,
)
from apms.financial.schemas import (
    OVERNIGHT_SWEEP_INSTRUMENT_ID,
    AssetClass,
    ClientMandate,
    ClientSegment,
    Instrument,
    InstrumentQuote,
    PortfolioState,
    PrimaryObjective,
    RiskProfile,
)
from apms.governance.policies import is_issuer_cap_applicable, is_sector_cap_applicable


def _build_universe() -> tuple[list[Instrument], dict[str, InstrumentQuote]]:
    instruments = [
        Instrument(
            instrument_id=OVERNIGHT_SWEEP_INSTRUMENT_ID,
            name="Overnight Cash Sweep",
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
        Instrument(
            instrument_id="INS-MM-01",
            name="Short T-Bill",
            asset_class="MONEY_MARKET",
            issuer_id="ISS-SOV-IN",
            sector="SOVEREIGN",
            par_value=1000.0,
            credit_rating="AAA",
            credit_tier=1,
            maturity_session=120,
            maturity_months_remaining=5.0,
            modified_duration=0.45,
            convexity=0.25,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.99,
            base_spread_bps=2.0,
            transaction_fee_bps=1.0,
        ),
        Instrument(
            instrument_id="INS-GOV-01",
            name="Sovereign 2Y",
            asset_class="GOV_BOND",
            issuer_id="ISS-SOV-IN",
            sector="SOVEREIGN",
            par_value=1000.0,
            credit_rating="AAA",
            credit_tier=1,
            maturity_session=360,
            maturity_months_remaining=18.0,
            coupon_rate=0.068,
            coupon_frequency=2,
            coupon_sessions=[125, 250, 360],
            modified_duration=1.6,
            convexity=3.2,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.97,
            base_spread_bps=4.0,
            transaction_fee_bps=2.0,
        ),
        Instrument(
            instrument_id="INS-CORP-01",
            name="Alpha Finance AA",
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
            modified_duration=1.4,
            convexity=2.4,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.88,
            base_spread_bps=18.0,
            transaction_fee_bps=5.0,
        ),
        Instrument(
            instrument_id="INS-CORP-02",
            name="Beta Infra BBB",
            asset_class="CORP_BOND",
            issuer_id="ISS-INF-B",
            sector="INFRASTRUCTURE",
            par_value=1000.0,
            credit_rating="BBB",
            credit_tier=4,
            maturity_session=360,
            maturity_months_remaining=24.0,
            coupon_rate=0.095,
            coupon_frequency=2,
            coupon_sessions=[125, 250, 360],
            modified_duration=3.2,
            convexity=10.5,
            liquidity_tier="TIER_3_LOW",
            base_liquidity_haircut=0.72,
            base_spread_bps=35.0,
            transaction_fee_bps=5.0,
        ),
        Instrument(
            instrument_id="INS-CORP-03",
            name="Gamma Energy AA",
            asset_class="CORP_BOND",
            issuer_id="ISS-ENG-C",
            sector="ENERGY",
            par_value=1000.0,
            credit_rating="AA",
            credit_tier=2,
            maturity_session=240,
            maturity_months_remaining=12.0,
            coupon_rate=0.079,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.5,
            convexity=2.5,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.86,
            base_spread_bps=20.0,
            transaction_fee_bps=5.0,
        ),
        Instrument(
            instrument_id="INS-BETF-01",
            name="Aggregate Bond ETF",
            asset_class="BOND_ETF",
            issuer_id="ISS-ETF-BD",
            sector="DIVERSIFIED_ETF",
            is_diversified_fund=True,
            par_value=100.0,
            credit_rating="A",
            credit_tier=3,
            modified_duration=2.4,
            convexity=6.0,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.94,
            base_spread_bps=6.0,
            transaction_fee_bps=3.0,
        ),
        Instrument(
            instrument_id="INS-EQ-01",
            name="Core Equity Index ETF",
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
    ]

    price_map = {
        OVERNIGHT_SWEEP_INSTRUMENT_ID: 1.0,
        "INS-MM-01": 975.0,
        "INS-GOV-01": 1005.0,
        "INS-CORP-01": 1002.0,
        "INS-CORP-02": 990.0,
        "INS-CORP-03": 1000.0,
        "INS-BETF-01": 102.0,
        "INS-EQ-01": 110.0,
    }
    quotes: dict[str, InstrumentQuote] = {}
    for inst in instruments:
        px = price_map[inst.instrument_id]
        quotes[inst.instrument_id] = InstrumentQuote(
            snapshot_id="MKT-010",
            sim_session=10,
            instrument_id=inst.instrument_id,
            clean_price=px,
            accrued_interest=0.0,
            dirty_price=px,
            daily_return=0.0002,
            yield_to_maturity=0.075 if inst.asset_class != "EQUITY_ETF" else 0.0,
            credit_rating=inst.credit_rating,
            credit_tier=inst.credit_tier,
            credit_spread_bps=0.0 if inst.asset_class in {"CASH", "GOV_BOND", "EQUITY_ETF"} else 65.0,
            modified_duration=inst.modified_duration,
            convexity=inst.convexity,
            effective_spread_bps=inst.base_spread_bps,
            liquidity_factor=inst.base_liquidity_haircut,
            quote_as_of_session=10,
            quote_age_sessions=0,
            is_tradable=inst.is_tradable,
            defaulted=inst.defaulted,
            is_stale=False,
        )
    return instruments, quotes


def test_risk_engine_global_tick_cache_spd_and_performance() -> None:
    instruments, quotes = _build_universe()
    rng = np.random.default_rng(42)
    # Construct correlated rank-deficient return history to test shrinkage + SPD projection.
    base_factor = rng.normal(0.0002, 0.005, size=(30, 1))
    returns = base_factor @ np.ones((1, len(instruments)))

    engine = RiskEngine()
    snap1 = engine.get_tick_market_risk(10, instruments, quotes, return_history=returns)
    snap2 = engine.get_tick_market_risk(10, instruments, quotes, return_history=returns)
    assert snap1 is snap2  # Globally cached per tick

    eigs = np.linalg.eigvalsh(snap1.covariance_ann)
    assert float(np.min(eigs)) >= MIN_COV_EIGENVALUE - 1e-9
    assert np.allclose(snap1.covariance_ann, snap1.covariance_ann.T)

    navs = [1_000_000.0, 1_005_000.0, 998_000.0, 1_012_000.0, 1_015_000.0]
    perf = compute_portfolio_performance_metrics(navs, [50_000.0, 30_000.0])
    assert perf.annualized_volatility > 0.0
    assert perf.max_drawdown == pytest.approx(1.0 - 998_000.0 / 1_005_000.0, abs=1e-9)
    assert perf.total_turnover > 0.0


def test_optimizer_all_five_archetypes_feasible_and_dpp() -> None:
    instruments, quotes = _build_universe()
    inst_map = {i.instrument_id: i for i in instruments}
    risk_engine = RiskEngine()
    market_risk = risk_engine.get_tick_market_risk(10, instruments, quotes)
    opt = OptimizationService()

    archetypes: tuple[
        tuple[
            ClientSegment,
            RiskProfile,
            PrimaryObjective,
            dict[AssetClass, float],
            float,
            float,
            float,
            float,
            int,
            float,
            float,
            float,
        ],
        ...,
    ] = (
        (
            "CAPITAL_PRESERVATION",
            "CONSERVATIVE",
            "PRESERVATION",
            {"CASH": 0.15, "MONEY_MARKET": 0.25, "GOV_BOND": 0.40, "CORP_BOND": 0.15, "EQUITY_ETF": 0.05},
            0.10,
            0.25,
            0.25,
            0.12,
            3,
            3.0,
            0.06,
            2.0,
        ),
        (
            "INCOME_GENERATION",
            "MODERATE",
            "INCOME",
            {"CASH": 0.10, "MONEY_MARKET": 0.15, "GOV_BOND": 0.25, "CORP_BOND": 0.40, "EQUITY_ETF": 0.10},
            0.20,
            0.45,
            0.20,
            0.16,
            4,
            4.0,
            0.08,
            1.5,
        ),
        (
            "BALANCED_GROWTH",
            "MODERATE",
            "BALANCED",
            {"CASH": 0.10, "GOV_BOND": 0.25, "CORP_BOND": 0.30, "BOND_ETF": 0.05, "EQUITY_ETF": 0.30},
            0.40,
            0.35,
            0.20,
            0.16,
            4,
            4.5,
            0.10,
            1.0,
        ),
        (
            "LONG_TERM_GROWTH",
            "AGGRESSIVE",
            "GROWTH",
            {"CASH": 0.05, "GOV_BOND": 0.15, "CORP_BOND": 0.20, "BOND_ETF": 0.10, "EQUITY_ETF": 0.50},
            0.60,
            0.35,
            0.18,
            0.18,
            4,
            6.0,
            0.15,
            0.5,
        ),
        (
            "LIQUIDITY_FOCUSED",
            "CONSERVATIVE",
            "LIQUIDITY",
            {"CASH": 0.35, "MONEY_MARKET": 0.35, "GOV_BOND": 0.20, "CORP_BOND": 0.10},
            0.05,
            0.15,
            0.50,
            0.10,
            2,
            2.0,
            0.04,
            2.0,
        ),
    )

    for idx, (seg, rp, obj, tw, max_eq, max_cred, min_liq, max_iss, max_tier, max_dur, max_stress, lam) in enumerate(
        archetypes, start=1
    ):
        mandate = ClientMandate(
            client_id=f"CLT-{idx:03d}",
            mandate_version=1,
            effective_from_session=0,
            segment=seg,
            risk_profile=rp,
            primary_objective=obj,
            investment_horizon_months=60,
            target_weights=tw,
            drift_tolerance=0.05,
            max_equity_exposure=max_eq,
            max_credit_exposure=max_cred,
            max_issuer_exposure=max_iss,
            max_sector_exposure=0.35,
            min_liquidity_ratio=min_liq,
            max_credit_tier=max_tier,
            max_duration=max_dur,
            max_drawdown_tolerance=0.15,
            max_stress_loss_tolerance=max_stress,
            risk_aversion_lambda=lam,
        )
        portfolio = PortfolioState(
            client_id=mandate.client_id,
            portfolio_version=1,
            sim_session=10,
            cash_balance=5_000_000.0,
            accrued_interest_breakdown=0.0,
            holdings={},
            cost_basis={},
            nav=5_000_000.0,
            peak_nav=5_000_000.0,
        )
        res = opt.optimize(mandate, portfolio, instruments, quotes, market_risk)
        assert res.is_dpp is True
        assert res.used_fallback is False
        assert res.status in {"OPTIMAL_QP", "NO_OP"}

        w_map = res.target_weights
        eq_w = sum(w for iid, w in w_map.items() if inst_map[iid].asset_class == "EQUITY_ETF")
        cred_w = sum(w for iid, w in w_map.items() if inst_map[iid].asset_class == "CORP_BOND")
        dur = sum(w * quotes[iid].modified_duration for iid, w in w_map.items())
        liq = res.target_operating_cash_weight + sum(
            w * (1.0 if inst_map[iid].asset_class == "CASH" else quotes[iid].liquidity_factor)
            for iid, w in w_map.items()
        )
        sr, ss = compute_portfolio_stress_losses(w_map, inst_map, quotes)
        assert eq_w <= max_eq + 1e-5
        assert cred_w <= max_cred + 1e-5
        assert dur <= max_dur + 1e-5
        assert liq + 1e-5 >= min_liq
        assert max(sr, ss) <= max_stress + 1e-5
        for iid, w in w_map.items():
            inst = inst_map[iid]
            if is_issuer_cap_applicable(inst):
                assert w <= max_iss + 1e-5
            if is_sector_cap_applicable(inst):
                assert w <= 0.35 + 1e-5


def test_downgrade_liquidation_fallback_and_drawdown_defense() -> None:
    instruments, quotes = _build_universe()
    risk_engine = RiskEngine()
    opt = OptimizationService()

    # Case 1: Downgrade exit (INS-CORP-02 downgraded from BBB tier 4 -> BB tier 5; mandate max_credit_tier=4).
    quotes_downgraded = dict(quotes)
    quotes_downgraded["INS-CORP-02"] = quotes["INS-CORP-02"].model_copy(
        update={"credit_rating": "BB", "credit_tier": 5}
    )
    risk_dg = risk_engine.get_tick_market_risk(11, instruments, quotes_downgraded)
    mandate = ClientMandate(
        client_id="CLT-010",
        mandate_version=1,
        effective_from_session=0,
        segment="INCOME_GENERATION",
        risk_profile="MODERATE",
        primary_objective="INCOME",
        investment_horizon_months=60,
        target_weights={"CASH": 0.15, "GOV_BOND": 0.45, "CORP_BOND": 0.30, "EQUITY_ETF": 0.10},
        drift_tolerance=0.05,
        max_equity_exposure=0.15,
        max_credit_exposure=0.40,
        max_issuer_exposure=0.15,
        max_sector_exposure=0.30,
        min_liquidity_ratio=0.15,
        max_credit_tier=4,
        max_duration=3.5,
        max_drawdown_tolerance=0.12,
        max_stress_loss_tolerance=0.06,
        risk_aversion_lambda=3.0,
    )
    nav_dg = 500_000.0 + 300.0 * 990.0 + 400.0 * 1005.0 + 1000.0 * 110.0
    p_dg = PortfolioState(
        client_id="CLT-010",
        portfolio_version=2,
        sim_session=11,
        cash_balance=500_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-CORP-02": 300.0, "INS-GOV-01": 400.0, "INS-EQ-01": 1000.0},
        cost_basis={"INS-CORP-02": 1000.0, "INS-GOV-01": 1000.0, "INS-EQ-01": 105.0},
        nav=nav_dg,
        peak_nav=nav_dg,
    )
    res_dg = opt.optimize(mandate, p_dg, instruments, quotes_downgraded, risk_dg)
    assert any(o.instrument_id == "INS-CORP-02" and o.action == "SELL" and o.quantity == 300.0 for o in res_dg.orders)
    assert res_dg.target_weights.get("INS-CORP-02", 0.0) < 1e-6

    # Case 2: Suspended overweight position forces Feasibility-Projection Fallback.
    quotes_susp = dict(quotes)
    quotes_susp["INS-CORP-02"] = quotes["INS-CORP-02"].model_copy(
        update={"is_tradable": False, "liquidity_factor": 0.0}
    )
    risk_susp = risk_engine.get_tick_market_risk(12, instruments, quotes_susp)
    # 70% weight pinned in suspended INS-CORP-02 (duration 3.2, spread stress 4.8%) violates max_issuer=0.15.
    nav_susp = 500_000.0 + 2500.0 * 990.0 + 1000.0 * 1005.0
    p_susp = PortfolioState(
        client_id="CLT-010",
        portfolio_version=3,
        sim_session=12,
        cash_balance=500_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-CORP-02": 2500.0, "INS-GOV-01": 1000.0},
        cost_basis={"INS-CORP-02": 990.0, "INS-GOV-01": 1005.0},
        nav=nav_susp,
        peak_nav=nav_susp,
    )
    res_fb = opt.optimize(mandate, p_susp, instruments, quotes_susp, risk_susp)
    assert res_fb.used_fallback is True
    assert res_fb.status == "FEASIBILITY_FALLBACK"
    assert not any(o.instrument_id == "INS-CORP-02" for o in res_fb.orders)

    # Case 3: DRAWDOWN_DEFENSE (T8) suppresses all non-CASH BUYs and de-risks toward cash.
    nav_dd = 500_000.0 + 400.0 * 1005.0 + 1500.0 * 110.0
    p_dd = PortfolioState(
        client_id="CLT-010",
        portfolio_version=4,
        sim_session=10,
        cash_balance=500_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-GOV-01": 400.0, "INS-EQ-01": 1500.0},
        cost_basis={"INS-GOV-01": 1005.0, "INS-EQ-01": 110.0},
        nav=nav_dd,
        peak_nav=nav_dd / (1.0 - 0.11),  # 11% drawdown >= 0.85 * 12% = 10.2%
    )
    res_dd = opt.optimize(mandate, p_dd, instruments, quotes, risk_engine.get_tick_market_risk(10, instruments, quotes))
    assert res_dd.drawdown_defense_active is True
    assert all(o.action == "SELL" or o.instrument_id == OVERNIGHT_SWEEP_INSTRUMENT_ID for o in res_dd.orders)


def test_micro_trade_suppression_under_min_notional_pct() -> None:
    instruments, quotes = _build_universe()
    risk_engine = RiskEngine()
    market_risk = risk_engine.get_tick_market_risk(10, instruments, quotes)
    opt = OptimizationService(min_rebalance_notional_pct=0.05)  # 5% high threshold to test clean suppression

    mandate = ClientMandate(
        client_id="CLT-020",
        mandate_version=1,
        effective_from_session=0,
        segment="LIQUIDITY_FOCUSED",
        risk_profile="CONSERVATIVE",
        primary_objective="LIQUIDITY",
        investment_horizon_months=24,
        target_weights={"CASH": 0.50, "MONEY_MARKET": 0.50},
        drift_tolerance=0.05,
        max_equity_exposure=0.0,
        max_credit_exposure=0.10,
        max_issuer_exposure=0.10,
        max_sector_exposure=0.20,
        min_liquidity_ratio=0.50,
        max_credit_tier=2,
        max_duration=1.5,
        max_drawdown_tolerance=0.08,
        max_stress_loss_tolerance=0.04,
        restricted_classes=["EQUITY_ETF"],
        risk_aversion_lambda=2.0,
    )
    # 50% operating cash, 50% MM -> already right at optimum; tiny <5% tweaks must be suppressed.
    p_aligned = PortfolioState(
        client_id="CLT-020",
        portfolio_version=1,
        sim_session=10,
        cash_balance=500_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-MM-01": 512.0},  # 499,200
        cost_basis={"INS-MM-01": 975.0},
        nav=999_200.0,
        peak_nav=999_200.0,
    )
    res = opt.optimize(mandate, p_aligned, instruments, quotes, market_risk, min_rebalance_notional_pct=0.80)
    assert res.orders == []
    assert res.status == "NO_OP"


def test_d2_3_modules_have_no_generator_dependency() -> None:
    for rel_path in ("src/apms/financial/risk.py", "src/apms/financial/optimization.py"):
        tree = ast.parse(Path(rel_path).read_text(encoding="utf-8"))
        mods = [
            *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
            *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
        ]
        assert not any(m.startswith("apms.data.generator") for m in mods)
