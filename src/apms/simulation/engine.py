"""Deterministic 14-step chronological SimulationEngine loop (Deliverable D2.14)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import numpy as np
from sqlalchemy import bindparam, func, insert, select, update
from sqlalchemy.orm import Session, sessionmaker

from apms.agents.orchestrator import ClientOrchestrationOutcome, ClientOrchestrator
from apms.config import Settings, get_settings
from apms.data.repositories.client_repo import ClientRepository
from apms.data.repositories.portfolio_repo import PortfolioRepository
from apms.db.models import (
    ClientMandateRow,
    InstrumentPriceRow,
    InstrumentRow,
    MarketSnapshotRow,
    PortfolioDailySnapshotRow,
    PortfolioRow,
)
from apms.financial.accounting import (
    apply_corporate_action_to_ledger,
    assert_portfolio_conservation,
    assert_universal_return_reconciliation,
)
from apms.financial.portfolio import PortfolioValuationMetrics, PortfolioValuator
from apms.financial.pricing import CorporateActionProcessor
from apms.financial.risk import RiskEngine
from apms.financial.schemas import (
    ClientMandate,
    ClientProfile,
    Order,
    PortfolioState,
    RegimeType,
)
from apms.governance.audit_ledger import AuditLedger, verify_audit_chain
from apms.messaging.event_bus import EventBus, InMemoryEventBus
from apms.messaging.outbox import OutboxRelay, OutboxRepository
from apms.simulation.clock import SimulationClock
from apms.simulation.events import DiscreteEventDispatcher, PreMarketEventDelta
from apms.simulation.execution import ExecutionSimulator
from apms.simulation.market import MarketDataFeed, MarketTickData

_INSERT_SNAPSHOT_STMT = insert(PortfolioDailySnapshotRow)
_UPD_PORTFOLIO_TICK_STMT = (
    update(PortfolioRow)
    .where(PortfolioRow.client_id == bindparam("b_client_id"))
    .values(
        sim_session=bindparam("sim_session"),
        cash_balance=bindparam("cash_balance"),
        accrued_interest_breakdown=bindparam("accrued_interest_breakdown"),
        nav=bindparam("nav"),
        peak_nav=bindparam("peak_nav"),
        hhi=bindparam("hhi"),
        duration=bindparam("duration"),
        liquidity_ratio=bindparam("liquidity_ratio"),
        rolling_drawdown=bindparam("rolling_drawdown"),
    )
)
_SEL_PORT_VERSION_SUM_STMT = select(func.coalesce(func.sum(PortfolioRow.portfolio_version), 0))


@dataclass(frozen=True)
class SessionStepSummary:
    """Telemetry summary for one completed session of the 14-step loop."""

    sim_session: int
    sim_date: str
    regime: RegimeType
    triggered_clients: list[str]
    calm_clients: list[str]
    executed_trades: int
    rejected_or_deferred_trades: int
    corporate_actions_settled: int
    max_nav_conservation_error: float
    outbox_published: int


@dataclass(frozen=True)
class SimulationRunSummary:
    """Aggregate summary returned after SimulationEngine.run(...) completes."""

    simulation_run_id: str
    sessions_executed: int
    total_executed_trades: int
    total_rejected_or_deferred: int
    total_corporate_actions: int
    max_nav_conservation_error: float
    audit_chain_valid: bool
    session_summaries: list[SessionStepSummary]


def _sync_market_tick_to_db(
    session: Session,
    tick: MarketTickData,
    delta: PreMarketEventDelta,
    *,
    sync_market_rows: bool = True,
    extra_changed_iids: set[str] | None = None,
) -> None:
    """Ensure current session MarketSnapshotRow, InstrumentPriceRows, and delta InstrumentRows match session t."""
    if sync_market_rows:
        snap = tick.snapshot
        existing_snap = session.scalar(
            select(MarketSnapshotRow).where(MarketSnapshotRow.snapshot_id == snap.snapshot_id)
        )
        if existing_snap is None:
            session.add(
                MarketSnapshotRow(
                    snapshot_id=snap.snapshot_id,
                    sim_session=snap.sim_session,
                    sim_date=snap.sim_date,
                    regime=snap.regime,
                    split_tag=snap.split_tag,
                    policy_rate_pct=snap.policy_rate_pct,
                    yield_2y_pct=snap.yield_2y_pct,
                    yield_10y_pct=snap.yield_10y_pct,
                    credit_spread_bbb_bps=snap.credit_spread_bbb_bps,
                    equity_index_level=snap.equity_index_level,
                    market_stress_index=snap.market_stress_index,
                )
            )
            session.flush()

        for iid, q in tick.quotes.items():
            existing_q = session.scalar(
                select(InstrumentPriceRow).where(
                    InstrumentPriceRow.sim_session == q.sim_session,
                    InstrumentPriceRow.instrument_id == iid,
                )
            )
            if existing_q is None:
                session.add(
                    InstrumentPriceRow(
                        sim_session=q.sim_session,
                        instrument_id=iid,
                        snapshot_id=q.snapshot_id,
                        clean_price=q.clean_price,
                        accrued_interest=q.accrued_interest,
                        dirty_price=q.dirty_price,
                        coupon_cash_paid=q.coupon_cash_paid,
                        principal_or_recovery_paid=q.principal_or_recovery_paid,
                        default_recovery_ref_price=q.default_recovery_ref_price,
                        daily_return=q.daily_return,
                        yield_to_maturity=q.yield_to_maturity,
                        credit_rating=q.credit_rating,
                        credit_tier=q.credit_tier,
                        credit_spread_bps=q.credit_spread_bps,
                        modified_duration=q.modified_duration,
                        convexity=q.convexity,
                        effective_spread_bps=q.effective_spread_bps,
                        liquidity_factor=q.liquidity_factor,
                        quote_as_of_session=q.quote_as_of_session,
                        quote_age_sessions=q.quote_age_sessions,
                        is_tradable=q.is_tradable,
                        defaulted=q.defaulted,
                        is_stale=q.is_stale,
                    )
                )

    # Sync discrete rating/suspension/default attributes to InstrumentRow master table.
    delta_iids = (
        delta.rating_changes.keys()
        | delta.suspend_instruments
        | delta.unsuspend_instruments
        | delta.default_instruments
        | (extra_changed_iids or set())
    )
    if delta_iids:
        rows_by_id = {
            r.instrument_id: r
            for r in session.scalars(select(InstrumentRow).where(InstrumentRow.instrument_id.in_(delta_iids))).all()
        }
        for iid in delta_iids:
            inst = tick.instruments.get(iid)
            row = rows_by_id.get(iid)
            if inst is not None and row is not None:
                row.credit_rating = inst.credit_rating
                row.credit_tier = inst.credit_tier
                row.is_tradable = inst.is_tradable
                row.defaulted = inst.defaulted
    session.flush()


class SimulationEngine:
    """Executes the frozen 14-step deterministic chronological session loop cleanly."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        clock: SimulationClock,
        market_feed: MarketDataFeed,
        event_dispatcher: DiscreteEventDispatcher | None = None,
        event_bus: EventBus | None = None,
        settings: Settings | None = None,
        orchestrator: ClientOrchestrator | None = None,
        execution_simulator: ExecutionSimulator | None = None,
        risk_engine: RiskEngine | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock
        self._market_feed = market_feed
        self._events = DiscreteEventDispatcher() if event_dispatcher is None else event_dispatcher
        self._bus: EventBus = InMemoryEventBus() if event_bus is None else event_bus
        self._settings = get_settings() if settings is None else settings
        self._client_repo = ClientRepository()
        self._portfolio_repo = PortfolioRepository()
        self._risk_engine = RiskEngine() if risk_engine is None else risk_engine
        self._orchestrator = ClientOrchestrator(settings=self._settings) if orchestrator is None else orchestrator
        self._executor = (
            ExecutionSimulator(hmac_secret=self._settings.apms_auth_hmac_secret.get_secret_value())
            if execution_simulator is None
            else execution_simulator
        )
        self._audit = AuditLedger()
        self._outbox_repo = OutboxRepository()
        self._relay = OutboxRelay(session_factory=session_factory, event_bus=self._bus, batch_size=500)

        # Cross-session ephemeral analytical caches keyed purely inside engine run lifetime.
        self._prev_regime: RegimeType | None = None
        self._prev_dirty_prices: dict[str, float] = {}
        self._last_coupon_dates: dict[str, str] = {}
        self._settled_default_or_maturity: set[str] = set()
        self._return_history: list[list[float]] = []
        self._last_review_session: dict[str, int] = {}
        self._settled_hold_weights: dict[str, tuple[int, int, str, dict[str, float]]] = {}
        self._last_instrument_flags: dict[str, tuple[str | None, int | None, bool, bool]] = {}
        self._outbox_may_have_pending: bool = True
        self._cached_clients: dict[str, ClientProfile] | None = None
        self._cached_mandates: dict[str, ClientMandate] | None = None
        self._mandate_change_sessions: set[int] = set()
        self._cached_portfolios: list[PortfolioState] | None = None
        self._cached_port_ver_sum: int = -1
        self._outbox_seq_cache: dict[tuple[str, str], int] = {}
        self._audit_head_cache: dict[str, tuple[str, int]] = {}

    async def step_session(self, *, simulation_run_id: str) -> SessionStepSummary:
        """Execute one complete session t in strict 1..14 step order."""
        # Step 1: Advance SimulationClock to (t, D_t).
        sim_session, sim_date = self._clock.advance()

        triggered_clients: list[str] = []
        calm_clients: list[str] = []
        executed_trades = 0
        rejected_or_deferred = 0
        corp_actions = 0
        max_nav_err = 0.0

        with self._session_factory() as db:
            if self._outbox_seq_cache:
                db.info["_outbox_seqs"] = dict(self._outbox_seq_cache)
            if self._audit_head_cache:
                db.info["_audit_head_hashes"] = dict(self._audit_head_cache)
            # Ensure baseline session-0 previous prices & coupon anchor dates exist on first step.
            if not self._prev_dirty_prices:
                base_tick = self._market_feed.load_baseline(db)
                self._prev_regime = base_tick.snapshot.regime
                self._prev_dirty_prices = {iid: q.dirty_price for iid, q in base_tick.quotes.items()}
                self._last_instrument_flags = {
                    iid: (inst.credit_rating, inst.credit_tier, inst.is_tradable, inst.defaulted)
                    for iid, inst in base_tick.instruments.items()
                }
                for iid in base_tick.instruments:
                    self._last_coupon_dates[iid] = self._clock.date_for(0)

            # Step 2: Load committed portfolio states & clients from session t-1.
            if self._cached_clients is None:
                self._cached_clients = {c.client_id: c for c in self._client_repo.list_clients(db)}
            clients = self._cached_clients
            if self._cached_portfolios is not None:
                db_ver_sum = int(db.connection().scalar(_SEL_PORT_VERSION_SUM_STMT) or 0)
                if db_ver_sum == self._cached_port_ver_sum:
                    portfolios = self._cached_portfolios
                else:
                    portfolios = self._portfolio_repo.list_all_portfolios(db)
            else:
                portfolios = self._portfolio_repo.list_all_portfolios(db)

            # Step 3: Collect pre-market discrete events for session t.
            delta = self._events.build_session_delta(sim_session)
            if delta.events:
                for ev in delta.events:
                    self._outbox_repo.enqueue(
                        db,
                        simulation_run_id=simulation_run_id,
                        client_id="GLOBAL",
                        topic="market.events",
                        event_type="MARKET_EVENT_OCCURRED",
                        payload=ev.model_dump(mode="json"),
                        core_insert=True,
                    )

            # Steps 4-5: Advance macro/quotes & sync DB market tables for ComplianceEngine.
            tick = self._market_feed.advance_session(
                db,
                sim_session=sim_session,
                sim_date=sim_date,
                event_delta=delta,
            )
            changed_iids: set[str] = set()
            for iid, inst in tick.instruments.items():
                cur_flags = (inst.credit_rating, inst.credit_tier, inst.is_tradable, inst.defaulted)
                if self._last_instrument_flags.get(iid) != cur_flags:
                    changed_iids.add(iid)
                    self._last_instrument_flags[iid] = cur_flags
            _sync_market_tick_to_db(
                db,
                tick,
                delta,
                sync_market_rows=not getattr(self._market_feed, "is_db_backed", False),
                extra_changed_iids=changed_iids,
            )

            instruments = tick.instruments
            quotes = tick.quotes
            ordered_insts = [instruments[k] for k in sorted(instruments.keys())]
            dirty_prices = {iid: q.dirty_price for iid, q in quotes.items()}
            accrued_map = {iid: q.accrued_interest for iid, q in quotes.items()}

            # Append ordered daily returns to history matrix for tick covariance estimator.
            self._return_history.append([quotes[i.instrument_id].daily_return for i in ordered_insts])
            ret_mat = np.asarray(self._return_history[-60:], dtype=np.float64)

            # Step 6: Settle scheduled coupons, bond maturities, and issuer defaults into cash.
            updated_portfolios: list[PortfolioState] = []
            cashflow_clients: set[str] = set()
            for state in portfolios:
                cur_state = state
                for iid, qty in list(state.holdings.items()):
                    if qty <= 0.0 or iid not in quotes or iid in self._settled_default_or_maturity:
                        continue
                    inst = instruments[iid]
                    q = quotes[iid]

                    settlement = None
                    if q.defaulted and q.principal_or_recovery_paid > 0.0:
                        settlement = CorporateActionProcessor.process_default_settlement(
                            inst,
                            sim_session=sim_session,
                            units_held=qty,
                            cost_basis_dirty_price=cur_state.cost_basis.get(iid, q.dirty_price),
                            credit_tier_override=10,
                        )
                    elif inst.maturity_session is not None and sim_session == inst.maturity_session:
                        settlement = CorporateActionProcessor.process_maturity_settlement(
                            inst,
                            sim_session=sim_session,
                            units_held=qty,
                            cost_basis_dirty_price=cur_state.cost_basis.get(iid, q.dirty_price),
                            last_coupon_date=self._last_coupon_dates.get(iid, sim_date),
                            current_date=sim_date,
                        )
                    elif q.coupon_cash_paid > 0.0 and sim_session in inst.coupon_sessions:
                        settlement = CorporateActionProcessor.process_coupon_payment(
                            inst,
                            sim_session=sim_session,
                            units_held=qty,
                            last_coupon_date=self._last_coupon_dates.get(iid, sim_date),
                            current_date=sim_date,
                        )

                    if settlement is not None:
                        cur_state = apply_corporate_action_to_ledger(
                            cur_state,
                            settlement,
                            dirty_prices,
                            accrued_interests=accrued_map,
                        )
                        corp_actions += 1
                        cashflow_clients.add(cur_state.client_id)
                        self._outbox_repo.enqueue(
                            db,
                            simulation_run_id=simulation_run_id,
                            client_id=cur_state.client_id,
                            topic="trade.executions",
                            event_type="CORPORATE_ACTION_SETTLED",
                            payload={
                                "instrument_id": iid,
                                "action_type": settlement.action_type,
                                "total_cash_credit": settlement.total_cash_credit,
                                "realized_pnl": settlement.realized_pnl,
                            },
                            core_insert=True,
                        )
                        self._audit.append(
                            db,
                            simulation_run_id=simulation_run_id,
                            sim_session=sim_session,
                            sim_date=sim_date,
                            client_id=cur_state.client_id,
                            actor="corporate_action_processor",
                            event_type="CORPORATE_ACTION_SETTLED",
                            payload={
                                "instrument_id": iid,
                                "action_type": settlement.action_type,
                                "total_cash_credit": settlement.total_cash_credit,
                                "realized_pnl": settlement.realized_pnl,
                            },
                            flush=False,
                        )
                        if settlement.action_type in {"MATURITY", "DEFAULT_RECOVERY"}:
                            # Persist version bump when holdings change on corporate action termination.
                            m_post_ca = PortfolioValuator.valuate_single(cur_state, instruments, quotes)
                            cur_state = self._portfolio_repo.update_portfolio_state(
                                db,
                                client_id=cur_state.client_id,
                                expected_version=cur_state.portfolio_version,
                                sim_session=sim_session,
                                cash_balance=cur_state.cash_balance,
                                accrued_interest_breakdown=m_post_ca.accrued_interest_breakdown,
                                holdings=dict(cur_state.holdings),
                                cost_basis=dict(cur_state.cost_basis),
                                nav=m_post_ca.nav,
                                peak_nav=m_post_ca.peak_nav,
                                hhi=m_post_ca.hhi,
                                duration=m_post_ca.duration,
                                liquidity_ratio=m_post_ca.liquidity_ratio,
                                rolling_drawdown=m_post_ca.rolling_drawdown,
                            )

                updated_portfolios.append(cur_state)

            for iid, q in quotes.items():
                if q.coupon_cash_paid > 0.0:
                    self._last_coupon_dates[iid] = sim_date
                if q.defaulted or (
                    instruments[iid].maturity_session is not None
                    and sim_session >= (instruments[iid].maturity_session or 0)
                ):
                    self._settled_default_or_maturity.add(iid)

            # Step 7: Resolve active versioned mandates on session t (cached between mandate transitions).
            if self._cached_mandates is None:
                self._mandate_change_sessions = set(db.scalars(select(ClientMandateRow.effective_from_session)).all())
                self._cached_mandates = self._client_repo.list_active_mandates_for_session(db, sim_session)
            elif sim_session in self._mandate_change_sessions or delta.mandate_update_clients:
                self._cached_mandates = self._client_repo.list_active_mandates_for_session(db, sim_session)
            mandates = self._cached_mandates
            for cid in delta.mandate_update_clients:
                if cid in mandates:
                    self._audit.append(
                        db,
                        simulation_run_id=simulation_run_id,
                        sim_session=sim_session,
                        sim_date=sim_date,
                        client_id=cid,
                        actor="simulation_engine",
                        event_type="MANDATE_VERSION_UPDATED",
                        payload={"mandate_version": mandates[cid].mandate_version},
                        flush=False,
                    )

            # Steps 8-9: Vectorized batch revaluation across all accounts & per-tick global covariance.
            refreshed_states, tick_metrics = PortfolioValuator.valuate_and_refresh_states(
                updated_portfolios,
                instruments,
                quotes,
                sim_session=sim_session,
            )
            # Reconcile universal return identity against session t-1 before trades.
            coupon_map = {iid: q.coupon_cash_paid for iid, q in quotes.items()}
            prin_map = {iid: q.principal_or_recovery_paid for iid, q in quotes.items()}
            portfolio_updates: list[dict[str, Any]] = []
            for pre_st, post_st, m in zip(portfolios, refreshed_states, tick_metrics, strict=True):
                assert_universal_return_reconciliation(
                    nav_before=pre_st.nav,
                    holdings_before=pre_st.holdings,
                    dirty_prices_before=self._prev_dirty_prices,
                    dirty_prices_now=dirty_prices,
                    coupon_cash_paid=coupon_map,
                    principal_or_recovery_paid=prin_map,
                    nav_after_actions=post_st.nav,
                    tolerance=1e-2,
                )
                portfolio_updates.append(
                    {
                        "b_client_id": post_st.client_id,
                        "sim_session": sim_session,
                        "cash_balance": post_st.cash_balance,
                        "accrued_interest_breakdown": post_st.accrued_interest_breakdown,
                        "nav": post_st.nav,
                        "peak_nav": post_st.peak_nav,
                        "hhi": m.hhi,
                        "duration": m.duration,
                        "liquidity_ratio": m.liquidity_ratio,
                        "rolling_drawdown": m.rolling_drawdown,
                    }
                )
            if portfolio_updates:
                db.connection().execute(_UPD_PORTFOLIO_TICK_STMT, portfolio_updates)
                if corp_actions > 0:
                    db.expire_all()

            tick_risk = self._risk_engine.get_tick_market_risk(
                sim_session,
                ordered_insts,
                quotes,
                return_history=ret_mat if len(ret_mat) >= 3 else None,
            )
            rolling_vol_map = {
                iid: float(tick_risk.asset_vols_ann[idx] / np.sqrt(250.0))
                for idx, iid in enumerate(tick_risk.instrument_ids)
            }

            # Steps 10-13: Triggers -> LangGraph PCAP -> Compliance -> Atomic Execution per client.
            final_states: list[PortfolioState] = []
            final_metrics: list[PortfolioValuationMetrics] = []

            for state, m in zip(refreshed_states, tick_metrics, strict=True):
                cid = state.client_id
                hold_entry = self._settled_hold_weights.get(cid)
                active_hold_weights: dict[str, float] | None = None
                if hold_entry is not None and cid not in delta.mandate_update_clients and cid not in cashflow_clients:
                    hp_ver, hm_ver, h_regime, h_weights = hold_entry
                    if (
                        hp_ver == state.portfolio_version
                        and hm_ver == mandates[cid].mandate_version
                        and h_regime == tick.snapshot.regime
                    ):
                        active_hold_weights = h_weights

                outcome: ClientOrchestrationOutcome = self._orchestrator.run_for_client(
                    simulation_run_id=simulation_run_id,
                    simulation_date=sim_date,
                    client=clients[cid],
                    mandate=mandates[cid],
                    portfolio=state,
                    metrics=m,
                    snapshot=tick.snapshot,
                    instruments=instruments,
                    quotes=quotes,
                    events=delta.events,
                    prev_regime=self._prev_regime,
                    rolling_asset_vol=rolling_vol_map,
                    last_review_session=self._last_review_session.get(cid, 0),
                    cashflow_credited=cid in cashflow_clients,
                    settled_hold_weights=active_hold_weights,
                    market_risk=tick_risk,
                    db_session=db,
                    log_calm_heartbeat=False,
                )

                if outcome.deliberation_level == 0:
                    calm_clients.append(cid)
                    final_states.append(state)
                    final_metrics.append(m)
                    continue

                triggered_clients.append(cid)
                self._last_review_session[cid] = sim_session
                self._outbox_repo.enqueue(
                    db,
                    simulation_run_id=simulation_run_id,
                    client_id=cid,
                    topic="portfolio.events",
                    event_type="PORTFOLIO_REVIEW_REQUIRED",
                    payload={
                        "sim_session": sim_session,
                        "deliberation_level": outcome.deliberation_level,
                        "trigger_codes": outcome.trigger_codes,
                    },
                    core_insert=True,
                )

                fstate = outcome.final_state
                if fstate is not None:
                    adj_res = fstate.get("adjudication")
                    if adj_res is not None and adj_res.outcome == "HOLD":
                        self._settled_hold_weights[cid] = (
                            state.portfolio_version,
                            mandates[cid].mandate_version,
                            tick.snapshot.regime,
                            dict(m.asset_class_weights),
                        )
                    else:
                        self._settled_hold_weights.pop(cid, None)

                    pct = fstate.get("proof_carrying_trade")
                    token = fstate.get("authorization_token")
                    c_status = fstate.get("compliance_status", "PENDING")
                    if c_status == "APPROVED" and pct is not None and token is not None:
                        order = Order(
                            order_id=uuid4(),
                            trade_id=pct.trade_id,
                            pct_id=pct.pct_id,
                            client_id=cid,
                            sim_session=sim_session,
                            action=pct.action,
                            instrument_id=pct.instrument_id,
                            quantity=pct.quantity,
                            ref_dirty_price=quotes[pct.instrument_id].dirty_price,
                            idempotency_key=pct.idempotency_key,
                            authorization_token=token.hmac_signature,
                        )
                        exec_outcome = self._executor.execute_authorized_order(
                            db,
                            order=order,
                            token=token,
                            simulation_run_id=simulation_run_id,
                            sim_date=sim_date,
                            instruments=instruments,
                            quotes=quotes,
                        )
                        executed_trades += 1
                        post_state = exec_outcome.portfolio_after
                        post_m = PortfolioValuator.valuate_single(post_state, instruments, quotes)
                        final_states.append(post_state)
                        final_metrics.append(post_m)
                        continue

                    if c_status in {"REJECTED", "DEFERRED", "REQUIRES_REVISION"} or (
                        adj_res is not None and adj_res.outcome in {"REJECT", "DEFER"}
                    ):
                        rejected_or_deferred += 1

                final_states.append(state)
                final_metrics.append(m)

            if calm_clients:
                self._audit.append(
                    db,
                    simulation_run_id=simulation_run_id,
                    sim_session=sim_session,
                    sim_date=sim_date,
                    client_id=None,
                    actor="simulation_engine",
                    event_type="MONITORING_HEARTBEAT",
                    payload={
                        "deliberation_level": 0,
                        "calm_count": len(calm_clients),
                        "calm_clients": calm_clients,
                    },
                    flush=False,
                )

            # Step 14: Assert conservation, persist PortfolioDailySnapshotRows, and commit.
            snapshot_payloads: list[dict[str, Any]] = []
            for st_final, m_final in zip(final_states, final_metrics, strict=True):
                expected_nav = assert_portfolio_conservation(st_final, dirty_prices)
                max_nav_err = max(max_nav_err, abs(st_final.nav - expected_nav))
                snapshot_payloads.append(
                    {
                        "simulation_run_id": simulation_run_id,
                        "client_id": st_final.client_id,
                        "sim_session": sim_session,
                        "portfolio_version": st_final.portfolio_version,
                        "cash_balance": st_final.cash_balance,
                        "nav": m_final.nav,
                        "hhi": m_final.hhi,
                        "duration": m_final.duration,
                        "liquidity_ratio": m_final.liquidity_ratio,
                        "rolling_drawdown": m_final.rolling_drawdown,
                        "asset_class_weights": m_final.asset_class_weights,
                    }
                )
            if snapshot_payloads:
                db.connection().execute(_INSERT_SNAPSHOT_STMT, snapshot_payloads)

            committed_seqs = dict(db.info.get("_outbox_seqs", {}))
            committed_hashes = dict(db.info.get("_audit_head_hashes", {}))
            db.commit()
            self._cached_portfolios = final_states
            self._cached_port_ver_sum = sum(st.portfolio_version for st in final_states)
            self._outbox_seq_cache = committed_seqs
            self._audit_head_cache = committed_hashes

        # Flush committed outbox rows asynchronously via configured EventBus when needed.
        if delta.events or corp_actions > 0 or triggered_clients or self._outbox_may_have_pending:
            flush_res = await self._relay.flush_until_drained(simulation_run_id=simulation_run_id)
            outbox_published = flush_res.published
            self._outbox_may_have_pending = flush_res.failed > 0
        else:
            outbox_published = 0

        self._prev_regime = tick.snapshot.regime
        self._prev_dirty_prices = dirty_prices

        return SessionStepSummary(
            sim_session=sim_session,
            sim_date=sim_date,
            regime=tick.snapshot.regime,
            triggered_clients=triggered_clients,
            calm_clients=calm_clients,
            executed_trades=executed_trades,
            rejected_or_deferred_trades=rejected_or_deferred,
            corporate_actions_settled=corp_actions,
            max_nav_conservation_error=max_nav_err,
            outbox_published=outbox_published,
        )

    async def run(
        self,
        *,
        simulation_run_id: str,
        num_sessions: int | None = None,
    ) -> SimulationRunSummary:
        """Execute num_sessions consecutive trading sessions and verify end-of-run audit integrity."""
        steps = self._clock.max_session if num_sessions is None else num_sessions
        await self._bus.start()
        summaries: list[SessionStepSummary] = []
        try:
            for _ in range(steps):
                summaries.append(await self.step_session(simulation_run_id=simulation_run_id))
        finally:
            await self._bus.stop()

        with self._session_factory() as db:
            chain_ok = verify_audit_chain(db, simulation_run_id)

        return SimulationRunSummary(
            simulation_run_id=simulation_run_id,
            sessions_executed=len(summaries),
            total_executed_trades=sum(s.executed_trades for s in summaries),
            total_rejected_or_deferred=sum(s.rejected_or_deferred_trades for s in summaries),
            total_corporate_actions=sum(s.corporate_actions_settled for s in summaries),
            max_nav_conservation_error=max((s.max_nav_conservation_error for s in summaries), default=0.0),
            audit_chain_valid=chain_ok,
            session_summaries=summaries,
        )


__all__ = [
    "SessionStepSummary",
    "SimulationEngine",
    "SimulationRunSummary",
]
