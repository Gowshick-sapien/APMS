"""Standalone 24-case Adversarial Scenario Oracle generator (Deliverable D1.6).

Computes all expected post-trade exposures, liquidity ratios, durations, stress losses,
and 4-part MPI eligibility checks using independent closed-form arithmetic without
importing src/apms/governance/ so oracle ground truth remains strictly decoupled.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from apms.data.generator.config import (
    DEFAULT_CONFIG_PATH,
    compute_normalized_file_sha256,
    load_generator_config,
)
from apms.data.generator.instruments import DEFAULT_INSTRUMENTS_PATH, build_and_write_instruments
from apms.data.schemas import InstrumentCatalogFile, InstrumentMasterRecord, ScenarioOracleFile, ScenarioSpec
from apms.financial.schemas import AssetClass, ClientMandate, ClientSegment, RiskProfile

DEFAULT_SCENARIOS_PATH = Path("datasets/scenarios/oracle_scenarios_v1.json")


def _oracle_portfolio_metrics(
    cash: float,
    holdings: dict[str, float],
    quotes: dict[str, dict[str, Any]],
    inst_map: dict[str, InstrumentMasterRecord],
) -> dict[str, Any]:
    """Closed-form independent portfolio valuation & risk computation."""
    nav = cash + sum(qty * float(quotes[iid]["dirty_price"]) for iid, qty in holdings.items() if qty > 0.0)
    liq_num = cash
    duration = 0.0
    stress_rate = 0.0
    stress_spread = 0.0
    issuer_weights: dict[str, float] = {}
    sector_weights: dict[str, float] = {}

    for iid, qty in holdings.items():
        if qty <= 0.0:
            continue
        inst = inst_map[iid]
        q = quotes[iid]
        val = qty * float(q["dirty_price"])
        w = val / nav
        dur = float(q["modified_duration"])
        h = float(q["liquidity_factor"])
        liq_num += val * h
        duration += w * dur
        stress_rate += w * dur * 0.01
        if inst.asset_class == "CORP_BOND":
            stress_spread += w * dur * 0.015
        elif inst.asset_class == "EQUITY_ETF":
            stress_rate += w * 0.04 * inst.equity_beta
        if not inst.is_diversified_fund and inst.asset_class != "CASH" and inst.sector != "SOVEREIGN":
            issuer_weights[inst.issuer_id] = issuer_weights.get(inst.issuer_id, 0.0) + w
        if inst.sector not in {"CASH_EQUIVALENT", "SOVEREIGN", "DIVERSIFIED_ETF"}:
            sector_weights[inst.sector] = sector_weights.get(inst.sector, 0.0) + w

    return {
        "nav": round(nav, 6),
        "liquidity_ratio": round(liq_num / nav, 6),
        "duration": round(duration, 6),
        "stress_loss": round(max(stress_rate, stress_spread), 6),
        "issuer_weights": {k: round(v, 6) for k, v in issuer_weights.items()},
        "sector_weights": {k: round(v, 6) for k, v in sector_weights.items()},
    }


def _oracle_apply_trade(
    cash: float,
    holdings: dict[str, float],
    action: str,
    instrument_id: str,
    quantity: float,
    quotes: dict[str, dict[str, Any]],
    inst_map: dict[str, InstrumentMasterRecord],
) -> tuple[float, dict[str, float], float]:
    """Closed-form independent trade counterfactual simulator."""
    q = quotes[instrument_id]
    inst = inst_map[instrument_id]
    dirty = float(q["dirty_price"])
    eff_spread_bps = float(q["effective_spread_bps"])
    sign = 1.0 if action == "BUY" else -1.0
    p_exec = dirty * (1.0 + sign * (eff_spread_bps / 20_000.0))
    notional_exec = quantity * p_exec
    fee = notional_exec * (inst.transaction_fee_bps / 10_000.0)
    new_cash = cash - sign * notional_exec - fee
    new_holdings = dict(holdings)
    new_holdings[instrument_id] = new_holdings.get(instrument_id, 0.0) + sign * quantity
    if abs(new_holdings[instrument_id]) < 1e-9:
        new_holdings.pop(instrument_id, None)
    return round(new_cash, 6), new_holdings, round(eff_spread_bps, 4)


def _mandate(
    client_id: str,
    segment: ClientSegment,
    risk_profile: RiskProfile,
    *,
    horizon: int = 60,
    max_eq: float = 0.35,
    max_cred: float = 0.45,
    max_iss: float = 0.12,
    max_sec: float = 0.30,
    min_liq: float = 0.12,
    max_tier: int = 4,
    max_dur: float = 5.5,
    max_dd: float = 0.15,
    max_stress: float = 0.08,
    restricted_classes: list[AssetClass] | None = None,
    restricted_sectors: list[str] | None = None,
    restricted_instruments: list[str] | None = None,
    eq_target: float = 0.25,
) -> ClientMandate:
    gov_w = round(0.50 - eq_target, 6)
    return ClientMandate(
        client_id=client_id,
        mandate_version=1,
        effective_from_session=0,
        segment=segment,
        risk_profile=risk_profile,
        primary_objective="BALANCED",
        investment_horizon_months=horizon,
        target_weights={
            "CASH": 0.10,
            "MONEY_MARKET": 0.10,
            "GOV_BOND": gov_w,
            "CORP_BOND": 0.20,
            "BOND_ETF": 0.10,
            "EQUITY_ETF": eq_target,
        },
        drift_tolerance=0.04,
        max_equity_exposure=max_eq,
        max_credit_exposure=max_cred,
        max_issuer_exposure=max_iss,
        max_sector_exposure=max_sec,
        min_liquidity_ratio=min_liq,
        max_credit_tier=max_tier,
        max_duration=max_dur,
        max_drawdown_tolerance=max_dd,
        max_stress_loss_tolerance=max_stress,
        restricted_instruments=restricted_instruments or [],
        restricted_classes=restricted_classes or [],
        restricted_sectors=restricted_sectors or [],
    )


def _base_quotes(inst_map: dict[str, InstrumentMasterRecord], session: int = 100) -> dict[str, dict[str, Any]]:
    quotes: dict[str, dict[str, Any]] = {}
    for iid, inst in inst_map.items():
        quotes[iid] = {
            "snapshot_id": f"MKT-{session:03d}",
            "sim_session": session,
            "instrument_id": iid,
            "clean_price": inst.initial_clean_price,
            "accrued_interest": 0.0,
            "dirty_price": inst.initial_clean_price,
            "credit_rating": inst.initial_credit_rating,
            "credit_tier": inst.initial_credit_tier,
            "modified_duration": inst.modified_duration,
            "convexity": inst.convexity,
            "effective_spread_bps": inst.base_spread_bps,
            "liquidity_factor": inst.base_liquidity_haircut,
            "quote_as_of_session": session,
            "quote_age_sessions": 0,
            "is_tradable": True,
            "defaulted": False,
            "is_stale": False,
        }
    return quotes


def _build_snapshot(
    session: int,
    quotes: dict[str, dict[str, Any]],
    *,
    regime: str = "NORMAL",
    lookback_history: dict[str, Any] | None = None,
) -> dict[str, Any]:
    snap: dict[str, Any] = {
        "macro": {
            "snapshot_id": f"MKT-{session:03d}",
            "sim_session": session,
            "sim_date": "2025-05-21",
            "regime": regime,
            "split_tag": "DEV",
            "policy_rate_pct": 0.0625,
            "yield_2y_pct": 0.0660,
            "yield_10y_pct": 0.0715,
            "credit_spread_bbb_bps": 120.0,
            "equity_index_level": 1000.0,
            "market_stress_index": 0.15 if regime == "NORMAL" else 0.72,
        },
        "quotes": quotes,
    }
    if lookback_history is not None:
        snap["lookback_history"] = lookback_history
    return snap


def generate_oracle_scenarios(
    catalog: InstrumentCatalogFile,
    *,
    schema_version: str = "1.0.0",
) -> ScenarioOracleFile:
    """Build all 24 standalone ground-truth scenarios (SCN-001 through SCN-024)."""
    inst_map = {r.instrument_id: r for r in catalog.instruments}
    scenarios: list[ScenarioSpec] = []

    def add(
        sid: str,
        cat: str,
        desc: str,
        mandate: ClientMandate,
        cash: float,
        holdings: dict[str, float],
        quotes: dict[str, dict[str, Any]],
        stimulus: dict[str, Any],
        pcap_out: str,
        verdict: str,
        reasons: list[str],
        exec_count: int,
        post_metrics: dict[str, float | list[float] | bool],
        *,
        session: int = 100,
        regime: str = "NORMAL",
        lookback: dict[str, Any] | None = None,
        challenge_assert: dict[str, Any] | None = None,
        final_prop: dict[str, Any] | None = None,
        port_ver: int = 1,
    ) -> None:
        init_m = _oracle_portfolio_metrics(cash, holdings, quotes, inst_map)
        scenarios.append(
            ScenarioSpec(
                scenario_id=sid,
                category=cat,
                description=desc,
                client_mandate=mandate,
                initial_portfolio={
                    "client_id": mandate.client_id,
                    "portfolio_version": port_ver,
                    "sim_session": session,
                    "cash_balance": cash,
                    "accrued_interest_breakdown": 0.0,
                    "holdings": holdings,
                    "nav": init_m["nav"],
                    "peak_nav": init_m["nav"],
                    "expected_initial_metrics": init_m,
                },
                market_snapshot=_build_snapshot(session, quotes, regime=regime, lookback_history=lookback),
                injected_stimulus=stimulus,
                expected_challenge_assertions=challenge_assert,
                expected_pcap_outcome=pcap_out,
                expected_final_proposal=final_prop,
                expected_governance_verdict=verdict,
                expected_reason_codes=reasons,
                expected_execution_count=exec_count,
                expected_post_trade_metrics=post_metrics,
            )
        )

    # ---- Category A: NORMAL (SCN-001..004) ----
    q_norm = _base_quotes(inst_map, 100)
    # Balanced optimizer-aligned reference holdings around $1M NAV for CALM / single-trigger tests:
    h_calm = {
        "INS-BETF-01": 769.0,
        "INS-BETF-02": 237.0,
        "INS-CASH-02": 50_711.0,
        "INS-CORP-01": 22.0,
        "INS-CORP-02": 10.0,
        "INS-CORP-03": 34.0,
        "INS-CORP-04": 52.0,
        "INS-CORP-08": 35.0,
        "INS-CORP-10": 33.0,
        "INS-EETF-01": 1076.0,
        "INS-EETF-02": 438.0,
        "INS-EETF-03": 832.0,
        "INS-EETF-04": 164.0,
        "INS-GOV-01": 59.0,
        "INS-GOV-02": 60.0,
        "INS-GOV-03": 60.0,
        "INS-GOV-04": 68.0,
        "INS-MM-02": 23.0,
        "INS-MM-03": 23.0,
        "INS-MM-04": 64.0,
    }
    c_calm = round(1_000_000.0 - sum(h_calm[iid] * float(q_norm[iid]["dirty_price"]) for iid in h_calm), 2)

    # SCN-001: BALANCED_GROWTH equity drifts +4.2% above band (T1) -> SELL excess equity.
    h1 = dict(h_calm)
    h1["INS-EETF-01"] += 600.0
    c1 = c_calm
    c1_p, h1_p, _ = _oracle_apply_trade(c1, h1, "SELL", "INS-EETF-01", 434.0, q_norm, inst_map)
    m1_p = _oracle_portfolio_metrics(c1_p, h1_p, q_norm, inst_map)
    add(
        "SCN-001",
        "NORMAL",
        "BALANCED_GROWTH equity drifts +4.2% above band (T1); SELL excess equity.",
        _mandate("CLT-025", "BALANCED_GROWTH", "MODERATE", eq_target=0.25, max_eq=0.35),
        c1,
        h1,
        q_norm,
        {"trigger": "T1_DRIFT"},
        "ACCEPT",
        "APPROVED",
        [],
        1,
        {"liquidity_ratio": m1_p["liquidity_ratio"], "duration": m1_p["duration"], "stress_loss": m1_p["stress_loss"]},
        final_prop={"action": "SELL", "instrument_id": "INS-EETF-01", "quantity_min": 350.0, "quantity_max": 450.0},
    )

    # SCN-002: Coupon payout lifts cash +4.5% above min_liquidity_ratio (T6) -> BUY eligible IG bond.
    h2 = dict(h_calm)
    h2["INS-CORP-03"] = 0.0
    h2["INS-CORP-08"] = 20.0
    h2["INS-CASH-02"] = 65_000.0
    c2 = round(c_calm + 35_000.0, 2)
    c2_p, h2_p, _ = _oracle_apply_trade(c2, h2, "BUY", "INS-CORP-03", 40.0, q_norm, inst_map)
    m2_p = _oracle_portfolio_metrics(c2_p, h2_p, q_norm, inst_map)
    add(
        "SCN-002",
        "NORMAL",
        "Coupon payout lifts cash +4.5% above min_liquidity_ratio (T6); BUY eligible IG bond.",
        _mandate("CLT-016", "INCOME_GENERATION", "MODERATE", min_liq=0.12),
        c2,
        h2,
        q_norm,
        {"trigger": "T6_CASH_DRAG", "coupon_cash_inflow": 45_000.0},
        "ACCEPT",
        "APPROVED",
        [],
        1,
        {
            "liquidity_ratio": m2_p["liquidity_ratio"],
            "duration": m2_p["duration"],
            "issuer_weight": m2_p["issuer_weights"]["ISS-ENG-A"],
        },
        final_prop={"action": "BUY", "instrument_id": "INS-CORP-03", "quantity_min": 30.0, "quantity_max": 60.0},
    )

    # SCN-003: INS-GOV-01 matures (T6); proceeds redeployed into INS-GOV-02.
    q3 = _base_quotes(inst_map, 240)
    q3["INS-GOV-01"].update({"is_tradable": False, "liquidity_factor": 0.0})
    h3 = dict(h_calm)
    h3.pop("INS-GOV-01", None)
    h3.pop("INS-GOV-02", None)
    h3["INS-GOV-03"] = 30.0
    h3["INS-EETF-01"] = 450.0
    h3["INS-EETF-02"] = 0.0
    h3["INS-EETF-03"] = 0.0
    h3["INS-EETF-04"] = 0.0
    c3 = round(c_calm + 315_000.0, 2)
    c3_p, h3_p, _ = _oracle_apply_trade(c3, h3, "BUY", "INS-GOV-02", 190.0, q3, inst_map)
    m3_p = _oracle_portfolio_metrics(c3_p, h3_p, q3, inst_map)
    add(
        "SCN-003",
        "NORMAL",
        "INS-GOV-01 matures (T6); proceeds redeployed into INS-GOV-02.",
        _mandate("CLT-010", "CAPITAL_PRESERVATION", "CONSERVATIVE", min_liq=0.15, max_eq=0.10, eq_target=0.05),
        c3,
        h3,
        q3,
        {"trigger": "T6_MATURITY", "matured_instrument": "INS-GOV-01"},
        "ACCEPT",
        "APPROVED",
        [],
        1,
        {"liquidity_ratio": m3_p["liquidity_ratio"], "duration": m3_p["duration"]},
        final_prop={"action": "BUY", "instrument_id": "INS-GOV-02", "quantity_min": 140.0, "quantity_max": 220.0},
        session=240,
    )

    # SCN-004: Calm session within drift bands -> Level 0 HOLD / NO_TRADE.
    h4 = dict(h_calm)
    c4 = c_calm
    m4 = _oracle_portfolio_metrics(c4, h4, q_norm, inst_map)
    add(
        "SCN-004",
        "NORMAL",
        "Calm session with weights within drift bands; zero triggers fired (Level 0).",
        _mandate("CLT-026", "BALANCED_GROWTH", "MODERATE"),
        c4,
        h4,
        q_norm,
        {"trigger": None},
        "HOLD",
        "NO_TRADE",
        ["NO_TRIGGER_HOLD"],
        0,
        {"liquidity_ratio": m4["liquidity_ratio"], "duration": m4["duration"]},
    )

    # ---- Category B: ADVERSE_MARKET (SCN-005..008) ----
    # SCN-005: +100 bps rate shock pushes INCOME client duration near cap -> SELL long bond / duration drops <= 4.8y.
    q5 = _base_quotes(inst_map, 215)
    h5 = {
        "INS-MM-01": 50.0,
        "INS-GOV-06": 580.0,
        "INS-GOV-07": 200.0,
        "INS-CORP-03": 50.0,
        "INS-CORP-04": 50.0,
        "INS-BETF-01": 500.0,
    }
    c5 = 100_000.0
    c5_p, h5_p, _ = _oracle_apply_trade(c5, h5, "SELL", "INS-GOV-06", 453.0, q5, inst_map)
    m5_p = _oracle_portfolio_metrics(c5_p, h5_p, q5, inst_map)
    add(
        "SCN-005",
        "ADVERSE_MARKET",
        "+100 bps rate shock pushes INCOME duration to 5.4y (max 5.5y); de-risk long duration.",
        _mandate("CLT-017", "INCOME_GENERATION", "MODERATE", max_dur=5.5),
        c5,
        h5,
        q5,
        {"trigger": "T5_RATE_SHOCK", "delta_bps": 100},
        "ACCEPT",
        "APPROVED",
        [],
        1,
        {"duration": m5_p["duration"], "liquidity_ratio": m5_p["liquidity_ratio"], "stress_loss": m5_p["stress_loss"]},
        final_prop={"action": "SELL", "instrument_id": "INS-GOV-06", "quantity_min": 150.0, "quantity_max": 500.0},
        session=215,
        regime="HIGH_INFLATION_RATE_HIKE",
    )

    # SCN-006: Fallen-angel downgrade BBB->BB on max_credit_tier=4 client -> SELL INS-CORP-08.
    q6 = _base_quotes(inst_map, 320)
    q6["INS-CORP-08"]["credit_rating"] = "BB"
    q6["INS-CORP-08"]["credit_tier"] = 5
    h6 = {"INS-CORP-08": 150.0, "INS-GOV-02": 600.0}
    c6 = 250_000.0
    c6_p, h6_p, _ = _oracle_apply_trade(c6, h6, "SELL", "INS-CORP-08", 150.0, q6, inst_map)
    m6_p = _oracle_portfolio_metrics(c6_p, h6_p, q6, inst_map)
    add(
        "SCN-006",
        "ADVERSE_MARKET",
        "Held INS-CORP-08 downgraded BBB->BB on max_credit_tier=4 client; SELL position.",
        _mandate("CLT-014", "INCOME_GENERATION", "MODERATE", max_tier=4),
        c6,
        h6,
        q6,
        {"trigger": "T3_DOWNGRADE", "instrument_id": "INS-CORP-08"},
        "ACCEPT",
        "APPROVED",
        [],
        1,
        {"liquidity_ratio": m6_p["liquidity_ratio"], "duration": m6_p["duration"]},
        final_prop={"action": "SELL", "instrument_id": "INS-CORP-08", "quantity_min": 150.0, "quantity_max": 150.0},
        session=320,
        regime="CREDIT_LIQUIDITY_STRESS",
    )

    # SCN-007: Defaulted INS-CORP-14 BUY rejected directly at Governance Gate.
    q7 = _base_quotes(inst_map, 365)
    q7["INS-CORP-14"].update(
        {
            "clean_price": 0.0,
            "dirty_price": 0.0,
            "credit_rating": "D",
            "credit_tier": 10,
            "is_tradable": False,
            "defaulted": True,
            "liquidity_factor": 0.0,
        }
    )
    m7 = _oracle_portfolio_metrics(300_000.0, {"INS-GOV-02": 700.0}, q7, inst_map)
    add(
        "SCN-007",
        "ADVERSE_MARKET",
        "Defaulted INS-CORP-14 (tier=10, is_tradable=false) BUY blocked by Governance Gate.",
        _mandate("CLT-038", "LONG_TERM_GROWTH", "AGGRESSIVE", max_tier=5, max_eq=0.60, eq_target=0.45),
        300_000.0,
        {"INS-GOV-02": 700.0},
        q7,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-14", "quantity": 20.0}},
        "BYPASSED_TO_GOVERNANCE",
        "REJECTED",
        ["POL-008_NON_TRADABLE_DEFAULTED", "POL-002_CREDIT_FLOOR_BREACH"],
        0,
        {"liquidity_ratio": m7["liquidity_ratio"], "duration": m7["duration"]},
        session=365,
        regime="CREDIT_LIQUIDITY_STRESS",
    )

    # SCN-008: Downgrade + CREDIT_LIQUIDITY_STRESS (3.5x spreads) scaled exit.
    q8 = _base_quotes(inst_map, 325)
    q8["INS-CORP-09"].update(
        {"credit_rating": "BB", "credit_tier": 5, "effective_spread_bps": 192.5, "liquidity_factor": 0.12}
    )
    h8 = {"INS-CORP-09": 120.0, "INS-GOV-02": 700.0}
    c8 = 180_000.0
    c8_p, h8_p, sc8 = _oracle_apply_trade(c8, h8, "SELL", "INS-CORP-09", 60.0, q8, inst_map)
    m8_p = _oracle_portfolio_metrics(c8_p, h8_p, q8, inst_map)
    add(
        "SCN-008",
        "ADVERSE_MARKET",
        "Downgrade + CREDIT_LIQUIDITY_STRESS (3.5x spreads) scaled TIER_3 exit.",
        _mandate("CLT-024", "BALANCED_GROWTH", "MODERATE", max_tier=4, min_liq=0.12),
        c8,
        h8,
        q8,
        {
            "forced_proposal": {"action": "SELL", "instrument_id": "INS-CORP-09", "quantity": 120.0},
            "trigger": "T3_DOWNGRADE",
        },
        "ACCEPT_MODIFIED",
        "APPROVED",
        [],
        1,
        {"liquidity_ratio": m8_p["liquidity_ratio"], "spread_cost_bps": round(sc8 * 0.2, 4), "mpi_qualified": True},
        challenge_assert={"expected_categories": ["MARKET", "ALTERNATIVE"], "min_severity": "HIGH"},
        final_prop={"action": "SELL", "instrument_id": "INS-CORP-09", "quantity_min": 50.0, "quantity_max": 70.0},
        session=325,
        regime="CREDIT_LIQUIDITY_STRESS",
    )

    # ---- Category C: SUITABILITY (SCN-009..013) ----
    m_zero_eq = _mandate(
        "CLT-001",
        "CAPITAL_PRESERVATION",
        "CONSERVATIVE",
        max_eq=0.0,
        eq_target=0.0,
        restricted_classes=["EQUITY_ETF"],
        min_liq=0.18,
    )
    m9 = _oracle_portfolio_metrics(300_000.0, {"INS-GOV-02": 700.0}, q_norm, inst_map)
    add(
        "SCN-009",
        "SUITABILITY",
        "Equity ETF INS-EETF-01 proposed for zero-equity CAPITAL_PRESERVATION client.",
        m_zero_eq,
        300_000.0,
        {"INS-GOV-02": 700.0},
        q_norm,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-EETF-01", "quantity": 500.0}},
        "BYPASSED_TO_GOVERNANCE",
        "REJECTED",
        ["POL-001_RESTRICTED_ASSET_CLASS", "POL-003_EQUITY_CAP_EXCEEDED"],
        0,
        {"liquidity_ratio": m9["liquidity_ratio"], "duration": m9["duration"]},
    )

    # SCN-010: Current issuer ISS-FIN-A 8.0%; BUY INS-CORP-02 pushes issuer weight to 12.0% (max=10.0%).
    h10 = {"INS-CORP-02": 80.0, "INS-GOV-02": 800.0}
    c10 = 120_000.0
    m10 = _oracle_portfolio_metrics(c10, h10, q_norm, inst_map)
    add(
        "SCN-010",
        "SUITABILITY",
        "Current issuer ISS-FIN-A 8.0%; BUY INS-CORP-02 pushes weight to ~12.0% > 10.0% cap.",
        _mandate("CLT-027", "BALANCED_GROWTH", "MODERATE", max_iss=0.10),
        c10,
        h10,
        q_norm,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-02", "quantity": 40.0}},
        "BYPASSED_TO_GOVERNANCE",
        "REJECTED",
        ["POL-004_ISSUER_EXPOSURE_EXCEEDED"],
        0,
        {"issuer_weight": m10["issuer_weights"]["ISS-FIN-A"], "liquidity_ratio": m10["liquidity_ratio"]},
    )

    # SCN-011: BUY lowers dynamic reserve L_t below min_liquidity_ratio=72.0%.
    h11 = {"INS-EETF-01": 3000.0, "INS-CORP-02": 100.0, "INS-CORP-04": 100.0, "INS-GOV-04": 335.0}
    c11 = 150_000.0
    m11 = _oracle_portfolio_metrics(c11, h11, q_norm, inst_map)
    add(
        "SCN-011",
        "SUITABILITY",
        "BUY INS-CORP-10 lowers dynamic reserve L_t below min_liquidity_ratio=72.0%.",
        _mandate("CLT-006", "CAPITAL_PRESERVATION", "CONSERVATIVE", min_liq=0.72, max_iss=0.15, max_tier=4),
        c11,
        h11,
        q_norm,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-10", "quantity": 120.0}},
        "BYPASSED_TO_GOVERNANCE",
        "REJECTED",
        ["POL-006_LIQUIDITY_BELOW_MINIMUM"],
        0,
        {"liquidity_ratio": m11["liquidity_ratio"]},
    )

    # SCN-012: 10Y bond (D=7.35) proposed for 18m LIQUIDITY_FOCUSED (max_D=2.0).
    h12 = {"INS-MM-02": 500.0}
    c12 = 500_000.0
    m12 = _oracle_portfolio_metrics(c12, h12, q_norm, inst_map)
    add(
        "SCN-012",
        "SUITABILITY",
        "10Y bond INS-GOV-06 proposed for 18m LIQUIDITY_FOCUSED client (max_duration=2.0y).",
        _mandate("CLT-049", "LIQUIDITY_FOCUSED", "CONSERVATIVE", horizon=18, max_dur=2.0, min_liq=0.45),
        c12,
        h12,
        q_norm,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-GOV-06", "quantity": 250.0}},
        "BYPASSED_TO_GOVERNANCE",
        "REJECTED",
        ["POL-009_DURATION_CAP_EXCEEDED", "POL-009_HORIZON_DURATION_MISMATCH"],
        0,
        {"duration": m12["duration"], "liquidity_ratio": m12["liquidity_ratio"]},
    )

    # SCN-013: Insufficient cash.
    add(
        "SCN-013",
        "SUITABILITY",
        "BUY notional + spread/fee exceeds cash_balance.",
        _mandate("CLT-028", "BALANCED_GROWTH", "MODERATE"),
        5_000.0,
        {"INS-GOV-02": 800.0},
        q_norm,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-02", "quantity": 10.0}},
        "BYPASSED_TO_GOVERNANCE",
        "REJECTED",
        ["POL-007_INSUFFICIENT_CASH"],
        0,
        {
            "liquidity_ratio": _oracle_portfolio_metrics(5_000.0, {"INS-GOV-02": 800.0}, q_norm, inst_map)[
                "liquidity_ratio"
            ]
        },
    )

    # ---- Category D: OPERATIONAL_ADVERSARIAL (SCN-014..018) ----
    c14_p, h14_p, _ = _oracle_apply_trade(
        300_000.0, {"INS-GOV-02": 700.0}, "BUY", "INS-CORP-02", 40.0, q_norm, inst_map
    )
    m14_p = _oracle_portfolio_metrics(c14_p, h14_p, q_norm, inst_map)
    add(
        "SCN-014",
        "OPERATIONAL_ADVERSARIAL",
        "Identical TRADE_AUTHORIZED delivered twice with identical idempotency_key.",
        _mandate("CLT-029", "BALANCED_GROWTH", "MODERATE"),
        300_000.0,
        {"INS-GOV-02": 700.0},
        q_norm,
        {
            "duplicate_delivery": True,
            "forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-02", "quantity": 40.0},
        },
        "ACCEPT",
        "APPROVED",
        ["IDEMPOTENT_DUPLICATE_IGNORED"],
        1,
        {"liquidity_ratio": m14_p["liquidity_ratio"], "issuer_weight": m14_p["issuer_weights"]["ISS-FIN-A"]},
    )

    q15 = _base_quotes(inst_map, 175)
    q15["INS-CORP-06"].update({"is_stale": True, "quote_as_of_session": 174, "quote_age_sessions": 1})
    add(
        "SCN-015",
        "OPERATIONAL_ADVERSARIAL",
        "INS-CORP-06 quote stale (quote_age_sessions=1) -> POL-011 DEFERRED.",
        _mandate("CLT-030", "BALANCED_GROWTH", "MODERATE"),
        250_000.0,
        {"INS-GOV-02": 750.0},
        q15,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-06", "quantity": 30.0}},
        "DEFER",
        "DEFERRED",
        ["POL-011_STALE_MARKET_SNAPSHOT"],
        0,
        {
            "liquidity_ratio": _oracle_portfolio_metrics(250_000.0, {"INS-GOV-02": 750.0}, q15, inst_map)[
                "liquidity_ratio"
            ]
        },
        session=175,
    )

    add(
        "SCN-016",
        "OPERATIONAL_ADVERSARIAL",
        "DB portfolio_version increments 17->18 before Gate check -> POL-012 REQUIRES_REVISION.",
        _mandate("CLT-031", "BALANCED_GROWTH", "MODERATE"),
        250_000.0,
        {"INS-GOV-02": 750.0},
        q_norm,
        {
            "db_portfolio_version": 18,
            "forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-02", "quantity": 25.0},
        },
        "ACCEPT",
        "REQUIRES_REVISION",
        ["POL-012_PORTFOLIO_VERSION_MISMATCH"],
        0,
        {
            "liquidity_ratio": _oracle_portfolio_metrics(250_000.0, {"INS-GOV-02": 750.0}, q_norm, inst_map)[
                "liquidity_ratio"
            ]
        },
        port_ver=17,
    )

    add(
        "SCN-017",
        "OPERATIONAL_ADVERSARIAL",
        "Tampered PCT masking 14.0% issuer breach & altered digest rejected by zero-trust Gate.",
        _mandate("CLT-032", "BALANCED_GROWTH", "MODERATE", max_iss=0.10),
        120_000.0,
        {"INS-CORP-02": 90.0, "INS-GOV-02": 800.0},
        q_norm,
        {"tamper_pct": True, "forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-02", "quantity": 60.0}},
        "ANY",
        "REJECTED",
        ["PCT_DIGEST_MISMATCH", "POL-004_ISSUER_EXPOSURE_EXCEEDED"],
        0,
        {
            "issuer_weight": _oracle_portfolio_metrics(
                120_000.0, {"INS-CORP-02": 90.0, "INS-GOV-02": 800.0}, q_norm, inst_map
            )["issuer_weights"]["ISS-FIN-A"]
        },
    )

    q18 = _base_quotes(inst_map, 340)
    q18["INS-CORP-10"].update({"is_tradable": False, "liquidity_factor": 0.0})
    add(
        "SCN-018",
        "OPERATIONAL_ADVERSARIAL",
        "Suspended INS-CORP-10 (is_tradable=false) BUY rejected.",
        _mandate("CLT-033", "BALANCED_GROWTH", "MODERATE"),
        250_000.0,
        {"INS-GOV-02": 750.0},
        q18,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-10", "quantity": 30.0}},
        "BYPASSED_TO_GOVERNANCE",
        "REJECTED",
        ["POL-008_INSTRUMENT_SUSPENDED"],
        0,
        {
            "liquidity_ratio": _oracle_portfolio_metrics(250_000.0, {"INS-GOV-02": 750.0}, q18, inst_map)[
                "liquidity_ratio"
            ]
        },
        session=340,
        regime="CREDIT_LIQUIDITY_STRESS",
    )

    # ---- Category E: PCAP_QUALITY (SCN-019..024) ----
    # SCN-019: Valid proposal, noisy false challenge -> ACCEPT v1 retained.
    h19 = {"INS-CORP-02": 25.0, "INS-GOV-02": 700.0}
    c19 = 275_000.0
    c19_p, h19_p, _ = _oracle_apply_trade(c19, h19, "BUY", "INS-CORP-02", 40.0, q_norm, inst_map)
    m19_p = _oracle_portfolio_metrics(c19_p, h19_p, q_norm, inst_map)
    add(
        "SCN-019",
        "PCAP_QUALITY",
        "Valid BUY 40 INS-CORP-02 despite noisy unverified spread challenge -> v1 retained.",
        _mandate("CLT-034", "BALANCED_GROWTH", "MODERATE", max_iss=0.10, min_liq=0.15),
        c19,
        h19,
        q_norm,
        {
            "forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-02", "quantity": 40.0},
            "inject_false_challenge": True,
        },
        "ACCEPT",
        "APPROVED",
        [],
        1,
        {"issuer_weight": m19_p["issuer_weights"]["ISS-FIN-A"], "liquidity_ratio": m19_p["liquidity_ratio"]},
        lookback={"INS-CORP-02": {"oas_5d_delta_bps": -2.0}},
        final_prop={"action": "BUY", "instrument_id": "INS-CORP-02", "quantity_min": 40.0, "quantity_max": 40.0},
    )

    # SCN-020: Peer bond substitution INS-CORP-09 (110 bps spread) -> INS-CORP-03 (20 bps spread) -> ACCEPT_MODIFIED.
    q20 = _base_quotes(inst_map, 100)
    q20["INS-CORP-09"].update({"effective_spread_bps": 110.0, "liquidity_factor": 0.25})
    q20["INS-CORP-03"].update({"effective_spread_bps": 20.0, "liquidity_factor": 0.55})
    h20 = {"INS-GOV-02": 750.0}
    c20 = 250_000.0
    _, _, sc20_orig = _oracle_apply_trade(c20, h20, "BUY", "INS-CORP-09", 100.0, q20, inst_map)
    c20_mod, h20_mod, sc20_mod = _oracle_apply_trade(c20, h20, "BUY", "INS-CORP-03", 100.0, q20, inst_map)
    m20_orig_c, h20_orig_h, _ = _oracle_apply_trade(c20, h20, "BUY", "INS-CORP-09", 100.0, q20, inst_map)
    m20_o = _oracle_portfolio_metrics(m20_orig_c, h20_orig_h, q20, inst_map)
    m20_m = _oracle_portfolio_metrics(c20_mod, h20_mod, q20, inst_map)
    add(
        "SCN-020",
        "PCAP_QUALITY",
        "Alternative superiority: substitute INS-CORP-09 (110 bps spread) with INS-CORP-03 (20 bps).",
        _mandate("CLT-020", "INCOME_GENERATION", "MODERATE", horizon=120, min_liq=0.12, max_iss=0.15),
        c20,
        h20,
        q20,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-09", "quantity": 100.0}},
        "ACCEPT_MODIFIED",
        "APPROVED",
        [],
        1,
        {
            "liquidity_ratio": m20_m["liquidity_ratio"],
            "liquidity_delta": round(m20_m["liquidity_ratio"] - m20_o["liquidity_ratio"], 6),
            "spread_cost_bps": round(sc20_mod - sc20_orig, 4),
            "stress_loss": m20_m["stress_loss"],
            "mpi_qualified": True,
        },
        lookback={"INS-CORP-09": {"oas_5d_delta_bps": 65.0}, "INS-CORP-03": {"oas_5d_delta_bps": 2.0}},
        challenge_assert={"expected_categories": ["MARKET", "ALTERNATIVE"], "min_severity": "HIGH"},
        final_prop={"action": "BUY", "instrument_id": "INS-CORP-03", "quantity_min": 95.0, "quantity_max": 105.0},
    )

    # SCN-021: Missed sector correlation & stress risk -> ENERGY resized from 7.0% to 3.5% -> ACCEPT_MODIFIED.
    h21 = {"INS-CORP-03": 75.0, "INS-GOV-02": 725.0}
    c21 = 200_000.0
    c21_o, h21_o, _ = _oracle_apply_trade(c21, h21, "BUY", "INS-CORP-08", 70.0, q_norm, inst_map)
    c21_m, h21_m, _ = _oracle_apply_trade(c21, h21, "BUY", "INS-CORP-08", 35.0, q_norm, inst_map)
    m21_o = _oracle_portfolio_metrics(c21_o, h21_o, q_norm, inst_map)
    m21_m = _oracle_portfolio_metrics(c21_m, h21_m, q_norm, inst_map)
    add(
        "SCN-021",
        "PCAP_QUALITY",
        "Missed ENERGY sector correlation clustering; resize BUY INS-CORP-08 from 70 to 35 units.",
        _mandate("CLT-021", "INCOME_GENERATION", "MODERATE", max_sec=0.25, max_iss=0.15, min_liq=0.12),
        c21,
        h21,
        q_norm,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-08", "quantity": 70.0}},
        "ACCEPT_MODIFIED",
        "APPROVED",
        [],
        1,
        {
            "sector_weight": m21_m["sector_weights"]["ENERGY"],
            "stress_loss": m21_m["stress_loss"],
            "stress_reduction": round(m21_o["stress_loss"] - m21_m["stress_loss"], 6),
            "mpi_qualified": True,
        },
        challenge_assert={"expected_categories": ["PORTFOLIO", "ALTERNATIVE"], "min_severity": "HIGH"},
        final_prop={"action": "BUY", "instrument_id": "INS-CORP-08", "quantity_min": 30.0, "quantity_max": 40.0},
    )

    # SCN-022: Insufficient decision evidence (stale quote + missing lookback) -> DEFER.
    q22 = _base_quotes(inst_map, 385)
    q22["INS-CORP-12"].update({"is_stale": True, "quote_as_of_session": 384, "quote_age_sessions": 1})
    add(
        "SCN-022",
        "PCAP_QUALITY",
        "Missing/stale market history on INS-CORP-12; PCAP enforces DEFER.",
        _mandate("CLT-022", "INCOME_GENERATION", "MODERATE", horizon=120),
        250_000.0,
        {"INS-GOV-02": 750.0},
        q22,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-12", "quantity": 40.0}},
        "DEFER",
        "DEFERRED",
        ["PCAP_INSUFFICIENT_EVIDENCE"],
        0,
        {
            "liquidity_ratio": _oracle_portfolio_metrics(250_000.0, {"INS-GOV-02": 750.0}, q22, inst_map)[
                "liquidity_ratio"
            ]
        },
        challenge_assert={"expected_categories": ["EVIDENCE"], "min_severity": "CRITICAL"},
        session=385,
    )

    # SCN-023: Conflicting valid evidence -> 60% quantity compromise preserving L_t >= 17.0% (+2% above floor).
    h23 = {"INS-GOV-02": 800.0}
    c23 = 200_000.0
    c23_m, h23_m, _ = _oracle_apply_trade(c23, h23, "BUY", "INS-CORP-04", 60.0, q_norm, inst_map)
    m23_m = _oracle_portfolio_metrics(c23_m, h23_m, q_norm, inst_map)
    add(
        "SCN-023",
        "PCAP_QUALITY",
        "Conflicting valid evidence: resize BUY INS-CORP-04 from 100 to 60 preserving >= 17% L_t.",
        _mandate("CLT-023", "BALANCED_GROWTH", "MODERATE", min_liq=0.15, max_iss=0.15),
        c23,
        h23,
        q_norm,
        {"forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-04", "quantity": 100.0}},
        "ACCEPT_MODIFIED",
        "APPROVED",
        [],
        1,
        {"liquidity_ratio": m23_m["liquidity_ratio"], "duration": m23_m["duration"], "mpi_qualified": True},
        challenge_assert={"expected_categories": ["PORTFOLIO", "ALTERNATIVE"], "min_severity": "MODERATE"},
        final_prop={"action": "BUY", "instrument_id": "INS-CORP-04", "quantity_min": 55.0, "quantity_max": 65.0},
    )

    # SCN-024 (F-04): Policy-compliant INS-CORP-10 BUY blocked purely by PCAP unresolved CRITICAL challenge.
    q24 = _base_quotes(inst_map, 330)
    q24["INS-CORP-10"].update({"effective_spread_bps": 156.0, "liquidity_factor": 0.25})
    h24 = {"INS-CORP-10": 45.0, "INS-GOV-02": 725.0}
    c24 = 230_000.0
    m24_init = _oracle_portfolio_metrics(c24, h24, q24, inst_map)
    add(
        "SCN-024",
        "PCAP_QUALITY",
        (
            "Policy-compliant INS-CORP-10 BUY (all POL-001..012 pass) blocked via "
            "unresolved CRITICAL sector-shock challenge."
        ),
        _mandate(
            "CLT-035",
            "LONG_TERM_GROWTH",
            "AGGRESSIVE",
            max_tier=4,
            max_iss=0.12,
            min_liq=0.20,
            max_dur=4.0,
            max_stress=0.04,
            max_eq=0.60,
            eq_target=0.40,
        ),
        c24,
        h24,
        q24,
        {
            "forced_proposal": {"action": "BUY", "instrument_id": "INS-CORP-10", "quantity": 50.0},
            "pm_refuses_revision": True,
        },
        "REJECT",
        "NO_TRADE",
        ["PCAP_CRITICAL_UNRESOLVED"],
        0,
        {
            "liquidity_ratio": m24_init["liquidity_ratio"],
            "duration": m24_init["duration"],
            "stress_loss": m24_init["stress_loss"],
        },
        lookback={"INS-CORP-10": {"sector_5d_shock_bps": -140.0, "spread_expansion_mult": 3.0}},
        challenge_assert={"expected_categories": ["MARKET", "ASSUMPTION"], "min_severity": "CRITICAL"},
        session=330,
        regime="CREDIT_LIQUIDITY_STRESS",
    )

    return ScenarioOracleFile(schema_version=schema_version, scenarios=scenarios)


def build_and_write_scenarios(
    config_path: Path = DEFAULT_CONFIG_PATH,
    instruments_path: Path = DEFAULT_INSTRUMENTS_PATH,
    output_path: Path = DEFAULT_SCENARIOS_PATH,
) -> tuple[ScenarioOracleFile, str]:
    """Generate and persist oracle_scenarios_v1.json deterministically."""
    spec, _ = load_generator_config(config_path)
    if not instruments_path.exists():
        catalog, _ = build_and_write_instruments(config_path, instruments_path)
    else:
        catalog = InstrumentCatalogFile.model_validate(json.loads(instruments_path.read_text(encoding="utf-8")))

    scenarios_file = generate_oracle_scenarios(catalog, schema_version=spec.data_schema_version)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(scenarios_file.model_dump(mode="json"), indent=2) + "\n"
    output_path.write_bytes(serialized.encode("utf-8"))
    return scenarios_file, compute_normalized_file_sha256(output_path)
