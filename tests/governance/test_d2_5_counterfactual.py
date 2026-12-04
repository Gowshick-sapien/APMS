"""Unit and parity tests for Deliverable D2.5 CounterfactualEvaluator."""

from __future__ import annotations

import ast
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from apms.db.models import (
    AuthorizationRow,
    Base,
    ClientMandateRow,
    ClientRow,
    DeliberationRow,
    InstrumentPriceRow,
    InstrumentRow,
    IssuerRow,
    MarketSnapshotRow,
    PortfolioRow,
    ProofCarryingTradeRow,
)
from apms.db.session import create_db_engine, create_session_factory, session_scope
from apms.financial.portfolio import PortfolioValuator
from apms.financial.schemas import Instrument, InstrumentQuote, Order, PortfolioState
from apms.governance.counterfactual import CounterfactualEvaluator
from apms.governance.policies import PolicyEvalContext, evaluate_pol_007, evaluate_pol_008
from apms.governance.schemas import (
    AuthorizationToken,
    ProofCarryingTrade,
    compute_authorization_hmac,
)
from apms.simulation.execution import ExecutionSimulator

TEST_SECRET = "cf-parity-test-hmac-secret"


def _sample_catalog() -> tuple[dict[str, Instrument], dict[str, InstrumentQuote]]:
    corp = Instrument(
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
        modified_duration=1.5,
        convexity=2.4,
        liquidity_tier="TIER_2_MODERATE",
        base_liquidity_haircut=0.86,
        base_spread_bps=24.0,
        transaction_fee_bps=5.0,
    )
    eq = Instrument(
        instrument_id="INS-EQ-01",
        name="Broad Equity ETF",
        asset_class="EQUITY_ETF",
        issuer_id="ISS-ETF-EQ",
        sector="DIVERSIFIED_ETF",
        is_diversified_fund=True,
        par_value=100.0,
        credit_rating=None,
        credit_tier=None,
        modified_duration=0.0,
        convexity=0.0,
        liquidity_tier="TIER_1_HIGH",
        base_liquidity_haircut=0.95,
        base_spread_bps=8.0,
        transaction_fee_bps=3.0,
        equity_beta=1.0,
    )
    q_corp = InstrumentQuote(
        snapshot_id="MKT-010",
        sim_session=10,
        instrument_id="INS-CORP-01",
        clean_price=980.0,
        accrued_interest=10.0,
        dirty_price=990.0,
        daily_return=0.0005,
        yield_to_maturity=0.085,
        credit_rating="AA",
        credit_tier=2,
        credit_spread_bps=60.0,
        modified_duration=1.5,
        convexity=2.4,
        effective_spread_bps=24.0,
        liquidity_factor=0.86,
        quote_as_of_session=10,
        quote_age_sessions=0,
        is_tradable=True,
        defaulted=False,
        is_stale=False,
    )
    q_eq = InstrumentQuote(
        snapshot_id="MKT-010",
        sim_session=10,
        instrument_id="INS-EQ-01",
        clean_price=105.0,
        accrued_interest=0.0,
        dirty_price=105.0,
        daily_return=0.002,
        yield_to_maturity=0.0,
        credit_rating=None,
        credit_tier=None,
        credit_spread_bps=0.0,
        modified_duration=0.0,
        convexity=0.0,
        effective_spread_bps=8.0,
        liquidity_factor=0.95,
        quote_as_of_session=10,
        quote_age_sessions=0,
        is_tradable=True,
        defaulted=False,
        is_stale=False,
    )
    return {"INS-CORP-01": corp, "INS-EQ-01": eq}, {"INS-CORP-01": q_corp, "INS-EQ-01": q_eq}


def _seed_parity_db(
    session: Session, state: PortfolioState, instruments: dict[str, Instrument], quotes: dict[str, InstrumentQuote]
) -> None:
    session.add(
        ClientRow(
            client_id=state.client_id,
            client_label="Parity Test Account",
            segment="BALANCED_GROWTH",
            initial_capital=state.nav,
            edge_profile_tags=[],
        )
    )
    session.add(
        IssuerRow(
            issuer_id="ISS-FIN-A",
            issuer_name="Alpha Finance",
            sector="FINANCE",
            is_sovereign=False,
            is_diversified_fund=False,
        )
    )
    session.add(
        IssuerRow(
            issuer_id="ISS-ETF-EQ",
            issuer_name="Equity ETF Trust",
            sector="DIVERSIFIED_ETF",
            is_sovereign=False,
            is_diversified_fund=True,
        )
    )
    session.add(
        MarketSnapshotRow(
            snapshot_id="MKT-010",
            sim_session=10,
            sim_date="2025-01-15",
            regime="NORMAL",
            split_tag="DEV",
            policy_rate_pct=0.0625,
            yield_2y_pct=0.066,
            yield_10y_pct=0.0715,
            credit_spread_bbb_bps=120.0,
            equity_index_level=1010.0,
            market_stress_index=0.1,
        )
    )
    session.flush()

    session.add(
        ClientMandateRow(
            client_id=state.client_id,
            mandate_version=1,
            effective_from_session=0,
            segment="BALANCED_GROWTH",
            risk_profile="MODERATE",
            primary_objective="BALANCED",
            investment_horizon_months=60,
            target_weights={"CASH": 0.2, "CORP_BOND": 0.4, "EQUITY_ETF": 0.4},
            drift_tolerance=0.05,
            max_equity_exposure=0.5,
            max_credit_exposure=0.6,
            max_issuer_exposure=0.5,
            max_sector_exposure=0.5,
            min_liquidity_ratio=0.1,
            max_credit_tier=4,
            max_duration=5.0,
            max_drawdown_tolerance=0.2,
            max_stress_loss_tolerance=0.1,
        )
    )
    for iid, inst in instruments.items():
        q = quotes[iid]
        session.add(
            InstrumentRow(
                instrument_id=inst.instrument_id,
                name=inst.name,
                asset_class=inst.asset_class,
                issuer_id=inst.issuer_id,
                sector=inst.sector,
                is_diversified_fund=inst.is_diversified_fund,
                currency=inst.currency,
                par_value=inst.par_value,
                initial_clean_price=q.clean_price,
                credit_rating=inst.credit_rating,
                credit_tier=inst.credit_tier,
                issue_session=0,
                maturity_session=inst.maturity_session,
                initial_maturity_months=inst.maturity_months_remaining,
                coupon_rate=inst.coupon_rate,
                coupon_frequency=inst.coupon_frequency,
                coupon_sessions=list(inst.coupon_sessions),
                modified_duration=inst.modified_duration,
                convexity=inst.convexity,
                liquidity_tier=inst.liquidity_tier,
                base_liquidity_haircut=inst.base_liquidity_haircut,
                base_spread_bps=inst.base_spread_bps,
                transaction_fee_bps=inst.transaction_fee_bps,
                equity_beta=inst.equity_beta,
                min_lot_size=inst.min_lot_size,
                is_tradable=True,
                defaulted=False,
            )
        )
    metrics = PortfolioValuator.valuate_single(state, instruments, quotes)
    session.add(
        PortfolioRow(
            client_id=state.client_id,
            portfolio_version=state.portfolio_version,
            sim_session=state.sim_session,
            cash_balance=state.cash_balance,
            accrued_interest_breakdown=metrics.accrued_interest_breakdown,
            nav=metrics.nav,
            peak_nav=metrics.peak_nav,
            hhi=metrics.hhi,
            duration=metrics.duration,
            liquidity_ratio=metrics.liquidity_ratio,
            rolling_drawdown=metrics.rolling_drawdown,
        )
    )
    session.flush()
    for iid, q in quotes.items():
        session.add(
            InstrumentPriceRow(
                sim_session=10,
                instrument_id=iid,
                snapshot_id="MKT-010",
                clean_price=q.clean_price,
                accrued_interest=q.accrued_interest,
                dirty_price=q.dirty_price,
                coupon_cash_paid=0.0,
                principal_or_recovery_paid=0.0,
                default_recovery_ref_price=None,
                daily_return=q.daily_return,
                yield_to_maturity=q.yield_to_maturity,
                credit_rating=q.credit_rating,
                credit_tier=q.credit_tier,
                credit_spread_bps=q.credit_spread_bps,
                modified_duration=q.modified_duration,
                convexity=q.convexity,
                effective_spread_bps=q.effective_spread_bps,
                liquidity_factor=q.liquidity_factor,
                quote_as_of_session=10,
                quote_age_sessions=0,
                is_tradable=True,
                defaulted=False,
                is_stale=False,
            )
        )
    session.flush()


def test_counterfactual_immutability_and_execution_parity(tmp_path: Path) -> None:
    instruments, quotes = _sample_catalog()
    initial = PortfolioState(
        client_id="CLT-005",
        portfolio_version=1,
        sim_session=10,
        cash_balance=1_000_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-CORP-01": 100.0, "INS-EQ-01": 500.0},
        cost_basis={"INS-CORP-01": 980.0, "INS-EQ-01": 102.0},
        nav=1_000_000.0 + 100.0 * 990.0 + 500.0 * 105.0,
        peak_nav=1_200_000.0,
    )
    snapshot_dict = initial.model_dump(mode="json")

    cf_buy = CounterfactualEvaluator.evaluate(
        initial, "BUY", "INS-CORP-01", 80.0, instruments, quotes, market_snapshot_id="MKT-010"
    )
    assert initial.model_dump(mode="json") == snapshot_dict  # Source state completely untouched
    assert cf_buy.post_cash < cf_buy.pre_cash
    assert cf_buy.post_duration > cf_buy.pre_duration
    assert cf_buy.post_issuer_weights["ISS-FIN-A"] > cf_buy.pre_issuer_weights["ISS-FIN-A"]
    assert cf_buy.stress_drawdown_100bps_rate > 0.0
    assert cf_buy.stress_drawdown_150bps_spread == pytest.approx(
        cf_buy.post_asset_class_weights["CORP_BOND"] * 1.5 * 0.015, abs=1e-9
    )

    cf_static = CounterfactualEvaluator.evaluate_static_portfolio(
        initial, instruments, quotes, market_snapshot_id="MKT-010"
    )
    assert cf_static.pre_nav == cf_static.post_nav
    assert cf_static.estimated_fee_and_slippage == 0.0

    # Parity check against ExecutionSimulator settlement (< 1e-6).
    engine = create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'cf_parity.db'}")
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    simulator = ExecutionSimulator(hmac_secret=TEST_SECRET)

    with session_scope(factory) as session:
        _seed_parity_db(session, initial, instruments, quotes)
        from apms.db.models import HoldingRow

        for iid, qty in initial.holdings.items():
            session.add(
                HoldingRow(
                    client_id=initial.client_id,
                    instrument_id=iid,
                    quantity=qty,
                    cost_basis_dirty_price=initial.cost_basis[iid],
                )
            )
        session.flush()

        delib_id = uuid4()
        pct_id = uuid4()
        trade_id = uuid4()
        token_id = uuid4()
        order_id = uuid4()
        idemp_key = "cf-parity-buy-0001"
        session.add(
            DeliberationRow(
                deliberation_id=delib_id,
                simulation_run_id="RUN-PARITY",
                client_id=initial.client_id,
                sim_session=10,
                mandate_version=1,
                snapshot_id="MKT-010",
                deliberation_level=1,
                trigger_codes=["T1_DRIFT"],
                outcome="ACCEPT",
            )
        )
        session.flush()
        pct = ProofCarryingTrade(
            pct_id=pct_id,
            trade_id=trade_id,
            idempotency_key=idemp_key,
            client_id=initial.client_id,
            mandate_version=1,
            portfolio_version=1,
            market_snapshot_id="MKT-010",
            deliberation_id=delib_id,
            original_proposal_version=1,
            selected_proposal_version=1,
            adjudication_outcome="ACCEPT",
            evidence_ids=["EV-01"],
            action="BUY",
            instrument_id="INS-CORP-01",
            quantity=80.0,
            expected_execution_price=990.0,
            estimated_total_cost=cf_buy.estimated_fee_and_slippage,
            counterfactual=cf_buy.model_dump(mode="json"),
            suitability_verification_mode="COUNTERFACTUAL_BASELINE",
            suitability_report_id=None,
        )
        session.add(
            ProofCarryingTradeRow(
                pct_id=pct_id,
                trade_id=trade_id,
                idempotency_key=idemp_key,
                client_id=initial.client_id,
                mandate_version=1,
                portfolio_version=1,
                market_snapshot_id="MKT-010",
                policy_version="1.0.0",
                deliberation_id=delib_id,
                suitability_verification_mode="COUNTERFACTUAL_BASELINE",
                suitability_report_id=None,
                payload_sha256=pct.payload_sha256,
                compliance_status="APPROVED",
                payload=pct.model_dump(mode="json"),
            )
        )
        session.flush()
        sig = compute_authorization_hmac(
            secret=TEST_SECRET,
            token_id=token_id,
            pct_id=pct_id,
            payload_sha256=pct.payload_sha256,
            trade_id=trade_id,
            client_id=initial.client_id,
            portfolio_version=1,
            mandate_version=1,
            market_snapshot_id="MKT-010",
            expires_at_session=10,
        )
        session.add(
            AuthorizationRow(
                token_id=token_id,
                pct_id=pct_id,
                trade_id=trade_id,
                client_id=initial.client_id,
                portfolio_version=1,
                mandate_version=1,
                market_snapshot_id="MKT-010",
                payload_sha256=pct.payload_sha256,
                hmac_signature=sig,
                expires_at_session=10,
            )
        )
        session.flush()

        order = Order(
            order_id=order_id,
            trade_id=trade_id,
            pct_id=pct_id,
            client_id=initial.client_id,
            sim_session=10,
            action="BUY",
            instrument_id="INS-CORP-01",
            quantity=80.0,
            ref_dirty_price=990.0,
            idempotency_key=idemp_key,
            authorization_token=sig,
        )
        token = AuthorizationToken(
            token_id=token_id,
            pct_id=pct_id,
            payload_sha256=pct.payload_sha256,
            trade_id=trade_id,
            client_id=initial.client_id,
            portfolio_version=1,
            mandate_version=1,
            market_snapshot_id="MKT-010",
            expires_at_session=10,
            hmac_signature=sig,
        )
        outcome = simulator.execute_authorized_order(
            session,
            order=order,
            token=token,
            simulation_run_id="RUN-PARITY",
            sim_date="2025-01-15",
            instruments=instruments,
            quotes=quotes,
        )
        post_metrics = PortfolioValuator.valuate_single(outcome.portfolio_after, instruments, quotes)

        assert cf_buy.post_cash == pytest.approx(outcome.portfolio_after.cash_balance, abs=1e-6)
        assert cf_buy.post_nav == pytest.approx(outcome.portfolio_after.nav, abs=1e-6)
        assert cf_buy.estimated_fee_and_slippage == pytest.approx(
            outcome.execution.fee + outcome.execution.slippage_cost, abs=1e-6
        )
        assert cf_buy.post_duration == pytest.approx(post_metrics.duration, abs=1e-8)
        assert cf_buy.post_hhi == pytest.approx(post_metrics.hhi, abs=1e-8)
        assert cf_buy.post_liquidity_ratio == pytest.approx(post_metrics.liquidity_ratio, abs=1e-8)
        assert cf_buy.post_issuer_weights["ISS-FIN-A"] == pytest.approx(
            post_metrics.issuer_weights["ISS-FIN-A"], abs=1e-8
        )


def test_counterfactual_handles_overdraft_and_defaulted_quotes_cleanly() -> None:
    instruments, quotes = _sample_catalog()
    from apms.financial.schemas import ClientMandate

    mandate = ClientMandate(
        client_id="CLT-005",
        mandate_version=1,
        effective_from_session=0,
        segment="BALANCED_GROWTH",
        risk_profile="MODERATE",
        primary_objective="BALANCED",
        investment_horizon_months=60,
        target_weights={"CASH": 0.2, "CORP_BOND": 0.4, "EQUITY_ETF": 0.4},
        drift_tolerance=0.05,
        max_equity_exposure=0.5,
        max_credit_exposure=0.6,
        max_issuer_exposure=0.5,
        max_sector_exposure=0.5,
        min_liquidity_ratio=0.1,
        max_credit_tier=4,
        max_duration=5.0,
        max_drawdown_tolerance=0.2,
        max_stress_loss_tolerance=0.1,
    )
    state = PortfolioState(
        client_id="CLT-005",
        portfolio_version=1,
        sim_session=10,
        cash_balance=10_000.0,
        accrued_interest_breakdown=0.0,
        holdings={"INS-EQ-01": 500.0},
        cost_basis={"INS-EQ-01": 100.0},
        nav=10_000.0 + 500.0 * 105.0,
        peak_nav=70_000.0,
    )

    cf_over = CounterfactualEvaluator.evaluate(
        state, "BUY", "INS-CORP-01", 50.0, instruments, quotes, market_snapshot_id="MKT-010"
    )
    assert cf_over.post_cash < 0.0
    pol7 = evaluate_pol_007(
        PolicyEvalContext(
            mandate=mandate,
            portfolio_before=state,
            counterfactual=cf_over,
            action="BUY",
            quantity=50.0,
            instrument=instruments["INS-CORP-01"],
            quote=quotes["INS-CORP-01"],
        )
    )
    assert pol7.status == "FAIL"
    assert pol7.reason_code == "POL-007_INSUFFICIENT_CASH"

    # Defaulted quote (dirty_price == 0.0) cleanly produces CounterfactualResult -> POL-008 rejects.
    quotes_def = dict(quotes)
    quotes_def["INS-CORP-01"] = quotes["INS-CORP-01"].model_copy(
        update={
            "clean_price": 0.0,
            "accrued_interest": 0.0,
            "dirty_price": 0.0,
            "credit_rating": "D",
            "credit_tier": 10,
            "default_recovery_ref_price": 450.0,
            "defaulted": True,
            "is_tradable": False,
            "liquidity_factor": 0.0,
        }
    )
    cf_def = CounterfactualEvaluator.evaluate(
        state, "BUY", "INS-CORP-01", 5.0, instruments, quotes_def, market_snapshot_id="MKT-010"
    )
    pol8 = evaluate_pol_008(
        PolicyEvalContext(
            mandate=mandate,
            portfolio_before=state,
            counterfactual=cf_def,
            action="BUY",
            quantity=5.0,
            instrument=instruments["INS-CORP-01"],
            quote=quotes_def["INS-CORP-01"],
        )
    )
    assert pol8.status == "FAIL"
    assert pol8.reason_code == "POL-008_NON_TRADABLE_DEFAULTED"


def test_d2_5_has_no_generator_dependency() -> None:
    tree = ast.parse(Path("src/apms/governance/counterfactual.py").read_text(encoding="utf-8"))
    mods = [
        *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
        *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
    ]
    assert not any(m.startswith("apms.data.generator") for m in mods)
