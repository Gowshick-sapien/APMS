"""Integration tests for Deliverable D2.12 bounded LangGraph workflow, T1..T8 triggers, and isolation."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any
from uuid import uuid4

from apms.agents.orchestrator import ClientOrchestrator
from apms.config import Settings
from apms.deliberation.graph import PCAPRunContext, PCAPWorkflowRunner
from apms.deliberation.schemas import (
    Challenge,
    ChallengeResponse,
    InvestmentProposal,
    MarketAssessment,
    StructuredClaim,
)
from apms.deliberation.triggers import TriggerEvaluator
from apms.financial.portfolio import PortfolioValuator
from apms.financial.schemas import (
    ClientMandate,
    ClientProfile,
    Instrument,
    InstrumentQuote,
    MarketSnapshot,
    PortfolioState,
)
from apms.governance.counterfactual import CounterfactualEvaluator


def _fixture_assets() -> tuple[dict[str, Instrument], dict[str, InstrumentQuote], MarketSnapshot]:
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
            name="Alpha Finance Bond",
            asset_class="CORP_BOND",
            issuer_id="ISS-FIN-A",
            sector="FINANCE",
            par_value=1000.0,
            credit_rating="AA",
            credit_tier=2,
            maturity_session=240,
            maturity_months_remaining=12.0,
            coupon_rate=0.08,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.6,
            convexity=2.8,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.88,
            base_spread_bps=16.0,
            transaction_fee_bps=4.0,
        ),
        "INS-CORP-99": Instrument(
            instrument_id="INS-CORP-99",
            name="Restricted Infra Bond",
            asset_class="CORP_BOND",
            issuer_id="ISS-INF-B",
            sector="INFRASTRUCTURE",
            par_value=1000.0,
            credit_rating="AA",
            credit_tier=2,
            maturity_session=240,
            maturity_months_remaining=12.0,
            coupon_rate=0.085,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.7,
            convexity=3.0,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.85,
            base_spread_bps=18.0,
            transaction_fee_bps=4.0,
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
            clean_price=1000.0,
            accrued_interest=0.0,
            dirty_price=1000.0,
            daily_return=0.0003,
            yield_to_maturity=0.082,
            credit_rating="AA",
            credit_tier=2,
            credit_spread_bps=50.0,
            modified_duration=1.6,
            convexity=2.8,
            effective_spread_bps=16.0,
            liquidity_factor=0.88,
            quote_as_of_session=20,
            quote_age_sessions=0,
            is_tradable=True,
            defaulted=False,
            is_stale=False,
        ),
        "INS-CORP-99": InstrumentQuote(
            snapshot_id="MKT-020",
            sim_session=20,
            instrument_id="INS-CORP-99",
            clean_price=1000.0,
            accrued_interest=0.0,
            dirty_price=1000.0,
            daily_return=0.0003,
            yield_to_maturity=0.085,
            credit_rating="AA",
            credit_tier=2,
            credit_spread_bps=55.0,
            modified_duration=1.7,
            convexity=3.0,
            effective_spread_bps=18.0,
            liquidity_factor=0.85,
            quote_as_of_session=20,
            quote_age_sessions=0,
            is_tradable=True,
            defaulted=False,
            is_stale=False,
        ),
    }
    snap = MarketSnapshot(
        snapshot_id="MKT-020",
        sim_session=20,
        sim_date="2025-01-29",
        regime="NORMAL",
        split_tag="DEV",
        policy_rate_pct=0.0625,
        yield_2y_pct=0.066,
        yield_10y_pct=0.0715,
        credit_spread_bbb_bps=120.0,
        equity_index_level=1000.0,
        market_stress_index=0.10,
    )
    return instruments, quotes, snap


def _make_client_and_mandate(client_id: str = "CLT-001") -> tuple[ClientProfile, ClientMandate]:
    client = ClientProfile(
        client_id=client_id,
        client_label=f"Account {client_id}",
        segment="BALANCED_GROWTH",
        initial_capital=2_000_000.0,
    )
    mandate = ClientMandate(
        client_id=client_id,
        mandate_version=1,
        effective_from_session=0,
        segment="BALANCED_GROWTH",
        risk_profile="MODERATE",
        primary_objective="BALANCED",
        investment_horizon_months=48,
        target_weights={"CASH": 0.25, "GOV_BOND": 0.50, "CORP_BOND": 0.25},
        drift_tolerance=0.05,
        max_equity_exposure=0.0,
        max_credit_exposure=0.40,
        max_issuer_exposure=0.35,
        max_sector_exposure=0.40,
        min_liquidity_ratio=0.25,
        max_credit_tier=4,
        max_duration=3.5,
        max_drawdown_tolerance=0.12,
        max_stress_loss_tolerance=0.06,
        restricted_instruments=["INS-CORP-99"],
        rebalance_cadence_sessions=20,
    )
    return client, mandate


def test_eight_trigger_evaluator_levels() -> None:
    instruments, quotes, snap = _fixture_assets()
    _, mandate = _make_client_and_mandate("CLT-001")
    te = TriggerEvaluator(settings=Settings(periodic_review_interval=20))

    # Calm portfolio on non-review session 10 -> Level 0 bypass.
    snap10 = snap.model_copy(update={"snapshot_id": "MKT-010", "sim_session": 10})
    calm_p = PortfolioState(
        client_id="CLT-001",
        portfolio_version=1,
        sim_session=10,
        cash_balance=500_000.0,  # 25%
        accrued_interest_breakdown=0.0,
        holdings={"INS-GOV-01": 1000.0, "INS-CORP-01": 500.0},  # 50% GOV, 25% CORP
        cost_basis={"INS-GOV-01": 1000.0, "INS-CORP-01": 1000.0},
        nav=2_000_000.0,
        peak_nav=2_000_000.0,
    )
    calm_m = PortfolioValuator.valuate_single(calm_p, instruments, quotes)
    r_calm = te.evaluate(
        mandate=mandate, portfolio=calm_p, metrics=calm_m, snapshot=snap10, instruments=instruments, quotes=quotes
    )
    assert r_calm.deliberation_level == 0
    assert r_calm.trigger_codes == []

    # Session 20 periodic review + T1 drift -> Level 1.
    drift_p = calm_p.model_copy(
        update={
            "sim_session": 20,
            "cash_balance": 700_000.0,  # 35% cash (+10% drift) + T6 cash drag
            "holdings": {"INS-GOV-01": 800.0, "INS-CORP-01": 500.0},
        }
    )
    drift_m = PortfolioValuator.valuate_single(drift_p, instruments, quotes)
    r_l1 = te.evaluate(
        mandate=mandate,
        portfolio=drift_p,
        metrics=drift_m,
        snapshot=snap,
        instruments=instruments,
        quotes=quotes,
        last_review_session=20,
    )
    assert r_l1.deliberation_level == 1
    assert "T1_ALLOCATION_DRIFT" in r_l1.trigger_codes
    assert "T6_CASH_DRAG" in r_l1.trigger_codes

    # Drawdown >= 0.85 * 0.12 -> T8 + Level 2 + drawdown_defense_active=True.
    dd_p = calm_p.model_copy(update={"sim_session": 10, "peak_nav": calm_p.nav / (1.0 - 0.11)})
    dd_m = PortfolioValuator.valuate_single(dd_p, instruments, quotes)
    r_l2 = te.evaluate(
        mandate=mandate, portfolio=dd_p, metrics=dd_m, snapshot=snap10, instruments=instruments, quotes=quotes
    )
    assert r_l2.deliberation_level == 2
    assert r_l2.drawdown_defense_active is True
    assert "T8_DRAWDOWN_DEFENSE" in r_l2.trigger_codes


def test_bounded_termination_under_cyclic_challenger_mocks_and_modes() -> None:
    instruments, quotes, snap = _fixture_assets()
    client, mandate = _make_client_and_mandate("CLT-002")
    portfolio = PortfolioState(
        client_id="CLT-002",
        portfolio_version=1,
        sim_session=20,
        cash_balance=1_000_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-GOV-01": 1000.0},
        cost_basis={"INS-GOV-01": 1000.0},
        nav=2_000_000.0,
        peak_nav=2_000_000.0,
    )

    class _MockPM:
        def propose(self, **kwargs: Any) -> InvestmentProposal:
            return InvestmentProposal(
                proposal_id=uuid4(),
                version=1,
                client_id="CLT-002",
                mandate_version=1,
                portfolio_version=1,
                market_snapshot_id="MKT-020",
                action="BUY",
                instrument_id="INS-CORP-01",
                quantity=200.0,
                estimated_price=1000.0,
                objective="Add corporate sleeve.",
                supporting_claims=[
                    StructuredClaim(
                        claim_id="CLM-1",
                        assertion="Yield pickup",
                        evidence_ids=["MKT-020"],
                        source_agent="portfolio_manager",
                    )
                ],
                evidence_ids=["MKT-020"],
            )

        def respond(
            self, *, proposal: InvestmentProposal, challenges: Any, **kwargs: Any
        ) -> tuple[list[ChallengeResponse], InvestmentProposal | None]:
            rev = proposal.model_copy(update={"proposal_id": uuid4(), "version": 2, "quantity": 100.0})
            resps = [
                ChallengeResponse(
                    challenge_id=ch.challenge_id,
                    response_type="ACCEPT",
                    explanation="Trimmed to 100 units.",
                    evidence_ids=["MKT-020"],
                    revised_quantity=100.0,
                    unresolved=False,
                )
                for ch in challenges
            ]
            return resps, rev

    class _CyclicChallenger:
        def review(self, *, proposal: InvestmentProposal, **kwargs: Any) -> tuple[list[Challenge], Any]:
            # Always emits a HIGH challenge regardless of cycle or proposal version to test loop bound.
            ch = Challenge(
                challenge_id=uuid4(),
                proposal_id=proposal.proposal_id,
                category="PORTFOLIO",
                severity="HIGH",
                claim="Relentless cyclical challenge.",
                explanation="Testing cycle cap enforcement.",
                evidence_ids=["MKT-020"],
                affected_constraints=["CYCLIC_TEST"],
                recommended_action="REDUCE_QUANTITY",
                alternative_quantity=100.0,
            )
            cf = CounterfactualEvaluator.evaluate(
                portfolio, "BUY", "INS-CORP-01", proposal.quantity, instruments, quotes, market_snapshot_id="MKT-020"
            )
            return [ch], cf

    runner = PCAPWorkflowRunner(portfolio_manager=_MockPM(), challenger=_CyclicChallenger())  # type: ignore[arg-type]
    ctx = PCAPRunContext(
        client=client, mandate=mandate, portfolio=portfolio, snapshot=snap, instruments=instruments, quotes=quotes
    )

    # Level 1 bounded run: max 1 cycle, max 1 revision, COUNTERFACTUAL_BASELINE, zero suitability injection.
    l1_state = runner.run(
        simulation_run_id="RUN-CYCLIC",
        simulation_date="2025-01-29",
        deliberation_level=1,
        trigger_codes=["T1_ALLOCATION_DRIFT"],
        drawdown_defense_active=False,
        run_context=ctx,
    )
    assert l1_state["cycle_count"] == 1
    assert l1_state["revision_count"] == 1
    assert l1_state["suitability_report"] is None
    assert l1_state["adjudication"] is not None
    assert l1_state["adjudication"].outcome == "ACCEPT_MODIFIED"
    assert l1_state["proof_carrying_trade"] is not None
    assert l1_state["proof_carrying_trade"].suitability_verification_mode == "COUNTERFACTUAL_BASELINE"
    assert l1_state["compliance_status"] == "APPROVED"

    # Level 2 bounded run under cyclic challenger: caps strictly at cycle_count=2, revision_count=1,
    # injects Risk & Suitability report (ANALYST_LEVEL_2), and terminates cleanly!
    l2_state = runner.run(
        simulation_run_id="RUN-CYCLIC",
        simulation_date="2025-01-29",
        deliberation_level=2,
        trigger_codes=["T5_MARKET_SHOCK"],
        drawdown_defense_active=False,
        run_context=ctx,
    )
    assert l2_state["cycle_count"] == 2
    assert l2_state["revision_count"] == 1
    assert l2_state["suitability_report"] is not None
    assert l2_state["adjudication"] is not None


def test_fast_path_hard_breach_bypass_and_client_isolation() -> None:
    instruments, quotes, snap = _fixture_assets()
    c1, m1 = _make_client_and_mandate("CLT-001")
    c2, m2 = _make_client_and_mandate("CLT-002")

    # Fast-path bypass test: rogue mock PM proposes restricted INS-CORP-99 -> 0 challenge cycles!
    class _RoguePM:
        def propose(self, **kwargs: Any) -> InvestmentProposal:
            return InvestmentProposal(
                proposal_id=uuid4(),
                version=1,
                client_id="CLT-001",
                mandate_version=1,
                portfolio_version=1,
                market_snapshot_id="MKT-020",
                action="BUY",
                instrument_id="INS-CORP-99",
                quantity=10.0,
                estimated_price=1000.0,
                objective="Rogue buy",
                supporting_claims=[
                    StructuredClaim(
                        claim_id="CLM-R",
                        assertion="Buy restricted asset",
                        evidence_ids=["MKT-020"],
                        source_agent="portfolio_manager",
                    )
                ],
                evidence_ids=["MKT-020"],
            )

        def respond(self, **kwargs: Any) -> tuple[list[ChallengeResponse], None]:
            return [], None

    p1 = PortfolioState(
        client_id="CLT-001",
        portfolio_version=1,
        sim_session=20,
        cash_balance=500_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-GOV-01": 1500.0},
        cost_basis={"INS-GOV-01": 1000.0},
        nav=2_000_000.0,
        peak_nav=2_000_000.0,
    )
    rogue_runner = PCAPWorkflowRunner(portfolio_manager=_RoguePM())  # type: ignore[arg-type]
    fast_state = rogue_runner.run(
        simulation_run_id="RUN-FAST",
        simulation_date="2025-01-29",
        deliberation_level=1,
        trigger_codes=["T1_ALLOCATION_DRIFT"],
        drawdown_defense_active=False,
        run_context=PCAPRunContext(
            client=c1,
            mandate=m1,
            portfolio=p1,
            snapshot=snap,
            instruments=instruments,
            quotes=quotes,
            market_assessment=MarketAssessment(snapshot_id="MKT-020", sim_session=20, regime="NORMAL"),
        ),
    )
    assert fast_state["pre_deliberation_hard_breach"] is True
    assert fast_state["cycle_count"] == 0
    assert fast_state["adjudication"] is not None
    assert fast_state["adjudication"].outcome == "REJECT"

    # Cross-client isolation test with ClientOrchestrator:
    # CLT-001 calm Level 0 bypass; CLT-002 unbalanced cash triggers Level 1 rebalance.
    orch = ClientOrchestrator(settings=Settings(periodic_review_interval=25))
    snap10 = snap.model_copy(update={"snapshot_id": "MKT-010", "sim_session": 10})
    calm_p1 = PortfolioState(
        client_id="CLT-001",
        portfolio_version=1,
        sim_session=10,
        cash_balance=500_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-GOV-01": 1000.0, "INS-CORP-01": 500.0},
        cost_basis={"INS-GOV-01": 1000.0, "INS-CORP-01": 1000.0},
        nav=2_000_000.0,
        peak_nav=2_000_000.0,
    )
    p2 = PortfolioState(
        client_id="CLT-002",
        portfolio_version=1,
        sim_session=10,
        cash_balance=2_000_000.0,
        accrued_interest_breakdown=0.0,
        holdings={},
        cost_basis={},
        nav=2_000_000.0,
        peak_nav=2_000_000.0,
    )
    m1_val = PortfolioValuator.valuate_single(calm_p1, instruments, quotes)
    m2_val = PortfolioValuator.valuate_single(p2, instruments, quotes)

    out1 = orch.run_for_client(
        simulation_run_id="RUN-ISO",
        simulation_date="2025-01-15",
        client=c1,
        mandate=m1,
        portfolio=calm_p1,
        metrics=m1_val,
        snapshot=snap10,
        instruments=instruments,
        quotes=quotes,
    )
    out2 = orch.run_for_client(
        simulation_run_id="RUN-ISO",
        simulation_date="2025-01-15",
        client=c2,
        mandate=m2,
        portfolio=p2,
        metrics=m2_val,
        snapshot=snap10,
        instruments=instruments,
        quotes=quotes,
    )
    assert out1.deliberation_level == 0
    assert out1.status == "CALM_BYPASS"
    assert out2.deliberation_level >= 1
    assert out2.final_state is not None
    assert out2.final_state["client_id"] == "CLT-002"
    assert p2.cash_balance == 2_000_000.0  # Original client state not mutated


def test_d2_12_modules_have_no_generator_dependency() -> None:
    for rel_path in (
        "src/apms/deliberation/state.py",
        "src/apms/deliberation/triggers.py",
        "src/apms/deliberation/graph.py",
        "src/apms/agents/orchestrator.py",
    ):
        tree = ast.parse(Path(rel_path).read_text(encoding="utf-8"))
        mods = [
            *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
            *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
        ]
        assert not any(m.startswith("apms.data.generator") for m in mods)
