"""Unit tests verifying Deliverable D0.2 declarative compliance policy catalog POL-001..POL-012."""

from __future__ import annotations

from uuid import uuid4

from apms.financial.schemas import (
    ClientMandate,
    Instrument,
    InstrumentQuote,
    PortfolioState,
)
from apms.governance.policies import (
    POLICY_CATALOG,
    PolicyEvalContext,
    evaluate_day0_policies,
    evaluate_pol_001,
    evaluate_pol_002,
    evaluate_pol_003,
    evaluate_pol_004,
    evaluate_pol_005,
    evaluate_pol_006,
    evaluate_pol_007,
    evaluate_pol_008,
    evaluate_pol_009,
    evaluate_pol_010,
    evaluate_pol_011,
    evaluate_pol_012,
    evaluate_policy_catalog,
    is_issuer_cap_applicable,
)
from apms.governance.schemas import CounterfactualResult, ProofCarryingTrade


def _corp_instrument(
    instrument_id: str = "INS-CORP-02",
    issuer_id: str = "ISS-FIN-A",
    sector: str = "FINANCE",
    credit_rating: str = "AA",
    credit_tier: int = 2,
    maturity_months: float = 48.0,
    min_lot: float = 1.0,
    is_tradable: bool = True,
    defaulted: bool = False,
) -> Instrument:
    return Instrument(
        instrument_id=instrument_id,
        name=instrument_id,
        asset_class="CORP_BOND",
        issuer_id=issuer_id,
        sector=sector,  # type: ignore[arg-type]
        is_diversified_fund=False,
        par_value=1000.0,
        credit_rating=credit_rating,  # type: ignore[arg-type]
        credit_tier=credit_tier,
        maturity_session=1000,
        maturity_months_remaining=maturity_months,
        coupon_rate=0.078,
        coupon_frequency=2,
        coupon_sessions=[125, 250, 375, 500],
        modified_duration=3.35,
        convexity=12.0,
        liquidity_tier="TIER_2_MODERATE",
        base_liquidity_haircut=0.55,
        base_spread_bps=15.0,
        min_lot_size=min_lot,
        is_tradable=is_tradable,
        defaulted=defaulted,
    )


def _quote(
    instrument_id: str = "INS-CORP-02",
    credit_rating: str | None = "AA",
    credit_tier: int | None = 2,
    sim_session: int = 10,
    quote_as_of_session: int = 10,
    is_tradable: bool = True,
    defaulted: bool = False,
    dirty_price: float = 1010.0,
) -> InstrumentQuote:
    return InstrumentQuote(
        snapshot_id=f"MKT-{sim_session:03d}",
        sim_session=sim_session,
        instrument_id=instrument_id,
        clean_price=dirty_price if not defaulted else 0.0,
        accrued_interest=0.0,
        dirty_price=dirty_price if not defaulted else 0.0,
        default_recovery_ref_price=450.0 if defaulted else None,
        daily_return=0.0,
        yield_to_maturity=0.078 if not defaulted else 0.0,
        credit_rating=credit_rating,  # type: ignore[arg-type]
        credit_tier=credit_tier,
        credit_spread_bps=100.0,
        modified_duration=3.35 if not defaulted else 0.0,
        convexity=12.0 if not defaulted else 0.0,
        effective_spread_bps=15.0,
        liquidity_factor=0.0 if (defaulted or not is_tradable) else 0.55,
        quote_as_of_session=quote_as_of_session,
        quote_age_sessions=sim_session - quote_as_of_session,
        is_tradable=is_tradable,
        defaulted=defaulted,
        is_stale=(sim_session - quote_as_of_session) > 0,
    )


def _mandate(**overrides: object) -> ClientMandate:
    data: dict[str, object] = {
        "client_id": "CLT-001",
        "mandate_version": 1,
        "effective_from_session": 0,
        "segment": "BALANCED_GROWTH",
        "risk_profile": "MODERATE",
        "primary_objective": "BALANCED",
        "investment_horizon_months": 60,
        "target_weights": {
            "CASH": 0.05,
            "MONEY_MARKET": 0.05,
            "GOV_BOND": 0.30,
            "CORP_BOND": 0.25,
            "BOND_ETF": 0.10,
            "EQUITY_ETF": 0.25,
        },
        "drift_tolerance": 0.04,
        "max_equity_exposure": 0.35,
        "max_credit_exposure": 0.35,
        "max_issuer_exposure": 0.10,
        "max_sector_exposure": 0.25,
        "min_liquidity_ratio": 0.10,
        "max_credit_tier": 4,
        "max_duration": 5.5,
        "max_drawdown_tolerance": 0.15,
        "max_stress_loss_tolerance": 0.08,
    }
    data.update(overrides)
    return ClientMandate(**data)  # type: ignore[arg-type]


def _portfolio(**overrides: object) -> PortfolioState:
    data: dict[str, object] = {
        "client_id": "CLT-001",
        "portfolio_version": 1,
        "sim_session": 10,
        "cash_balance": 200_000.0,
        "accrued_interest_breakdown": 1_000.0,
        "holdings": {"INS-CORP-02": 50.0, "INS-GOV-02": 500.0},
        "nav": 1_000_000.0,
        "peak_nav": 1_020_000.0,
    }
    data.update(overrides)
    return PortfolioState(**data)  # type: ignore[arg-type]


def _counterfactual(**overrides: object) -> CounterfactualResult:
    data: dict[str, object] = {
        "client_id": "CLT-001",
        "portfolio_version": 1,
        "market_snapshot_id": "MKT-010",
        "pre_nav": 1_000_000.0,
        "post_nav": 999_900.0,
        "pre_cash": 200_000.0,
        "post_cash": 149_400.0,
        "estimated_fee_and_slippage": 100.0,
        "estimated_spread_cost_bps": 15.0,
        "estimated_net_yield": 0.074,
        "pre_liquidity_ratio": 0.30,
        "post_liquidity_ratio": 0.27,
        "pre_duration": 3.0,
        "post_duration": 3.2,
        "pre_hhi": 0.12,
        "post_hhi": 0.13,
        "pre_drawdown": 0.02,
        "post_stressed_drawdown": 0.06,
        "pre_issuer_weights": {"ISS-FIN-A": 0.05},
        "pre_sector_weights": {"FINANCE": 0.05},
        "post_asset_class_weights": {"CASH": 0.15, "GOV_BOND": 0.50, "CORP_BOND": 0.35},
        "post_issuer_weights": {"ISS-FIN-A": 0.095},
        "post_sector_weights": {"FINANCE": 0.095},
        "stress_drawdown_100bps_rate": 0.032,
        "stress_drawdown_150bps_spread": 0.020,
    }
    data.update(overrides)
    return CounterfactualResult(**data)  # type: ignore[arg-type]


def _pct(cf: CounterfactualResult) -> ProofCarryingTrade:
    return ProofCarryingTrade(
        pct_id=uuid4(),
        trade_id=uuid4(),
        idempotency_key="run1:CLT-001:010:pctcheck001",
        client_id="CLT-001",
        mandate_version=1,
        portfolio_version=1,
        market_snapshot_id="MKT-010",
        deliberation_id=uuid4(),
        original_proposal_version=1,
        selected_proposal_version=1,
        adjudication_outcome="ACCEPT",
        evidence_ids=["MKT-010"],
        action="BUY",
        instrument_id="INS-CORP-02",
        quantity=50.0,
        expected_execution_price=1010.0,
        estimated_total_cost=100.0,
        counterfactual=cf.model_dump(),
        suitability_verification_mode="COUNTERFACTUAL_BASELINE",
        suitability_report_id=None,
    )


def test_catalog_cardinality_and_all_pass_baseline() -> None:
    assert len(POLICY_CATALOG) == 12
    cf = _counterfactual()
    ctx = PolicyEvalContext(
        mandate=_mandate(),
        portfolio_before=_portfolio(),
        counterfactual=cf,
        action="BUY",
        quantity=50.0,
        instrument=_corp_instrument(),
        quote=_quote(),
        pct=_pct(cf),
        active_db_mandate_version=1,
        active_db_portfolio_version=1,
        current_snapshot_id="MKT-010",
    )
    results = evaluate_policy_catalog(ctx)
    assert len(results) == 12
    assert all(r.status == "PASS" for r in results), results


def test_pol_001_restrictions() -> None:
    cf = _counterfactual()
    mandate = _mandate(
        restricted_classes=["EQUITY_ETF"],
        max_equity_exposure=0.0,
        target_weights={
            "CASH": 0.10,
            "MONEY_MARKET": 0.10,
            "GOV_BOND": 0.40,
            "CORP_BOND": 0.30,
            "BOND_ETF": 0.10,
            "EQUITY_ETF": 0.0,
        },
    )
    eq_inst = Instrument(
        instrument_id="INS-EETF-01",
        asset_class="EQUITY_ETF",
        issuer_id="ISS-ETF-EQ",
        sector="DIVERSIFIED_ETF",
        is_diversified_fund=True,
        liquidity_tier="TIER_2_MODERATE",
        base_liquidity_haircut=0.75,
        base_spread_bps=8.0,
    )
    res = evaluate_pol_001(
        PolicyEvalContext(
            mandate=mandate,
            portfolio_before=_portfolio(),
            counterfactual=cf,
            action="BUY",
            quantity=10.0,
            instrument=eq_inst,
        )
    )
    assert res.status == "FAIL"
    assert res.reason_code == "POL-001_RESTRICTED_ASSET_CLASS"


def test_pol_002_credit_floor_and_sell_exemption() -> None:
    cf = _counterfactual()
    bb_inst = _corp_instrument(instrument_id="INS-CORP-08", credit_rating="BB", credit_tier=5)
    bb_quote = _quote(instrument_id="INS-CORP-08", credit_rating="BB", credit_tier=5)

    buy_res = evaluate_pol_002(
        PolicyEvalContext(
            mandate=_mandate(max_credit_tier=4),
            portfolio_before=_portfolio(),
            counterfactual=cf,
            action="BUY",
            quantity=10.0,
            instrument=bb_inst,
            quote=bb_quote,
        )
    )
    assert buy_res.status == "FAIL"
    assert buy_res.reason_code == "POL-002_CREDIT_FLOOR_BREACH"

    sell_res = evaluate_pol_002(
        PolicyEvalContext(
            mandate=_mandate(max_credit_tier=4),
            portfolio_before=_portfolio(),
            counterfactual=cf,
            action="SELL",
            quantity=10.0,
            instrument=bb_inst,
            quote=bb_quote,
        )
    )
    assert sell_res.status == "PASS"


def test_pol_003_to_005_concentration_caps_and_sovereign_etf_exemptions() -> None:
    cf_eq_breach = _counterfactual(post_asset_class_weights={"EQUITY_ETF": 0.40, "CORP_BOND": 0.20, "CASH": 0.40})
    r3 = evaluate_pol_003(
        PolicyEvalContext(
            mandate=_mandate(max_equity_exposure=0.35),
            portfolio_before=_portfolio(),
            counterfactual=cf_eq_breach,
            action="BUY",
            quantity=10.0,
            instrument=_corp_instrument(),
        )
    )
    assert r3.status == "FAIL"

    cf_iss_breach = _counterfactual(post_issuer_weights={"ISS-FIN-A": 0.12})
    r4 = evaluate_pol_004(
        PolicyEvalContext(
            mandate=_mandate(max_issuer_exposure=0.10),
            portfolio_before=_portfolio(),
            counterfactual=cf_iss_breach,
            action="BUY",
            quantity=10.0,
            instrument=_corp_instrument(),
        )
    )
    assert r4.status == "FAIL"
    assert r4.reason_code == "POL-004_ISSUER_EXPOSURE_EXCEEDED"

    # Sovereign & Diversified ETFs must not trip single-name corporate issuer concentration caps.
    etf = Instrument(
        instrument_id="INS-EETF-01",
        asset_class="EQUITY_ETF",
        issuer_id="ISS-ETF-EQ",
        sector="DIVERSIFIED_ETF",
        is_diversified_fund=True,
        liquidity_tier="TIER_2_MODERATE",
        base_liquidity_haircut=0.75,
        base_spread_bps=8.0,
    )
    gov = Instrument(
        instrument_id="INS-GOV-01",
        asset_class="GOV_BOND",
        issuer_id="ISS-GOV-SOV",
        sector="SOVEREIGN",
        is_diversified_fund=False,
        credit_rating="AAA",
        credit_tier=1,
        maturity_session=240,
        maturity_months_remaining=11.5,
        liquidity_tier="TIER_1_HIGH",
        base_liquidity_haircut=0.95,
        base_spread_bps=3.0,
    )
    assert is_issuer_cap_applicable(etf) is False
    assert is_issuer_cap_applicable(gov) is False

    cf_sec_breach = _counterfactual(post_sector_weights={"FINANCE": 0.30})
    r5 = evaluate_pol_005(
        PolicyEvalContext(
            mandate=_mandate(max_sector_exposure=0.25),
            portfolio_before=_portfolio(),
            counterfactual=cf_sec_breach,
            action="BUY",
            quantity=10.0,
            instrument=_corp_instrument(),
        )
    )
    assert r5.status == "FAIL"
    assert r5.reason_code == "POL-005_SECTOR_EXPOSURE_EXCEEDED"


def test_pol_006_to_009_liquidity_sufficiency_tradability_horizon() -> None:
    r6 = evaluate_pol_006(
        PolicyEvalContext(
            mandate=_mandate(min_liquidity_ratio=0.20),
            portfolio_before=_portfolio(),
            counterfactual=_counterfactual(post_liquidity_ratio=0.16),
            action="BUY",
            quantity=10.0,
            instrument=_corp_instrument(),
        )
    )
    assert r6.status == "FAIL" and r6.reason_code == "POL-006_LIQUIDITY_BELOW_MINIMUM"

    r7_cash = evaluate_pol_007(
        PolicyEvalContext(
            mandate=_mandate(),
            portfolio_before=_portfolio(),
            counterfactual=_counterfactual(post_cash=-2450.0),
            action="BUY",
            quantity=500.0,
            instrument=_corp_instrument(),
        )
    )
    assert r7_cash.status == "FAIL" and r7_cash.reason_code == "POL-007_INSUFFICIENT_CASH"

    r7_qty = evaluate_pol_007(
        PolicyEvalContext(
            mandate=_mandate(),
            portfolio_before=_portfolio(),
            counterfactual=_counterfactual(),
            action="SELL",
            quantity=100.0,
            instrument=_corp_instrument(),
        )
    )
    assert r7_qty.status == "FAIL" and r7_qty.reason_code == "POL-007_INSUFFICIENT_HOLDING"

    r8_susp = evaluate_pol_008(
        PolicyEvalContext(
            mandate=_mandate(),
            portfolio_before=_portfolio(),
            counterfactual=_counterfactual(),
            action="BUY",
            quantity=10.0,
            instrument=_corp_instrument(is_tradable=False),
            quote=_quote(is_tradable=False),
        )
    )
    assert r8_susp.status == "FAIL" and r8_susp.reason_code == "POL-008_INSTRUMENT_SUSPENDED"

    r8_lot = evaluate_pol_008(
        PolicyEvalContext(
            mandate=_mandate(),
            portfolio_before=_portfolio(),
            counterfactual=_counterfactual(),
            action="BUY",
            quantity=7.0,
            instrument=_corp_instrument(min_lot=5.0),
            quote=_quote(),
        )
    )
    assert r8_lot.status == "FAIL" and r8_lot.reason_code == "POL-008_INVALID_LOT_SIZE"

    r9_mat = evaluate_pol_009(
        PolicyEvalContext(
            mandate=_mandate(investment_horizon_months=18),
            portfolio_before=_portfolio(),
            counterfactual=_counterfactual(),
            action="BUY",
            quantity=10.0,
            instrument=_corp_instrument(maturity_months=120.0),
        )
    )
    assert r9_mat.status == "FAIL" and r9_mat.reason_code == "POL-009_HORIZON_DURATION_MISMATCH"


def test_pol_010_drawdown_defense_allows_derisking_sell_blocks_risky_buy() -> None:
    mandate = _mandate(max_drawdown_tolerance=0.10, max_stress_loss_tolerance=0.08)
    # Pre-trade drawdown 0.09 >= 0.85 * 0.10 (in DRAWDOWN_DEFENSE mode).
    cf_buy = _counterfactual(
        pre_drawdown=0.09,
        post_stressed_drawdown=0.12,
        pre_duration=3.0,
        post_duration=3.4,
        pre_liquidity_ratio=0.25,
        post_liquidity_ratio=0.20,
    )
    buy_res = evaluate_pol_010(
        PolicyEvalContext(
            mandate=mandate,
            portfolio_before=_portfolio(),
            counterfactual=cf_buy,
            action="BUY",
            quantity=20.0,
            instrument=_corp_instrument(),
            quote=_quote(),
        )
    )
    assert buy_res.status == "FAIL"
    assert buy_res.reason_code == "POL-010_DRAWDOWN_DEFENSE_RISK_INCREASE_BLOCKED"

    # Risk-reducing / liquidity-raising SELL MUST be permitted even during a market drawdown breach.
    cf_sell = _counterfactual(
        pre_drawdown=0.12,
        post_stressed_drawdown=0.11,
        pre_duration=3.4,
        post_duration=2.8,
        pre_liquidity_ratio=0.20,
        post_liquidity_ratio=0.30,
    )
    sell_res = evaluate_pol_010(
        PolicyEvalContext(
            mandate=mandate,
            portfolio_before=_portfolio(),
            counterfactual=cf_sell,
            action="SELL",
            quantity=20.0,
            instrument=_corp_instrument(),
            quote=_quote(),
        )
    )
    assert sell_res.status == "PASS"


def test_pol_011_staleness_and_pol_012_version_locks_and_day0_subset() -> None:
    cf = _counterfactual()
    stale_q = _quote(sim_session=175, quote_as_of_session=174)
    r11 = evaluate_pol_011(
        PolicyEvalContext(
            mandate=_mandate(),
            portfolio_before=_portfolio(),
            counterfactual=cf,
            action="BUY",
            quantity=10.0,
            instrument=_corp_instrument(),
            quote=stale_q,
        )
    )
    assert r11.status == "DEFER"
    assert r11.reason_code == "POL-011_STALE_MARKET_SNAPSHOT"

    pct = _pct(cf)
    r12 = evaluate_pol_012(
        PolicyEvalContext(
            mandate=_mandate(),
            portfolio_before=_portfolio(),
            counterfactual=cf,
            action="BUY",
            quantity=50.0,
            instrument=_corp_instrument(),
            quote=_quote(),
            pct=pct,
            active_db_mandate_version=1,
            active_db_portfolio_version=2,
            current_snapshot_id="MKT-010",
        )
    )
    assert r12.status == "REQUIRES_REVISION"
    assert r12.reason_code == "POL-012_PORTFOLIO_VERSION_MISMATCH"

    # Day-0 subset must evaluate cleanly with STATIC_PORTFOLIO mode (no Order or PCT required).
    inst = _corp_instrument()
    day0_cf = _counterfactual(
        post_asset_class_weights={"CORP_BOND": 0.25, "GOV_BOND": 0.50, "CASH": 0.25},
        post_issuer_weights={"ISS-FIN-A": 0.05},
        post_sector_weights={"FINANCE": 0.05},
        post_duration=3.0,
    )
    day0_ctx = PolicyEvalContext(
        mandate=_mandate(),
        portfolio_before=PortfolioState(
            client_id="CLT-001",
            portfolio_version=1,
            sim_session=0,
            cash_balance=250_000.0,
            accrued_interest_breakdown=0.0,
            holdings={"INS-CORP-02": 50.0},
            nav=1_000_000.0,
            peak_nav=1_000_000.0,
        ),
        counterfactual=day0_cf,
        action="STATIC_PORTFOLIO",
        instruments_by_id={"INS-CORP-02": inst},
        quotes_by_id={"INS-CORP-02": _quote(sim_session=0, quote_as_of_session=0)},
    )
    day0_res = evaluate_day0_policies(day0_ctx)
    assert len(day0_res) == 10
    assert all(r.status == "PASS" for r in day0_res), day0_res
