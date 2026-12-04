"""Client-isolated Portfolio repository enforcing optimistic version locks (D1.7)."""

from __future__ import annotations

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from apms.db.models import HoldingRow, PortfolioRow
from apms.financial.schemas import OPERATING_CASH_INSTRUMENT_ID, PortfolioState


class OptimisticVersionConflictError(RuntimeError):
    """Raised when WHERE portfolio_version = :expected_version matches zero rows."""


class PortfolioRepository:
    """Strictly client-scoped portfolio state repository with optimistic locking."""

    def get_portfolio_state(self, session: Session, client_id: str) -> PortfolioState:
        p_row = session.scalar(select(PortfolioRow).where(PortfolioRow.client_id == client_id))
        if p_row is None:
            raise KeyError(f"Unknown portfolio for client_id={client_id}")
        h_rows = session.scalars(
            select(HoldingRow)
            .where(HoldingRow.client_id == client_id, HoldingRow.quantity > 0.0)
            .order_by(HoldingRow.instrument_id)
        ).all()
        return PortfolioState(
            client_id=p_row.client_id,
            portfolio_version=p_row.portfolio_version,
            sim_session=p_row.sim_session,
            cash_balance=p_row.cash_balance,
            accrued_interest_breakdown=p_row.accrued_interest_breakdown,
            holdings={h.instrument_id: h.quantity for h in h_rows},
            cost_basis={h.instrument_id: h.cost_basis_dirty_price for h in h_rows},
            nav=p_row.nav,
            peak_nav=p_row.peak_nav,
        )

    def list_all_portfolios(self, session: Session) -> list[PortfolioState]:
        p_rows = session.scalars(select(PortfolioRow).order_by(PortfolioRow.client_id)).all()
        h_rows = session.scalars(
            select(HoldingRow).where(HoldingRow.quantity > 0.0).order_by(HoldingRow.client_id, HoldingRow.instrument_id)
        ).all()
        holdings_by_client: dict[str, dict[str, float]] = {}
        basis_by_client: dict[str, dict[str, float]] = {}
        for h in h_rows:
            holdings_by_client.setdefault(h.client_id, {})[h.instrument_id] = h.quantity
            basis_by_client.setdefault(h.client_id, {})[h.instrument_id] = h.cost_basis_dirty_price

        return [
            PortfolioState(
                client_id=p.client_id,
                portfolio_version=p.portfolio_version,
                sim_session=p.sim_session,
                cash_balance=p.cash_balance,
                accrued_interest_breakdown=p.accrued_interest_breakdown,
                holdings=holdings_by_client.get(p.client_id, {}),
                cost_basis=basis_by_client.get(p.client_id, {}),
                nav=p.nav,
                peak_nav=p.peak_nav,
            )
            for p in p_rows
        ]

    def update_portfolio_state(
        self,
        session: Session,
        *,
        client_id: str,
        expected_version: int,
        sim_session: int,
        cash_balance: float,
        accrued_interest_breakdown: float,
        holdings: dict[str, float],
        cost_basis: dict[str, float],
        nav: float,
        peak_nav: float,
        hhi: float,
        duration: float,
        liquidity_ratio: float,
        rolling_drawdown: float,
    ) -> PortfolioState:
        """Atomically persist updated portfolio state iff active DB portfolio_version matches expected_version."""
        if OPERATING_CASH_INSTRUMENT_ID in holdings:
            raise ValueError(f"{OPERATING_CASH_INSTRUMENT_ID} cannot enter holdings.")

        stmt = (
            update(PortfolioRow)
            .where(
                PortfolioRow.client_id == client_id,
                PortfolioRow.portfolio_version == expected_version,
            )
            .values(
                portfolio_version=expected_version + 1,
                sim_session=sim_session,
                cash_balance=cash_balance,
                accrued_interest_breakdown=accrued_interest_breakdown,
                nav=nav,
                peak_nav=peak_nav,
                hhi=hhi,
                duration=duration,
                liquidity_ratio=liquidity_ratio,
                rolling_drawdown=rolling_drawdown,
            )
        )
        res = session.execute(stmt)
        if res.rowcount != 1:  # type: ignore[attr-defined]
            raise OptimisticVersionConflictError(
                f"Optimistic lock failed for client_id={client_id}, expected_version={expected_version}."
            )

        session.execute(delete(HoldingRow).where(HoldingRow.client_id == client_id))
        for iid, qty in sorted(holdings.items()):
            if qty <= 0.0:
                continue
            session.add(
                HoldingRow(
                    client_id=client_id,
                    instrument_id=iid,
                    quantity=qty,
                    cost_basis_dirty_price=cost_basis[iid],
                )
            )
        session.flush()
        return self.get_portfolio_state(session, client_id)
