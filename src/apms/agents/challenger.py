"""Adversarial Challenger Agent auditing raw market and ledger state across 6 axes (D2.10)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from apms.deliberation.challenge import deduplicate_challenges
from apms.deliberation.schemas import (
    Challenge,
    ChallengeCategory,
    ChallengeSeverity,
    InvestmentProposal,
    MarketAssessment,
    RecommendedAction,
)
from apms.financial.schemas import (
    Instrument,
    InstrumentQuote,
    MandateContext,
    MarketSnapshot,
    PortfolioState,
)
from apms.governance.counterfactual import CounterfactualEvaluator
from apms.governance.policies import is_issuer_cap_applicable, is_sector_cap_applicable
from apms.governance.schemas import CounterfactualResult

ALLOWED_TOOLS: tuple[str, ...] = (
    "recompute_post_trade_exposures",
    "run_counterfactual",
    "query_comparable_instruments",
    "check_liquidity_trend",
    "check_correlation_cluster",
    "check_data_freshness",
)

_EPS = 1e-6


class ChallengerAgent:
    """Independent adversarial verifier inspecting raw state across all 6 PCAP probe axes."""

    role_name: str = "challenger"
    allowed_tools: tuple[str, ...] = ALLOWED_TOOLS

    def __init__(
        self,
        *,
        approach_limit_ratio: float = 0.90,
        drawdown_warning_ratio: float = 0.85,
        max_staleness_sessions: int = 0,
    ) -> None:
        self._approach_limit_ratio = approach_limit_ratio
        self._drawdown_warning_ratio = drawdown_warning_ratio
        self._max_staleness_sessions = max_staleness_sessions

    def review(
        self,
        *,
        proposal: InvestmentProposal,
        mandate_context: MandateContext,
        portfolio: PortfolioState,
        snapshot: MarketSnapshot,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
        market_assessment: MarketAssessment | None = None,
        lookback_history: Mapping[str, Any] | None = None,
    ) -> tuple[list[Challenge], CounterfactualResult | None]:
        """Challenge proposal using raw snapshot/holdings/counterfactual across 6 standardized axes."""
        if proposal.action == "HOLD" or proposal.instrument_id is None:
            return [], CounterfactualEvaluator.evaluate_static_portfolio(
                portfolio, instruments, quotes, market_snapshot_id=snapshot.snapshot_id
            )

        inst = instruments.get(proposal.instrument_id)
        quote = quotes.get(proposal.instrument_id)
        mandate = mandate_context.mandate
        challenges: list[Challenge] = []
        ev_base = [snapshot.snapshot_id, *proposal.evidence_ids]
        if market_assessment is not None:
            ev_base.extend(market_assessment.evidence_ids)
        ev_ids = list(dict.fromkeys(ev_base))

        def _add(
            *,
            category: ChallengeCategory,
            severity: ChallengeSeverity,
            claim: str,
            explanation: str,
            metrics: dict[str, float | str],
            constraints: list[str],
            action: RecommendedAction,
            alt_id: str | None = None,
            alt_qty: float | None = None,
        ) -> None:
            challenges.append(
                Challenge(
                    challenge_id=uuid4(),
                    proposal_id=proposal.proposal_id,
                    category=category,
                    severity=severity,
                    claim=claim,
                    explanation=explanation,
                    independently_computed_metrics=metrics,
                    evidence_ids=ev_ids,
                    affected_constraints=constraints,
                    recommended_action=action,
                    alternative_instrument_id=alt_id,
                    alternative_quantity=alt_qty,
                )
            )

        # 1. EVIDENCE probe: missing instrument/quote, stale price, or default/halt hazard.
        if inst is None or quote is None:
            _add(
                category="EVIDENCE",
                severity="CRITICAL",
                claim="Missing instrument master or session price quote.",
                explanation=f"Raw catalog lacks live quote for {proposal.instrument_id} on {snapshot.snapshot_id}.",
                metrics={"missing_instrument": proposal.instrument_id},
                constraints=["POL-008", "POL-011"],
                action="DEFER",
            )
            return deduplicate_challenges(challenges), None

        if quote.is_stale or quote.quote_age_sessions > self._max_staleness_sessions:
            _add(
                category="EVIDENCE",
                severity="CRITICAL",
                claim="Market quote exceeds execution staleness limit.",
                explanation=f"Quote age {quote.quote_age_sessions} > max {self._max_staleness_sessions}.",
                metrics={"quote_age_sessions": float(quote.quote_age_sessions)},
                constraints=["POL-011"],
                action="DEFER",
            )

        if quote.defaulted or inst.defaulted or not quote.is_tradable or not inst.is_tradable:
            _add(
                category="EVIDENCE",
                severity="CRITICAL",
                claim="Target instrument is suspended or defaulted.",
                explanation=f"{inst.instrument_id} tradable={quote.is_tradable}, defaulted={quote.defaulted}.",
                metrics={"is_tradable": str(quote.is_tradable), "defaulted": str(quote.defaulted)},
                constraints=["POL-008"],
                action="REJECT",
            )

        # Independently compute counterfactual on raw PortfolioState (never trusting PM assertions).
        cf = CounterfactualEvaluator.evaluate(
            portfolio,
            proposal.action,
            proposal.instrument_id,
            proposal.quantity,
            instruments,
            quotes,
            market_snapshot_id=snapshot.snapshot_id,
        )

        # Catch distorted PM numeric claims via independent counterfactual comparison.
        pm_claimed_dur = proposal.expected_impact.get("post_duration")
        if pm_claimed_dur is not None and abs(pm_claimed_dur - cf.post_duration) > 0.25:
            _add(
                category="EVIDENCE",
                severity="HIGH",
                claim="PM expected post-trade duration diverges from independent counterfactual.",
                explanation=f"PM asserted post_duration={pm_claimed_dur:.3f}, actual={cf.post_duration:.3f}.",
                metrics={"pm_post_duration": pm_claimed_dur, "cf_post_duration": cf.post_duration},
                constraints=["EVIDENCE_DISCREPANCY"],
                action="REDUCE_QUANTITY",
                alt_qty=round(max(inst.min_lot_size, proposal.quantity * 0.5), 4),
            )

        # 2. ASSUMPTION probe: verify implied assumptions against actual spread/liquidity stress.
        lb = lookback_history.get(inst.instrument_id, {}) if lookback_history is not None else {}
        spread_mult = max(
            float(lb.get("spread_expansion_mult", 1.0)),
            quote.effective_spread_bps / max(1.0, inst.base_spread_bps),
        )
        oas_5d_delta_bps = float(lb.get("oas_5d_delta_bps", 0.0))
        sector_5d_shock_bps = float(lb.get("sector_5d_shock_bps", 0.0))

        if proposal.action == "BUY" and (
            quote.liquidity_factor < inst.base_liquidity_haircut * 0.95
            or quote.effective_spread_bps > max(1.0, inst.base_spread_bps * 1.8)
        ):
            reduced_qty = max(
                inst.min_lot_size, float(int((proposal.quantity * 0.6) // inst.min_lot_size)) * inst.min_lot_size
            )
            assump_sev: ChallengeSeverity = (
                "CRITICAL"
                if spread_mult >= 2.5
                and (snapshot.regime == "CREDIT_LIQUIDITY_STRESS" or snapshot.market_stress_index >= 0.45)
                else "HIGH"
            )
            _add(
                category="ASSUMPTION",
                severity=assump_sev,
                claim="Stable-liquidity assumption contradicted by widened bid-ask spread and haircut.",
                explanation=(
                    f"{inst.instrument_id} liquidity={quote.liquidity_factor:.3f} vs "
                    f"base={inst.base_liquidity_haircut:.3f}, "
                    f"spread={quote.effective_spread_bps:.1f} vs base={inst.base_spread_bps:.1f}."
                ),
                metrics={
                    "liquidity_factor": quote.liquidity_factor,
                    "effective_spread_bps": quote.effective_spread_bps,
                    "spread_expansion_mult": round(spread_mult, 3),
                },
                constraints=["LIQUIDITY_ASSUMPTION"],
                action="REDUCE_QUANTITY",
                alt_qty=reduced_qty,
            )

        # 3. MARKET probe: adverse macro/stress regime, sector shock, or illiquid liquidation drag.
        if proposal.action == "BUY" and (
            snapshot.regime == "CREDIT_LIQUIDITY_STRESS" or snapshot.market_stress_index >= 0.45
        ):
            if inst.asset_class in {"CORP_BOND", "EQUITY_ETF"}:
                reduced_qty = max(
                    inst.min_lot_size, float(int((proposal.quantity * 0.5) // inst.min_lot_size)) * inst.min_lot_size
                )
                mkt_sev: ChallengeSeverity = (
                    "CRITICAL" if (spread_mult >= 2.5 or sector_5d_shock_bps <= -100.0) else "HIGH"
                )
                _add(
                    category="MARKET",
                    severity=mkt_sev,
                    claim="Adverse market stress regime elevates spread and drawdown risk on purchase.",
                    explanation=(
                        f"Snapshot {snapshot.snapshot_id} reports regime={snapshot.regime}, "
                        f"stress_index={snapshot.market_stress_index:.2f}, spread_mult={spread_mult:.2f}x."
                    ),
                    metrics={"market_stress_index": snapshot.market_stress_index, "spread_expansion_mult": spread_mult},
                    constraints=["MARKET_STRESS"],
                    action="REDUCE_QUANTITY",
                    alt_qty=reduced_qty,
                )
        elif proposal.action == "BUY" and (
            quote.effective_spread_bps > max(1.0, inst.base_spread_bps * 1.8) or oas_5d_delta_bps >= 40.0
        ):
            reduced_qty = max(
                inst.min_lot_size, float(int((proposal.quantity * 0.6) // inst.min_lot_size)) * inst.min_lot_size
            )
            _add(
                category="MARKET",
                severity="HIGH",
                claim="Widening credit OAS and elevated bid-ask spread penalize execution quality.",
                explanation=(
                    f"{inst.instrument_id} spread={quote.effective_spread_bps:.1f}bps "
                    f"(base={inst.base_spread_bps:.1f}), oas_5d_delta={oas_5d_delta_bps:.1f}bps."
                ),
                metrics={"effective_spread_bps": quote.effective_spread_bps, "oas_5d_delta_bps": oas_5d_delta_bps},
                constraints=["MARKET_SPREAD_WIDENING"],
                action="REDUCE_QUANTITY",
                alt_qty=reduced_qty,
            )
        elif (
            proposal.action == "SELL"
            and proposal.version == 1
            and inst.asset_class == "CORP_BOND"
            and snapshot.regime == "CREDIT_LIQUIDITY_STRESS"
            and quote.effective_spread_bps >= max(1.0, inst.base_spread_bps * 2.5)
            and quote.liquidity_factor < inst.base_liquidity_haircut * 0.65
            and proposal.quantity >= 2.0 * inst.min_lot_size
        ):
            half_qty = max(
                inst.min_lot_size, float(int((proposal.quantity * 0.5) // inst.min_lot_size)) * inst.min_lot_size
            )
            _add(
                category="MARKET",
                severity="HIGH",
                claim="Severe stress-regime illiquidity amplifies full-size liquidation spread cost.",
                explanation=(
                    f"SELL {inst.instrument_id} faces {quote.effective_spread_bps:.1f}bps spread "
                    f"and liquidity_factor={quote.liquidity_factor:.2f}."
                ),
                metrics={
                    "effective_spread_bps": quote.effective_spread_bps,
                    "liquidity_factor": quote.liquidity_factor,
                },
                constraints=["STRESS_EXIT_LIQUIDITY"],
                action="REDUCE_QUANTITY",
                alt_qty=half_qty,
            )
            _add(
                category="ALTERNATIVE",
                severity="HIGH",
                claim="Staged 50% liquidation exit reduces market impact while preserving liquidity reserve.",
                explanation=f"Step down liquidation quantity from {proposal.quantity:.1f} to {half_qty:.1f}.",
                metrics={"staged_quantity": half_qty},
                constraints=["STAGED_LIQUIDATION"],
                action="REDUCE_QUANTITY",
                alt_qty=half_qty,
            )

        # 4. PORTFOLIO probe: concentration caps, approach-limit warnings, liquidity & cash sufficiency.
        if cf.post_cash < -_EPS:
            _add(
                category="PORTFOLIO",
                severity="CRITICAL",
                claim="Proposed purchase produces negative post-trade cash balance.",
                explanation=f"post_cash={cf.post_cash:.2f} < 0.",
                metrics={"post_cash": cf.post_cash, "pre_cash": cf.pre_cash},
                constraints=["POL-007"],
                action="REJECT",
            )
        if is_issuer_cap_applicable(inst):
            post_iss = cf.post_issuer_weights.get(inst.issuer_id, 0.0)
            if post_iss > mandate.max_issuer_exposure + _EPS:
                _add(
                    category="PORTFOLIO",
                    severity="CRITICAL" if proposal.action == "BUY" else "MODERATE",
                    claim="Issuer concentration breaches mandate cap.",
                    explanation=(
                        f"Issuer {inst.issuer_id} post_weight={post_iss:.4f} > {mandate.max_issuer_exposure:.4f}."
                    ),
                    metrics={"post_issuer_weight": post_iss, "cap": mandate.max_issuer_exposure},
                    constraints=["POL-004"],
                    action="REDUCE_QUANTITY" if proposal.action == "BUY" else "RETAIN",
                    alt_qty=max(
                        inst.min_lot_size,
                        float(int((proposal.quantity * 0.4) // inst.min_lot_size)) * inst.min_lot_size,
                    ),
                )
            elif proposal.action == "BUY" and post_iss >= self._approach_limit_ratio * mandate.max_issuer_exposure:
                _add(
                    category="PORTFOLIO",
                    severity="HIGH",
                    claim="Post-trade issuer exposure enters 90% concentration caution band.",
                    explanation=(
                        f"Issuer {inst.issuer_id} at {post_iss:.4f} near cap {mandate.max_issuer_exposure:.4f}."
                    ),
                    metrics={"post_issuer_weight": post_iss, "cap": mandate.max_issuer_exposure},
                    constraints=["POL-004_APPROACH"],
                    action="REDUCE_QUANTITY",
                    alt_qty=max(
                        inst.min_lot_size,
                        float(int((proposal.quantity * 0.65) // inst.min_lot_size)) * inst.min_lot_size,
                    ),
                )

        if is_sector_cap_applicable(inst):
            pre_sec = cf.pre_sector_weights.get(inst.sector, 0.0)
            post_sec = cf.post_sector_weights.get(inst.sector, 0.0)
            if post_sec > mandate.max_sector_exposure + _EPS and proposal.action == "BUY":
                _add(
                    category="PORTFOLIO",
                    severity="CRITICAL",
                    claim="Corporate sector exposure exceeds mandate ceiling.",
                    explanation=f"Sector {inst.sector} weight {post_sec:.4f} > {mandate.max_sector_exposure:.4f}.",
                    metrics={"post_sector_weight": post_sec, "cap": mandate.max_sector_exposure},
                    constraints=["POL-005"],
                    action="REJECT",
                )
            elif (
                proposal.action == "BUY"
                and pre_sec >= 0.05
                and (post_sec - pre_sec) >= 0.05
                and proposal.quantity >= 2.0 * inst.min_lot_size
            ):
                half_qty = max(
                    inst.min_lot_size,
                    float(int((proposal.quantity * 0.5) // inst.min_lot_size)) * inst.min_lot_size,
                )
                _add(
                    category="PORTFOLIO",
                    severity="HIGH",
                    claim="Incremental allocation compounds correlated same-sector exposure.",
                    explanation=f"Sector {inst.sector} rises from {pre_sec:.4f} to {post_sec:.4f}.",
                    metrics={"pre_sector_weight": pre_sec, "post_sector_weight": post_sec},
                    constraints=["SECTOR_CORRELATION_CLUSTER"],
                    action="REDUCE_QUANTITY",
                    alt_qty=half_qty,
                )
                _add(
                    category="ALTERNATIVE",
                    severity="HIGH",
                    claim="Halving purchase quantity curbs correlated sector stress concentration.",
                    explanation=f"Resize {inst.instrument_id} BUY from {proposal.quantity:.1f} to {half_qty:.1f}.",
                    metrics={"resized_quantity": half_qty},
                    constraints=["SECTOR_CORRELATION_RESIZE"],
                    action="REDUCE_QUANTITY",
                    alt_qty=half_qty,
                )

        if (
            proposal.action == "BUY"
            and cf.pre_cash > 0.0
            and (cf.pre_cash - cf.post_cash) > 0.45 * cf.pre_cash
            and (cf.post_cash / max(cf.post_nav, 1.0)) < 0.10
            and is_issuer_cap_applicable(inst)
            and cf.post_issuer_weights.get(inst.issuer_id, 0.0) >= 0.65 * mandate.max_issuer_exposure
            and proposal.quantity >= 2.0 * inst.min_lot_size
        ):
            trim_qty = max(
                inst.min_lot_size,
                float(int((proposal.quantity * 0.6) // inst.min_lot_size)) * inst.min_lot_size,
            )
            _add(
                category="PORTFOLIO",
                severity="MODERATE",
                claim="Large cash drawdown narrows operating liquidity buffer alongside rising issuer concentration.",
                explanation=(
                    f"Post-trade cash drops to {cf.post_cash / max(cf.post_nav, 1.0):.3f} of NAV while "
                    f"{inst.issuer_id} reaches {cf.post_issuer_weights.get(inst.issuer_id, 0.0):.4f}."
                ),
                metrics={"post_cash_ratio": cf.post_cash / max(cf.post_nav, 1.0)},
                constraints=["LIQUIDITY_BUFFER_CONCENTRATION"],
                action="REDUCE_QUANTITY",
                alt_qty=trim_qty,
            )
            _add(
                category="ALTERNATIVE",
                severity="MODERATE",
                claim="Scaling purchase to 60% size preserves post-trade liquidity buffer above floor.",
                explanation=f"Compromise sizing of {trim_qty:.1f} units balances yield and liquidity.",
                metrics={"compromise_quantity": trim_qty},
                constraints=["LIQUIDITY_CONSERVATION_RESIZE"],
                action="REDUCE_QUANTITY",
                alt_qty=trim_qty,
            )

        if cf.post_liquidity_ratio + _EPS < mandate.min_liquidity_ratio and not (
            proposal.action == "SELL" and cf.post_liquidity_ratio >= cf.pre_liquidity_ratio - _EPS
        ):
            _add(
                category="PORTFOLIO",
                severity="CRITICAL",
                claim="Dynamic liquidity reserve falls below minimum threshold.",
                explanation=f"post_liquidity={cf.post_liquidity_ratio:.4f} < {mandate.min_liquidity_ratio:.4f}.",
                metrics={"post_liquidity_ratio": cf.post_liquidity_ratio},
                constraints=["POL-006"],
                action="REJECT",
            )

        # 5. SUITABILITY probe: restrictions, credit floor, horizon/duration, drawdown defense.
        if proposal.action == "BUY" and (
            inst.instrument_id in mandate.restricted_instruments
            or inst.asset_class in mandate.restricted_classes
            or inst.sector in mandate.restricted_sectors
        ):
            _add(
                category="SUITABILITY",
                severity="CRITICAL",
                claim="Proposed BUY violates client restriction policy.",
                explanation=f"{inst.instrument_id} prohibited by client mandate restrictions.",
                metrics={"instrument_id": inst.instrument_id},
                constraints=["POL-001"],
                action="REJECT",
            )

        eff_tier = quote.credit_tier if quote.credit_tier is not None else inst.credit_tier
        if proposal.action == "BUY" and inst.asset_class != "EQUITY_ETF":
            if eff_tier is None or eff_tier > mandate.max_credit_tier:
                _add(
                    category="SUITABILITY",
                    severity="CRITICAL",
                    claim="Credit tier below client minimum quality floor.",
                    explanation=f"Tier {eff_tier} exceeds max_credit_tier {mandate.max_credit_tier}.",
                    metrics={"credit_tier": float(eff_tier or 10)},
                    constraints=["POL-002"],
                    action="REJECT",
                )

        if proposal.action == "BUY" and inst.maturity_months_remaining is not None:
            if inst.maturity_months_remaining > float(mandate.investment_horizon_months) + _EPS:
                _add(
                    category="SUITABILITY",
                    severity="CRITICAL",
                    claim="Bond maturity exceeds client investment horizon.",
                    explanation=f"Maturity {inst.maturity_months_remaining}m > {mandate.investment_horizon_months}m.",
                    metrics={"maturity_months": inst.maturity_months_remaining},
                    constraints=["POL-009"],
                    action="REJECT",
                )

        if cf.pre_drawdown >= self._drawdown_warning_ratio * mandate.max_drawdown_tolerance - _EPS:
            if proposal.action == "BUY" and inst.asset_class != "CASH":
                _add(
                    category="SUITABILITY",
                    severity="CRITICAL",
                    claim="Risky BUY blocked under DRAWDOWN_DEFENSE mode.",
                    explanation=f"Pre-drawdown {cf.pre_drawdown:.4f} triggers defense threshold.",
                    metrics={"pre_drawdown": cf.pre_drawdown},
                    constraints=["POL-010"],
                    action="HOLD",
                )

        if cf.post_duration > mandate_context.effective_max_duration + _EPS and proposal.action == "BUY":
            _add(
                category="SUITABILITY",
                severity="MODERATE" if cf.post_duration <= mandate.max_duration + _EPS else "CRITICAL",
                claim="Post-trade portfolio duration exceeds horizon-adjusted comfort bound.",
                explanation=f"post_duration={cf.post_duration:.3f} > {mandate_context.effective_max_duration:.3f}.",
                metrics={"post_duration": cf.post_duration, "effective_cap": mandate_context.effective_max_duration},
                constraints=["POL-009_DURATION"],
                action="REDUCE_QUANTITY",
                alt_qty=max(
                    inst.min_lot_size, float(int((proposal.quantity * 0.5) // inst.min_lot_size)) * inst.min_lot_size
                ),
            )

        # 6. ALTERNATIVE probe: scan eligible peers for cleaner liquidity, lower spread, higher yield/risk.
        impaired_target = (
            quote.effective_spread_bps >= max(40.0, inst.base_spread_bps * 1.5) or oas_5d_delta_bps >= 30.0
        )
        if proposal.action == "BUY" and impaired_target:
            best_alt = self._find_superior_peer(
                target=inst,
                target_quote=quote,
                mandate_context=mandate_context,
                instruments=instruments,
                quotes=quotes,
            )
            if best_alt is not None:
                alt_inst, alt_quote = best_alt
                notional = proposal.quantity * quote.dirty_price
                alt_qty = max(
                    alt_inst.min_lot_size,
                    float(int((notional / alt_quote.dirty_price) // alt_inst.min_lot_size)) * alt_inst.min_lot_size,
                )
                alt_cf = CounterfactualEvaluator.evaluate(
                    portfolio,
                    "BUY",
                    alt_inst.instrument_id,
                    alt_qty,
                    instruments,
                    quotes,
                    market_snapshot_id=snapshot.snapshot_id,
                )
                alt_iss_ok = (not is_issuer_cap_applicable(alt_inst)) or (
                    alt_cf.post_issuer_weights.get(alt_inst.issuer_id, 0.0) <= mandate.max_issuer_exposure + _EPS
                )
                alt_sec_ok = (not is_sector_cap_applicable(alt_inst)) or (
                    alt_cf.post_sector_weights.get(alt_inst.sector, 0.0) <= mandate.max_sector_exposure + _EPS
                )
                alt_ok = (
                    alt_cf.post_cash >= -_EPS
                    and alt_iss_ok
                    and alt_sec_ok
                    and alt_cf.post_asset_class_weights.get("EQUITY_ETF", 0.0) <= mandate.max_equity_exposure + _EPS
                    and alt_cf.post_asset_class_weights.get("CORP_BOND", 0.0) <= mandate.max_credit_exposure + _EPS
                    and alt_cf.post_liquidity_ratio + _EPS >= mandate.min_liquidity_ratio
                    and alt_cf.post_duration <= mandate_context.effective_max_duration + _EPS
                    and alt_cf.post_stressed_drawdown <= cf.post_stressed_drawdown + 1e-4
                    and alt_cf.post_liquidity_ratio + 1e-4 >= cf.post_liquidity_ratio - 0.01
                    and alt_cf.post_duration <= cf.post_duration + 0.05
                )
                if alt_ok:
                    _add(
                        category="ALTERNATIVE",
                        severity="HIGH",
                        claim=f"Superior peer {alt_inst.instrument_id} offers lower spread or higher liquidity.",
                        explanation=(
                            f"{alt_inst.instrument_id} (liq={alt_quote.liquidity_factor:.3f}, "
                            f"spread={alt_quote.effective_spread_bps:.1f}bps) dominates {inst.instrument_id}."
                        ),
                        metrics={
                            "alt_liquidity_factor": alt_quote.liquidity_factor,
                            "alt_spread_bps": alt_quote.effective_spread_bps,
                        },
                        constraints=["ALTERNATIVE_PEER_DOMINANCE"],
                        action="SUBSTITUTE_INSTRUMENT",
                        alt_id=alt_inst.instrument_id,
                        alt_qty=alt_qty,
                    )

        return deduplicate_challenges(challenges), cf

    @staticmethod
    def _find_superior_peer(
        *,
        target: Instrument,
        target_quote: InstrumentQuote,
        mandate_context: MandateContext,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
    ) -> tuple[Instrument, InstrumentQuote] | None:
        mandate = mandate_context.mandate
        target_score = (
            target_quote.yield_to_maturity * 100.0
            + target_quote.liquidity_factor * 5.0
            - target_quote.effective_spread_bps * 0.05
        )
        best_same_sector: tuple[float, Instrument, InstrumentQuote] | None = None
        best_cross_sector: tuple[float, Instrument, InstrumentQuote] | None = None
        for iid, cand in sorted(instruments.items()):
            if iid == target.instrument_id or cand.asset_class != target.asset_class:
                continue
            if cand.instrument_id in mandate.restricted_instruments or cand.sector in mandate.restricted_sectors:
                continue
            cq = quotes.get(iid)
            if cq is None or not cq.is_tradable or cq.defaulted or cq.is_stale or cq.dirty_price <= 0.0:
                continue
            tier = cq.credit_tier if cq.credit_tier is not None else cand.credit_tier
            if cand.asset_class != "EQUITY_ETF" and (tier is None or tier > mandate.max_credit_tier):
                continue
            if cand.maturity_months_remaining is not None and cand.maturity_months_remaining > float(
                mandate.investment_horizon_months
            ):
                continue
            cand_score = (
                cq.yield_to_maturity * 100.0
                + cq.liquidity_factor * 5.0
                - cq.effective_spread_bps * 0.15
                - float(tier or 1) * 0.40
            )
            if (
                cand_score > target_score + 0.75
                and cq.liquidity_factor >= target_quote.liquidity_factor + 0.05
                and cq.effective_spread_bps <= target_quote.effective_spread_bps
            ):
                if cand.sector == target.sector:
                    if best_same_sector is None or cand_score > best_same_sector[0]:
                        best_same_sector = (cand_score, cand, cq)
                elif best_cross_sector is None or cand_score > best_cross_sector[0]:
                    best_cross_sector = (cand_score, cand, cq)
        best = best_same_sector if best_same_sector is not None else best_cross_sector
        return None if best is None else (best[1], best[2])


__all__ = ["ALLOWED_TOOLS", "ChallengerAgent"]
