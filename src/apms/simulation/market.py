"""Runtime MarketDataFeed abstractions: DB Replay and Procedural Pricer feeds (D2.14)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np
from sqlalchemy.orm import Session

from apms.data.repositories.market_repo import MarketRepository
from apms.financial.pricing import (
    DEFAULT_RECOVERY_RATE,
    REGIME_LIQUIDITY_MULTIPLIERS,
    compound_fund_price,
    compute_accrued_interest,
    compute_effective_spread_bps,
    compute_liquidity_factor,
    compute_total_asset_return,
    generate_bond_cashflow_schedule,
    interpolate_yield_curve,
    price_fixed_income_dcf,
    price_money_market,
)
from apms.financial.schemas import (
    OVERNIGHT_SWEEP_INSTRUMENT_ID,
    CreditRating,
    Instrument,
    InstrumentQuote,
    MarketSnapshot,
    RegimeType,
    SplitTag,
)
from apms.simulation.events import PreMarketEventDelta


@dataclass(frozen=True)
class MarketTickData:
    """Complete session t market state consumed by the 14-step simulation loop."""

    snapshot: MarketSnapshot
    instruments: dict[str, Instrument]
    quotes: dict[str, InstrumentQuote]


@runtime_checkable
class MarketDataFeed(Protocol):
    """Unified session market stream supporting DB replay and standalone procedural ticks."""

    def load_baseline(self, session: Session) -> MarketTickData:
        """Return Session-0 baseline snapshot, instruments, and quotes."""
        ...

    def advance_session(
        self,
        session: Session,
        *,
        sim_session: int,
        sim_date: str,
        event_delta: PreMarketEventDelta,
    ) -> MarketTickData:
        """Advance and return MarketTickData for session t."""
        ...


class DatabaseMarketFeed:
    """Reads frozen pre-committed session snapshots & quotes directly via MarketRepository with bulk caching."""

    is_db_backed: bool = True

    def __init__(self, *, cache: bool = True) -> None:
        self._repo = MarketRepository()
        self._cache_enabled = cache
        self._base_instruments: dict[str, Instrument] | None = None
        self._snapshots_by_session: dict[int, MarketSnapshot] | None = None
        self._quotes_by_session: dict[int, dict[str, InstrumentQuote]] | None = None

    def _ensure_loaded(self, session: Session) -> None:
        if self._cache_enabled and self._base_instruments is not None:
            return
        self._base_instruments = self._repo.list_instruments(session)
        self._snapshots_by_session = self._repo.list_all_snapshots(session)
        self._quotes_by_session = self._repo.list_all_quotes_by_session(session)

    @staticmethod
    def _instruments_for_quotes(
        base_instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
    ) -> dict[str, Instrument]:
        updated: dict[str, Instrument] = {}
        for iid, inst in base_instruments.items():
            q = quotes.get(iid)
            if q is None or (
                q.credit_rating == inst.credit_rating
                and q.credit_tier == inst.credit_tier
                and q.is_tradable == inst.is_tradable
                and q.defaulted == inst.defaulted
            ):
                updated[iid] = inst
            else:
                updated[iid] = inst.model_copy(
                    update={
                        "credit_rating": q.credit_rating,
                        "credit_tier": q.credit_tier,
                        "is_tradable": q.is_tradable,
                        "defaulted": q.defaulted,
                    }
                )
        return updated

    def load_baseline(self, session: Session) -> MarketTickData:
        self._ensure_loaded(session)
        assert self._base_instruments is not None
        assert self._snapshots_by_session is not None
        assert self._quotes_by_session is not None
        quotes0 = self._quotes_by_session[0]
        return MarketTickData(
            snapshot=self._snapshots_by_session[0],
            instruments=self._instruments_for_quotes(self._base_instruments, quotes0),
            quotes=quotes0,
        )

    def advance_session(
        self,
        session: Session,
        *,
        sim_session: int,
        sim_date: str,
        event_delta: PreMarketEventDelta,
    ) -> MarketTickData:
        _ = sim_date, event_delta
        self._ensure_loaded(session)
        assert self._base_instruments is not None
        assert self._snapshots_by_session is not None
        assert self._quotes_by_session is not None
        quotes_t = self._quotes_by_session[sim_session]
        return MarketTickData(
            snapshot=self._snapshots_by_session[sim_session],
            instruments=self._instruments_for_quotes(self._base_instruments, quotes_t),
            quotes=quotes_t,
        )


@dataclass
class _ProceduralAssetState:
    instrument: Instrument
    schedule: list[tuple[int, float]]
    coupon_set: set[int]
    rating: CreditRating | None
    credit_tier: int | None
    spread_bps: float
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


class ProceduralMarketFeed:
    """Seed-locked standalone runtime pricer (zero apms.data.generator dependency) for Track 2."""

    def __init__(
        self,
        *,
        instruments: Sequence[Instrument],
        session_dates: Mapping[int, str],
        seed: int = 20261204,
        policy_rate_pct: float = 0.0625,
        yield_2y_pct: float = 0.0660,
        yield_10y_pct: float = 0.0715,
        regime_schedule: Mapping[int, RegimeType] | None = None,
    ) -> None:
        self._instruments: dict[str, Instrument] = {i.instrument_id: i for i in instruments}
        self._session_dates = dict(session_dates)
        self._rng = np.random.default_rng(seed)
        self._policy_rate = policy_rate_pct
        self._yield_2y = yield_2y_pct
        self._yield_10y = yield_10y_pct
        self._equity_index = 1000.0
        self._regime_schedule = {} if regime_schedule is None else dict(regime_schedule)
        self._states: dict[str, _ProceduralAssetState] = {}
        self._baseline_tick: MarketTickData | None = None

        self._init_baseline()

    def _init_baseline(self) -> None:
        tier_spreads = {1: 30.0, 2: 55.0, 3: 85.0, 4: 120.0, 5: 280.0}
        quotes0: dict[str, InstrumentQuote] = {}
        for iid, inst in sorted(self._instruments.items()):
            schedule: list[tuple[int, float]] = []
            spread_bps = (
                0.0
                if inst.asset_class in {"CASH", "GOV_BOND", "EQUITY_ETF"}
                else tier_spreads.get(inst.credit_tier or 1, 50.0)
            )
            if inst.asset_class in {"GOV_BOND", "CORP_BOND"} and inst.maturity_session is not None:
                schedule = generate_bond_cashflow_schedule(
                    par_value=inst.par_value,
                    coupon_rate=inst.coupon_rate,
                    coupon_sessions=inst.coupon_sessions,
                    maturity_session=inst.maturity_session,
                    session_dates=self._session_dates,
                    issue_session=0,
                )
                val = price_fixed_income_dcf(
                    schedule,
                    0,
                    self._session_dates,
                    self._policy_rate,
                    self._yield_2y,
                    self._yield_10y,
                    spread_bps,
                )
                dirty0, mod_dur0, conv0, ytm0 = (
                    val.dirty_price,
                    val.modified_duration,
                    val.convexity,
                    val.yield_to_maturity,
                )
            elif inst.asset_class == "MONEY_MARKET" and inst.maturity_session is not None:
                val = price_money_market(
                    inst.par_value,
                    inst.maturity_session,
                    0,
                    self._session_dates,
                    self._policy_rate,
                    self._yield_2y,
                    self._yield_10y,
                    spread_bps,
                )
                dirty0, mod_dur0, conv0, ytm0 = (
                    val.dirty_price,
                    val.modified_duration,
                    val.convexity,
                    val.yield_to_maturity,
                )
            elif inst.asset_class == "BOND_ETF":
                dirty0 = float(inst.par_value)
                mod_dur0 = inst.modified_duration
                ytm0 = (
                    interpolate_yield_curve(mod_dur0, self._policy_rate, self._yield_2y, self._yield_10y)
                    + spread_bps * 1e-4
                )
                conv0 = round(mod_dur0 * (mod_dur0 + 1.0) / ((1.0 + ytm0) ** 2), 6)
            elif inst.asset_class == "CASH":
                dirty0 = 1.0
                mod_dur0 = 0.0
                conv0 = 0.0
                ytm0 = round(0.80 * self._policy_rate, 8) if iid == OVERNIGHT_SWEEP_INSTRUMENT_ID else 0.0
            else:
                dirty0 = float(inst.par_value)
                mod_dur0 = 0.0
                conv0 = 0.0
                ytm0 = 0.0

            st = _ProceduralAssetState(
                instrument=inst,
                schedule=schedule,
                coupon_set=set(inst.coupon_sessions),
                rating=inst.credit_rating,
                credit_tier=inst.credit_tier,
                spread_bps=spread_bps,
                is_tradable=inst.is_tradable,
                defaulted=inst.defaulted,
                is_stale=False,
                quote_as_of_session=0,
                last_coupon_session=0,
                event_liq_mult=1.0,
                clean_price=dirty0,
                accrued_interest=0.0,
                dirty_price=dirty0,
                ytm=ytm0,
                mod_dur=mod_dur0,
                convexity=conv0,
            )
            self._states[iid] = st
            quotes0[iid] = InstrumentQuote(
                snapshot_id="MKT-000",
                sim_session=0,
                instrument_id=iid,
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
                credit_spread_bps=round(st.spread_bps, 4),
                modified_duration=st.mod_dur,
                convexity=st.convexity,
                effective_spread_bps=inst.base_spread_bps,
                liquidity_factor=inst.base_liquidity_haircut,
                quote_as_of_session=0,
                quote_age_sessions=0,
                is_tradable=st.is_tradable,
                defaulted=st.defaulted,
                is_stale=False,
            )

        snap0 = MarketSnapshot(
            snapshot_id="MKT-000",
            sim_session=0,
            sim_date=self._session_dates[0],
            regime="NORMAL",
            split_tag="BASELINE",
            policy_rate_pct=self._policy_rate,
            yield_2y_pct=self._yield_2y,
            yield_10y_pct=self._yield_10y,
            credit_spread_bbb_bps=120.0,
            equity_index_level=self._equity_index,
            market_stress_index=0.0,
        )
        self._baseline_tick = MarketTickData(snapshot=snap0, instruments=dict(self._instruments), quotes=quotes0)

    def load_baseline(self, session: Session) -> MarketTickData:
        _ = session
        assert self._baseline_tick is not None
        return self._baseline_tick

    def advance_session(
        self,
        session: Session,
        *,
        sim_session: int,
        sim_date: str,
        event_delta: PreMarketEventDelta,
    ) -> MarketTickData:
        """Advance 3-node yield curve, spreads, DCF/ETF prices, and discrete states cleanly."""
        _ = session
        regime: RegimeType = self._regime_schedule.get(sim_session, "NORMAL")
        liq_mult = REGIME_LIQUIDITY_MULTIPLIERS[regime]

        # Pre-market discrete updates (Step 3).
        for iid, rc in event_delta.rating_changes.items():
            if iid in self._states:
                st = self._states[iid]
                st.rating = rc.new_rating
                st.credit_tier = rc.new_tier
                st.event_liq_mult = max(st.event_liq_mult, rc.event_liq_mult)
                self._instruments[iid] = st.instrument.model_copy(
                    update={"credit_rating": rc.new_rating, "credit_tier": rc.new_tier}
                )
        for iid in event_delta.suspend_instruments:
            if iid in self._states:
                self._states[iid].is_tradable = False
        for iid in event_delta.unsuspend_instruments:
            if iid in self._states and not self._states[iid].defaulted:
                self._states[iid].is_tradable = True
        for iid in event_delta.stale_instruments:
            if iid in self._states:
                self._states[iid].is_stale = True
        for iid in event_delta.unstale_instruments:
            if iid in self._states:
                self._states[iid].is_stale = False
        default_today: set[str] = set()
        for iid in event_delta.default_instruments:
            if iid in self._states:
                st = self._states[iid]
                st.defaulted = True
                st.rating = "D"
                st.credit_tier = 10
                st.is_tradable = False
                default_today.add(iid)
                self._instruments[iid] = st.instrument.model_copy(
                    update={"credit_rating": "D", "credit_tier": 10, "is_tradable": False, "defaulted": True}
                )

        # Macro innovations & curve update (Step 4).
        z_rate = float(self._rng.normal())
        z_slope = float(self._rng.normal())
        z_eq = float(self._rng.normal())
        z_spr = float(self._rng.normal())

        self._policy_rate = max(
            0.005, self._policy_rate + 0.0025 * z_rate / math.sqrt(250.0) + event_delta.policy_rate_delta
        )
        self._yield_2y = max(
            0.005,
            self._yield_2y + 0.003 * (0.8 * z_rate + 0.2 * z_slope) / math.sqrt(250.0) + event_delta.yield_2y_delta,
        )
        self._yield_10y = max(
            0.005,
            self._yield_10y + 0.0035 * (0.7 * z_rate + 0.3 * z_slope) / math.sqrt(250.0) + event_delta.yield_10y_delta,
        )

        eq_idx_ret = (0.08 / 250.0 if regime != "CREDIT_LIQUIDITY_STRESS" else -0.15 / 250.0) + (
            0.15 / math.sqrt(250.0)
        ) * z_eq
        self._equity_index *= math.exp(eq_idx_ret)

        snap_id = f"MKT-{sim_session:03d}"
        quotes: dict[str, InstrumentQuote] = {}
        bbb_spreads: list[float] = []

        # Price every asset cleanly (Step 5).
        for iid, st in sorted(self._states.items()):
            inst = st.instrument
            prev_dirty = st.dirty_price
            eta = float(self._rng.normal())
            coupon_paid = 0.0
            prin_or_rec = 0.0

            if st.defaulted:
                st.spread_bps = 0.0
                st.mod_dur = 0.0
                st.convexity = 0.0
                st.ytm = 0.0
                st.clean_price = 0.0
                st.accrued_interest = 0.0
                st.dirty_price = 0.0
                st.is_tradable = False
                st.quote_as_of_session = sim_session
                if iid in default_today:
                    rec_cash = round(DEFAULT_RECOVERY_RATE * inst.par_value, 6)
                    prin_or_rec = rec_cash
                    st.default_recovery_ref_price = rec_cash
                daily_ret = compute_total_asset_return(0.0, prev_dirty, 0.0, prin_or_rec)
                quotes[iid] = InstrumentQuote(
                    snapshot_id=snap_id,
                    sim_session=sim_session,
                    instrument_id=iid,
                    clean_price=0.0,
                    accrued_interest=0.0,
                    dirty_price=0.0,
                    coupon_cash_paid=0.0,
                    principal_or_recovery_paid=prin_or_rec,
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
                    quote_as_of_session=sim_session,
                    quote_age_sessions=0,
                    is_tradable=False,
                    defaulted=True,
                    is_stale=False,
                )
                continue

            if inst.maturity_session is not None and sim_session >= inst.maturity_session:
                matured_today = sim_session == inst.maturity_session
                st.spread_bps = 0.0
                st.mod_dur = 0.0
                st.convexity = 0.0
                st.ytm = 0.0
                st.clean_price = 0.0
                st.accrued_interest = 0.0
                st.dirty_price = 0.0
                st.is_tradable = False
                st.quote_as_of_session = sim_session
                if matured_today:
                    if sim_session in st.coupon_set and inst.coupon_rate > 0.0:
                        coupon_paid, _ = compute_accrued_interest(
                            inst.par_value,
                            inst.coupon_rate,
                            self._session_dates[st.last_coupon_session],
                            sim_date,
                            is_coupon_session=True,
                        )
                        st.last_coupon_session = sim_session
                    prin_or_rec = float(inst.par_value)
                daily_ret = compute_total_asset_return(0.0, prev_dirty, coupon_paid, prin_or_rec)
                quotes[iid] = InstrumentQuote(
                    snapshot_id=snap_id,
                    sim_session=sim_session,
                    instrument_id=iid,
                    clean_price=0.0,
                    accrued_interest=0.0,
                    dirty_price=0.0,
                    coupon_cash_paid=coupon_paid,
                    principal_or_recovery_paid=prin_or_rec,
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
                    quote_as_of_session=sim_session,
                    quote_age_sessions=0,
                    is_tradable=False,
                    defaulted=False,
                    is_stale=False,
                )
                continue

            if inst.asset_class in {"CORP_BOND", "MONEY_MARKET", "BOND_ETF"} and st.credit_tier is not None:
                sec_jump = (
                    event_delta.sector_spread_shocks_bps.get(inst.sector, 0.0)
                    if inst.asset_class == "CORP_BOND"
                    else 0.0
                )
                inst_jump = event_delta.spread_jumps_bps.get(iid, 0.0)
                st.spread_bps = float(
                    max(15.0, min(2500.0, st.spread_bps + 4.0 * z_spr + 2.0 * eta + inst_jump + sec_jump))
                )
                if inst.asset_class == "CORP_BOND" and st.credit_tier == 4:
                    bbb_spreads.append(st.spread_bps)

            eff_spread = compute_effective_spread_bps(
                inst.base_spread_bps,
                inst.asset_class,
                inst.liquidity_tier,
                regime,
                regime_liq_mult=liq_mult,
                event_liq_mult=st.event_liq_mult,
            )
            liq_fac = compute_liquidity_factor(
                inst.base_liquidity_haircut,
                inst.base_spread_bps,
                eff_spread,
                inst.asset_class,
                is_tradable=st.is_tradable,
                defaulted=st.defaulted,
            )

            if st.is_stale:
                quotes[iid] = InstrumentQuote(
                    snapshot_id=snap_id,
                    sim_session=sim_session,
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
                    credit_spread_bps=round(st.spread_bps, 4),
                    modified_duration=st.mod_dur,
                    convexity=st.convexity,
                    effective_spread_bps=eff_spread,
                    liquidity_factor=liq_fac,
                    quote_as_of_session=st.quote_as_of_session,
                    quote_age_sessions=sim_session - st.quote_as_of_session,
                    is_tradable=st.is_tradable,
                    defaulted=False,
                    is_stale=True,
                )
                continue

            st.quote_as_of_session = sim_session
            if inst.asset_class in {"GOV_BOND", "CORP_BOND"}:
                is_cp = sim_session in st.coupon_set and inst.coupon_rate > 0.0
                coupon_paid, ai_now = compute_accrued_interest(
                    inst.par_value,
                    inst.coupon_rate,
                    self._session_dates[st.last_coupon_session],
                    sim_date,
                    is_coupon_session=is_cp,
                )
                if is_cp:
                    st.last_coupon_session = sim_session
                val = price_fixed_income_dcf(
                    st.schedule,
                    sim_session,
                    self._session_dates,
                    self._policy_rate,
                    self._yield_2y,
                    self._yield_10y,
                    st.spread_bps,
                    accrued_interest=ai_now,
                    coupon_cash_paid=coupon_paid,
                )
                st.dirty_price = val.dirty_price
                st.clean_price = val.clean_price
                st.accrued_interest = val.accrued_interest
                st.mod_dur = val.modified_duration
                st.convexity = val.convexity
                st.ytm = val.yield_to_maturity
                daily_ret = compute_total_asset_return(st.dirty_price, prev_dirty, coupon_paid, 0.0)
            elif inst.asset_class == "MONEY_MARKET" and inst.maturity_session is not None:
                val = price_money_market(
                    inst.par_value,
                    inst.maturity_session,
                    sim_session,
                    self._session_dates,
                    self._policy_rate,
                    self._yield_2y,
                    self._yield_10y,
                    st.spread_bps,
                )
                st.dirty_price = val.dirty_price
                st.clean_price = val.clean_price
                st.accrued_interest = 0.0
                st.mod_dur = val.modified_duration
                st.convexity = 0.0
                st.ytm = val.yield_to_maturity
                daily_ret = compute_total_asset_return(st.dirty_price, prev_dirty)
            elif inst.asset_class == "BOND_ETF":
                r_log = (st.ytm / 250.0) + 0.003 * eta
                st.dirty_price = compound_fund_price(prev_dirty, r_log)
                st.clean_price = st.dirty_price
                st.accrued_interest = 0.0
                daily_ret = compute_total_asset_return(st.dirty_price, prev_dirty)
            elif inst.asset_class == "CASH":
                if iid == OVERNIGHT_SWEEP_INSTRUMENT_ID:
                    st.dirty_price = round(prev_dirty * (1.0 + (0.80 * self._policy_rate) / 250.0), 6)
                    st.clean_price = st.dirty_price
                    st.ytm = round(0.80 * self._policy_rate, 8)
                else:
                    st.dirty_price = 1.0
                    st.clean_price = 1.0
                    st.ytm = 0.0
                st.accrued_interest = 0.0
                daily_ret = compute_total_asset_return(st.dirty_price, prev_dirty)
            else:
                r_log = inst.equity_beta * eq_idx_ret + 0.008 * eta
                st.dirty_price = compound_fund_price(prev_dirty, r_log)
                st.clean_price = st.dirty_price
                st.accrued_interest = 0.0
                daily_ret = compute_total_asset_return(st.dirty_price, prev_dirty)

            quotes[iid] = InstrumentQuote(
                snapshot_id=snap_id,
                sim_session=sim_session,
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
                credit_spread_bps=round(st.spread_bps, 4),
                modified_duration=st.mod_dur,
                convexity=st.convexity,
                effective_spread_bps=eff_spread,
                liquidity_factor=liq_fac,
                quote_as_of_session=sim_session,
                quote_age_sessions=0,
                is_tradable=st.is_tradable,
                defaulted=False,
                is_stale=False,
            )

        stress_idx = min(1.0, max(0.0, 0.15 * liq_mult))
        split_tag: SplitTag = "DEV" if sim_session <= 350 else ("VAL" if sim_session <= 425 else "EVAL")
        snap = MarketSnapshot(
            snapshot_id=snap_id,
            sim_session=sim_session,
            sim_date=sim_date,
            regime=regime,
            split_tag=split_tag,
            policy_rate_pct=round(self._policy_rate, 6),
            yield_2y_pct=round(self._yield_2y, 6),
            yield_10y_pct=round(self._yield_10y, 6),
            credit_spread_bbb_bps=round(sum(bbb_spreads) / len(bbb_spreads), 4) if bbb_spreads else 120.0,
            equity_index_level=round(self._equity_index, 4),
            market_stress_index=round(stress_idx, 4),
        )
        return MarketTickData(snapshot=snap, instruments=dict(self._instruments), quotes=quotes)


__all__ = [
    "DatabaseMarketFeed",
    "MarketDataFeed",
    "MarketTickData",
    "ProceduralMarketFeed",
]
