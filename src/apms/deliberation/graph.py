"""Bounded LangGraph StateGraph orchestrating PCAP v1.0 stages and Governance handoff (D2.12)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from apms.agents.adjudicator import DecisionAdjudicatorAgent
from apms.agents.challenger import ChallengerAgent
from apms.agents.client_agent import ClientIntelligenceAgent
from apms.agents.market_analyst import MarketAnalystAgent
from apms.agents.portfolio_manager import PortfolioManagerAgent
from apms.agents.risk_suitability import RiskSuitabilityAnalyst
from apms.config import Settings, get_settings
from apms.db.models import (
    AdjudicationRow,
    ChallengeResponseRow,
    ChallengeRow,
    ClaimAssessmentRow,
    DeliberationRow,
    EvidenceRecordRow,
    ProposalRow,
)
from apms.deliberation.evidence import EvidenceRegistry
from apms.deliberation.schemas import (
    AdjudicationResult,
    InvestmentProposal,
    MarketAssessment,
    StructuredClaim,
)
from apms.deliberation.state import DeliberationState
from apms.financial.risk import TickMarketRiskSnapshot
from apms.financial.schemas import (
    ClientMandate,
    ClientProfile,
    Instrument,
    InstrumentQuote,
    MandateContext,
    MarketEvent,
    MarketSnapshot,
    PortfolioState,
)
from apms.governance.compliance import ComplianceEngine
from apms.governance.counterfactual import CounterfactualEvaluator
from apms.governance.policies import (
    PolicyEvalContext,
    evaluate_policy_catalog,
)
from apms.governance.proof_carrying_trade import (
    ProofCarryingTradeAssembler,
    apply_governance_verdict_to_pct,
)
from apms.governance.schemas import CounterfactualResult, GovernanceComplianceStatus, ProofCarryingTrade


@dataclass(frozen=True)
class PCAPRunContext:
    """Immutable per-invocation client context bound cleanly during one LangGraph run."""

    client: ClientProfile
    mandate: ClientMandate
    portfolio: PortfolioState
    snapshot: MarketSnapshot
    instruments: Mapping[str, Instrument]
    quotes: Mapping[str, InstrumentQuote]
    events: Sequence[MarketEvent] = ()
    market_risk: TickMarketRiskSnapshot | None = None
    db_session: Session | None = None
    market_assessment: MarketAssessment | None = None


def _has_pre_deliberation_hard_breach(
    proposal: InvestmentProposal,
    mandate: ClientMandate,
    portfolio: PortfolioState,
    instruments: Mapping[str, Instrument],
    quotes: Mapping[str, InstrumentQuote],
    snapshot: MarketSnapshot,
) -> tuple[bool, list[str]]:
    """Detect unmistakable hard violations for immediate fast-path bypass to deterministic Governance."""
    if proposal.action == "HOLD" or proposal.instrument_id is None:
        return False, []
    inst = instruments.get(proposal.instrument_id)
    quote = quotes.get(proposal.instrument_id)
    reasons: list[str] = []

    if inst is None or quote is None:
        reasons.append("POL-008_MISSING_QUOTE")
        return True, reasons
    if quote.defaulted or inst.defaulted or not quote.is_tradable or not inst.is_tradable:
        reasons.append("POL-008_NON_TRADABLE_OR_DEFAULTED")
    if proposal.action == "BUY":
        if (
            inst.instrument_id in mandate.restricted_instruments
            or inst.asset_class in mandate.restricted_classes
            or inst.sector in mandate.restricted_sectors
        ):
            reasons.append("POL-001_RESTRICTED_ASSET")
        eff_tier = quote.credit_tier if quote.credit_tier is not None else inst.credit_tier
        if inst.asset_class != "EQUITY_ETF" and (eff_tier is None or eff_tier > mandate.max_credit_tier):
            reasons.append("POL-002_CREDIT_FLOOR_BREACH")
        if quote.dirty_price > 0.0 and portfolio.cash_balance + 1e-6 < proposal.quantity * quote.dirty_price:
            reasons.append("POL-007_INSUFFICIENT_CASH")
    else:
        held = portfolio.holdings.get(inst.instrument_id, 0.0)
        if held + 1e-9 < proposal.quantity:
            reasons.append("POL-007_INSUFFICIENT_HOLDING")

    _ = snapshot
    return bool(reasons), reasons


class PCAPWorkflowRunner:
    """Compiled bounded LangGraph StateGraph runner executing Level 1/2 PCAP workflows."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        client_agent: ClientIntelligenceAgent | None = None,
        market_analyst: MarketAnalystAgent | None = None,
        portfolio_manager: PortfolioManagerAgent | None = None,
        challenger: ChallengerAgent | None = None,
        risk_suitability: RiskSuitabilityAnalyst | None = None,
        adjudicator: DecisionAdjudicatorAgent | None = None,
        compliance_engine: ComplianceEngine | None = None,
    ) -> None:
        self._settings = get_settings() if settings is None else settings
        self._client_agent = ClientIntelligenceAgent() if client_agent is None else client_agent
        self._market_analyst = MarketAnalystAgent() if market_analyst is None else market_analyst
        self._pm = PortfolioManagerAgent() if portfolio_manager is None else portfolio_manager
        self._challenger = (
            ChallengerAgent(
                approach_limit_ratio=self._settings.approach_limit_ratio,
                drawdown_warning_ratio=self._settings.drawdown_warning_ratio,
                max_staleness_sessions=self._settings.max_execution_staleness_sessions,
            )
            if challenger is None
            else challenger
        )
        self._risk_suitability = RiskSuitabilityAnalyst() if risk_suitability is None else risk_suitability
        self._adjudicator = DecisionAdjudicatorAgent() if adjudicator is None else adjudicator
        self._compliance = ComplianceEngine(settings=self._settings) if compliance_engine is None else compliance_engine

    def run(
        self,
        *,
        simulation_run_id: str,
        simulation_date: str,
        deliberation_level: Literal[1, 2],
        trigger_codes: Sequence[str],
        drawdown_defense_active: bool,
        run_context: PCAPRunContext,
    ) -> DeliberationState:
        """Execute a strictly isolated, bounded PCAP workflow graph for one client."""
        delib_id = uuid4()
        registry = EvidenceRegistry()

        # Register grounded market, event, and portfolio evidence entries upfront.
        registry.register(
            evidence_id=run_context.snapshot.snapshot_id,
            source_type="MARKET_SNAPSHOT",
            reference_timestamp=simulation_date,
            freshness_age_sessions=0,
            metrics={
                "policy_rate_pct": run_context.snapshot.policy_rate_pct,
                "yield_10y_pct": run_context.snapshot.yield_10y_pct,
                "market_stress_index": run_context.snapshot.market_stress_index,
                "regime": run_context.snapshot.regime,
            },
        )
        for ev in run_context.events:
            registry.register(
                evidence_id=ev.event_id,
                source_type="MARKET_EVENT",
                reference_timestamp=simulation_date,
                freshness_age_sessions=0,
                metrics={"event_type": ev.event_type, "target_id": ev.target_id, "severity": ev.severity},
            )

        mandate_ctx: MandateContext = self._client_agent.resolve_mandate_context(
            client=run_context.client,
            mandate=run_context.mandate,
            portfolio=run_context.portfolio,
            sim_session=run_context.snapshot.sim_session,
            recent_events=list(run_context.events),
            drawdown_warning_ratio=self._settings.drawdown_warning_ratio,
        )
        market_assessment: MarketAssessment = (
            self._market_analyst.assess_market(
                snapshot=run_context.snapshot,
                instruments=run_context.instruments,
                quotes=run_context.quotes,
                events=run_context.events,
            )
            if run_context.market_assessment is None
            else run_context.market_assessment
        )

        # Build isolated graph with closures over per-run immutable context (zero shared state).
        cf_by_version: dict[int, CounterfactualResult] = {}

        def node_propose(state: DeliberationState) -> dict[str, Any]:
            v1 = self._pm.propose(
                mandate_context=mandate_ctx,
                portfolio=run_context.portfolio,
                snapshot=run_context.snapshot,
                instruments=run_context.instruments,
                quotes=run_context.quotes,
                market_assessment=market_assessment,
                trigger_codes=state["trigger_codes"],
                market_risk=run_context.market_risk,
                drawdown_defense_active=state["drawdown_defense_active"],
            )
            # Register referenced quote staleness evidence if quote exists.
            if v1.instrument_id and v1.instrument_id in run_context.quotes:
                q = run_context.quotes[v1.instrument_id]
                q_ev_id = f"QUOTE-{v1.instrument_id}-S{run_context.snapshot.sim_session}"
                registry.register(
                    evidence_id=q_ev_id,
                    source_type="MARKET_SNAPSHOT",
                    reference_timestamp=simulation_date,
                    freshness_age_sessions=q.quote_age_sessions,
                    metrics={"dirty_price": q.dirty_price, "is_stale": q.is_stale, "is_tradable": q.is_tradable},
                )

            cf_list = list(state["counterfactual_results"])
            v1_action = v1.action
            if v1_action != "HOLD" and v1.instrument_id and v1.instrument_id in run_context.quotes:
                cf1 = CounterfactualEvaluator.evaluate(
                    run_context.portfolio,
                    v1_action,
                    v1.instrument_id,
                    v1.quantity,
                    run_context.instruments,
                    run_context.quotes,
                    market_snapshot_id=run_context.snapshot.snapshot_id,
                )
                cf_by_version[v1.version] = cf1
                cf_list.append(cf1.model_dump(mode="json"))

            hard_breach, breach_reasons = _has_pre_deliberation_hard_breach(
                v1,
                run_context.mandate,
                run_context.portfolio,
                run_context.instruments,
                run_context.quotes,
                run_context.snapshot,
            )
            return {
                "proposal": v1,
                "proposal_history": [v1],
                "evidence": list(registry.all_records().values()),
                "counterfactual_results": cf_list,
                "pre_deliberation_hard_breach": hard_breach,
                "reason_codes": [*state["reason_codes"], *breach_reasons],
                "status": "FAST_PATH_HARD_BREACH" if hard_breach else ("HOLD" if v1.action == "HOLD" else "PROPOSED"),
            }

        def node_challenge(state: DeliberationState) -> dict[str, Any]:
            current = state["proposal"]
            assert current is not None
            new_challenges, cf_ch = self._challenger.review(
                proposal=current,
                mandate_context=mandate_ctx,
                portfolio=run_context.portfolio,
                snapshot=run_context.snapshot,
                instruments=run_context.instruments,
                quotes=run_context.quotes,
                market_assessment=market_assessment,
            )
            cf_list = list(state["counterfactual_results"])
            if cf_ch is not None and current.version not in cf_by_version:
                cf_by_version[current.version] = cf_ch
                cf_list.append(cf_ch.model_dump(mode="json"))

            # In second cycle of Level 2, merge responses' resolved context cleanly while keeping bounded cycle_count.
            return {
                "challenges": list(new_challenges),
                "counterfactual_results": cf_list,
                "cycle_count": state["cycle_count"] + 1,
                "probe_count": state["probe_count"] + 1,
                "status": "CHALLENGED",
            }

        def node_respond(state: DeliberationState) -> dict[str, Any]:
            current = state["proposal"]
            assert current is not None
            responses, revised = self._pm.respond(
                proposal=current,
                challenges=state["challenges"],
                mandate_context=mandate_ctx,
                portfolio=run_context.portfolio,
                snapshot=run_context.snapshot,
                instruments=run_context.instruments,
                quotes=run_context.quotes,
            )
            history = list(state["proposal_history"])
            cf_list = list(state["counterfactual_results"])
            active_prop = current
            if revised is not None:
                active_prop = revised
                history.append(revised)
                if revised.action != "HOLD" and revised.instrument_id and revised.instrument_id in run_context.quotes:
                    cf_rev = CounterfactualEvaluator.evaluate(
                        run_context.portfolio,
                        revised.action,
                        revised.instrument_id,
                        revised.quantity,
                        run_context.instruments,
                        run_context.quotes,
                        market_snapshot_id=run_context.snapshot.snapshot_id,
                    )
                    cf_by_version[revised.version] = cf_rev
                    cf_list.append(cf_rev.model_dump(mode="json"))

            return {
                "proposal": active_prop,
                "proposal_history": history,
                "responses": [*state["responses"], *responses],
                "counterfactual_results": cf_list,
                "revision_count": state["revision_count"] + 1,
                "status": "RESPONDED",
            }

        def node_suitability_probe(state: DeliberationState) -> dict[str, Any]:
            active = state["proposal"]
            assert active is not None
            cf_active = cf_by_version.get(active.version)
            if cf_active is None:
                cf_active = CounterfactualEvaluator.evaluate_static_portfolio(
                    run_context.portfolio,
                    run_context.instruments,
                    run_context.quotes,
                    market_snapshot_id=run_context.snapshot.snapshot_id,
                )
            rep = self._risk_suitability.evaluate(
                proposal=active,
                mandate_context=mandate_ctx,
                portfolio=run_context.portfolio,
                counterfactual=cf_active,
                market_assessment=market_assessment,
                instruments=run_context.instruments,
                quotes=run_context.quotes,
            )
            return {
                "suitability_report": rep,
                "probe_count": state["probe_count"] + 1,
                "status": "SUITABILITY_ASSESSED",
            }

        def _persist_pcap_trace(
            state: DeliberationState,
            *,
            adj: AdjudicationResult,
            v1: InvestmentProposal,
            v2: InvestmentProposal | None,
        ) -> None:
            db = run_context.db_session
            if db is None:
                return
            if (
                db.scalar(select(DeliberationRow).where(DeliberationRow.deliberation_id == adj.deliberation_id))
                is not None
            ):
                return

            db.add(
                DeliberationRow(
                    deliberation_id=adj.deliberation_id,
                    simulation_run_id=state["simulation_run_id"],
                    client_id=run_context.portfolio.client_id,
                    sim_session=run_context.snapshot.sim_session,
                    mandate_version=run_context.mandate.mandate_version,
                    snapshot_id=run_context.snapshot.snapshot_id,
                    deliberation_level=2 if state["deliberation_level"] == 2 else 1,
                    trigger_codes=list(state["trigger_codes"]),
                    outcome=adj.outcome,
                )
            )
            db.flush()

            seen_proposals: set[UUID] = set()
            claims_by_id: dict[str, StructuredClaim] = {}
            for prop in state["proposal_history"]:
                for claim in prop.supporting_claims:
                    claims_by_id[claim.claim_id] = claim
                if prop.proposal_id in seen_proposals:
                    continue
                seen_proposals.add(prop.proposal_id)
                cf_prop = cf_by_version.get(prop.version)
                db.add(
                    ProposalRow(
                        proposal_id=prop.proposal_id,
                        deliberation_id=adj.deliberation_id,
                        version=prop.version,
                        client_id=prop.client_id,
                        action=prop.action,
                        instrument_id=prop.instrument_id,
                        quantity=prop.quantity,
                        estimated_price=prop.estimated_price,
                        payload={
                            **prop.model_dump(mode="json"),
                            "counterfactual": cf_prop.model_dump(mode="json") if cf_prop is not None else None,
                        },
                    )
                )
            db.flush()

            seen_challenges: set[UUID] = set()
            for ch in state["challenges"]:
                if ch.challenge_id in seen_challenges:
                    continue
                seen_challenges.add(ch.challenge_id)
                db.add(
                    ChallengeRow(
                        challenge_id=ch.challenge_id,
                        deliberation_id=adj.deliberation_id,
                        proposal_id=ch.proposal_id,
                        category=ch.category,
                        severity=ch.severity,
                        recommended_action=ch.recommended_action,
                        payload=ch.model_dump(mode="json"),
                    )
                )
            db.flush()

            for resp in state["responses"]:
                if resp.challenge_id not in seen_challenges:
                    continue
                db.add(
                    ChallengeResponseRow(
                        deliberation_id=adj.deliberation_id,
                        challenge_id=resp.challenge_id,
                        response_type=resp.response_type,
                        unresolved=resp.unresolved,
                        payload=resp.model_dump(mode="json"),
                    )
                )

            for ev_rec in registry.all_records().values():
                db.add(
                    EvidenceRecordRow(
                        evidence_id=ev_rec.evidence_id,
                        deliberation_id=adj.deliberation_id,
                        source_type=ev_rec.source_type,
                        freshness_age_sessions=ev_rec.freshness_age_sessions,
                        payload_digest=ev_rec.payload_digest,
                        metrics=dict(ev_rec.metrics),
                    )
                )

            accepted_set = set(adj.accepted_claim_ids)
            for claim_id, score in adj.claim_scores.items():
                claim_obj = claims_by_id.get(claim_id)
                db.add(
                    ClaimAssessmentRow(
                        deliberation_id=adj.deliberation_id,
                        claim_id=claim_id,
                        source_agent=claim_obj.source_agent if claim_obj is not None else "portfolio_manager",
                        evidence_score=float(score),
                        accepted=claim_id in accepted_set,
                        score_breakdown={"composite_score": float(score)},
                    )
                )

            cf_v1 = cf_by_version.get(v1.version)
            cf_v2 = cf_by_version.get(v2.version) if v2 is not None else None
            suit = state["suitability_report"]
            db.add(
                AdjudicationRow(
                    deliberation_id=adj.deliberation_id,
                    proposal_id=adj.proposal_id,
                    outcome=adj.outcome,
                    selected_proposal_version=adj.selected_proposal_version,
                    requires_governance_review=adj.requires_governance_review,
                    decision_rationale=adj.decision_rationale,
                    payload={
                        **adj.model_dump(mode="json"),
                        "counterfactual_v1": cf_v1.model_dump(mode="json") if cf_v1 is not None else None,
                        "counterfactual_v2": cf_v2.model_dump(mode="json") if cf_v2 is not None else None,
                        "suitability_report": suit.model_dump(mode="json") if suit is not None else None,
                    },
                )
            )
            db.flush()

        def node_adjudicate(state: DeliberationState) -> dict[str, Any]:
            history = state["proposal_history"]
            v1 = history[0]
            v2 = history[-1] if len(history) > 1 else None

            if state["pre_deliberation_hard_breach"]:
                adj = AdjudicationResult(
                    deliberation_id=delib_id,
                    proposal_id=v1.proposal_id,
                    outcome="REJECT",
                    accepted_claim_ids=[],
                    rejected_claim_ids=[c.claim_id for c in v1.supporting_claims],
                    unresolved_challenge_ids=[],
                    selected_proposal_version=None,
                    decision_rationale=(
                        f"Fast-path pre-deliberation hard violation bypassed PCAP debate: "
                        f"{', '.join(state['reason_codes'])}."
                    ),
                    claim_scores={c.claim_id: 0.0 for c in v1.supporting_claims},
                    evidence_ids=list(v1.evidence_ids),
                    requires_governance_review=False,
                )
                _persist_pcap_trace(state, adj=adj, v1=v1, v2=None)
                return {
                    "adjudication": adj,
                    "compliance_status": "REJECTED",
                    "status": "ADJUDICATED_REJECT",
                }

            adj = self._adjudicator.adjudicate(
                deliberation_id=delib_id,
                original_proposal=v1,
                revised_proposal=v2,
                challenges=state["challenges"],
                responses=state["responses"],
                suitability_report=state["suitability_report"],
                original_counterfactual=cf_by_version.get(v1.version),
                revised_counterfactual=cf_by_version.get(v2.version) if v2 is not None else None,
                evidence_records=registry,
                max_staleness_sessions=self._settings.max_execution_staleness_sessions,
            )
            _persist_pcap_trace(state, adj=adj, v1=v1, v2=v2)
            return {
                "adjudication": adj,
                "status": f"ADJUDICATED_{adj.outcome}",
            }

        def node_govern(state: DeliberationState) -> dict[str, Any]:
            adj = state["adjudication"]
            selected = state["proposal"]
            assert adj is not None and selected is not None
            cf_sel = cf_by_version[selected.version]
            suit_id = (
                state["suitability_report"].suitability_report_id if state["suitability_report"] is not None else None
            )
            pct: ProofCarryingTrade = ProofCarryingTradeAssembler.assemble(
                selected_proposal=selected,
                adjudication=adj,
                counterfactual=cf_sel,
                simulation_run_id=state["simulation_run_id"],
                simulation_date=state["simulation_date"],
                deliberation_level=2 if state["deliberation_level"] == 2 else 1,
                suitability_report_id=suit_id,
                original_proposal_version=state["proposal_history"][0].version,
                policy_version=self._settings.policy_version,
            )

            if run_context.db_session is not None:
                if (
                    run_context.db_session.scalar(
                        select(DeliberationRow).where(DeliberationRow.deliberation_id == pct.deliberation_id)
                    )
                    is None
                ):
                    run_context.db_session.add(
                        DeliberationRow(
                            deliberation_id=pct.deliberation_id,
                            simulation_run_id=state["simulation_run_id"],
                            client_id=run_context.portfolio.client_id,
                            sim_session=run_context.snapshot.sim_session,
                            mandate_version=run_context.mandate.mandate_version,
                            snapshot_id=run_context.snapshot.snapshot_id,
                            deliberation_level=2 if state["deliberation_level"] == 2 else 1,
                            trigger_codes=list(state["trigger_codes"]),
                            outcome=adj.outcome,
                        )
                    )
                    run_context.db_session.flush()
                decision = self._compliance.evaluate_and_authorize(
                    run_context.db_session,
                    pct=pct,
                    sim_session=run_context.snapshot.sim_session,
                    simulation_run_id=state["simulation_run_id"],
                    sim_date=state["simulation_date"],
                )
                return {
                    "proof_carrying_trade": decision.pct,
                    "compliance_status": decision.status,
                    "authorization_token": decision.authorization_token,
                    "reason_codes": [*state["reason_codes"], *decision.reason_codes],
                    "status": f"GOVERNED_{decision.status}",
                }

            # Stateless deterministic policy evaluation when invoked without a DB session.
            assert selected.action != "HOLD" and selected.instrument_id is not None
            ctx = PolicyEvalContext(
                mandate=run_context.mandate,
                portfolio_before=run_context.portfolio,
                counterfactual=cf_sel,
                action=selected.action,
                quantity=selected.quantity,
                instrument=run_context.instruments.get(selected.instrument_id),
                quote=run_context.quotes.get(selected.instrument_id),
                instruments_by_id=dict(run_context.instruments),
                quotes_by_id=dict(run_context.quotes),
                pct=pct,
                active_db_mandate_version=run_context.mandate.mandate_version,
                active_db_portfolio_version=run_context.portfolio.portfolio_version,
                current_snapshot_id=run_context.snapshot.snapshot_id,
                snapshot_exists=True,
                max_execution_staleness_sessions=self._settings.max_execution_staleness_sessions,
                drawdown_warning_ratio=self._settings.drawdown_warning_ratio,
                policy_version=self._settings.policy_version,
            )
            recs = evaluate_policy_catalog(ctx)
            statuses = {r.status for r in recs}
            verdict: GovernanceComplianceStatus = (
                "REJECTED"
                if "FAIL" in statuses
                else (
                    "REQUIRES_REVISION"
                    if "REQUIRES_REVISION" in statuses
                    else ("DEFERRED" if "DEFER" in statuses else "APPROVED")
                )
            )
            reasons = [r.reason_code for r in recs if r.status != "PASS" and r.reason_code is not None]
            verdict_pct = apply_governance_verdict_to_pct(pct, compliance_status=verdict, policy_check_results=recs)
            return {
                "proof_carrying_trade": verdict_pct,
                "compliance_status": verdict,
                "reason_codes": [*state["reason_codes"], *reasons],
                "status": f"GOVERNED_{verdict}",
            }

        def route_after_propose(state: DeliberationState) -> str:
            prop = state["proposal"]
            if state["pre_deliberation_hard_breach"] or prop is None or prop.action == "HOLD":
                return "adjudicate"
            return "challenge"

        def route_after_challenge(state: DeliberationState) -> str:
            material = [ch for ch in state["challenges"] if ch.severity in {"CRITICAL", "HIGH", "MODERATE"}]
            max_revisions = 1
            if material and state["revision_count"] < max_revisions:
                return "respond"
            if state["deliberation_level"] == 2 and state["suitability_report"] is None:
                return "suitability_probe"
            return "adjudicate"

        def route_after_respond(state: DeliberationState) -> str:
            max_cycles = 2 if state["deliberation_level"] == 2 else 1
            has_v2 = len(state["proposal_history"]) > 1
            if state["deliberation_level"] == 2 and state["cycle_count"] < max_cycles and has_v2:
                return "challenge"
            if state["deliberation_level"] == 2 and state["suitability_report"] is None:
                return "suitability_probe"
            return "adjudicate"

        def route_after_adjudicate(state: DeliberationState) -> str:
            adj = state["adjudication"]
            if adj is not None and adj.outcome in {"ACCEPT", "ACCEPT_MODIFIED"}:
                return "govern"
            return str(END)

        graph = StateGraph(cast(Any, DeliberationState))
        graph.add_node("propose", node_propose)
        graph.add_node("challenge", node_challenge)
        graph.add_node("respond", node_respond)
        graph.add_node("suitability_probe", node_suitability_probe)
        graph.add_node("adjudicate", node_adjudicate)
        graph.add_node("govern", node_govern)

        graph.add_edge(START, "propose")
        graph.add_conditional_edges(
            "propose",
            route_after_propose,
            {"challenge": "challenge", "adjudicate": "adjudicate"},
        )
        graph.add_conditional_edges(
            "challenge",
            route_after_challenge,
            {"respond": "respond", "suitability_probe": "suitability_probe", "adjudicate": "adjudicate"},
        )
        graph.add_conditional_edges(
            "respond",
            route_after_respond,
            {"challenge": "challenge", "suitability_probe": "suitability_probe", "adjudicate": "adjudicate"},
        )
        graph.add_edge("suitability_probe", "adjudicate")
        graph.add_conditional_edges(
            "adjudicate",
            route_after_adjudicate,
            {"govern": "govern", END: END},
        )
        graph.add_edge("govern", END)

        compiled = graph.compile()
        init_state: DeliberationState = {
            "simulation_run_id": simulation_run_id,
            "simulation_date": simulation_date,
            "client_id": run_context.portfolio.client_id,
            "sim_session": run_context.snapshot.sim_session,
            "deliberation_id": str(delib_id),
            "deliberation_level": deliberation_level,
            "trigger_codes": list(trigger_codes),
            "drawdown_defense_active": drawdown_defense_active,
            "mandate_context": mandate_ctx.model_dump(mode="json"),
            "market_assessment": market_assessment.model_dump(mode="json"),
            "proposal": None,
            "proposal_history": [],
            "challenges": [],
            "responses": [],
            "suitability_report": None,
            "evidence": [],
            "counterfactual_results": [],
            "cycle_count": 0,
            "revision_count": 0,
            "probe_count": 0,
            "pre_deliberation_hard_breach": False,
            "adjudication": None,
            "proof_carrying_trade": None,
            "compliance_status": "PENDING",
            "authorization_token": None,
            "reason_codes": [],
            "status": "STARTED",
        }
        result = compiled.invoke(init_state, config={"recursion_limit": 12})
        return cast(DeliberationState, result)


__all__ = ["PCAPRunContext", "PCAPWorkflowRunner"]
