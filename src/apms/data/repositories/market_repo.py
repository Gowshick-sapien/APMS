"""Typed SQLAlchemy repository for instruments, market snapshots, quotes, and events (D1.7)."""

from __future__ import annotations

from typing import Literal, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from apms.db.models import InstrumentPriceRow, InstrumentRow, MarketEventRow, MarketSnapshotRow
from apms.financial.schemas import (
    AssetClass,
    CreditRating,
    EventScope,
    EventType,
    Instrument,
    InstrumentQuote,
    LiquidityTier,
    MarketEvent,
    MarketSnapshot,
    RegimeType,
    Sector,
    SeverityLevel,
    SplitTag,
)


def _row_to_instrument(row: InstrumentRow) -> Instrument:
    freq = row.coupon_frequency
    if freq not in (0, 2, 4):
        raise ValueError(f"Invalid stored coupon_frequency={freq}")
    return Instrument(
        instrument_id=row.instrument_id,
        name=row.name,
        asset_class=cast(AssetClass, row.asset_class),
        issuer_id=row.issuer_id,
        sector=cast(Sector, row.sector),
        is_diversified_fund=row.is_diversified_fund,
        currency=row.currency,
        par_value=row.par_value,
        credit_rating=cast(CreditRating, row.credit_rating) if row.credit_rating is not None else None,
        credit_tier=row.credit_tier,
        maturity_session=row.maturity_session,
        maturity_months_remaining=row.initial_maturity_months,
        coupon_rate=row.coupon_rate,
        coupon_frequency=cast(Literal[0, 2, 4], freq),
        coupon_sessions=list(row.coupon_sessions),
        modified_duration=row.modified_duration,
        convexity=row.convexity,
        liquidity_tier=cast(LiquidityTier, row.liquidity_tier),
        base_liquidity_haircut=row.base_liquidity_haircut,
        base_spread_bps=row.base_spread_bps,
        transaction_fee_bps=row.transaction_fee_bps,
        equity_beta=row.equity_beta,
        min_lot_size=row.min_lot_size,
        is_tradable=row.is_tradable,
        defaulted=row.defaulted,
    )


def _row_to_quote(row: InstrumentPriceRow) -> InstrumentQuote:
    return InstrumentQuote(
        snapshot_id=row.snapshot_id,
        sim_session=row.sim_session,
        instrument_id=row.instrument_id,
        clean_price=row.clean_price,
        accrued_interest=row.accrued_interest,
        dirty_price=row.dirty_price,
        coupon_cash_paid=row.coupon_cash_paid,
        principal_or_recovery_paid=row.principal_or_recovery_paid,
        default_recovery_ref_price=row.default_recovery_ref_price,
        daily_return=row.daily_return,
        yield_to_maturity=row.yield_to_maturity,
        credit_rating=cast(CreditRating, row.credit_rating) if row.credit_rating is not None else None,
        credit_tier=row.credit_tier,
        credit_spread_bps=row.credit_spread_bps,
        modified_duration=row.modified_duration,
        convexity=row.convexity,
        effective_spread_bps=row.effective_spread_bps,
        liquidity_factor=row.liquidity_factor,
        quote_as_of_session=row.quote_as_of_session,
        quote_age_sessions=row.quote_age_sessions,
        is_tradable=row.is_tradable,
        defaulted=row.defaulted,
        is_stale=row.is_stale,
    )


class MarketRepository:
    """Read-optimized repository for market snapshots, prices, instruments, and discrete events."""

    def list_instruments(self, session: Session) -> dict[str, Instrument]:
        rows = session.scalars(select(InstrumentRow).order_by(InstrumentRow.instrument_id)).all()
        return {r.instrument_id: _row_to_instrument(r) for r in rows}

    def get_instrument(self, session: Session, instrument_id: str) -> Instrument:
        row = session.scalar(select(InstrumentRow).where(InstrumentRow.instrument_id == instrument_id))
        if row is None:
            raise KeyError(f"Unknown instrument_id: {instrument_id}")
        return _row_to_instrument(row)

    def get_snapshot(self, session: Session, sim_session: int) -> MarketSnapshot:
        row = session.scalar(select(MarketSnapshotRow).where(MarketSnapshotRow.sim_session == sim_session))
        if row is None:
            raise KeyError(f"Missing market snapshot for sim_session={sim_session}")
        return MarketSnapshot(
            snapshot_id=row.snapshot_id,
            sim_session=row.sim_session,
            sim_date=row.sim_date,
            regime=cast(RegimeType, row.regime),
            split_tag=cast(SplitTag, row.split_tag),
            policy_rate_pct=row.policy_rate_pct,
            yield_2y_pct=row.yield_2y_pct,
            yield_10y_pct=row.yield_10y_pct,
            credit_spread_bbb_bps=row.credit_spread_bbb_bps,
            equity_index_level=row.equity_index_level,
            market_stress_index=row.market_stress_index,
        )

    def list_all_snapshots(self, session: Session) -> dict[int, MarketSnapshot]:
        """Bulk-load all persisted MarketSnapshotRows keyed by sim_session."""
        rows = session.scalars(select(MarketSnapshotRow).order_by(MarketSnapshotRow.sim_session)).all()
        return {
            row.sim_session: MarketSnapshot(
                snapshot_id=row.snapshot_id,
                sim_session=row.sim_session,
                sim_date=row.sim_date,
                regime=cast(RegimeType, row.regime),
                split_tag=cast(SplitTag, row.split_tag),
                policy_rate_pct=row.policy_rate_pct,
                yield_2y_pct=row.yield_2y_pct,
                yield_10y_pct=row.yield_10y_pct,
                credit_spread_bbb_bps=row.credit_spread_bbb_bps,
                equity_index_level=row.equity_index_level,
                market_stress_index=row.market_stress_index,
            )
            for row in rows
        }

    def get_quotes_for_session(self, session: Session, sim_session: int) -> dict[str, InstrumentQuote]:
        rows = session.scalars(
            select(InstrumentPriceRow)
            .where(InstrumentPriceRow.sim_session == sim_session)
            .order_by(InstrumentPriceRow.instrument_id)
        ).all()
        return {r.instrument_id: _row_to_quote(r) for r in rows}

    def list_all_quotes_by_session(self, session: Session) -> dict[int, dict[str, InstrumentQuote]]:
        """Bulk-load all persisted InstrumentPriceRows grouped by sim_session -> instrument_id."""
        rows = session.scalars(
            select(InstrumentPriceRow).order_by(InstrumentPriceRow.sim_session, InstrumentPriceRow.instrument_id)
        ).all()
        by_session: dict[int, dict[str, InstrumentQuote]] = {}
        for row in rows:
            by_session.setdefault(row.sim_session, {})[row.instrument_id] = _row_to_quote(row)
        return by_session

    def get_events_for_session(self, session: Session, sim_session: int) -> list[MarketEvent]:
        rows = session.scalars(
            select(MarketEventRow).where(MarketEventRow.sim_session == sim_session).order_by(MarketEventRow.event_id)
        ).all()
        return [
            MarketEvent(
                event_id=r.event_id,
                sim_session=r.sim_session,
                event_type=cast(EventType, r.event_type),
                target_scope=cast(EventScope, r.target_scope),
                target_id=r.target_id,
                parameters=dict(r.parameters),
                severity=cast(SeverityLevel, r.severity),
            )
            for r in rows
        ]

    def list_all_events(self, session: Session) -> list[MarketEvent]:
        """Bulk-load all discrete MarketEventRows ordered chronologically."""
        rows = session.scalars(
            select(MarketEventRow).order_by(MarketEventRow.sim_session, MarketEventRow.event_id)
        ).all()
        return [
            MarketEvent(
                event_id=r.event_id,
                sim_session=r.sim_session,
                event_type=cast(EventType, r.event_type),
                target_scope=cast(EventScope, r.target_scope),
                target_id=r.target_id,
                parameters=dict(r.parameters),
                severity=cast(SeverityLevel, r.severity),
            )
            for r in rows
        ]
