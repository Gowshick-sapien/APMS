"""PCAP deliberation trace listing and step-by-step inspector endpoints (/api/v1/deliberations) (D3.5)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select

from apms.api.dependencies import DbDep
from apms.api.schemas import (
    DeliberationDetailResponse,
    DeliberationListResponse,
    DeliberationSummaryItem,
)
from apms.db.models import (
    AdjudicationRow,
    ChallengeResponseRow,
    ChallengeRow,
    ClaimAssessmentRow,
    DeliberationRow,
    EvidenceRecordRow,
    ProposalRow,
)

router = APIRouter(prefix="/api/v1/deliberations", tags=["deliberations"])


@router.get("", response_model=DeliberationListResponse)
def list_deliberations(
    db: DbDep,
    run_id: str | None = Query(default=None),
    client_id: str | None = Query(default=None),
    outcome: str | None = Query(default=None),
    level: int | None = Query(default=None, ge=1, le=2),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> DeliberationListResponse:
    """List filterable PCAP deliberations ordered chronologically descending."""
    base_stmt = select(DeliberationRow)
    if run_id is not None:
        base_stmt = base_stmt.where(DeliberationRow.simulation_run_id == run_id)
    if client_id is not None:
        base_stmt = base_stmt.where(DeliberationRow.client_id == client_id)
    if outcome is not None:
        base_stmt = base_stmt.where(DeliberationRow.outcome == outcome)
    if level is not None:
        base_stmt = base_stmt.where(DeliberationRow.deliberation_level == level)

    total = int(db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0)
    rows = db.scalars(
        base_stmt.order_by(DeliberationRow.sim_session.desc(), DeliberationRow.created_utc.desc())
        .offset(offset)
        .limit(limit)
    ).all()

    delib_ids = [r.deliberation_id for r in rows]
    prop_counts: dict[UUID, int] = {}
    chal_counts: dict[UUID, int] = {}
    adj_rationales: dict[UUID, str] = {}
    if delib_ids:
        for did, cnt in db.execute(
            select(ProposalRow.deliberation_id, func.count())
            .where(ProposalRow.deliberation_id.in_(delib_ids))
            .group_by(ProposalRow.deliberation_id)
        ).all():
            prop_counts[did] = int(cnt)
        for did, cnt in db.execute(
            select(ChallengeRow.deliberation_id, func.count())
            .where(ChallengeRow.deliberation_id.in_(delib_ids))
            .group_by(ChallengeRow.deliberation_id)
        ).all():
            chal_counts[did] = int(cnt)
        for adj in db.scalars(select(AdjudicationRow).where(AdjudicationRow.deliberation_id.in_(delib_ids))).all():
            adj_rationales[adj.deliberation_id] = adj.decision_rationale

    items = [
        DeliberationSummaryItem(
            deliberation_id=str(r.deliberation_id),
            simulation_run_id=r.simulation_run_id,
            client_id=r.client_id,
            sim_session=r.sim_session,
            deliberation_level=r.deliberation_level,
            outcome=r.outcome,
            trigger_codes=list(r.trigger_codes or []),
            proposal_count=prop_counts.get(r.deliberation_id, 0),
            challenge_count=chal_counts.get(r.deliberation_id, 0),
            decision_rationale=adj_rationales.get(r.deliberation_id),
            created_utc=r.created_utc,
        )
        for r in rows
    ]
    return DeliberationListResponse(total=total, limit=limit, offset=offset, items=items)


@router.get("/{delib_id}", response_model=DeliberationDetailResponse)
def get_deliberation_detail(delib_id: str, db: DbDep) -> DeliberationDetailResponse:
    """Return full Proposal v1 -> Challenges -> Responses/v2 -> Evidence -> Counterfactual -> Adjudication trace."""
    try:
        uid = UUID(delib_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Invalid deliberation UUID {delib_id!r}."
        ) from exc

    row = db.get(DeliberationRow, uid)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Deliberation {delib_id!r} not found.")

    proposals = [
        {
            "proposal_id": str(p.proposal_id),
            "version": p.version,
            "action": p.action,
            "instrument_id": p.instrument_id,
            "quantity": p.quantity,
            "estimated_price": p.estimated_price,
            **dict(p.payload or {}),
        }
        for p in db.scalars(
            select(ProposalRow).where(ProposalRow.deliberation_id == uid).order_by(ProposalRow.version)
        ).all()
    ]
    challenges = [
        {
            "challenge_id": str(c.challenge_id),
            "proposal_id": str(c.proposal_id),
            "category": c.category,
            "severity": c.severity,
            "recommended_action": c.recommended_action,
            **dict(c.payload or {}),
        }
        for c in db.scalars(select(ChallengeRow).where(ChallengeRow.deliberation_id == uid)).all()
    ]
    responses = [
        {
            "challenge_id": str(r.challenge_id),
            "response_type": r.response_type,
            "unresolved": r.unresolved,
            **dict(r.payload or {}),
        }
        for r in db.scalars(select(ChallengeResponseRow).where(ChallengeResponseRow.deliberation_id == uid)).all()
    ]
    evidence = [
        {
            "evidence_id": e.evidence_id,
            "source_type": e.source_type,
            "freshness_age_sessions": e.freshness_age_sessions,
            "payload_digest": e.payload_digest,
            "metrics": dict(e.metrics or {}),
        }
        for e in db.scalars(select(EvidenceRecordRow).where(EvidenceRecordRow.deliberation_id == uid)).all()
    ]
    claims = [
        {
            "claim_id": cl.claim_id,
            "source_agent": cl.source_agent,
            "evidence_score": cl.evidence_score,
            "accepted": cl.accepted,
            "score_breakdown": dict(cl.score_breakdown or {}),
        }
        for cl in db.scalars(select(ClaimAssessmentRow).where(ClaimAssessmentRow.deliberation_id == uid)).all()
    ]

    adj_row = db.get(AdjudicationRow, uid)
    adj_payload = dict(adj_row.payload or {}) if adj_row is not None else {}

    return DeliberationDetailResponse(
        deliberation_id=str(row.deliberation_id),
        simulation_run_id=row.simulation_run_id,
        client_id=row.client_id,
        sim_session=row.sim_session,
        mandate_version=row.mandate_version,
        snapshot_id=row.snapshot_id,
        deliberation_level=row.deliberation_level,
        outcome=row.outcome,
        trigger_codes=list(row.trigger_codes or []),
        proposals=proposals,
        challenges=challenges,
        responses=responses,
        evidence_records=evidence,
        claim_assessments=claims,
        suitability_report=adj_payload.get("suitability_report"),
        counterfactual_v1=adj_payload.get("counterfactual_v1"),
        counterfactual_v2=adj_payload.get("counterfactual_v2"),
        adjudication={
            "outcome": adj_row.outcome,
            "selected_proposal_version": adj_row.selected_proposal_version,
            "requires_governance_review": adj_row.requires_governance_review,
            "decision_rationale": adj_row.decision_rationale,
            "accepted_claim_ids": adj_payload.get("accepted_claim_ids", []),
            "rejected_claim_ids": adj_payload.get("rejected_claim_ids", []),
            "unresolved_challenge_ids": adj_payload.get("unresolved_challenge_ids", []),
            "claim_scores": adj_payload.get("claim_scores", {}),
        }
        if adj_row is not None
        else None,
    )
