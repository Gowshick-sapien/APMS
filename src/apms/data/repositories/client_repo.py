"""Typed SQLAlchemy repository for client profiles and versioned mandates (D1.7)."""

from __future__ import annotations

from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from apms.db.models import ClientMandateRow, ClientRow
from apms.financial.schemas import (
    AssetClass,
    ClientMandate,
    ClientProfile,
    ClientSegment,
    PrimaryObjective,
    RiskProfile,
    Sector,
)


def _row_to_mandate(row: ClientMandateRow) -> ClientMandate:
    return ClientMandate(
        client_id=row.client_id,
        mandate_version=row.mandate_version,
        effective_from_session=row.effective_from_session,
        segment=cast(ClientSegment, row.segment),
        risk_profile=cast(RiskProfile, row.risk_profile),
        primary_objective=cast(PrimaryObjective, row.primary_objective),
        investment_horizon_months=row.investment_horizon_months,
        target_weights={cast(AssetClass, k): float(v) for k, v in row.target_weights.items()},
        drift_tolerance=row.drift_tolerance,
        max_equity_exposure=row.max_equity_exposure,
        max_credit_exposure=row.max_credit_exposure,
        max_issuer_exposure=row.max_issuer_exposure,
        max_sector_exposure=row.max_sector_exposure,
        min_liquidity_ratio=row.min_liquidity_ratio,
        max_credit_tier=row.max_credit_tier,
        max_duration=row.max_duration,
        max_drawdown_tolerance=row.max_drawdown_tolerance,
        max_stress_loss_tolerance=row.max_stress_loss_tolerance,
        risk_aversion_lambda=row.risk_aversion_lambda,
        rebalance_cadence_sessions=row.rebalance_cadence_sessions,
        restricted_instruments=list(row.restricted_instruments),
        restricted_classes=[cast(AssetClass, x) for x in row.restricted_classes],
        restricted_sectors=[cast(Sector, x) for x in row.restricted_sectors],
    )


class ClientRepository:
    """Strictly client-isolated repository for client identity and versioned mandates."""

    def list_clients(self, session: Session) -> list[ClientProfile]:
        rows = session.scalars(select(ClientRow).order_by(ClientRow.client_id)).all()
        return [
            ClientProfile(
                client_id=r.client_id,
                client_label=r.client_label,
                segment=cast(ClientSegment, r.segment),
                initial_capital=r.initial_capital,
                edge_profile_tags=list(r.edge_profile_tags),
            )
            for r in rows
        ]

    def get_client(self, session: Session, client_id: str) -> ClientProfile:
        row = session.scalar(select(ClientRow).where(ClientRow.client_id == client_id))
        if row is None:
            raise KeyError(f"Unknown client_id: {client_id}")
        return ClientProfile(
            client_id=row.client_id,
            client_label=row.client_label,
            segment=cast(ClientSegment, row.segment),
            initial_capital=row.initial_capital,
            edge_profile_tags=list(row.edge_profile_tags),
        )

    def get_active_mandate(self, session: Session, client_id: str, sim_session: int) -> ClientMandate:
        """Resolve the highest mandate_version effective on or before sim_session."""
        stmt = (
            select(ClientMandateRow)
            .where(
                ClientMandateRow.client_id == client_id,
                ClientMandateRow.effective_from_session <= sim_session,
            )
            .order_by(ClientMandateRow.mandate_version.desc())
            .limit(1)
        )
        row = session.scalar(stmt)
        if row is None:
            raise KeyError(f"No active mandate found for client_id={client_id} at session={sim_session}.")
        return _row_to_mandate(row)

    def list_active_mandates_for_session(self, session: Session, sim_session: int) -> dict[str, ClientMandate]:
        """Resolve the active mandate for every client on or before sim_session in a single query."""
        rows = session.scalars(
            select(ClientMandateRow)
            .where(ClientMandateRow.effective_from_session <= sim_session)
            .order_by(ClientMandateRow.client_id, ClientMandateRow.mandate_version.desc())
        ).all()
        active: dict[str, ClientMandate] = {}
        for row in rows:
            if row.client_id not in active:
                active[row.client_id] = _row_to_mandate(row)
        return active

    def get_mandate_version(self, session: Session, client_id: str, mandate_version: int) -> ClientMandate:
        """Fetch an exact immutable historical mandate version."""
        row = session.scalar(
            select(ClientMandateRow).where(
                ClientMandateRow.client_id == client_id,
                ClientMandateRow.mandate_version == mandate_version,
            )
        )
        if row is None:
            raise KeyError(f"Missing mandate_version={mandate_version} for client_id={client_id}.")
        return _row_to_mandate(row)
