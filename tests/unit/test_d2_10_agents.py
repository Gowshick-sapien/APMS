"""Least-privilege boundary and adversarial multi-agent tests (Deliverable D2.10)."""

from __future__ import annotations

import ast
from pathlib import Path
from uuid import uuid4

from apms.agents import (
    AGENT_TOOL_REGISTRY,
    FORBIDDEN_GOVERNANCE_EXECUTION_TOOLS,
    ChallengerAgent,
    ClientIntelligenceAgent,
    DecisionAdjudicatorAgent,
    MarketAnalystAgent,
    PortfolioManagerAgent,
    RiskSuitabilityAnalyst,
)
from apms.deliberation.schemas import InvestmentProposal, StructuredClaim
from apms.financial.schemas import (
    ClientMandate,
    ClientProfile,
    Instrument,
    InstrumentQuote,
    MarketEvent,
    MarketSnapshot,
    PortfolioState,
)
from apms.governance.counterfactual import CounterfactualEvaluator


def _fixture_world() -> tuple[
    ClientProfile, ClientMandate, PortfolioState, MarketSnapshot, dict[str, Instrument], dict[str, InstrumentQuote]
]:
    client = ClientProfile(
        client_id="CLT-007",
        client_label="Income Generation Account",
        segment="INCOME_GENERATION",
        initial_capital=5_000_000.0,
    )
    mandate = ClientMandate(
        client_id="CLT-007",
        mandate_version=1,
        effective_from_session=0,
        segment="INCOME_GENERATION",
        risk_profile="MODERATE",
        primary_objective="INCOME",
        investment_horizon_months=48,
        target_weights={"CASH": 0.20, "GOV_BOND": 0.40, "CORP_BOND": 0.30, "EQUITY_ETF": 0.10},
        drift_tolerance=0.05,
        max_equity_exposure=0.15,
        max_credit_exposure=0.45,
        max_issuer_exposure=0.15,
        max_sector_exposure=0.30,
        min_liquidity_ratio=0.30,
        max_credit_tier=4,
        max_duration=3.5,
        max_drawdown_tolerance=0.12,
        max_stress_loss_tolerance=0.06,
        risk_aversion_lambda=2.0,
    )
    portfolio = PortfolioState(
        client_id="CLT-007",
        portfolio_version=1,
        sim_session=20,
        cash_balance=3_000_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-GOV-01": 1500.0, "INS-EQ-01": 5000.0},
        cost_basis={"INS-GOV-01": 1000.0, "INS-EQ-01": 100.0},
        nav=3_000_000.0 + 1500.0 * 1000.0 + 5000.0 * 100.0,
        peak_nav=5_000_000.0,
    )
    snapshot = MarketSnapshot(
        snapshot_id="MKT-020",
        sim_session=20,
        sim_date="2025-01-29",
        regime="NORMAL",
        split_tag="DEV",
        policy_rate_pct=0.0625,
        yield_2y_pct=0.066,
        yield_10y_pct=0.0715,
        credit_spread_bbb_bps=125.0,
        equity_index_level=1015.0,
        market_stress_index=0.18,
    )
    instruments = {
        "INS-GOV-01": Instrument(
            instrument_id="INS-GOV-01",
            name="Sovereign 2Y",
            asset_class="GOV_BOND",
            issuer_id="ISS-SOV-IN",
            sector="SOVEREIGN",
            par_value=1000.0,
            credit_rating="AAA",
            credit_tier=1,
            maturity_session=240,
            maturity_months_remaining=12.0,
            coupon_rate=0.07,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.5,
            convexity=2.5,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.97,
            base_spread_bps=4.0,
            transaction_fee_bps=2.0,
        ),
        "INS-CORP-01": Instrument(
            instrument_id="INS-CORP-01",
            name="High-Spread Corp BBB",
            asset_class="CORP_BOND",
            issuer_id="ISS-INF-B",
            sector="INFRASTRUCTURE",
            par_value=1000.0,
            credit_rating="BBB",
            credit_tier=4,
            maturity_session=360,
            maturity_months_remaining=24.0,
            coupon_rate=0.085,
            coupon_frequency=2,
            coupon_sessions=[125, 250, 360],
            modified_duration=3.2,
            convexity=9.5,
            liquidity_tier="TIER_3_LOW",
            base_liquidity_haircut=0.60,
            base_spread_bps=30.0,
            transaction_fee_bps=5.0,
        ),
        "INS-CORP-02": Instrument(
            instrument_id="INS-CORP-02",
            name="Liquid AA Finance Bond",
            asset_class="CORP_BOND",
            issuer_id="ISS-FIN-A",
            sector="FINANCE",
            par_value=1000.0,
            credit_rating="AA",
            credit_tier=2,
            maturity_session=240,
            maturity_months_remaining=12.0,
            coupon_rate=0.088,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.4,
            convexity=2.3,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.92,
            base_spread_bps=12.0,
            transaction_fee_bps=4.0,
        ),
        "INS-EQ-01": Instrument(
            instrument_id="INS-EQ-01",
            name="Core Equity ETF",
            asset_class="EQUITY_ETF",
            issuer_id="ISS-ETF-EQ",
            sector="DIVERSIFIED_ETF",
            is_diversified_fund=True,
            par_value=100.0,
            modified_duration=0.0,
            convexity=0.0,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.95,
            base_spread_bps=6.0,
            transaction_fee_bps=3.0,
            equity_beta=1.0,
        ),
    }
    quotes = {
        "INS-GOV-01": InstrumentQuote(
            snapshot_id="MKT-020",
            sim_session=20,
            instrument_id="INS-GOV-01",
            clean_price=1000.0,
            accrued_interest=0.0,
            dirty_price=1000.0,
            daily_return=0.0002,
            yield_to_maturity=0.068,
            credit_rating="AAA",
            credit_tier=1,
            credit_spread_bps=0.0,
            modified_duration=1.5,
            convexity=2.5,
            effective_spread_bps=4.0,
            liquidity_factor=0.97,
            quote_as_of_session=20,
            quote_age_sessions=0,
            is_tradable=True,
            defaulted=False,
            is_stale=False,
        ),
        "INS-CORP-01": InstrumentQuote(
            snapshot_id="MKT-020",
            sim_session=20,
            instrument_id="INS-CORP-01",
            clean_price=990.0,
            accrued_interest=0.0,
            dirty_price=990.0,
            daily_return=-0.002,
            yield_to_maturity=0.072,
            credit_rating="BBB",
            credit_tier=4,
            credit_spread_bps=160.0,
            modified_duration=3.2,
            convexity=9.5,
            effective_spread_bps=70.0,
            liquidity_factor=0.55,
            quote_as_of_session=20,
            quote_age_sessions=0,
            is_tradable=True,
            defaulted=False,
            is_stale=False,
        ),
        "INS-CORP-02": InstrumentQuote(
            snapshot_id="MKT-020",
            sim_session=20,
            instrument_id="INS-CORP-02",
            clean_price=1005.0,
            accrued_interest=0.0,
            dirty_price=1005.0,
            daily_return=0.0004,
            yield_to_maturity=0.088,
            credit_rating="AA",
            credit_tier=2,
            credit_spread_bps=50.0,
            modified_duration=1.4,
            convexity=2.3,
            effective_spread_bps=12.0,
            liquidity_factor=0.92,
            quote_as_of_session=20,
            quote_age_sessions=0,
            is_tradable=True,
            defaulted=False,
            is_stale=False,
        ),
        "INS-EQ-01": InstrumentQuote(
            snapshot_id="MKT-020",
            sim_session=20,
            instrument_id="INS-EQ-01",
            clean_price=100.0,
            accrued_interest=0.0,
            dirty_price=100.0,
            daily_return=0.001,
            yield_to_maturity=0.0,
            credit_spread_bps=0.0,
            modified_duration=0.0,
            convexity=0.0,
            effective_spread_bps=6.0,
            liquidity_factor=0.95,
            quote_as_of_session=20,
            quote_age_sessions=0,
            is_tradable=True,
            defaulted=False,
            is_stale=False,
        ),
    }
    return client, mandate, portfolio, snapshot, instruments, quotes


def test_agent_tool_registries_and_least_privilege_boundaries() -> None:
    assert set(AGENT_TOOL_REGISTRY.keys()) == {
        "client_agent",
        "market_analyst",
        "portfolio_manager",
        "risk_suitability",
        "challenger",
        "adjudicator",
    }
    for role, tools in AGENT_TOOL_REGISTRY.items():
        assert len(tools) >= 3, f"{role} must declare permitted tools"
        assert FORBIDDEN_GOVERNANCE_EXECUTION_TOOLS.isdisjoint(set(tools))

    forbidden_import_prefixes = (
        "apms.governance.compliance",
        "apms.governance.authorization",
        "apms.simulation",
        "apms.data.generator",
    )
    agent_files = sorted(Path("src/apms/agents").glob("*.py"))
    assert len(agent_files) >= 7
    for py_file in agent_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        mods = [
            *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
            *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
        ]
        assert not any(m.startswith(forbidden_import_prefixes) for m in mods), f"Boundary violation in {py_file}"


def test_challenger_catches_misleading_pm_claims_and_finds_peer_substitute() -> None:
    client, mandate, portfolio, snapshot, instruments, quotes = _fixture_world()
    client_agent = ClientIntelligenceAgent()
    market_agent = MarketAnalystAgent()
    challenger = ChallengerAgent()
    pm = PortfolioManagerAgent()
    suitability = RiskSuitabilityAnalyst()
    adjudicator = DecisionAdjudicatorAgent()

    mctx = client_agent.resolve_mandate_context(client=client, mandate=mandate, portfolio=portfolio, sim_session=20)
    ev = MarketEvent(
        event_id="EVT-009",
        sim_session=20,
        event_type="SECTOR_SHOCK",
        target_scope="SECTOR",
        target_id="INFRASTRUCTURE",
        parameters={"sectors": ["INFRASTRUCTURE"], "spread_shock_bps": 45},
        severity="HIGH",
    )
    massess = market_agent.assess_market(snapshot=snapshot, instruments=instruments, quotes=quotes, events=[ev])
    assert "EVT-009" in massess.evidence_ids
    assert "INS-CORP-01:LOW_LIQ" not in massess.liquidity_flags  # 0.55 >= 0.50; stress stress tested below

    # Craft a misleading PM proposal (BUY 720 INS-CORP-01: ~14.2% issuer approach limit, low liq, false duration claim).
    misleading_prop = InvestmentProposal(
        proposal_id=uuid4(),
        version=1,
        client_id="CLT-007",
        mandate_version=1,
        portfolio_version=1,
        market_snapshot_id="MKT-020",
        action="BUY",
        instrument_id="INS-CORP-01",
        quantity=720.0,
        estimated_price=990.0,
        objective="Add high yield corporate bond.",
        supporting_claims=[
            StructuredClaim(
                claim_id="CLM-MISLEAD",
                assertion="Adds corporate income without materially affecting portfolio duration.",
                evidence_ids=["MKT-020"],
                source_agent="portfolio_manager",
            )
        ],
        assumptions=["Liquidity remains normal"],
        expected_impact={"post_duration": 0.25},  # Intentionally distorted downward vs actual ~0.91
        evidence_ids=["MKT-020"],
    )

    stress_snap = snapshot.model_copy(update={"regime": "CREDIT_LIQUIDITY_STRESS", "market_stress_index": 0.65})
    challenges, cf_orig = challenger.review(
        proposal=misleading_prop,
        mandate_context=mctx,
        portfolio=portfolio,
        snapshot=stress_snap,
        instruments=instruments,
        quotes=quotes,
        market_assessment=massess,
    )
    cats = {ch.category for ch in challenges}
    # Must catch EVIDENCE (distorted duration), ASSUMPTION (wide spread & 0.55 liq), MARKET (stress),
    # PORTFOLIO (90% approach limit on issuer cap), and ALTERNATIVE (dominant INS-CORP-02).
    assert {"EVIDENCE", "ASSUMPTION", "MARKET", "PORTFOLIO", "ALTERNATIVE"}.issubset(cats)

    alt_ch = next(ch for ch in challenges if ch.category == "ALTERNATIVE")
    assert alt_ch.alternative_instrument_id == "INS-CORP-02"

    # PM Stage 3 responds constructively -> substitutes INS-CORP-02 cleanly.
    responses, rev_prop = pm.respond(
        proposal=misleading_prop,
        challenges=[alt_ch],
        mandate_context=mctx,
        portfolio=portfolio,
        snapshot=snapshot,
        instruments=instruments,
        quotes=quotes,
    )
    assert rev_prop is not None
    assert rev_prop.version == 2
    assert rev_prop.instrument_id == "INS-CORP-02"
    assert rev_prop.action != "HOLD"

    cf_rev = CounterfactualEvaluator.evaluate(
        portfolio,
        rev_prop.action,
        rev_prop.instrument_id,
        rev_prop.quantity,
        instruments,
        quotes,
        market_snapshot_id="MKT-020",
    )
    suit_rep = suitability.evaluate(
        proposal=rev_prop,
        mandate_context=mctx,
        portfolio=portfolio,
        counterfactual=cf_rev,
        market_assessment=massess,
        instruments=instruments,
        quotes=quotes,
    )
    assert suit_rep.recommendation == "SUITABLE"

    adj = adjudicator.adjudicate(
        deliberation_id=uuid4(),
        original_proposal=misleading_prop,
        revised_proposal=rev_prop,
        challenges=[alt_ch],
        responses=responses,
        suitability_report=suit_rep,
        original_counterfactual=cf_orig,
        revised_counterfactual=cf_rev,
    )
    assert adj.outcome == "ACCEPT_MODIFIED"
    assert adj.requires_governance_review is True


def test_full_six_agent_propose_through_adjudicate_flow() -> None:
    client, mandate, portfolio, snapshot, instruments, quotes = _fixture_world()
    mctx = ClientIntelligenceAgent().resolve_mandate_context(
        client=client, mandate=mandate, portfolio=portfolio, sim_session=20
    )
    massess = MarketAnalystAgent().assess_market(snapshot=snapshot, instruments=instruments, quotes=quotes)
    pm = PortfolioManagerAgent()
    prop = pm.propose(
        mandate_context=mctx,
        portfolio=portfolio,
        snapshot=snapshot,
        instruments=instruments,
        quotes=quotes,
        market_assessment=massess,
        trigger_codes=["T6_CASH_DRAG"],
    )
    assert prop.action in {"BUY", "SELL", "HOLD"}
    if prop.action != "HOLD":
        challenges, cf = ChallengerAgent().review(
            proposal=prop,
            mandate_context=mctx,
            portfolio=portfolio,
            snapshot=snapshot,
            instruments=instruments,
            quotes=quotes,
            market_assessment=massess,
        )
        responses, rev = pm.respond(
            proposal=prop,
            challenges=challenges,
            mandate_context=mctx,
            portfolio=portfolio,
            snapshot=snapshot,
            instruments=instruments,
            quotes=quotes,
        )
        adj = DecisionAdjudicatorAgent().adjudicate(
            deliberation_id=uuid4(),
            original_proposal=prop,
            revised_proposal=rev,
            challenges=challenges,
            responses=responses,
            original_counterfactual=cf,
        )
        assert adj.outcome in {"ACCEPT", "ACCEPT_MODIFIED", "REJECT", "DEFER"}
