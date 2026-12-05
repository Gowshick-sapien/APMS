"""Client portfolio monitor, holdings breakdown, and historical NAV endpoints (/api/v1/clients) (D3.5)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from apms.api.dependencies import DbDep
from apms.api.schemas import (
    ClientExecutionMarker,
    ClientHistoryPoint,
    ClientHistoryResponse,
    ClientListResponse,
    ClientPortfolioDetailResponse,
    ClientSummaryItem,
    HoldingPositionItem,
)
from apms.db.models import (
    ClientMandateRow,
    ClientRow,
    ExecutionRow,
    HoldingRow,
    InstrumentPriceRow,
    InstrumentRow,
    MarketSnapshotRow,
    PortfolioDailySnapshotRow,
    PortfolioRow,
)

router = APIRouter(prefix="/api/v1/clients", tags=["clients"])


def _latest_mandates_map(db: Session) -> dict[str, ClientMandateRow]:
    out: dict[str, ClientMandateRow] = {}
    for m in db.scalars(select(ClientMandateRow).order_by(ClientMandateRow.effective_from_session.desc())).all():
        if m.client_id not in out:
            out[m.client_id] = m
    return out


@router.get("", response_model=ClientListResponse)
def list_clients(
    db: DbDep,
    segment: str | None = Query(default=None),
    risk_profile: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ClientListResponse:
    """List monitored client accounts filterable by segment and risk profile."""
    clients = db.scalars(select(ClientRow).order_by(ClientRow.client_id)).all()
    mandates = _latest_mandates_map(db)
    portfolios = {p.client_id: p for p in db.scalars(select(PortfolioRow)).all()}

    items: list[ClientSummaryItem] = []
    for cl in clients:
        mandate = mandates.get(cl.client_id)
        port = portfolios.get(cl.client_id)
        if segment is not None and cl.segment != segment:
            continue
        rp = mandate.risk_profile if mandate is not None else "MODERATE"
        if risk_profile is not None and rp != risk_profile:
            continue
        items.append(
            ClientSummaryItem(
                client_id=cl.client_id,
                client_label=cl.client_label,
                segment=cl.segment,
                risk_profile=rp,
                initial_capital=float(cl.initial_capital),
                current_nav=round(float(port.nav), 2) if port is not None else float(cl.initial_capital),
                cash_balance=round(float(port.cash_balance), 2) if port is not None else float(cl.initial_capital),
                liquidity_ratio=round(float(port.liquidity_ratio), 6) if port is not None else 1.0,
                duration=round(float(port.duration), 6) if port is not None else 0.0,
                hhi=round(float(port.hhi), 6) if port is not None else 0.0,
                rolling_drawdown=round(float(port.rolling_drawdown), 6) if port is not None else 0.0,
                portfolio_version=int(port.portfolio_version) if port is not None else 1,
                mandate_version=int(mandate.mandate_version) if mandate is not None else 1,
            )
        )

    total = len(items)
    sliced = items[offset : offset + limit]
    return ClientListResponse(total=total, limit=limit, offset=offset, items=sliced)


@router.get("/{client_id}/portfolio", response_model=ClientPortfolioDetailResponse)
def get_client_portfolio(client_id: str, db: DbDep) -> ClientPortfolioDetailResponse:
    """Return full mandate constraints, target vs. actual weights, and enriched holdings."""
    cl = db.get(ClientRow, client_id)
    port = db.get(PortfolioRow, client_id)
    if cl is None or port is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Client {client_id!r} not found.")

    mandate = db.scalar(
        select(ClientMandateRow)
        .where(ClientMandateRow.client_id == client_id)
        .order_by(ClientMandateRow.effective_from_session.desc())
        .limit(1)
    )
    if mandate is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Mandate missing for {client_id!r}.")

    holdings_rows = db.scalars(
        select(HoldingRow).where(HoldingRow.client_id == client_id, HoldingRow.quantity > 0.0)
    ).all()
    instruments = {i.instrument_id: i for i in db.scalars(select(InstrumentRow)).all()}
    price_rows = {
        p.instrument_id: p
        for p in db.scalars(select(InstrumentPriceRow).where(InstrumentPriceRow.sim_session == port.sim_session)).all()
    }

    nav = max(float(port.nav), 1e-9)
    actual_weights: dict[str, float] = {"CASH": round(float(port.cash_balance) / nav, 6)}
    positions: list[HoldingPositionItem] = []

    for hr in sorted(holdings_rows, key=lambda r: r.instrument_id):
        inst = instruments.get(hr.instrument_id)
        if inst is None:
            continue
        pr = price_rows.get(hr.instrument_id)
        px = float(pr.dirty_price) if pr is not None else float(hr.cost_basis_dirty_price)
        mv = float(hr.quantity) * px
        w = mv / nav
        actual_weights[inst.asset_class] = round(actual_weights.get(inst.asset_class, 0.0) + w, 6)
        positions.append(
            HoldingPositionItem(
                instrument_id=inst.instrument_id,
                name=inst.name,
                asset_class=inst.asset_class,
                issuer_id=inst.issuer_id,
                sector=inst.sector,
                credit_rating=pr.credit_rating if pr is not None else inst.credit_rating,
                liquidity_tier=inst.liquidity_tier,
                quantity=round(float(hr.quantity), 4),
                cost_basis_dirty_price=round(float(hr.cost_basis_dirty_price), 4),
                latest_dirty_price=round(px, 4),
                market_value=round(mv, 2),
                weight=round(w, 6),
            )
        )

    return ClientPortfolioDetailResponse(
        client_id=cl.client_id,
        client_label=cl.client_label,
        segment=cl.segment,
        risk_profile=mandate.risk_profile,
        primary_objective=mandate.primary_objective,
        mandate_version=mandate.mandate_version,
        portfolio_version=port.portfolio_version,
        sim_session=port.sim_session,
        cash_balance=round(float(port.cash_balance), 2),
        nav=round(float(port.nav), 2),
        peak_nav=round(float(port.peak_nav), 2),
        hhi=round(float(port.hhi), 6),
        duration=round(float(port.duration), 6),
        liquidity_ratio=round(float(port.liquidity_ratio), 6),
        rolling_drawdown=round(float(port.rolling_drawdown), 6),
        drift_tolerance=float(mandate.drift_tolerance),
        target_weights={str(k): float(v) for k, v in mandate.target_weights.items()},
        actual_weights=actual_weights,
        mandate_bounds={
            "max_equity_exposure": mandate.max_equity_exposure,
            "max_credit_exposure": mandate.max_credit_exposure,
            "max_issuer_exposure": mandate.max_issuer_exposure,
            "max_sector_exposure": mandate.max_sector_exposure,
            "min_liquidity_ratio": mandate.min_liquidity_ratio,
            "max_credit_tier": mandate.max_credit_tier,
            "max_duration": mandate.max_duration,
            "max_drawdown_tolerance": mandate.max_drawdown_tolerance,
            "max_stress_loss_tolerance": mandate.max_stress_loss_tolerance,
            "restricted_instruments": list(mandate.restricted_instruments),
            "restricted_classes": list(mandate.restricted_classes),
            "restricted_sectors": list(mandate.restricted_sectors),
        },
        holdings=positions,
    )


@router.get("/{client_id}/history", response_model=ClientHistoryResponse)
def get_client_history(
    client_id: str,
    db: DbDep,
    run_id: str | None = Query(default=None),
    start_session: int = Query(default=0, ge=0),
    end_session: int = Query(default=500, ge=0),
) -> ClientHistoryResponse:
    """Return daily NAV/drawdown/weights trajectory and executed trade markers."""
    cl = db.get(ClientRow, client_id)
    if cl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Client {client_id!r} not found.")

    active_run_id = run_id
    if active_run_id is None:
        latest_snap = db.scalar(
            select(PortfolioDailySnapshotRow)
            .where(PortfolioDailySnapshotRow.client_id == client_id)
            .order_by(PortfolioDailySnapshotRow.sim_session.desc())
            .limit(1)
        )
        active_run_id = latest_snap.simulation_run_id if latest_snap is not None else None

    points: list[ClientHistoryPoint] = []
    if active_run_id is not None:
        snaps = db.scalars(
            select(PortfolioDailySnapshotRow)
            .where(
                PortfolioDailySnapshotRow.simulation_run_id == active_run_id,
                PortfolioDailySnapshotRow.client_id == client_id,
                PortfolioDailySnapshotRow.sim_session >= start_session,
                PortfolioDailySnapshotRow.sim_session <= end_session,
            )
            .order_by(PortfolioDailySnapshotRow.sim_session)
        ).all()
        macro_map = {m.sim_session: m for m in db.scalars(select(MarketSnapshotRow)).all()}
        for s in snaps:
            macro = macro_map.get(s.sim_session)
            points.append(
                ClientHistoryPoint(
                    sim_session=s.sim_session,
                    sim_date=macro.sim_date if macro is not None else None,
                    regime=macro.regime if macro is not None else None,
                    nav=round(float(s.nav), 2),
                    cash_balance=round(float(s.cash_balance), 2),
                    duration=round(float(s.duration), 6),
                    liquidity_ratio=round(float(s.liquidity_ratio), 6),
                    rolling_drawdown=round(float(s.rolling_drawdown), 6),
                    asset_class_weights={str(k): float(v) for k, v in s.asset_class_weights.items()},
                )
            )

    execs = db.scalars(
        select(ExecutionRow)
        .where(
            ExecutionRow.client_id == client_id,
            ExecutionRow.sim_session >= start_session,
            ExecutionRow.sim_session <= end_session,
        )
        .order_by(ExecutionRow.sim_session, ExecutionRow.executed_utc)
    ).all()
    markers = [
        ClientExecutionMarker(
            execution_id=str(ex.execution_id),
            sim_session=ex.sim_session,
            action=ex.action,
            instrument_id=ex.instrument_id,
            quantity=round(float(ex.quantity), 4),
            fill_price=round(float(ex.fill_price), 4),
            fee=round(float(ex.fee), 4),
            slippage_cost=round(float(ex.slippage_cost), 4),
            realized_pnl=round(float(ex.realized_pnl), 4),
        )
        for ex in execs
    ]

    return ClientHistoryResponse(
        client_id=client_id,
        run_id=active_run_id,
        initial_capital=float(cl.initial_capital),
        points=points,
        executions=markers,
    )
