"""ProofCarryingTrade, POL-001..012 compliance rejections, and audit chain verification endpoints (D3.5)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from apms.api.dependencies import DbDep
from apms.api.schemas import (
    AuditRecordItem,
    ClientAuditTrailResponse,
    GovernanceTradeItem,
    GovernanceTradesResponse,
)
from apms.db.models import (
    AuditLedgerRow,
    ComplianceCheckRow,
    DeliberationRow,
    ExecutionRow,
    OrderRow,
    ProofCarryingTradeRow,
)
from apms.governance.audit_ledger import verify_audit_chain

router = APIRouter(prefix="/api/v1", tags=["governance"])


def _query_governance_trades(
    db: Session,
    *,
    run_id: str | None,
    client_id: str | None,
    compliance_status: str | None,
    statuses_in: tuple[str, ...] | None,
    verification_mode: str | None,
    limit: int,
    offset: int,
) -> GovernanceTradesResponse:
    stmt = select(ProofCarryingTradeRow)
    if run_id is not None:
        stmt = stmt.join(
            DeliberationRow, ProofCarryingTradeRow.deliberation_id == DeliberationRow.deliberation_id
        ).where(DeliberationRow.simulation_run_id == run_id)
    if client_id is not None:
        stmt = stmt.where(ProofCarryingTradeRow.client_id == client_id)
    if compliance_status is not None:
        stmt = stmt.where(ProofCarryingTradeRow.compliance_status == compliance_status)
    if statuses_in is not None:
        stmt = stmt.where(ProofCarryingTradeRow.compliance_status.in_(statuses_in))
    if verification_mode is not None:
        stmt = stmt.where(ProofCarryingTradeRow.suitability_verification_mode == verification_mode)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    pct_rows = db.scalars(
        stmt.order_by(ProofCarryingTradeRow.market_snapshot_id.desc(), ProofCarryingTradeRow.client_id)
        .offset(offset)
        .limit(limit)
    ).all()

    pct_ids = [r.pct_id for r in pct_rows]
    trade_ids = [r.trade_id for r in pct_rows]
    checks_by_pct: dict[UUID, ComplianceCheckRow] = {}
    execs_by_trade: dict[UUID, ExecutionRow] = {}

    if pct_ids:
        for ck in db.scalars(select(ComplianceCheckRow).where(ComplianceCheckRow.pct_id.in_(pct_ids))).all():
            checks_by_pct[ck.pct_id] = ck
    if trade_ids:
        for ex in db.scalars(
            select(ExecutionRow)
            .join(OrderRow, ExecutionRow.order_id == OrderRow.order_id)
            .where(ExecutionRow.trade_id.in_(trade_ids))
        ).all():
            execs_by_trade[ex.trade_id] = ex

    items: list[GovernanceTradeItem] = []
    for p in pct_rows:
        payload = dict(p.payload or {})
        chk_opt = checks_by_pct.get(p.pct_id)
        exec_opt = execs_by_trade.get(p.trade_id)
        items.append(
            GovernanceTradeItem(
                pct_id=str(p.pct_id),
                trade_id=str(p.trade_id),
                deliberation_id=str(p.deliberation_id),
                client_id=p.client_id,
                mandate_version=p.mandate_version,
                portfolio_version=p.portfolio_version,
                market_snapshot_id=p.market_snapshot_id,
                policy_version=p.policy_version,
                action=str(payload.get("action", "")),
                instrument_id=str(payload.get("instrument_id", "")),
                quantity=float(payload.get("quantity", 0.0)),
                expected_execution_price=float(payload.get("expected_execution_price", 0.0)),
                suitability_verification_mode=p.suitability_verification_mode,
                payload_sha256=p.payload_sha256,
                compliance_status=p.compliance_status,
                digest_valid=bool(chk_opt.digest_valid) if chk_opt is not None else None,
                reason_codes=list(chk_opt.reason_codes or []) if chk_opt is not None else [],
                policy_check_results=list(chk_opt.policy_check_results or []) if chk_opt is not None else [],
                executed=exec_opt is not None,
                execution_id=str(exec_opt.execution_id) if exec_opt is not None else None,
                fill_price=round(float(exec_opt.fill_price), 4) if exec_opt is not None else None,
            )
        )
    return GovernanceTradesResponse(total=total, limit=limit, offset=offset, items=items)


@router.get("/governance/trades", response_model=GovernanceTradesResponse)
def list_governance_trades(
    db: DbDep,
    run_id: str | None = Query(default=None),
    client_id: str | None = Query(default=None),
    compliance_status: str | None = Query(default=None),
    verification_mode: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> GovernanceTradesResponse:
    """List ProofCarryingTrade records alongside POL-001..012 matrices and execution links."""
    return _query_governance_trades(
        db,
        run_id=run_id,
        client_id=client_id,
        compliance_status=compliance_status,
        statuses_in=None,
        verification_mode=verification_mode,
        limit=limit,
        offset=offset,
    )


@router.get("/governance/rejections", response_model=GovernanceTradesResponse)
def list_governance_rejections(
    db: DbDep,
    run_id: str | None = Query(default=None),
    client_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> GovernanceTradesResponse:
    """List rejected, deferred, or version-lock invalidated ProofCarryingTrades."""
    return _query_governance_trades(
        db,
        run_id=run_id,
        client_id=client_id,
        compliance_status=None,
        statuses_in=("REJECTED", "DEFERRED", "REQUIRES_REVISION"),
        verification_mode=None,
        limit=limit,
        offset=offset,
    )


@router.get("/audit/{client_id}", response_model=ClientAuditTrailResponse)
def get_client_audit_trail(
    client_id: str,
    db: DbDep,
    run_id: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> ClientAuditTrailResponse:
    """Return client (or ALL) hash-chained AuditLedger entries plus live integrity verification."""
    active_run_id = run_id
    if active_run_id is None:
        latest_row = db.scalar(select(AuditLedgerRow).order_by(AuditLedgerRow.sequence_no.desc()).limit(1))
        active_run_id = latest_row.simulation_run_id if latest_row is not None else None

    stmt = select(AuditLedgerRow)
    if active_run_id is not None:
        stmt = stmt.where(AuditLedgerRow.simulation_run_id == active_run_id)
    if client_id.upper() != "ALL":
        stmt = stmt.where(AuditLedgerRow.client_id == client_id)

    rows = db.scalars(stmt.order_by(AuditLedgerRow.sequence_no).limit(limit)).all()
    chain_valid = verify_audit_chain(db, active_run_id) if active_run_id is not None else True

    items = [
        AuditRecordItem(
            sequence_no=r.sequence_no,
            event_id=str(r.event_id),
            simulation_run_id=r.simulation_run_id,
            sim_session=r.sim_session,
            sim_date=r.sim_date,
            client_id=r.client_id,
            actor=r.actor,
            event_type=r.event_type,
            payload=dict(r.event_payload or {}),
            prev_hash=r.prev_hash,
            record_hash=r.record_hash,
        )
        for r in rows
    ]
    return ClientAuditTrailResponse(
        client_id=client_id,
        run_id=active_run_id,
        audit_chain_valid=chain_valid,
        records_count=len(items),
        items=items,
    )
