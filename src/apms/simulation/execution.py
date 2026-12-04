"""Idempotent, single-use-token-gated simulated execution engine (Deliverable D2.4)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast
from uuid import uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from apms.config import get_settings
from apms.data.repositories.portfolio_repo import PortfolioRepository
from apms.db.models import (
    AuditLedgerRow,
    AuthorizationRow,
    ClientMandateRow,
    ExecutionRow,
    HoldingRow,
    InstrumentPriceRow,
    InstrumentRow,
    OrderRow,
    OutboxEventRow,
    PortfolioRow,
    ProofCarryingTradeRow,
    utc_now,
)
from apms.financial.accounting import apply_trade_to_ledger
from apms.financial.portfolio import PortfolioValuator
from apms.financial.pricing import compute_execution_quote
from apms.financial.schemas import (
    AssetClass,
    CreditRating,
    Execution,
    Instrument,
    InstrumentQuote,
    LiquidityTier,
    Order,
    PortfolioState,
    Sector,
)
from apms.governance.schemas import (
    AuthorizationToken,
    compute_audit_record_hash,
    verify_authorization_hmac,
)

GENESIS_AUDIT_HASH = "0" * 64


class UnauthorizedExecutionError(PermissionError):
    """Raised whenever execution is attempted without a valid, unconsumed AuthorizationToken."""


@dataclass(frozen=True)
class ExecutionOutcome:
    """Atomic execution outcome including settled ledger state and replay indicator."""

    execution: Execution
    portfolio_after: PortfolioState
    idempotent_replay: bool
    outbox_event_id: str
    audit_record_hash: str


def _is_postgresql(session: Session) -> bool:
    bind = session.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _with_row_lock(stmt: Any, session: Session) -> Any:
    return stmt.with_for_update() if _is_postgresql(session) else stmt


def _row_to_instrument(row: InstrumentRow) -> Instrument:
    return Instrument(
        instrument_id=row.instrument_id,
        name=row.name,
        asset_class=cast(AssetClass, row.asset_class),
        issuer_id=row.issuer_id,
        sector=cast(Sector, row.sector),
        is_diversified_fund=row.is_diversified_fund,
        currency=row.currency,
        par_value=row.par_value,
        credit_rating=cast(CreditRating | None, row.credit_rating),
        credit_tier=row.credit_tier,
        maturity_session=row.maturity_session,
        maturity_months_remaining=row.initial_maturity_months,
        coupon_rate=row.coupon_rate,
        coupon_frequency=cast(Any, row.coupon_frequency),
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
        credit_rating=cast(CreditRating | None, row.credit_rating),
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


def _execution_row_to_domain(row: ExecutionRow, ref_dirty_price: float, effective_spread_bps: float) -> Execution:
    return Execution(
        execution_id=row.execution_id,
        order_id=row.order_id,
        trade_id=row.trade_id,
        client_id=row.client_id,
        idempotency_key=row.idempotency_key,
        sim_session=row.sim_session,
        action=cast(Any, row.action),
        instrument_id=row.instrument_id,
        quantity=row.quantity,
        ref_dirty_price=ref_dirty_price,
        effective_spread_bps=effective_spread_bps,
        fill_price=row.fill_price,
        fee=row.fee,
        slippage_cost=row.slippage_cost,
        cash_before=row.cash_before,
        cash_after=row.cash_after,
        realized_pnl=row.realized_pnl,
        portfolio_version_before=row.portfolio_version_before,
        portfolio_version_after=row.portfolio_version_after,
        executed_utc=row.executed_utc,
    )


class ExecutionSimulator:
    """Zero-bypass simulated order executor gated by single-use HMAC AuthorizationTokens."""

    def __init__(self, *, hmac_secret: str | None = None) -> None:
        self._hmac_secret = hmac_secret
        self._portfolio_repo = PortfolioRepository()

    def execute_authorized_order(
        self,
        session: Session,
        *,
        order: Order,
        token: AuthorizationToken | None,
        simulation_run_id: str,
        sim_date: str,
        instruments: Mapping[str, Instrument] | None = None,
        quotes: Mapping[str, InstrumentQuote] | None = None,
    ) -> ExecutionOutcome:
        """Verify HMAC AuthorizationToken, consume it atomically, and settle trade into DB."""
        if token is None:
            raise UnauthorizedExecutionError("Execution attempted without an AuthorizationToken.")

        secret = (
            self._hmac_secret
            if self._hmac_secret is not None
            else get_settings().apms_auth_hmac_secret.get_secret_value()
        )
        if not verify_authorization_hmac(token, secret):
            raise UnauthorizedExecutionError("Invalid AuthorizationToken HMAC-SHA256 signature.")

        if order.authorization_token != token.hmac_signature:
            raise UnauthorizedExecutionError("Order authorization_token does not match AuthorizationToken signature.")
        if order.trade_id != token.trade_id or order.pct_id != token.pct_id or order.client_id != token.client_id:
            raise UnauthorizedExecutionError("Order identity does not match AuthorizationToken claims.")

        # Idempotent execution check: identical (client_id, idempotency_key) acks safely with zero mutation.
        existing_exec = session.scalar(
            select(ExecutionRow).where(
                ExecutionRow.client_id == order.client_id,
                ExecutionRow.idempotency_key == order.idempotency_key,
            )
        )
        if existing_exec is not None:
            if (
                existing_exec.trade_id != order.trade_id
                or existing_exec.instrument_id != order.instrument_id
                or abs(existing_exec.quantity - order.quantity) > 1e-9
            ):
                raise UnauthorizedExecutionError(
                    f"Idempotency key {order.idempotency_key} already bound to a different trade."
                )
            current_state = self._portfolio_repo.get_portfolio_state(session, order.client_id)
            return ExecutionOutcome(
                execution=_execution_row_to_domain(existing_exec, order.ref_dirty_price, 0.0),
                portfolio_after=current_state,
                idempotent_replay=True,
                outbox_event_id="",
                audit_record_hash="",
            )

        # Lock persisted AuthorizationRow, ProofCarryingTradeRow, PortfolioRow, and active mandate.
        auth_row = session.scalar(
            _with_row_lock(select(AuthorizationRow).where(AuthorizationRow.token_id == token.token_id), session)
        )
        if auth_row is None:
            raise UnauthorizedExecutionError(f"Unknown AuthorizationToken {token.token_id}.")
        if auth_row.consumed_at is not None:
            raise UnauthorizedExecutionError(f"AuthorizationToken {token.token_id} has already been consumed.")
        if auth_row.hmac_signature != token.hmac_signature:
            raise UnauthorizedExecutionError("Persisted AuthorizationToken HMAC mismatch.")
        if order.sim_session > auth_row.expires_at_session:
            raise UnauthorizedExecutionError(
                f"AuthorizationToken expired at session {auth_row.expires_at_session} (current={order.sim_session})."
            )
        if (
            auth_row.pct_id != token.pct_id
            or auth_row.trade_id != token.trade_id
            or auth_row.client_id != token.client_id
            or auth_row.portfolio_version != token.portfolio_version
            or auth_row.mandate_version != token.mandate_version
            or auth_row.market_snapshot_id != token.market_snapshot_id
            or auth_row.payload_sha256 != token.payload_sha256
        ):
            raise UnauthorizedExecutionError("AuthorizationToken claims do not match persisted authorization record.")

        pct_row = session.scalar(select(ProofCarryingTradeRow).where(ProofCarryingTradeRow.pct_id == token.pct_id))
        if pct_row is None or pct_row.compliance_status != "APPROVED":
            raise UnauthorizedExecutionError(f"PCT {token.pct_id} is missing or not APPROVED.")
        if pct_row.payload_sha256 != token.payload_sha256:
            raise UnauthorizedExecutionError("PCT payload_sha256 does not match AuthorizationToken digest.")
        if (
            pct_row.trade_id != token.trade_id
            or pct_row.client_id != token.client_id
            or pct_row.portfolio_version != token.portfolio_version
            or pct_row.mandate_version != token.mandate_version
            or pct_row.market_snapshot_id != token.market_snapshot_id
        ):
            raise UnauthorizedExecutionError("PCT lock claims do not match AuthorizationToken claims.")

        pct_body = pct_row.payload
        if (
            pct_body.get("action") != order.action
            or pct_body.get("instrument_id") != order.instrument_id
            or abs(float(pct_body.get("quantity", -1.0)) - order.quantity) > 1e-6
        ):
            raise UnauthorizedExecutionError("Order action, instrument_id, or quantity diverges from approved PCT.")

        p_row = session.scalar(
            _with_row_lock(select(PortfolioRow).where(PortfolioRow.client_id == order.client_id), session)
        )
        if p_row is None:
            raise UnauthorizedExecutionError(f"Unknown portfolio for client_id={order.client_id}.")
        if p_row.portfolio_version != token.portfolio_version:
            raise UnauthorizedExecutionError(
                f"Stale portfolio_version in token ({token.portfolio_version}) vs DB ({p_row.portfolio_version})."
            )

        active_mandate_ver = session.scalar(
            select(ClientMandateRow.mandate_version)
            .where(
                ClientMandateRow.client_id == order.client_id,
                ClientMandateRow.effective_from_session <= order.sim_session,
            )
            .order_by(ClientMandateRow.mandate_version.desc())
            .limit(1)
        )
        if active_mandate_ver is None or active_mandate_ver != token.mandate_version:
            raise UnauthorizedExecutionError(
                f"Stale mandate_version in token ({token.mandate_version}) vs active DB ({active_mandate_ver})."
            )

        # Atomic single-use token consumption: strictly 1 row updated.
        consumed_ts = utc_now()
        consume_res = session.execute(
            update(AuthorizationRow)
            .where(
                AuthorizationRow.token_id == token.token_id,
                AuthorizationRow.consumed_at.is_(None),
            )
            .values(consumed_at=consumed_ts)
        )
        if consume_res.rowcount != 1:  # type: ignore[attr-defined]
            raise UnauthorizedExecutionError(f"Single-use consumption failed for AuthorizationToken {token.token_id}.")

        # Resolve instruments, quotes, and current locked portfolio state.
        portfolio_before = self._portfolio_repo.get_portfolio_state(session, order.client_id)
        inst_map = self._resolve_instruments(session, order, portfolio_before, instruments)
        quote_map = self._resolve_quotes(session, order.sim_session, inst_map, quotes)

        trade_inst = inst_map[order.instrument_id]
        trade_quote = quote_map[order.instrument_id]
        if trade_quote.snapshot_id != token.market_snapshot_id:
            raise UnauthorizedExecutionError(
                f"Quote snapshot_id {trade_quote.snapshot_id} != token snapshot_id {token.market_snapshot_id}."
            )
        if trade_quote.defaulted or not trade_quote.is_tradable or not trade_inst.is_tradable:
            raise UnauthorizedExecutionError(f"Instrument {order.instrument_id} is non-tradable or defaulted.")

        quote_brk = compute_execution_quote(
            action=order.action,
            quantity=order.quantity,
            ref_dirty_price=trade_quote.dirty_price,
            effective_spread_bps=trade_quote.effective_spread_bps,
            transaction_fee_bps=trade_inst.transaction_fee_bps,
        )
        dirty_prices = {iid: q.dirty_price for iid, q in quote_map.items()}
        accrued_map = {iid: q.accrued_interest for iid, q in quote_map.items()}

        portfolio_after, realized_pnl = apply_trade_to_ledger(
            portfolio_before,
            order.action,
            order.instrument_id,
            order.quantity,
            quote_brk,
            dirty_prices,
            accrued_interests=accrued_map,
            next_version=portfolio_before.portfolio_version + 1,
            sim_session=order.sim_session,
        )
        post_metrics = PortfolioValuator.valuate_single(portfolio_after, inst_map, quote_map)

        # Persist updated portfolio and holdings atomically inside transaction.
        p_row.portfolio_version = portfolio_after.portfolio_version
        p_row.sim_session = order.sim_session
        p_row.cash_balance = portfolio_after.cash_balance
        p_row.accrued_interest_breakdown = post_metrics.accrued_interest_breakdown
        p_row.nav = post_metrics.nav
        p_row.peak_nav = post_metrics.peak_nav
        p_row.hhi = post_metrics.hhi
        p_row.duration = post_metrics.duration
        p_row.liquidity_ratio = post_metrics.liquidity_ratio
        p_row.rolling_drawdown = post_metrics.rolling_drawdown

        session.execute(delete(HoldingRow).where(HoldingRow.client_id == order.client_id))
        for iid, qty in sorted(portfolio_after.holdings.items()):
            if qty > 0.0:
                session.add(
                    HoldingRow(
                        client_id=order.client_id,
                        instrument_id=iid,
                        quantity=qty,
                        cost_basis_dirty_price=portfolio_after.cost_basis[iid],
                    )
                )

        order_row = OrderRow(
            order_id=order.order_id,
            trade_id=order.trade_id,
            pct_id=order.pct_id,
            client_id=order.client_id,
            sim_session=order.sim_session,
            action=order.action,
            instrument_id=order.instrument_id,
            quantity=order.quantity,
            idempotency_key=order.idempotency_key,
            authorization_token_id=token.token_id,
        )
        session.add(order_row)
        session.flush()

        exec_id = uuid4()
        executed_utc = utc_now()
        exec_row = ExecutionRow(
            execution_id=exec_id,
            order_id=order.order_id,
            trade_id=order.trade_id,
            client_id=order.client_id,
            idempotency_key=order.idempotency_key,
            sim_session=order.sim_session,
            action=order.action,
            instrument_id=order.instrument_id,
            quantity=order.quantity,
            fill_price=quote_brk.fill_price,
            fee=quote_brk.fee,
            slippage_cost=quote_brk.slippage_cost,
            cash_before=portfolio_before.cash_balance,
            cash_after=portfolio_after.cash_balance,
            realized_pnl=realized_pnl,
            portfolio_version_before=portfolio_before.portfolio_version,
            portfolio_version_after=portfolio_after.portfolio_version,
            executed_utc=executed_utc,
        )
        session.add(exec_row)

        next_seq = (
            session.scalar(
                select(func.coalesce(func.max(OutboxEventRow.client_event_seq), 0)).where(
                    OutboxEventRow.simulation_run_id == simulation_run_id,
                    OutboxEventRow.client_id == order.client_id,
                )
            )
            or 0
        ) + 1
        outbox_id = uuid4()
        outbox_payload: dict[str, Any] = {
            "execution_id": str(exec_id),
            "order_id": str(order.order_id),
            "trade_id": str(order.trade_id),
            "pct_id": str(order.pct_id),
            "client_id": order.client_id,
            "sim_session": order.sim_session,
            "action": order.action,
            "instrument_id": order.instrument_id,
            "quantity": order.quantity,
            "fill_price": quote_brk.fill_price,
            "fee": quote_brk.fee,
            "slippage_cost": quote_brk.slippage_cost,
            "cash_before": portfolio_before.cash_balance,
            "cash_after": portfolio_after.cash_balance,
            "realized_pnl": realized_pnl,
            "portfolio_version_after": portfolio_after.portfolio_version,
        }
        session.add(
            OutboxEventRow(
                event_id=outbox_id,
                simulation_run_id=simulation_run_id,
                client_id=order.client_id,
                client_event_seq=next_seq,
                causation_id=order.trade_id,
                topic="trade.executions",
                event_type="TRADE_EXECUTED",
                payload=outbox_payload,
            )
        )

        last_audit = session.scalar(
            _with_row_lock(
                select(AuditLedgerRow)
                .where(AuditLedgerRow.simulation_run_id == simulation_run_id)
                .order_by(AuditLedgerRow.sequence_no.desc())
                .limit(1),
                session,
            )
        )
        prev_hash = last_audit.record_hash if last_audit is not None else GENESIS_AUDIT_HASH
        audit_payload: dict[str, Any] = {
            "simulation_run_id": simulation_run_id,
            "sim_session": order.sim_session,
            "sim_date": sim_date,
            "client_id": order.client_id,
            "actor": "execution_simulator",
            "event_type": "TRADE_EXECUTED",
            **outbox_payload,
        }
        rec_hash = compute_audit_record_hash(prev_hash, audit_payload)
        session.add(
            AuditLedgerRow(
                event_id=uuid4(),
                simulation_run_id=simulation_run_id,
                sim_session=order.sim_session,
                sim_date=sim_date,
                client_id=order.client_id,
                actor="execution_simulator",
                event_type="TRADE_EXECUTED",
                event_payload=audit_payload,
                prev_hash=prev_hash,
                record_hash=rec_hash,
            )
        )
        session.flush()

        execution = Execution(
            execution_id=exec_id,
            order_id=order.order_id,
            trade_id=order.trade_id,
            client_id=order.client_id,
            idempotency_key=order.idempotency_key,
            sim_session=order.sim_session,
            action=order.action,
            instrument_id=order.instrument_id,
            quantity=order.quantity,
            ref_dirty_price=trade_quote.dirty_price,
            effective_spread_bps=trade_quote.effective_spread_bps,
            fill_price=quote_brk.fill_price,
            fee=quote_brk.fee,
            slippage_cost=quote_brk.slippage_cost,
            cash_before=portfolio_before.cash_balance,
            cash_after=portfolio_after.cash_balance,
            realized_pnl=realized_pnl,
            portfolio_version_before=portfolio_before.portfolio_version,
            portfolio_version_after=portfolio_after.portfolio_version,
            executed_utc=executed_utc,
        )
        return ExecutionOutcome(
            execution=execution,
            portfolio_after=portfolio_after,
            idempotent_replay=False,
            outbox_event_id=str(outbox_id),
            audit_record_hash=rec_hash,
        )

    @staticmethod
    def _resolve_instruments(
        session: Session,
        order: Order,
        portfolio: PortfolioState,
        provided: Mapping[str, Instrument] | None,
    ) -> dict[str, Instrument]:
        needed = set(portfolio.holdings.keys()) | {order.instrument_id}
        result: dict[str, Instrument] = dict(provided) if provided is not None else {}
        missing = sorted(needed - set(result.keys()))
        if missing:
            rows = session.scalars(select(InstrumentRow).where(InstrumentRow.instrument_id.in_(missing))).all()
            for r in rows:
                result[r.instrument_id] = _row_to_instrument(r)
        still_missing = needed - set(result.keys())
        if still_missing:
            raise KeyError(f"Missing instrument metadata for: {sorted(still_missing)}")
        return result

    @staticmethod
    def _resolve_quotes(
        session: Session,
        sim_session: int,
        inst_map: Mapping[str, Instrument],
        provided: Mapping[str, InstrumentQuote] | None,
    ) -> dict[str, InstrumentQuote]:
        needed = set(inst_map.keys())
        result: dict[str, InstrumentQuote] = dict(provided) if provided is not None else {}
        missing = sorted(needed - set(result.keys()))
        if missing:
            rows = session.scalars(
                select(InstrumentPriceRow).where(
                    InstrumentPriceRow.sim_session == sim_session,
                    InstrumentPriceRow.instrument_id.in_(missing),
                )
            ).all()
            for r in rows:
                result[r.instrument_id] = _row_to_quote(r)
        still_missing = needed - set(result.keys())
        if still_missing:
            raise KeyError(f"Missing session={sim_session} quotes for: {sorted(still_missing)}")
        return result


__all__ = [
    "ExecutionOutcome",
    "ExecutionSimulator",
    "GENESIS_AUDIT_HASH",
    "UnauthorizedExecutionError",
]
