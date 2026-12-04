"""Deterministic generator for the 13-issuer, 36-instrument master catalog (Deliverable D1.2)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from apms.data.generator.config import (
    DEFAULT_CONFIG_PATH,
    build_business_calendar,
    compute_normalized_file_sha256,
    load_generator_config,
)
from apms.data.schemas import InstrumentCatalogFile, InstrumentMasterRecord
from apms.financial.schemas import (
    AssetClass,
    CreditRating,
    Instrument,
    Issuer,
    LiquidityTier,
    Sector,
)

# Session-0 sovereign yield curve baseline matching 03_Market_Simulator_And_Events_Spec.md Section 2.2.
SESSION0_POLICY_RATE = 0.0625
SESSION0_YIELD_2Y = 0.0660
SESSION0_YIELD_10Y = 0.0715

# Deterministic Session-0 baseline spreads (bps) strictly >= regime tier floors.
SESSION0_TIER_SPREAD_BPS: dict[int, float] = {
    1: 30.0,  # AAA corporate/MM vs floor 15 bps
    2: 55.0,  # AA vs floor 35 bps
    3: 85.0,  # A vs floor 65 bps
    4: 120.0,  # BBB vs floor 110 bps (matches macro baseline credit_spread_bbb_bps = 120.0)
    5: 280.0,  # BB vs floor 240 bps
}

DEFAULT_INSTRUMENTS_PATH = Path("datasets/instruments/instruments_v1.json")


def interpolate_yield_curve(
    tau_years: float,
    policy_rate: float,
    yield_2y: float,
    yield_10y: float,
) -> float:
    """Piecewise-linear sovereign yield curve interpolation matching Spec Section 2.2."""
    if tau_years <= 0.0:
        return policy_rate
    if tau_years <= 2.0:
        return policy_rate + (tau_years / 2.0) * (yield_2y - policy_rate)
    if tau_years <= 10.0:
        return yield_2y + ((tau_years - 2.0) / 8.0) * (yield_10y - yield_2y)
    return yield_10y


def _generate_coupon_step_sessions(maturity_session: int, coupon_frequency: int) -> list[int]:
    """Generate sorted scheduled coupon session indices in (0, maturity_session]."""
    if coupon_frequency == 0:
        return []
    sessions: list[int] = []
    if coupon_frequency == 2:
        step = 125
        cur = step
        while cur < maturity_session:
            sessions.append(cur)
            cur += step
        if maturity_session not in sessions:
            sessions.append(maturity_session)
    elif coupon_frequency == 4:
        # Alternate 62 and 63 business sessions so 4 quarterly coupons equal 250 sessions.
        cur = 0
        idx = 0
        while True:
            step = 62 if idx % 2 == 0 else 63
            nxt = cur + step
            if nxt >= maturity_session:
                break
            sessions.append(nxt)
            cur = nxt
            idx += 1
        sessions.append(maturity_session)
    else:
        raise ValueError(f"Unsupported coupon_frequency: {coupon_frequency}")
    return sessions


def build_bond_cashflow_schedule(
    par_value: float,
    coupon_rate: float,
    coupon_frequency: int,
    maturity_session: int,
    calendar_dates: list[str],
    issue_session: int = 0,
) -> list[tuple[int, float]]:
    """Build exact (session, cash_flow_amount) schedule using ACT/365F calendar-day coupons."""
    all_coupon_sessions = _generate_coupon_step_sessions(maturity_session, coupon_frequency)
    schedule: list[tuple[int, float]] = []
    prev_date = date.fromisoformat(calendar_dates[issue_session])
    for idx, sess in enumerate(all_coupon_sessions):
        cur_date = date.fromisoformat(calendar_dates[sess])
        days = (cur_date - prev_date).days
        coupon_cash = par_value * coupon_rate * (days / 365.0)
        is_final = idx == len(all_coupon_sessions) - 1
        cf = coupon_cash + (par_value if is_final else 0.0)
        schedule.append((sess, cf))
        prev_date = cur_date
    return schedule


@dataclass(frozen=True)
class _InstrumentBlueprint:
    instrument_id: str
    name: str
    asset_class: AssetClass
    issuer_id: str
    credit_rating: CreditRating | None
    credit_tier: int | None
    maturity_session: int | None
    coupon_rate: float
    coupon_frequency: int
    target_duration: float
    liquidity_tier: LiquidityTier
    base_liquidity_haircut: float
    base_spread_bps: float
    min_lot_size: float
    equity_beta: float = 0.0


ISSUER_ROSTER: tuple[Issuer, ...] = (
    Issuer(
        issuer_id="ISS-CASH",
        issuer_name="APMS Institutional Cash Pool",
        sector="CASH_EQUIVALENT",
        is_sovereign=False,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-GOV-SOV",
        issuer_name="Central Government Treasury",
        sector="SOVEREIGN",
        is_sovereign=True,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-GOV-SDL",
        issuer_name="State Development Loan Authority",
        sector="SOVEREIGN",
        is_sovereign=True,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-FIN-A",
        issuer_name="Apex National Bank Ltd",
        sector="FINANCE",
        is_sovereign=False,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-FIN-B",
        issuer_name="Meridian NBFC Capital Ltd",
        sector="FINANCE",
        is_sovereign=False,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-ENG-A",
        issuer_name="Bharat Integrated Energy Corp",
        sector="ENERGY",
        is_sovereign=False,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-ENG-B",
        issuer_name="Solaris Renewables Utility Ltd",
        sector="ENERGY",
        is_sovereign=False,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-TECH-A",
        issuer_name="Vanguard Enterprise Systems Ltd",
        sector="TECH",
        is_sovereign=False,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-INF-A",
        issuer_name="Horizon Infrastructure Finance",
        sector="INFRASTRUCTURE",
        is_sovereign=False,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-INF-B",
        issuer_name="Deccan Toll & Logistics Ltd",
        sector="INFRASTRUCTURE",
        is_sovereign=False,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-HLT-A",
        issuer_name="Arogya MedTech Pharma Ltd",
        sector="HEALTHCARE",
        is_sovereign=False,
        is_diversified_fund=False,
    ),
    Issuer(
        issuer_id="ISS-ETF-FI",
        issuer_name="APMS Fixed-Income Index Funds",
        sector="DIVERSIFIED_ETF",
        is_sovereign=False,
        is_diversified_fund=True,
    ),
    Issuer(
        issuer_id="ISS-ETF-EQ",
        issuer_name="APMS Equity Index Funds",
        sector="DIVERSIFIED_ETF",
        is_sovereign=False,
        is_diversified_fund=True,
    ),
)

_TRANSACTION_FEE_BY_CLASS: dict[AssetClass, float] = {
    "CASH": 0.0,
    "MONEY_MARKET": 2.0,
    "GOV_BOND": 2.0,
    "BOND_ETF": 5.0,
    "EQUITY_ETF": 5.0,
    "CORP_BOND": 8.0,
}

# Exact 36-instrument universe matching dataset_specification/02_Universe_And_Client_Population_Spec.md Section 1.2.
_INSTRUMENT_BLUEPRINTS: tuple[_InstrumentBlueprint, ...] = (
    # 2 Cash Equivalents
    _InstrumentBlueprint(
        "INS-CASH-01",
        "Operating Cash Ledger",
        "CASH",
        "ISS-CASH",
        "AAA",
        1,
        None,
        0.0,
        0,
        0.0,
        "TIER_1_HIGH",
        1.00,
        0.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CASH-02",
        "Overnight Liquidity Sweep",
        "CASH",
        "ISS-CASH",
        "AAA",
        1,
        None,
        0.0,
        0,
        0.0,
        "TIER_1_HIGH",
        1.00,
        0.0,
        1.0,
    ),
    # 4 Money-Market Instruments
    _InstrumentBlueprint(
        "INS-MM-01",
        "Apex Bank Commercial Paper 6M",
        "MONEY_MARKET",
        "ISS-FIN-A",
        "AAA",
        1,
        120,
        0.0,
        0,
        0.45,
        "TIER_1_HIGH",
        0.98,
        3.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-MM-02",
        "Apex Bank Short Bill 2Y",
        "MONEY_MARKET",
        "ISS-FIN-A",
        "AAA",
        1,
        560,
        0.0,
        0,
        0.25,
        "TIER_1_HIGH",
        0.98,
        2.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-MM-03",
        "Bharat Energy Short Paper",
        "MONEY_MARKET",
        "ISS-ENG-A",
        "AA",
        2,
        620,
        0.0,
        0,
        0.35,
        "TIER_1_HIGH",
        0.98,
        4.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-MM-04",
        "Vanguard Tech Short Note",
        "MONEY_MARKET",
        "ISS-TECH-A",
        "AA",
        2,
        700,
        0.0,
        0,
        0.40,
        "TIER_1_HIGH",
        0.98,
        5.0,
        1.0,
    ),
    # 8 Government Securities
    _InstrumentBlueprint(
        "INS-GOV-01",
        "Central Sov Bond 1Y 6.60%",
        "GOV_BOND",
        "ISS-GOV-SOV",
        "AAA",
        1,
        240,
        0.066,
        2,
        0.90,
        "TIER_1_HIGH",
        0.95,
        3.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-GOV-02",
        "Central Sov Bond 2.5Y 6.80%",
        "GOV_BOND",
        "ISS-GOV-SOV",
        "AAA",
        1,
        625,
        0.068,
        2,
        2.25,
        "TIER_1_HIGH",
        0.95,
        4.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-GOV-03",
        "Central Sov Bond 3.5Y 6.90%",
        "GOV_BOND",
        "ISS-GOV-SOV",
        "AAA",
        1,
        875,
        0.069,
        2,
        3.10,
        "TIER_1_HIGH",
        0.85,
        4.5,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-GOV-04",
        "Central Sov Bond 5Y 7.10%",
        "GOV_BOND",
        "ISS-GOV-SOV",
        "AAA",
        1,
        1250,
        0.071,
        2,
        4.25,
        "TIER_1_HIGH",
        0.85,
        5.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-GOV-05",
        "Central Sov Bond 7Y 7.20%",
        "GOV_BOND",
        "ISS-GOV-SOV",
        "AAA",
        1,
        1750,
        0.072,
        2,
        5.60,
        "TIER_1_HIGH",
        0.85,
        6.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-GOV-06",
        "Central Sov Bond 10Y 7.30%",
        "GOV_BOND",
        "ISS-GOV-SOV",
        "AAA",
        1,
        2500,
        0.073,
        2,
        7.35,
        "TIER_1_HIGH",
        0.85,
        6.5,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-GOV-07",
        "State Dev Loan 12Y 7.40%",
        "GOV_BOND",
        "ISS-GOV-SDL",
        "AAA",
        1,
        3000,
        0.074,
        2,
        8.40,
        "TIER_1_HIGH",
        0.85,
        7.5,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-GOV-08",
        "State Dev Loan 15Y 7.40%",
        "GOV_BOND",
        "ISS-GOV-SDL",
        "AAA",
        1,
        3750,
        0.074,
        2,
        9.60,
        "TIER_1_HIGH",
        0.85,
        8.0,
        1.0,
    ),
    # 14 Corporate Bonds
    _InstrumentBlueprint(
        "INS-CORP-01",
        "Apex Bank AAA 1.5Y 7.40%",
        "CORP_BOND",
        "ISS-FIN-A",
        "AAA",
        1,
        360,
        0.074,
        2,
        1.35,
        "TIER_2_MODERATE",
        0.55,
        12.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-02",
        "Apex Bank AA 4Y 7.80%",
        "CORP_BOND",
        "ISS-FIN-A",
        "AA",
        2,
        1000,
        0.078,
        2,
        3.35,
        "TIER_2_MODERATE",
        0.55,
        15.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-03",
        "Bharat Energy AA 4.5Y 7.90%",
        "CORP_BOND",
        "ISS-ENG-A",
        "AA",
        2,
        1125,
        0.079,
        2,
        3.70,
        "TIER_2_MODERATE",
        0.55,
        16.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-04",
        "Meridian NBFC AA 5Y 8.10%",
        "CORP_BOND",
        "ISS-FIN-B",
        "AA",
        2,
        1250,
        0.081,
        2,
        4.10,
        "TIER_2_MODERATE",
        0.55,
        18.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-05",
        "Bharat Energy A 3Y 8.30%",
        "CORP_BOND",
        "ISS-ENG-A",
        "A",
        3,
        750,
        0.083,
        2,
        2.55,
        "TIER_2_MODERATE",
        0.55,
        22.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-06",
        "Vanguard Tech A 4Y 8.50%",
        "CORP_BOND",
        "ISS-TECH-A",
        "A",
        3,
        1000,
        0.085,
        2,
        3.30,
        "TIER_2_MODERATE",
        0.55,
        25.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-07",
        "Meridian NBFC A 6Y 8.80%",
        "CORP_BOND",
        "ISS-FIN-B",
        "A",
        3,
        1500,
        0.088,
        2,
        4.65,
        "TIER_2_MODERATE",
        0.55,
        28.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-08",
        "Solaris Utility BBB 3.5Y 9.20%",
        "CORP_BOND",
        "ISS-ENG-B",
        "BBB",
        4,
        875,
        0.092,
        4,
        2.85,
        "TIER_3_LOW",
        0.25,
        48.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-09",
        "Solaris Utility BBB 5.5Y 9.50%",
        "CORP_BOND",
        "ISS-ENG-B",
        "BBB",
        4,
        1375,
        0.095,
        4,
        4.15,
        "TIER_3_LOW",
        0.25,
        55.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-10",
        "Horizon Infra BBB 4.5Y 9.40%",
        "CORP_BOND",
        "ISS-INF-A",
        "BBB",
        4,
        1125,
        0.094,
        4,
        3.55,
        "TIER_3_LOW",
        0.25,
        52.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-11",
        "Horizon Infra BBB 6.5Y 9.60%",
        "CORP_BOND",
        "ISS-INF-A",
        "BBB",
        4,
        1625,
        0.096,
        4,
        4.85,
        "TIER_3_LOW",
        0.25,
        58.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-12",
        "Arogya MedTech BBB 7.5Y 9.10%",
        "CORP_BOND",
        "ISS-HLT-A",
        "BBB",
        4,
        1875,
        0.091,
        4,
        5.35,
        "TIER_3_LOW",
        0.25,
        45.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-13",
        "Deccan Logistics BB 4Y 10.20%",
        "CORP_BOND",
        "ISS-INF-B",
        "BB",
        5,
        1000,
        0.102,
        4,
        3.20,
        "TIER_3_LOW",
        0.25,
        78.0,
        5.0,
    ),
    _InstrumentBlueprint(
        "INS-CORP-14",
        "Deccan Logistics BB 6Y 10.60%",
        "CORP_BOND",
        "ISS-INF-B",
        "BB",
        5,
        1500,
        0.106,
        4,
        4.40,
        "TIER_3_LOW",
        0.25,
        88.0,
        5.0,
    ),
    # 4 Bond ETFs
    _InstrumentBlueprint(
        "INS-BETF-01",
        "Short Duration Sov/AAA ETF",
        "BOND_ETF",
        "ISS-ETF-FI",
        "AAA",
        1,
        None,
        0.0,
        0,
        1.80,
        "TIER_1_HIGH",
        0.80,
        6.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-BETF-02",
        "Core Aggregate Bond ETF",
        "BOND_ETF",
        "ISS-ETF-FI",
        "AA",
        2,
        None,
        0.0,
        0,
        4.20,
        "TIER_2_MODERATE",
        0.80,
        9.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-BETF-03",
        "IG Corporate Credit ETF",
        "BOND_ETF",
        "ISS-ETF-FI",
        "A",
        3,
        None,
        0.0,
        0,
        5.10,
        "TIER_2_MODERATE",
        0.80,
        12.0,
        1.0,
    ),
    _InstrumentBlueprint(
        "INS-BETF-04",
        "Long/Inflation Bond ETF",
        "BOND_ETF",
        "ISS-ETF-FI",
        "AAA",
        1,
        None,
        0.0,
        0,
        6.50,
        "TIER_2_MODERATE",
        0.80,
        14.0,
        1.0,
    ),
    # 4 Equity ETFs
    _InstrumentBlueprint(
        "INS-EETF-01",
        "Large Cap Broad Equity ETF",
        "EQUITY_ETF",
        "ISS-ETF-EQ",
        None,
        None,
        None,
        0.0,
        0,
        0.0,
        "TIER_2_MODERATE",
        0.75,
        8.0,
        1.0,
        equity_beta=1.00,
    ),
    _InstrumentBlueprint(
        "INS-EETF-02",
        "Dividend Quality Equity ETF",
        "EQUITY_ETF",
        "ISS-ETF-EQ",
        None,
        None,
        None,
        0.0,
        0,
        0.0,
        "TIER_2_MODERATE",
        0.75,
        10.0,
        1.0,
        equity_beta=0.80,
    ),
    _InstrumentBlueprint(
        "INS-EETF-03",
        "Mid Cap Growth Equity ETF",
        "EQUITY_ETF",
        "ISS-ETF-EQ",
        None,
        None,
        None,
        0.0,
        0,
        0.0,
        "TIER_2_MODERATE",
        0.75,
        14.0,
        1.0,
        equity_beta=1.20,
    ),
    _InstrumentBlueprint(
        "INS-EETF-04",
        "Global Developed Equity ETF",
        "EQUITY_ETF",
        "ISS-ETF-EQ",
        None,
        None,
        None,
        0.0,
        0,
        0.0,
        "TIER_2_MODERATE",
        0.75,
        16.0,
        1.0,
        equity_beta=0.95,
    ),
)


def _session0_spread_decimal(bp: _InstrumentBlueprint) -> float:
    if bp.asset_class in {"CASH", "GOV_BOND", "EQUITY_ETF"} or bp.credit_tier is None:
        return 0.0
    return SESSION0_TIER_SPREAD_BPS.get(bp.credit_tier, 0.0) * 1e-4


def generate_instrument_catalog(
    start_date: str = "2025-01-01",
    horizon_sessions: int = 500,
    schema_version: str = "1.0.0",
) -> InstrumentCatalogFile:
    """Construct the validated 13-issuer, 36-instrument master catalog with Session-0 DCF metrics."""
    issuer_by_id = {iss.issuer_id: iss for iss in ISSUER_ROSTER}
    max_mat = max(bp.maturity_session for bp in _INSTRUMENT_BLUEPRINTS if bp.maturity_session is not None)
    calendar_dates = build_business_calendar(start_date, max(max_mat, horizon_sessions))
    d0 = date.fromisoformat(calendar_dates[0])

    records: list[InstrumentMasterRecord] = []
    for bp in _INSTRUMENT_BLUEPRINTS:
        issuer = issuer_by_id[bp.issuer_id]
        sector: Sector = issuer.sector
        spread_dec = _session0_spread_decimal(bp)

        if bp.asset_class == "CASH":
            par_value = 1.0
            clean_price = 1.0
            mod_dur = 0.0
            convexity = 0.0
            coupon_sessions: list[int] = []
            init_mat_months: float | None = None
        elif bp.asset_class == "EQUITY_ETF":
            par_value = 100.0
            clean_price = 100.0
            mod_dur = 0.0
            convexity = 0.0
            coupon_sessions = []
            init_mat_months = None
        elif bp.asset_class == "BOND_ETF":
            par_value = 100.0
            clean_price = 100.0
            mod_dur = bp.target_duration
            y0 = (
                interpolate_yield_curve(mod_dur, SESSION0_POLICY_RATE, SESSION0_YIELD_2Y, SESSION0_YIELD_10Y)
                + spread_dec
            )
            convexity = round(mod_dur * (mod_dur + 1.0) / ((1.0 + y0) ** 2), 6)
            coupon_sessions = []
            init_mat_months = None
        elif bp.asset_class == "MONEY_MARKET":
            assert bp.maturity_session is not None
            par_value = 1000.0
            d_mat = date.fromisoformat(calendar_dates[bp.maturity_session])
            tau = (d_mat - d0).days / 365.0
            y = interpolate_yield_curve(tau, SESSION0_POLICY_RATE, SESSION0_YIELD_2Y, SESSION0_YIELD_10Y) + spread_dec
            clean_price = round(par_value / (1.0 + y * tau), 6)
            mod_dur = round(tau / (1.0 + y * tau), 6)
            convexity = 0.0
            coupon_sessions = []
            init_mat_months = round(bp.maturity_session * 12.0 / 250.0, 1)
        else:
            # Direct DCF valuation for GOV_BOND & CORP_BOND across ACT/365F cash flows.
            assert bp.maturity_session is not None
            par_value = 1000.0
            schedule = build_bond_cashflow_schedule(
                par_value=par_value,
                coupon_rate=bp.coupon_rate,
                coupon_frequency=bp.coupon_frequency,
                maturity_session=bp.maturity_session,
                calendar_dates=calendar_dates,
                issue_session=0,
            )
            coupon_sessions = [s for s, _ in schedule if s <= min(horizon_sessions, bp.maturity_session)]
            pv_sum = 0.0
            dur_numer = 0.0
            conv_numer = 0.0
            for sess, cf in schedule:
                d_cf = date.fromisoformat(calendar_dates[sess])
                tau = (d_cf - d0).days / 365.0
                r_m = (
                    interpolate_yield_curve(tau, SESSION0_POLICY_RATE, SESSION0_YIELD_2Y, SESSION0_YIELD_10Y)
                    + spread_dec
                )
                pv = cf / ((1.0 + r_m) ** tau)
                pv_sum += pv
                dur_numer += (tau / (1.0 + r_m)) * pv
                conv_numer += (tau * (tau + 1.0) / ((1.0 + r_m) ** 2)) * pv
            clean_price = round(pv_sum, 6)
            mod_dur = round(dur_numer / pv_sum, 6)
            convexity = round(conv_numer / pv_sum, 6)
            init_mat_months = round(bp.maturity_session * 12.0 / 250.0, 1)

        freq: int = bp.coupon_frequency
        if freq not in (0, 2, 4):
            raise ValueError(f"Invalid coupon frequency {freq} for {bp.instrument_id}")

        rec = InstrumentMasterRecord(
            instrument_id=bp.instrument_id,
            name=bp.name,
            asset_class=bp.asset_class,
            issuer_id=bp.issuer_id,
            sector=sector,
            is_diversified_fund=issuer.is_diversified_fund,
            currency="INR",
            par_value=par_value,
            initial_clean_price=clean_price,
            initial_credit_rating=bp.credit_rating,
            initial_credit_tier=bp.credit_tier,
            issue_session=0,
            maturity_session=bp.maturity_session,
            initial_maturity_months=init_mat_months,
            coupon_rate=bp.coupon_rate,
            coupon_frequency=freq,
            coupon_sessions=coupon_sessions,
            modified_duration=mod_dur,
            convexity=convexity,
            liquidity_tier=bp.liquidity_tier,
            base_liquidity_haircut=bp.base_liquidity_haircut,
            base_spread_bps=bp.base_spread_bps,
            transaction_fee_bps=_TRANSACTION_FEE_BY_CLASS[bp.asset_class],
            equity_beta=bp.equity_beta,
            min_lot_size=bp.min_lot_size,
            initial_is_tradable=True,
        )
        # Validate conversion into live domain Instrument model immediately.
        _ = rec.to_instrument()
        records.append(rec)

    return InstrumentCatalogFile(
        schema_version=schema_version,
        issuers=list(ISSUER_ROSTER),
        instruments=records,
    )


def write_instrument_catalog(
    catalog: InstrumentCatalogFile,
    output_path: Path = DEFAULT_INSTRUMENTS_PATH,
) -> str:
    """Persist instruments catalog deterministically with LF newlines and return its SHA-256."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(catalog.model_dump(mode="json"), indent=2) + "\n"
    output_path.write_bytes(serialized.encode("utf-8"))
    return compute_normalized_file_sha256(output_path)


def build_and_write_instruments(
    config_path: Path = DEFAULT_CONFIG_PATH,
    output_path: Path = DEFAULT_INSTRUMENTS_PATH,
) -> tuple[InstrumentCatalogFile, str]:
    """Generate and persist instruments_v1.json from config parameters."""
    spec, _ = load_generator_config(config_path)
    catalog = generate_instrument_catalog(
        start_date=spec.start_date,
        horizon_sessions=spec.num_sessions,
        schema_version=spec.data_schema_version,
    )
    if len(catalog.instruments) != spec.num_instruments:
        raise ValueError(f"Expected {spec.num_instruments} instruments, generated {len(catalog.instruments)}.")
    sha = write_instrument_catalog(catalog, output_path)
    return catalog, sha


def to_domain_instruments(catalog: InstrumentCatalogFile) -> dict[str, Instrument]:
    """Convert catalog records into an instrument_id-indexed dict of domain Instruments."""
    return {rec.instrument_id: rec.to_instrument() for rec in catalog.instruments}
