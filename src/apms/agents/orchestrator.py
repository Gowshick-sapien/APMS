"""Stateless ClientOrchestrator coordinating isolated Level 0/1/2 per-client workflows (D2.12)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from apms.config import Settings, get_settings
from apms.deliberation.graph import PCAPRunContext, PCAPWorkflowRunner
from apms.deliberation.state import DeliberationState
from apms.deliberation.triggers import TriggerEvaluationResult, TriggerEvaluator
from apms.financial.portfolio import PortfolioValuationMetrics
from apms.financial.risk import TickMarketRiskSnapshot
from apms.financial.schemas import (
    ClientMandate,
    ClientProfile,
    Instrument,
    InstrumentQuote,
    MarketEvent,
    MarketSnapshot,
    PortfolioState,
    RegimeType,
)
from apms.governance.audit_ledger import AuditLedger


@dataclass(frozen=True)
class ClientOrchestrationOutcome:
    """Isolated orchestration outcome for one client on one simulation session."""

    client_id: str
    sim_session: int
    deliberation_level: Literal[0, 1, 2]
    trigger_codes: list[str]
    status: str
    final_state: DeliberationState | None


class ClientOrchestrator:
    """Invokes Level 0 calm bypass or isolated bounded LangGraph PCAP workflows per client."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        trigger_evaluator: TriggerEvaluator | None = None,
        workflow_runner: PCAPWorkflowRunner | None = None,
        audit_ledger: AuditLedger | None = None,
    ) -> None:
        self._settings = get_settings() if settings is None else settings
        self._triggers = TriggerEvaluator(settings=self._settings) if trigger_evaluator is None else trigger_evaluator
        self._runner = PCAPWorkflowRunner(settings=self._settings) if workflow_runner is None else workflow_runner
        self._audit = AuditLedger() if audit_ledger is None else audit_ledger

    def run_for_client(
        self,
        *,
        simulation_run_id: str,
        simulation_date: str,
        client: ClientProfile,
        mandate: ClientMandate,
        portfolio: PortfolioState,
        metrics: PortfolioValuationMetrics,
        snapshot: MarketSnapshot,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
        events: Sequence[MarketEvent] = (),
        prev_regime: RegimeType | None = None,
        rolling_asset_vol: Mapping[str, float] | None = None,
        last_review_session: int = 0,
        cashflow_credited: bool = False,
        settled_hold_weights: Mapping[str, float] | None = None,
        market_risk: TickMarketRiskSnapshot | None = None,
        db_session: Session | None = None,
        log_calm_heartbeat: bool = False,
    ) -> ClientOrchestrationOutcome:
        """Evaluate triggers for one client on an isolated copy of state and dispatch Level 0/1/2."""
        # Deep copy per-client mutable ledger objects so cross-client runs remain isolated.
        isolated_portfolio = portfolio.model_copy(deep=True)
        trig: TriggerEvaluationResult = self._triggers.evaluate(
            mandate=mandate,
            portfolio=isolated_portfolio,
            metrics=metrics,
            snapshot=snapshot,
            instruments=instruments,
            quotes=quotes,
            events=events,
            prev_regime=prev_regime,
            rolling_asset_vol=rolling_asset_vol,
            last_review_session=last_review_session,
            cashflow_credited=cashflow_credited,
            settled_hold_weights=settled_hold_weights,
        )

        if trig.deliberation_level == 0:
            if db_session is not None and log_calm_heartbeat:
                self._audit.append(
                    db_session,
                    simulation_run_id=simulation_run_id,
                    sim_session=snapshot.sim_session,
                    sim_date=simulation_date,
                    client_id=client.client_id,
                    actor="client_orchestrator",
                    event_type="MONITORING_HEARTBEAT",
                    payload={
                        "deliberation_level": 0,
                        "nav": metrics.nav,
                        "rolling_drawdown": metrics.rolling_drawdown,
                    },
                )
            return ClientOrchestrationOutcome(
                client_id=client.client_id,
                sim_session=snapshot.sim_session,
                deliberation_level=0,
                trigger_codes=[],
                status="CALM_BYPASS",
                final_state=None,
            )

        run_ctx = PCAPRunContext(
            client=client,
            mandate=mandate,
            portfolio=isolated_portfolio,
            snapshot=snapshot,
            instruments=instruments,
            quotes=quotes,
            events=events,
            market_risk=market_risk,
            db_session=db_session,
        )
        final_state = self._runner.run(
            simulation_run_id=simulation_run_id,
            simulation_date=simulation_date,
            deliberation_level=trig.deliberation_level,
            trigger_codes=trig.trigger_codes,
            drawdown_defense_active=trig.drawdown_defense_active,
            run_context=run_ctx,
        )
        return ClientOrchestrationOutcome(
            client_id=client.client_id,
            sim_session=snapshot.sim_session,
            deliberation_level=trig.deliberation_level,
            trigger_codes=trig.trigger_codes,
            status=final_state["status"],
            final_state=final_state,
        )


__all__ = ["ClientOrchestrationOutcome", "ClientOrchestrator"]
