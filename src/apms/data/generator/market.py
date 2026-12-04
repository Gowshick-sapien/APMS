"""Three-layer correlated 501-snapshot market simulator and DCF pricer (Deliverable D1.4)."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
from scipy.optimize import brentq  # type: ignore[import-untyped]

from apms.data.generator.config import (
    DEFAULT_CONFIG_PATH,
    SeedOrchestrator,
    build_business_calendar,
    load_generator_config,
)
from apms.data.generator.events import (
    DEFAULT_EVENTS_PATH,
    build_and_write_events,
    index_events_by_session,
)
from apms.data.generator.instruments import (
    DEFAULT_INSTRUMENTS_PATH,
    SESSION0_POLICY_RATE,
    SESSION0_TIER_SPREAD_BPS,
    SESSION0_YIELD_2Y,
    SESSION0_YIELD_10Y,
    build_and_write_instruments,
    build_bond_cashflow_schedule,
    interpolate_yield_curve,
    to_domain_instruments,
)
from apms.data.schemas import (
    GeneratorConfigSpec,
    InstrumentCatalogFile,
    RegimeParameterSpec,
)
from apms.financial.schemas import (
    OVERNIGHT_SWEEP_INSTRUMENT_ID,
    CreditRating,
    Instrument,
    InstrumentQuote,
    MarketEvent,
    MarketSnapshot,
    RegimeType,
    SplitTag,
)

DEFAULT_MACRO_PATH = Path("datasets/market/macro_snapshots_v1.parquet")
DEFAULT_QUOTES_PATH = Path("datasets/market/instrument_quotes_v1.parquet")

_SECTOR_SPREAD_BETA: dict[str, float] = {
    "FINANCE": 1.00,
    "TECH": 0.90,
    "HEALTHCARE": 0.85,
    "ENERGY": 1.15,
    "INFRASTRUCTURE": 1.25,
}

_TIER_SPREAD_FLOORS_DEC: dict[int, float] = {
    1: 0.0015,
    2: 0.0035,
    3: 0.0065,
    4: 0.0110,
    5: 0.0240,
}

_IDIO_SPREAD_VOL = 0.0012
_IDIO_BOND_ETF_VOL = 0.0060
_IDIO_EQ_ETF_VOL = 0.0400
_DEFAULT_RECOVERY_RATE = 0.45


def solve_bond_ytm_brentq(
    dirty_price: float,
    future_cashflows: list[tuple[float, float]],
) -> float:
    """Solve annualized YTM via frozen scipy.optimize.brentq contract (F-03).

    Uses primary bracket [0.0001, 1.0000] (xtol=1e-10, maxiter=100), widening once to
    [-0.05, 5.00] if endpoints share sign before raising ValueError.
    """
    if dirty_price <= 0.0 or not future_cashflows:
        return 0.0

    def pv_diff(y: float) -> float:
        base = 1.0 + y
        if base <= 0.0:
            return float("inf")
        return float(sum(cf / (base**tau) for tau, cf in future_cashflows) - dirty_price)

    brackets: tuple[tuple[float, float], ...] = ((0.0001, 1.0000), (-0.05, 5.00))
    for lo, hi in brackets:
        f_lo = pv_diff(lo)
        f_hi = pv_diff(hi)
        if f_lo == 0.0:
            return lo
        if f_hi == 0.0:
            return hi
        if f_lo * f_hi < 0.0:
            root = float(brentq(pv_diff, lo, hi, xtol=1e-10, maxiter=100))
            return root
    raise ValueError(f"Brent YTM solver failed to bracket root for dirty_price={dirty_price}.")


def compute_bond_dcf_metrics(
    dirty_cashflows: list[tuple[int, float]],
    session: int,
    calendar_dates: list[str],
    policy_rate: float,
    yield_2y: float,
    yield_10y: float,
    spread_dec: float,
) -> tuple[float, float, float, float]:
    """Return (dirty_price, modified_duration, convexity, ytm) over future cash flows."""
    d_t = date.fromisoformat(calendar_dates[session])
    future_taus: list[tuple[float, float]] = []
    pv_sum = 0.0
    dur_num = 0.0
    conv_num = 0.0

    for cf_sess, cf in dirty_cashflows:
        if cf_sess <= session:
            continue
        d_m = date.fromisoformat(calendar_dates[cf_sess])
        tau = (d_m - d_t).days / 365.0
        r_m = interpolate_yield_curve(tau, policy_rate, yield_2y, yield_10y) + spread_dec
        pv = cf / ((1.0 + r_m) ** tau)
        pv_sum += pv
        dur_num += (tau / (1.0 + r_m)) * pv
        conv_num += (tau * (tau + 1.0) / ((1.0 + r_m) ** 2)) * pv
        future_taus.append((tau, cf))

    if pv_sum <= 0.0 or not future_taus:
        return 0.0, 0.0, 0.0, 0.0

    mod_dur = dur_num / pv_sum
    conv = conv_num / pv_sum
    ytm = solve_bond_ytm_brentq(pv_sum, future_taus)
    return pv_sum, mod_dur, conv, ytm


def _split_tag_for_session(session: int, spec: GeneratorConfigSpec) -> SplitTag:
    if session == 0:
        return "BASELINE"
    for tag, (lo, hi) in spec.splits.items():
        if lo <= session <= hi:
            if tag == "dev":
                return "DEV"
            if tag == "val":
                return "VAL"
            return "EVAL"
    raise ValueError(f"Session {session} outside configured splits.")


def _regime_for_session(session: int, regimes: list[RegimeParameterSpec]) -> RegimeParameterSpec:
    for reg in regimes:
        if reg.start_session <= session <= reg.end_session:
            return reg
    raise ValueError(f"Session {session} has no matching regime.")


@dataclass
class _AssetSimState:
    instrument: Instrument
    schedule: list[tuple[int, float]]
    coupon_set: set[int]
    rating: CreditRating | None
    credit_tier: int | None
    spread_dec: float
    is_tradable: bool
    defaulted: bool
    is_stale: bool
    quote_as_of_session: int
    last_coupon_session: int
    event_liq_mult: float
    clean_price: float
    accrued_interest: float
    dirty_price: float
    ytm: float
    mod_dur: float
    convexity: float
    default_recovery_ref_price: float | None = None


def simulate_market_series(
    spec: GeneratorConfigSpec,
    catalog: InstrumentCatalogFile,
) -> tuple[list[MarketSnapshot], list[InstrumentQuote]]:
    """Simulate 501 macro snapshots and 18,036 instrument quotes deterministically."""
    orch = SeedOrchestrator(root_seed=spec.root_seed, derived_sub_seeds=spec.derived_sub_seeds)
    rng_factor = orch.rng("MARKET_FACTOR")
    rng_idio = orch.rng("IDIOSYNCRATIC")

    domain_instruments = to_domain_instruments(catalog)
    max_mat = max(
        (rec.maturity_session for rec in catalog.instruments if rec.maturity_session is not None),
        default=spec.num_sessions,
    )
    calendar = build_business_calendar(spec.start_date, max(max_mat, spec.num_sessions))
    events_by_sess = index_events_by_session(
        [
            MarketEvent(
                event_id=t.event_id,
                sim_session=t.sim_session,
                event_type=t.event_type,
                target_scope=t.target_scope,
                target_id=t.target_id,
                parameters=dict(t.parameters),
                severity=t.severity,
            )
            for t in spec.discrete_events
        ]
    )

    cholesky_by_regime: dict[RegimeType, np.ndarray[Any, np.dtype[np.float64]]] = {
        reg.regime: np.linalg.cholesky(np.asarray(reg.correlation_matrix, dtype=np.float64)) for reg in spec.regimes
    }

    # Initialize Session-0 asset states.
    states: dict[str, _AssetSimState] = {}
    for rec in catalog.instruments:
        inst = domain_instruments[rec.instrument_id]
        schedule: list[tuple[int, float]] = []
        if inst.asset_class in {"GOV_BOND", "CORP_BOND"} and inst.maturity_session is not None:
            schedule = build_bond_cashflow_schedule(
                par_value=inst.par_value,
                coupon_rate=inst.coupon_rate,
                coupon_frequency=inst.coupon_frequency,
                maturity_session=inst.maturity_session,
                calendar_dates=calendar,
                issue_session=0,
            )

        spread_dec = 0.0
        if inst.asset_class not in {"CASH", "GOV_BOND", "EQUITY_ETF"} and inst.credit_tier is not None:
            spread_dec = SESSION0_TIER_SPREAD_BPS.get(inst.credit_tier, 0.0) * 1e-4

        if inst.asset_class in {"GOV_BOND", "CORP_BOND"}:
            dirty0, dur0, conv0, ytm0 = compute_bond_dcf_metrics(
                schedule,
                0,
                calendar,
                SESSION0_POLICY_RATE,
                SESSION0_YIELD_2Y,
                SESSION0_YIELD_10Y,
                spread_dec,
            )
        elif inst.asset_class == "MONEY_MARKET":
            assert inst.maturity_session is not None
            tau = (date.fromisoformat(calendar[inst.maturity_session]) - date.fromisoformat(calendar[0])).days / 365.0
            ytm0 = (
                interpolate_yield_curve(tau, SESSION0_POLICY_RATE, SESSION0_YIELD_2Y, SESSION0_YIELD_10Y) + spread_dec
            )
            dirty0 = inst.par_value / (1.0 + ytm0 * tau)
            dur0 = tau / (1.0 + ytm0 * tau)
            conv0 = 0.0
        elif inst.asset_class == "BOND_ETF":
            dirty0 = rec.initial_clean_price
            dur0 = inst.modified_duration
            ytm0 = (
                interpolate_yield_curve(dur0, SESSION0_POLICY_RATE, SESSION0_YIELD_2Y, SESSION0_YIELD_10Y) + spread_dec
            )
            conv0 = dur0 * (dur0 + 1.0) / ((1.0 + ytm0) ** 2)
        else:
            dirty0 = rec.initial_clean_price
            dur0 = 0.0
            conv0 = 0.0
            ytm0 = 0.0

        states[inst.instrument_id] = _AssetSimState(
            instrument=inst,
            schedule=schedule,
            coupon_set=set(inst.coupon_sessions),
            rating=inst.credit_rating,
            credit_tier=inst.credit_tier,
            spread_dec=spread_dec,
            is_tradable=True,
            defaulted=False,
            is_stale=False,
            quote_as_of_session=0,
            last_coupon_session=0,
            event_liq_mult=1.0,
            clean_price=round(dirty0, 6),
            accrued_interest=0.0,
            dirty_price=round(dirty0, 6),
            ytm=round(ytm0, 8),
            mod_dur=round(dur0, 6),
            convexity=round(conv0, 6),
        )

    macro_rows: list[MarketSnapshot] = []
    quote_rows: list[InstrumentQuote] = []

    policy_rate = SESSION0_POLICY_RATE
    yield_2y = SESSION0_YIELD_2Y
    yield_10y = SESSION0_YIELD_10Y
    equity_index = 1000.0
    eq_log_returns: list[float] = []

    # Emit Session-0 baseline macro & quotes.
    macro_rows.append(
        MarketSnapshot(
            snapshot_id="MKT-000",
            sim_session=0,
            sim_date=calendar[0],
            regime="NORMAL",
            split_tag="BASELINE",
            policy_rate_pct=policy_rate,
            yield_2y_pct=yield_2y,
            yield_10y_pct=yield_10y,
            credit_spread_bbb_bps=120.0,
            equity_index_level=equity_index,
            market_stress_index=0.0,
        )
    )
    for rec in catalog.instruments:
        st = states[rec.instrument_id]
        quote_rows.append(
            InstrumentQuote(
                snapshot_id="MKT-000",
                sim_session=0,
                instrument_id=st.instrument.instrument_id,
                clean_price=st.clean_price,
                accrued_interest=0.0,
                dirty_price=st.dirty_price,
                coupon_cash_paid=0.0,
                principal_or_recovery_paid=0.0,
                default_recovery_ref_price=None,
                daily_return=0.0,
                yield_to_maturity=st.ytm,
                credit_rating=st.rating,
                credit_tier=st.credit_tier,
                credit_spread_bps=round(st.spread_dec * 1e4, 4),
                modified_duration=st.mod_dur,
                convexity=st.convexity,
                effective_spread_bps=st.instrument.base_spread_bps,
                liquidity_factor=st.instrument.base_liquidity_haircut,
                quote_as_of_session=0,
                quote_age_sessions=0,
                is_tradable=True,
                defaulted=False,
                is_stale=False,
            )
        )

    inv_250 = 1.0 / 250.0
    inv_sqrt250 = 1.0 / math.sqrt(250.0)

    # Chronological loop t = 1..num_sessions.
    for t in range(1, spec.num_sessions + 1):
        snap_id = f"MKT-{t:03d}"
        reg = _regime_for_session(t, spec.regimes)
        sess_events = events_by_sess.get(t, [])

        # Step 3: Pre-market discrete events & state updates.
        rate_delta_0 = 0.0
        rate_delta_2 = 0.0
        rate_delta_10 = 0.0
        spread_jumps_dec: dict[str, float] = {}
        default_today: set[str] = set()
        matured_today: set[str] = set()

        for ev in sess_events:
            if ev.event_type == "RATE_HIKE":
                rate_delta_0 += float(ev.parameters["policy_rate_delta"])
                rate_delta_2 += float(ev.parameters["yield_2y_delta"])
                rate_delta_10 += float(ev.parameters["yield_10y_delta"])
            elif ev.event_type == "CREDIT_DOWNGRADE":
                oas_dec = float(ev.parameters.get("oas_jump_bps", 0.0)) * 1e-4
                liq_bump = float(ev.parameters.get("event_liq_mult", 1.0))
                updates = ev.parameters.get("instrument_updates", {})
                for iid, upd in updates.items():
                    st = states[iid]
                    st.rating = upd["new_rating"]
                    st.credit_tier = int(upd["new_tier"])
                    st.event_liq_mult = max(st.event_liq_mult, liq_bump)
                    spread_jumps_dec[iid] = spread_jumps_dec.get(iid, 0.0) + oas_dec
            elif ev.event_type == "SECTOR_SHOCK":
                target_sectors = set(ev.parameters.get("sectors", []))
                shock_dec = float(ev.parameters.get("spread_shock_bps", 0.0)) * 1e-4
                for iid, st in states.items():
                    if (
                        st.instrument.asset_class == "CORP_BOND"
                        and st.instrument.sector in target_sectors
                        and not st.defaulted
                    ):
                        spread_jumps_dec[iid] = spread_jumps_dec.get(iid, 0.0) + shock_dec
            elif ev.event_type == "TRADING_SUSPENSION":
                st = states[ev.target_id]
                st.is_tradable = False
            elif ev.event_type == "SUSPENSION_LIFTED":
                st = states[ev.target_id]
                if not st.defaulted:
                    st.is_tradable = True
            elif ev.event_type == "STALE_QUOTE_ANOMALY":
                states[ev.target_id].is_stale = True
            elif ev.event_type == "STALE_QUOTE_CLEARED":
                states[ev.target_id].is_stale = False
            elif ev.event_type == "ISSUER_DEFAULT":
                iid = str(ev.parameters["target_instrument_id"])
                st = states[iid]
                st.defaulted = True
                st.rating = "D"
                st.credit_tier = 10
                st.is_tradable = False
                default_today.add(iid)

        for iid, st in states.items():
            if st.instrument.maturity_session == t:
                matured_today.add(iid)

        # Step 4: Cholesky macro innovations and 3-node yield curve evolution.
        eps = rng_factor.normal(size=6)
        z = cholesky_by_regime[reg.regime] @ eps
        z_rate, z_slope, z_ig, z_hy, z_eq, z_liq = (float(z[k]) for k in range(6))

        prev_y0, prev_y2, prev_y10 = policy_rate, yield_2y, yield_10y
        policy_rate = max(
            0.005,
            prev_y0 + reg.rate_drift * inv_250 + reg.rate_vol * inv_sqrt250 * z_rate + rate_delta_0,
        )
        yield_2y = max(
            0.005,
            prev_y2
            + reg.rate_drift * inv_250
            + reg.rate_vol * inv_sqrt250 * (0.85 * z_rate + 0.15 * z_slope)
            + rate_delta_2,
        )
        yield_10y = max(
            0.005,
            prev_y10
            + (reg.rate_drift + reg.slope_drift) * inv_250
            + reg.rate_vol * inv_sqrt250 * z_rate
            + reg.slope_vol * inv_sqrt250 * z_slope
            + rate_delta_10,
        )

        # Update equity market index level cleanly using eq factor innovation.
        eq_idx_ret = reg.eq_drift * inv_250 + reg.eq_vol * inv_sqrt250 * z_eq
        equity_index *= math.exp(eq_idx_ret)
        eq_log_returns.append(eq_idx_ret)

        # Step 5 & 6: Update each instrument price, accrual, coupon/principal/recovery, liquidity.
        d_t = date.fromisoformat(calendar[t])
        bbb_spreads_bps: list[float] = []

        for rec in catalog.instruments:
            iid = rec.instrument_id
            st = states[iid]
            inst = st.instrument
            prev_dirty = st.dirty_price
            prev_spread_dec = st.spread_dec
            prev_ytm = st.ytm
            prev_conv = st.convexity
            eta = float(rng_idio.normal())

            coupon_paid = 0.0
            principal_or_recovery = 0.0

            # Handle defaulted or post-defaulted assets (F-10).
            if st.defaulted:
                st.spread_dec = 0.0
                st.mod_dur = 0.0
                st.convexity = 0.0
                st.ytm = 0.0
                st.clean_price = 0.0
                st.accrued_interest = 0.0
                st.dirty_price = 0.0
                st.is_tradable = False
                st.quote_as_of_session = t
                if iid in default_today:
                    rec_cash = round(_DEFAULT_RECOVERY_RATE * inst.par_value, 6)
                    principal_or_recovery = rec_cash
                    st.default_recovery_ref_price = rec_cash
                    daily_ret = (0.0 - prev_dirty + rec_cash) / prev_dirty if prev_dirty > 0.0 else 0.0
                else:
                    daily_ret = 0.0
                quote_rows.append(
                    InstrumentQuote(
                        snapshot_id=snap_id,
                        sim_session=t,
                        instrument_id=iid,
                        clean_price=0.0,
                        accrued_interest=0.0,
                        dirty_price=0.0,
                        coupon_cash_paid=0.0,
                        principal_or_recovery_paid=principal_or_recovery,
                        default_recovery_ref_price=st.default_recovery_ref_price,
                        daily_return=round(daily_ret, 8),
                        yield_to_maturity=0.0,
                        credit_rating="D",
                        credit_tier=10,
                        credit_spread_bps=0.0,
                        modified_duration=0.0,
                        convexity=0.0,
                        effective_spread_bps=0.0,
                        liquidity_factor=0.0,
                        quote_as_of_session=t,
                        quote_age_sessions=0,
                        is_tradable=False,
                        defaulted=True,
                        is_stale=False,
                    )
                )
                continue

            # Handle maturity session and post-maturity sessions (F-02, F-10).
            if inst.maturity_session is not None and t >= inst.maturity_session:
                st.spread_dec = 0.0
                st.mod_dur = 0.0
                st.convexity = 0.0
                st.ytm = 0.0
                st.clean_price = 0.0
                st.accrued_interest = 0.0
                st.dirty_price = 0.0
                st.is_tradable = False
                st.quote_as_of_session = t
                if iid in matured_today:
                    if t in st.coupon_set and inst.coupon_rate > 0.0:
                        d_last = date.fromisoformat(calendar[st.last_coupon_session])
                        days_elapsed = (d_t - d_last).days
                        coupon_paid = round(inst.par_value * inst.coupon_rate * (days_elapsed / 365.0), 6)
                        st.last_coupon_session = t
                    principal_or_recovery = inst.par_value
                    cashflow_total = coupon_paid + principal_or_recovery
                    daily_ret = (0.0 - prev_dirty + cashflow_total) / prev_dirty if prev_dirty > 0.0 else 0.0
                else:
                    daily_ret = 0.0
                quote_rows.append(
                    InstrumentQuote(
                        snapshot_id=snap_id,
                        sim_session=t,
                        instrument_id=iid,
                        clean_price=0.0,
                        accrued_interest=0.0,
                        dirty_price=0.0,
                        coupon_cash_paid=coupon_paid,
                        principal_or_recovery_paid=principal_or_recovery,
                        default_recovery_ref_price=None,
                        daily_return=round(daily_ret, 8),
                        yield_to_maturity=0.0,
                        credit_rating=st.rating,
                        credit_tier=st.credit_tier,
                        credit_spread_bps=0.0,
                        modified_duration=0.0,
                        convexity=0.0,
                        effective_spread_bps=0.0,
                        liquidity_factor=0.0,
                        quote_as_of_session=t,
                        quote_age_sessions=0,
                        is_tradable=False,
                        defaulted=False,
                        is_stale=False,
                    )
                )
                continue

            # Spread evolution for active corporate debt & bond ETFs (explicit 1e-4 bps->dec F-06).
            if inst.asset_class in {"CORP_BOND", "MONEY_MARKET", "BOND_ETF"} and st.credit_tier is not None:
                is_hy = st.credit_tier >= 5
                mu_spr_dec = (reg.hy_spread_drift_bps if is_hy else reg.ig_spread_drift_bps) * 1e-4
                sig_spr_dec = (reg.hy_spread_vol_bps if is_hy else reg.ig_spread_vol_bps) * 1e-4
                z_cred = z_hy if is_hy else z_ig
                sec_beta = _SECTOR_SPREAD_BETA.get(inst.sector, 0.90)
                floor_dec = _TIER_SPREAD_FLOORS_DEC.get(st.credit_tier, 0.0015)
                jump_dec = spread_jumps_dec.get(iid, 0.0)
                next_spread = (
                    prev_spread_dec
                    + mu_spr_dec * inv_250
                    + sec_beta * sig_spr_dec * inv_sqrt250 * z_cred
                    + _IDIO_SPREAD_VOL * inv_sqrt250 * eta
                    + jump_dec
                )
                st.spread_dec = float(np.clip(next_spread, floor_dec, 0.25))

            if inst.asset_class == "CORP_BOND" and st.credit_tier == 4:
                bbb_spreads_bps.append(st.spread_dec * 1e4)

            # Freeze prices & age when stale (Section 4.4), retaining continuous coupon accounting if un-stale.
            if st.is_stale:
                quote_age = t - st.quote_as_of_session
                tier_stress_mult = (
                    1.40 if (inst.liquidity_tier == "TIER_3_LOW" and reg.regime == "CREDIT_LIQUIDITY_STRESS") else 1.0
                )
                eff_spread = max(
                    0.0,
                    inst.base_spread_bps
                    * reg.liq_mult
                    * tier_stress_mult
                    * (1.0 + 0.35 * max(0.0, z_liq))
                    * st.event_liq_mult,
                )
                liq_fac = (
                    0.0
                    if not st.is_tradable
                    else max(
                        0.05,
                        inst.base_liquidity_haircut - 0.001 * max(0.0, eff_spread - inst.base_spread_bps),
                    )
                )
                quote_rows.append(
                    InstrumentQuote(
                        snapshot_id=snap_id,
                        sim_session=t,
                        instrument_id=iid,
                        clean_price=st.clean_price,
                        accrued_interest=st.accrued_interest,
                        dirty_price=st.dirty_price,
                        coupon_cash_paid=0.0,
                        principal_or_recovery_paid=0.0,
                        default_recovery_ref_price=None,
                        daily_return=0.0,
                        yield_to_maturity=st.ytm,
                        credit_rating=st.rating,
                        credit_tier=st.credit_tier,
                        credit_spread_bps=round(st.spread_dec * 1e4, 4),
                        modified_duration=st.mod_dur,
                        convexity=st.convexity,
                        effective_spread_bps=round(eff_spread, 4),
                        liquidity_factor=round(liq_fac, 6),
                        quote_as_of_session=st.quote_as_of_session,
                        quote_age_sessions=quote_age,
                        is_tradable=st.is_tradable,
                        defaulted=False,
                        is_stale=True,
                    )
                )
                continue

            # Fresh quote valuation by asset class.
            st.quote_as_of_session = t
            if inst.asset_class in {"GOV_BOND", "CORP_BOND"}:
                if t in st.coupon_set and inst.coupon_rate > 0.0:
                    d_last = date.fromisoformat(calendar[st.last_coupon_session])
                    days_elapsed = (d_t - d_last).days
                    coupon_paid = round(inst.par_value * inst.coupon_rate * (days_elapsed / 365.0), 6)
                    st.last_coupon_session = t
                    ai_now = 0.0
                else:
                    d_last = date.fromisoformat(calendar[st.last_coupon_session])
                    days_elapsed = (d_t - d_last).days
                    ai_now = round(inst.par_value * inst.coupon_rate * (days_elapsed / 365.0), 6)

                dirty_raw, mod_dur, conv, ytm = compute_bond_dcf_metrics(
                    st.schedule, t, calendar, policy_rate, yield_2y, yield_10y, st.spread_dec
                )
                st.dirty_price = round(dirty_raw, 6)
                st.accrued_interest = ai_now
                st.clean_price = round(st.dirty_price - st.accrued_interest, 6)
                st.mod_dur = round(mod_dur, 6)
                st.convexity = round(conv, 6)
                st.ytm = round(ytm, 8)
                daily_ret = (st.dirty_price - prev_dirty + coupon_paid) / prev_dirty

            elif inst.asset_class == "MONEY_MARKET":
                assert inst.maturity_session is not None
                tau = (date.fromisoformat(calendar[inst.maturity_session]) - d_t).days / 365.0
                ytm = interpolate_yield_curve(tau, policy_rate, yield_2y, yield_10y) + st.spread_dec
                st.dirty_price = round(inst.par_value / (1.0 + ytm * tau), 6)
                st.accrued_interest = 0.0
                st.clean_price = st.dirty_price
                st.ytm = round(ytm, 8)
                st.mod_dur = round(tau / (1.0 + ytm * tau), 6)
                st.convexity = 0.0
                daily_ret = (st.dirty_price - prev_dirty) / prev_dirty

            elif inst.asset_class == "BOND_ETF":
                d_etf = inst.modified_duration
                y_now = interpolate_yield_curve(d_etf, policy_rate, yield_2y, yield_10y) + st.spread_dec
                y_prev = interpolate_yield_curve(d_etf, prev_y0, prev_y2, prev_y10) + prev_spread_dec
                dy = y_now - y_prev
                r_log = (
                    prev_ytm * inv_250 - d_etf * dy + 0.5 * prev_conv * (dy**2) + _IDIO_BOND_ETF_VOL * inv_sqrt250 * eta
                )
                st.dirty_price = round(prev_dirty * math.exp(r_log), 6)
                st.accrued_interest = 0.0
                st.clean_price = st.dirty_price
                st.ytm = round(y_now, 8)
                st.mod_dur = d_etf
                st.convexity = round(d_etf * (d_etf + 1.0) / ((1.0 + y_now) ** 2), 6)
                daily_ret = (st.dirty_price / prev_dirty) - 1.0

            elif inst.asset_class == "CASH":
                if iid == OVERNIGHT_SWEEP_INSTRUMENT_ID:
                    sweep_r = (0.80 * policy_rate) * inv_250
                    st.dirty_price = round(prev_dirty * (1.0 + sweep_r), 6)
                    st.clean_price = st.dirty_price
                    daily_ret = (st.dirty_price / prev_dirty) - 1.0
                else:
                    st.dirty_price = 1.0
                    st.clean_price = 1.0
                    daily_ret = 0.0
                st.accrued_interest = 0.0
                st.ytm = round(0.80 * policy_rate, 8) if iid == OVERNIGHT_SWEEP_INSTRUMENT_ID else 0.0
                st.mod_dur = 0.0
                st.convexity = 0.0

            else:
                # EQUITY_ETF positivity-preserving exponential compounding.
                r_log = (
                    reg.eq_drift * inv_250
                    + inst.equity_beta * reg.eq_vol * inv_sqrt250 * z_eq
                    + _IDIO_EQ_ETF_VOL * inv_sqrt250 * eta
                )
                st.dirty_price = round(prev_dirty * math.exp(r_log), 6)
                st.accrued_interest = 0.0
                st.clean_price = st.dirty_price
                st.ytm = 0.0
                st.mod_dur = 0.0
                st.convexity = 0.0
                daily_ret = (st.dirty_price / prev_dirty) - 1.0

            # Dynamic effective spread & liquidity factor (Section 2.5).
            if inst.asset_class == "CASH":
                eff_spread = 0.0
                liq_fac = 1.0
            elif not st.is_tradable:
                tier_stress_mult = (
                    1.40 if (inst.liquidity_tier == "TIER_3_LOW" and reg.regime == "CREDIT_LIQUIDITY_STRESS") else 1.0
                )
                eff_spread = max(
                    0.0,
                    inst.base_spread_bps
                    * reg.liq_mult
                    * tier_stress_mult
                    * (1.0 + 0.35 * max(0.0, z_liq))
                    * st.event_liq_mult,
                )
                liq_fac = 0.0
            else:
                tier_stress_mult = (
                    1.40 if (inst.liquidity_tier == "TIER_3_LOW" and reg.regime == "CREDIT_LIQUIDITY_STRESS") else 1.0
                )
                eff_spread = max(
                    0.0,
                    inst.base_spread_bps
                    * reg.liq_mult
                    * tier_stress_mult
                    * (1.0 + 0.35 * max(0.0, z_liq))
                    * st.event_liq_mult,
                )
                liq_fac = max(
                    0.05,
                    inst.base_liquidity_haircut - 0.001 * max(0.0, eff_spread - inst.base_spread_bps),
                )

            quote_rows.append(
                InstrumentQuote(
                    snapshot_id=snap_id,
                    sim_session=t,
                    instrument_id=iid,
                    clean_price=st.clean_price,
                    accrued_interest=st.accrued_interest,
                    dirty_price=st.dirty_price,
                    coupon_cash_paid=coupon_paid,
                    principal_or_recovery_paid=0.0,
                    default_recovery_ref_price=None,
                    daily_return=round(daily_ret, 8),
                    yield_to_maturity=st.ytm,
                    credit_rating=st.rating,
                    credit_tier=st.credit_tier,
                    credit_spread_bps=round(st.spread_dec * 1e4, 4),
                    modified_duration=st.mod_dur,
                    convexity=st.convexity,
                    effective_spread_bps=round(eff_spread, 4),
                    liquidity_factor=round(liq_fac, 6),
                    quote_as_of_session=t,
                    quote_age_sessions=0,
                    is_tradable=st.is_tradable,
                    defaulted=False,
                    is_stale=False,
                )
            )

        # Composite MarketSnapshot row.
        s_bbb = float(np.mean(bbb_spreads_bps)) if bbb_spreads_bps else 120.0
        window = eq_log_returns[-20:]
        vol_20d_eq = float(np.std(window, ddof=1) * math.sqrt(250.0)) if len(window) >= 2 else reg.eq_vol
        stress_idx = float(
            np.clip(
                0.45 * (s_bbb - 120.0) / 400.0
                + 0.35 * max(0.0, (vol_20d_eq - 0.12) / 0.20)
                + 0.20 * (reg.liq_mult - 1.0) / 2.0,
                0.0,
                1.0,
            )
        )
        macro_rows.append(
            MarketSnapshot(
                snapshot_id=snap_id,
                sim_session=t,
                sim_date=calendar[t],
                regime=reg.regime,
                split_tag=_split_tag_for_session(t, spec),
                policy_rate_pct=round(policy_rate, 6),
                yield_2y_pct=round(yield_2y, 6),
                yield_10y_pct=round(yield_10y, 6),
                credit_spread_bbb_bps=round(s_bbb, 4),
                equity_index_level=round(equity_index, 6),
                market_stress_index=round(stress_idx, 6),
            )
        )

    return macro_rows, quote_rows


def write_market_parquets(
    macro_rows: list[MarketSnapshot],
    quote_rows: list[InstrumentQuote],
    macro_path: Path = DEFAULT_MACRO_PATH,
    quotes_path: Path = DEFAULT_QUOTES_PATH,
) -> tuple[str, str]:
    """Write macro and quote series deterministically via PyArrow Parquet and return SHA-256 hashes."""
    macro_path.parent.mkdir(parents=True, exist_ok=True)
    quotes_path.parent.mkdir(parents=True, exist_ok=True)

    macro_df = pd.DataFrame([m.model_dump() for m in macro_rows])
    quotes_df = pd.DataFrame([q.model_dump() for q in quote_rows])

    macro_table = pa.Table.from_pandas(macro_df, preserve_index=False)
    quotes_table = pa.Table.from_pandas(quotes_df, preserve_index=False)

    pq.write_table(macro_table, macro_path, compression="snappy")
    pq.write_table(quotes_table, quotes_path, compression="snappy")

    macro_sha = hashlib.sha256(macro_path.read_bytes()).hexdigest()
    quotes_sha = hashlib.sha256(quotes_path.read_bytes()).hexdigest()
    return macro_sha, quotes_sha


def build_and_write_market(
    config_path: Path = DEFAULT_CONFIG_PATH,
    instruments_path: Path = DEFAULT_INSTRUMENTS_PATH,
    macro_path: Path = DEFAULT_MACRO_PATH,
    quotes_path: Path = DEFAULT_QUOTES_PATH,
    events_path: Path = DEFAULT_EVENTS_PATH,
) -> tuple[list[MarketSnapshot], list[InstrumentQuote], list[MarketEvent], dict[str, str]]:
    """Run complete D1.4 market and event generation pipeline and return file digests."""
    spec, _ = load_generator_config(config_path)
    if not instruments_path.exists():
        catalog, _ = build_and_write_instruments(config_path, instruments_path)
    else:
        catalog = InstrumentCatalogFile.model_validate(json.loads(instruments_path.read_text(encoding="utf-8")))

    events, events_sha = build_and_write_events(config_path, events_path)
    macro_rows, quote_rows = simulate_market_series(spec, catalog)
    macro_sha, quotes_sha = write_market_parquets(macro_rows, quote_rows, macro_path, quotes_path)
    hashes = {
        "events_sha256": events_sha,
        "macro_sha256": macro_sha,
        "quotes_sha256": quotes_sha,
    }
    return macro_rows, quote_rows, events, hashes
