"""Portfolio Manager Agent generating constrained proposals and Stage 3 revisions (D2.10)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from uuid import uuid4

from apms.deliberation.schemas import (
    Challenge,
    ChallengeResponse,
    InvestmentProposal,
    MarketAssessment,
    StructuredClaim,
)
from apms.financial.optimization import OptimizationService, OptimizedOrderSpec
from apms.financial.portfolio import PortfolioValuator
from apms.financial.risk import RiskEngine, TickMarketRiskSnapshot
from apms.financial.schemas import (
    ClientMandate,
    Instrument,
    InstrumentQuote,
    MandateContext,
    MarketSnapshot,
    PortfolioState,
)
from apms.governance.counterfactual import CounterfactualEvaluator
from apms.governance.schemas import CounterfactualResult

ALLOWED_TOOLS: tuple[str, ...] = (
    "run_constrained_optimizer",
    "estimate_transaction_cost",
    "query_eligible_instruments",
    "compute_portfolio_metrics",
)


class PortfolioManagerAgent:
    """Optimizes and revises trade proposals within mandate bounds; zero compliance authority."""

    role_name: str = "portfolio_manager"
    allowed_tools: tuple[str, ...] = ALLOWED_TOOLS

    def __init__(
        self,
        *,
        optimizer: OptimizationService | None = None,
        risk_engine: RiskEngine | None = None,
    ) -> None:
        self._optimizer = OptimizationService() if optimizer is None else optimizer
        self._risk_engine = RiskEngine() if risk_engine is None else risk_engine

    @staticmethod
    def _is_cf_within_mandate(cf: CounterfactualResult, mandate: ClientMandate) -> bool:
        if cf.post_cash < -1e-6:
            return False
        if cf.post_asset_class_weights.get("EQUITY_ETF", 0.0) > mandate.max_equity_exposure + 1e-6:
            return False
        if cf.post_asset_class_weights.get("CORP_BOND", 0.0) > mandate.max_credit_exposure + 1e-6:
            return False
        if max(cf.post_issuer_weights.values(), default=0.0) > mandate.max_issuer_exposure + 1e-6:
            return False
        if max(cf.post_sector_weights.values(), default=0.0) > mandate.max_sector_exposure + 1e-6:
            return False
        if cf.post_liquidity_ratio + 1e-6 < mandate.min_liquidity_ratio:
            return False
        if cf.post_duration > mandate.max_duration + 1e-6:
            return False
        stress_loss = max(cf.stress_drawdown_100bps_rate, cf.stress_drawdown_150bps_spread)
        if stress_loss > mandate.max_stress_loss_tolerance + 1e-6:
            return False
        return True

    @classmethod
    def _select_primary_order(
        cls,
        *,
        orders: Sequence[OptimizedOrderSpec],
        mandate: ClientMandate,
        portfolio: PortfolioState,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
        snapshot_id: str,
    ) -> tuple[OptimizedOrderSpec, CounterfactualResult]:
        pre_metrics = PortfolioValuator.valuate_single(portfolio, instruments, quotes)
        mandatory = [o for o in orders if o.action == "SELL" and o.mandatory_compliance_trade]
        if mandatory:
            chosen = max(mandatory, key=lambda o: o.estimated_notional)
            cf = CounterfactualEvaluator.evaluate(
                portfolio,
                chosen.action,
                chosen.instrument_id,
                chosen.quantity,
                instruments,
                quotes,
                market_snapshot_id=snapshot_id,
                pre_metrics=pre_metrics,
            )
            return chosen, cf

        sorted_orders = sorted(orders, key=lambda o: o.estimated_notional, reverse=True)
        evaluated: list[tuple[OptimizedOrderSpec, CounterfactualResult]] = []
        for order in sorted_orders:
            cf = CounterfactualEvaluator.evaluate(
                portfolio,
                order.action,
                order.instrument_id,
                order.quantity,
                instruments,
                quotes,
                market_snapshot_id=snapshot_id,
                pre_metrics=pre_metrics,
            )
            if cls._is_cf_within_mandate(cf, mandate):
                return order, cf
            evaluated.append((order, cf))

        def _breach_excess(cf: CounterfactualResult) -> float:
            eq_w = cf.post_asset_class_weights.get("EQUITY_ETF", 0.0)
            cred_w = cf.post_asset_class_weights.get("CORP_BOND", 0.0)
            stress_loss = max(cf.stress_drawdown_100bps_rate, cf.stress_drawdown_150bps_spread)
            return (
                max(0.0, -cf.post_cash)
                + max(0.0, eq_w - mandate.max_equity_exposure)
                + max(0.0, cred_w - mandate.max_credit_exposure)
                + max(0.0, max(cf.post_issuer_weights.values(), default=0.0) - mandate.max_issuer_exposure)
                + max(0.0, max(cf.post_sector_weights.values(), default=0.0) - mandate.max_sector_exposure)
                + max(0.0, mandate.min_liquidity_ratio - cf.post_liquidity_ratio)
                + max(0.0, stress_loss - mandate.max_stress_loss_tolerance)
                + max(0.0, cf.post_duration - mandate.max_duration) * 0.1
            )

        return min(evaluated, key=lambda pair: (_breach_excess(pair[1]), -pair[0].estimated_notional))

    def propose(
        self,
        *,
        mandate_context: MandateContext,
        portfolio: PortfolioState,
        snapshot: MarketSnapshot,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
        market_assessment: MarketAssessment,
        trigger_codes: Sequence[str] = (),
        market_risk: TickMarketRiskSnapshot | None = None,
        drawdown_defense_active: bool | None = None,
    ) -> InvestmentProposal:
        """Synthesize initial Stage 1 InvestmentProposal (v1) via CVXPY OptimizationService."""
        ordered_insts = [instruments[k] for k in sorted(instruments.keys())]
        risk_snap = (
            self._risk_engine.get_tick_market_risk(snapshot.sim_session, ordered_insts, quotes)
            if market_risk is None
            else market_risk
        )
        opt_res = self._optimizer.optimize(
            mandate=mandate_context.mandate,
            portfolio=portfolio,
            instruments=ordered_insts,
            quotes=quotes,
            market_risk=risk_snap,
            drawdown_defense_active=drawdown_defense_active,
        )

        ev_ids = list(dict.fromkeys([snapshot.snapshot_id, *market_assessment.evidence_ids]))
        if not opt_res.orders:
            pre_metrics = PortfolioValuator.valuate_single(portfolio, instruments, quotes)
            hold_claim = StructuredClaim(
                claim_id=f"CLM-PM-HOLD-{snapshot.sim_session}",
                assertion="Current portfolio allocation lies within active drift and risk limits.",
                evidence_ids=ev_ids,
                source_agent=self.role_name,
                quantified_effect={"pre_nav": pre_metrics.nav, "pre_duration": pre_metrics.duration},
            )
            return InvestmentProposal(
                proposal_id=uuid4(),
                version=1,
                client_id=portfolio.client_id,
                mandate_version=mandate_context.mandate_version,
                portfolio_version=portfolio.portfolio_version,
                market_snapshot_id=snapshot.snapshot_id,
                action="HOLD",
                instrument_id=None,
                quantity=0.0,
                estimated_price=0.0,
                objective="Hold current positions; no economically material rebalance required.",
                supporting_claims=[hold_claim],
                assumptions=["No immediate rebalance benefit above micro-trade threshold."],
                alternatives_considered=[],
                expected_impact={
                    "post_duration": pre_metrics.duration,
                    "post_liquidity_ratio": pre_metrics.liquidity_ratio,
                },
                evidence_ids=ev_ids,
            )

        primary, cf = self._select_primary_order(
            orders=opt_res.orders,
            mandate=mandate_context.mandate,
            portfolio=portfolio,
            instruments=instruments,
            quotes=quotes,
            snapshot_id=snapshot.snapshot_id,
        )
        q_target = quotes[primary.instrument_id]

        alternatives: list[dict[str, str]] = []
        for alt in opt_res.orders:
            if alt.instrument_id != primary.instrument_id:
                alternatives.append(
                    {
                        "instrument_id": alt.instrument_id,
                        "reason": f"Secondary {alt.action} notional={alt.estimated_notional:.0f}",
                    }
                )
        if not alternatives:
            alternatives.append({"instrument_id": "HOLD", "reason": "Drift/compliance requires active rebalance."})

        trig_label = ",".join(trigger_codes) if trigger_codes else "REBALANCE"
        claim = StructuredClaim(
            claim_id=f"CLM-PM-V1-{primary.instrument_id}",
            assertion=(
                f"{primary.action} {primary.quantity:.2f} units of {primary.instrument_id} "
                f"({primary.reason}) in response to {trig_label}."
            ),
            evidence_ids=ev_ids,
            source_agent=self.role_name,
            assumption_dependencies=["Execution quote remains fresh until settlement"],
            quantified_effect={
                "post_duration": cf.post_duration,
                "post_liquidity_ratio": cf.post_liquidity_ratio,
                "estimated_fee_and_slippage": cf.estimated_fee_and_slippage,
            },
        )
        return InvestmentProposal(
            proposal_id=uuid4(),
            version=1,
            client_id=portfolio.client_id,
            mandate_version=mandate_context.mandate_version,
            portfolio_version=portfolio.portfolio_version,
            market_snapshot_id=snapshot.snapshot_id,
            action=primary.action,
            instrument_id=primary.instrument_id,
            quantity=primary.quantity,
            estimated_price=q_target.dirty_price,
            objective=primary.reason,
            supporting_claims=[claim],
            assumptions=["Liquidity haircut matches session quote", "No unmodeled intraday spread spike"],
            alternatives_considered=alternatives,
            expected_impact={
                "post_duration": cf.post_duration,
                "post_liquidity_ratio": cf.post_liquidity_ratio,
                "estimated_net_yield": cf.estimated_net_yield,
                "estimated_fee_and_slippage": cf.estimated_fee_and_slippage,
            },
            evidence_ids=ev_ids,
        )

    def respond(
        self,
        *,
        proposal: InvestmentProposal,
        challenges: Sequence[Challenge],
        mandate_context: MandateContext,
        portfolio: PortfolioState,
        snapshot: MarketSnapshot,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
    ) -> tuple[list[ChallengeResponse], InvestmentProposal | None]:
        """Respond to Stage 2 Challenger objections and build a revised v2 proposal if helpful."""
        if not challenges:
            return [], None

        responses: list[ChallengeResponse] = []
        revised_action = proposal.action
        revised_inst_id = proposal.instrument_id
        revised_qty = proposal.quantity
        qty_reduction_ratio = 1.0
        should_revise = False
        abort_to_hold = False
        cf_v1: CounterfactualResult | None = None
        if (
            proposal.action in {"BUY", "SELL"}
            and proposal.instrument_id is not None
            and proposal.instrument_id in quotes
            and any(ch.recommended_action == "SUBSTITUTE_INSTRUMENT" for ch in challenges)
        ):
            cf_v1 = CounterfactualEvaluator.evaluate(
                portfolio,
                proposal.action,
                proposal.instrument_id,
                proposal.quantity,
                instruments,
                quotes,
                market_snapshot_id=snapshot.snapshot_id,
            )

        for ch in challenges:
            if ch.severity == "CRITICAL" and ch.recommended_action in {"REJECT", "DEFER", "HOLD"}:
                responses.append(
                    ChallengeResponse(
                        challenge_id=ch.challenge_id,
                        response_type="INVESTIGATE" if ch.recommended_action == "DEFER" else "ACCEPT",
                        explanation=f"Acknowledged critical objection ({ch.claim}); halting disputed trade.",
                        evidence_ids=list(ch.evidence_ids),
                        unresolved=True,
                    )
                )
                abort_to_hold = True
            elif ch.recommended_action == "SUBSTITUTE_INSTRUMENT" and ch.alternative_instrument_id in quotes:
                alt_id = ch.alternative_instrument_id
                assert alt_id is not None
                alt_inst = instruments[alt_id]
                raw_alt_qty = (
                    ch.alternative_quantity if ch.alternative_quantity and ch.alternative_quantity > 0 else revised_qty
                )
                alt_quote = quotes[alt_id]
                alt_unimpaired = alt_quote.effective_spread_bps <= max(1.0, alt_inst.base_spread_bps * 1.5)
                scaled_alt_qty = raw_alt_qty if alt_unimpaired else raw_alt_qty * qty_reduction_ratio
                lot = alt_inst.min_lot_size
                aligned_qty = max(lot, math.floor(scaled_alt_qty / lot) * lot)
                alt_cf = (
                    CounterfactualEvaluator.evaluate(
                        portfolio,
                        "BUY",
                        alt_id,
                        aligned_qty,
                        instruments,
                        quotes,
                        market_snapshot_id=snapshot.snapshot_id,
                    )
                    if alt_inst.is_tradable and quotes[alt_id].is_tradable
                    else None
                )
                non_regressing = True
                if cf_v1 is not None and alt_cf is not None:
                    non_regressing = (
                        alt_cf.post_stressed_drawdown <= cf_v1.post_stressed_drawdown + 1e-4
                        and alt_cf.post_liquidity_ratio + 1e-4 >= cf_v1.post_liquidity_ratio - 0.01
                        and alt_cf.post_duration <= cf_v1.post_duration + 0.05
                    )
                alt_compliant = (
                    alt_cf is not None
                    and self._is_cf_within_mandate(alt_cf, mandate_context.mandate)
                    and non_regressing
                )
                if alt_inst.is_tradable and quotes[alt_id].is_tradable and alt_compliant:
                    revised_inst_id = alt_id
                    revised_qty = aligned_qty
                    should_revise = True
                    responses.append(
                        ChallengeResponse(
                            challenge_id=ch.challenge_id,
                            response_type="ACCEPT",
                            explanation=f"Substituted superior instrument {alt_id} (qty={aligned_qty:.2f}).",
                            evidence_ids=list(ch.evidence_ids),
                            revised_instrument_id=alt_id,
                            revised_quantity=aligned_qty,
                            unresolved=False,
                        )
                    )
                else:
                    responses.append(
                        ChallengeResponse(
                            challenge_id=ch.challenge_id,
                            response_type="CONTEST",
                            explanation=(
                                "Alternative instrument is non-tradable, violates limits, or regresses risk metrics."
                            ),
                            evidence_ids=list(ch.evidence_ids),
                            unresolved=not (alt_inst.is_tradable and quotes[alt_id].is_tradable),
                        )
                    )
            elif ch.recommended_action == "REDUCE_QUANTITY" and ch.alternative_quantity is not None and revised_inst_id:
                target_inst = instruments[revised_inst_id]
                lot = target_inst.min_lot_size
                candidate_qty = math.floor(ch.alternative_quantity / lot) * lot
                if candidate_qty > 0.0 and candidate_qty < revised_qty:
                    revised_qty = candidate_qty
                    if proposal.quantity > 0.0:
                        qty_reduction_ratio = min(qty_reduction_ratio, candidate_qty / proposal.quantity)
                    should_revise = True
                    responses.append(
                        ChallengeResponse(
                            challenge_id=ch.challenge_id,
                            response_type="ACCEPT",
                            explanation=f"Reduced quantity to {candidate_qty:.2f} units per Challenger feedback.",
                            evidence_ids=list(ch.evidence_ids),
                            revised_quantity=candidate_qty,
                            unresolved=False,
                        )
                    )
                elif should_revise and 0.0 < revised_qty <= candidate_qty < proposal.quantity:
                    responses.append(
                        ChallengeResponse(
                            challenge_id=ch.challenge_id,
                            response_type="ACCEPT",
                            explanation=(
                                f"Accepted stricter quantity reduction to {revised_qty:.2f} units "
                                f"(<= {candidate_qty:.2f})."
                            ),
                            evidence_ids=list(ch.evidence_ids),
                            revised_quantity=revised_qty,
                            unresolved=False,
                        )
                    )
                else:
                    responses.append(
                        ChallengeResponse(
                            challenge_id=ch.challenge_id,
                            response_type="CONTEST",
                            explanation="Proposed lot-rounded reduction leaves zero executable units.",
                            evidence_ids=list(ch.evidence_ids),
                            unresolved=ch.severity == "CRITICAL",
                        )
                    )
            else:
                responses.append(
                    ChallengeResponse(
                        challenge_id=ch.challenge_id,
                        response_type="CONTEST",
                        explanation=f"Logged {ch.severity} note; retaining core mandate alignment.",
                        evidence_ids=list(ch.evidence_ids),
                        unresolved=ch.severity in {"CRITICAL", "HIGH"},
                    )
                )

        if (
            abort_to_hold
            or not should_revise
            or revised_action == "HOLD"
            or revised_inst_id is None
            or revised_qty <= 0.0
        ):
            return responses, None

        q_rev = quotes[revised_inst_id]
        cf_rev = CounterfactualEvaluator.evaluate(
            portfolio,
            revised_action,
            revised_inst_id,
            revised_qty,
            instruments,
            quotes,
            market_snapshot_id=snapshot.snapshot_id,
        )
        ev_ids = list(dict.fromkeys([snapshot.snapshot_id, *proposal.evidence_ids]))
        rev_claim = StructuredClaim(
            claim_id=f"CLM-PM-V{proposal.version + 1}-{revised_inst_id}",
            assertion=f"Constructive v{proposal.version + 1}: {revised_action} {revised_qty:.2f} {revised_inst_id}.",
            evidence_ids=ev_ids,
            source_agent=self.role_name,
            quantified_effect={
                "post_duration": cf_rev.post_duration,
                "post_liquidity_ratio": cf_rev.post_liquidity_ratio,
                "estimated_fee_and_slippage": cf_rev.estimated_fee_and_slippage,
            },
        )
        revised_proposal = InvestmentProposal(
            proposal_id=uuid4(),
            version=proposal.version + 1,
            client_id=proposal.client_id,
            mandate_version=mandate_context.mandate_version,
            portfolio_version=portfolio.portfolio_version,
            market_snapshot_id=snapshot.snapshot_id,
            action=revised_action,
            instrument_id=revised_inst_id,
            quantity=revised_qty,
            estimated_price=q_rev.dirty_price,
            objective=f"Revised proposal v{proposal.version + 1} addressing Challenger risk probe.",
            supporting_claims=[rev_claim],
            assumptions=list(proposal.assumptions),
            alternatives_considered=[
                *proposal.alternatives_considered,
                {"instrument_id": str(proposal.instrument_id), "reason": "Superseded by lower-risk v2 revision"},
            ],
            expected_impact={
                "post_duration": cf_rev.post_duration,
                "post_liquidity_ratio": cf_rev.post_liquidity_ratio,
                "estimated_net_yield": cf_rev.estimated_net_yield,
                "estimated_fee_and_slippage": cf_rev.estimated_fee_and_slippage,
            },
            evidence_ids=ev_ids,
        )
        return responses, revised_proposal


__all__ = ["ALLOWED_TOOLS", "PortfolioManagerAgent"]
