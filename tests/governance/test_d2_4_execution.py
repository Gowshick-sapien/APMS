"""Governance-gated execution, HMAC token security, and idempotency tests (Deliverable D2.4)."""

from __future__ import annotations

import ast
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from apms.db.models import (
    AuditLedgerRow,
    AuthorizationRow,
    Base,
    ClientMandateRow,
    ClientRow,
    DeliberationRow,
    ExecutionRow,
    InstrumentPriceRow,
    InstrumentRow,
    IssuerRow,
    MarketSnapshotRow,
    OrderRow,
    OutboxEventRow,
    PortfolioRow,
    ProofCarryingTradeRow,
)
from apms.db.session import create_db_engine, create_session_factory, session_scope
from apms.financial.pricing import compute_execution_quote
from apms.financial.schemas import Order
from apms.governance.schemas import (
    AuthorizationToken,
    ProofCarryingTrade,
    compute_authorization_hmac,
)
from apms.simulation.execution import (
    GENESIS_AUDIT_HASH,
    ExecutionSimulator,
    UnauthorizedExecutionError,
)

TEST_HMAC_SECRET = "unit-test-exclusive-hmac-secret-key"


def _seed_db(session: Session) -> None:
    session.add(
        ClientRow(
            client_id="CLT-001",
            client_label="Test Preservation Account",
            segment="CAPITAL_PRESERVATION",
            initial_capital=2_000_000.0,
            edge_profile_tags=[],
        )
    )
    session.add(
        IssuerRow(
            issuer_id="ISS-FIN-A",
            issuer_name="Alpha Finance Corp",
            sector="FINANCE",
            is_sovereign=False,
            is_diversified_fund=False,
        )
    )
    session.add(
        MarketSnapshotRow(
            snapshot_id="MKT-005",
            sim_session=5,
            sim_date="2025-01-08",
            regime="NORMAL",
            split_tag="DEV",
            policy_rate_pct=0.0625,
            yield_2y_pct=0.0660,
            yield_10y_pct=0.0715,
            credit_spread_bbb_bps=120.0,
            equity_index_level=1000.0,
            market_stress_index=0.10,
        )
    )
    session.flush()

    session.add(
        ClientMandateRow(
            client_id="CLT-001",
            mandate_version=1,
            effective_from_session=0,
            segment="CAPITAL_PRESERVATION",
            risk_profile="CONSERVATIVE",
            primary_objective="PRESERVATION",
            investment_horizon_months=36,
            target_weights={"CASH": 0.40, "CORP_BOND": 0.60},
            drift_tolerance=0.05,
            max_equity_exposure=0.0,
            max_credit_exposure=0.70,
            max_issuer_exposure=0.30,
            max_sector_exposure=0.40,
            min_liquidity_ratio=0.30,
            max_credit_tier=4,
            max_duration=4.0,
            max_drawdown_tolerance=0.10,
            max_stress_loss_tolerance=0.06,
            risk_aversion_lambda=3.0,
            rebalance_cadence_sessions=20,
        )
    )
    session.add(
        InstrumentRow(
            instrument_id="INS-CORP-01",
            name="Alpha Finance AA Bond",
            asset_class="CORP_BOND",
            issuer_id="ISS-FIN-A",
            sector="FINANCE",
            is_diversified_fund=False,
            currency="INR",
            par_value=1000.0,
            initial_clean_price=980.0,
            credit_rating="AA",
            credit_tier=2,
            issue_session=0,
            maturity_session=240,
            initial_maturity_months=12.0,
            coupon_rate=0.08,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.2,
            convexity=1.8,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.88,
            base_spread_bps=20.0,
            transaction_fee_bps=5.0,
            equity_beta=0.0,
            min_lot_size=1.0,
            is_tradable=True,
            defaulted=False,
        )
    )
    session.add(
        PortfolioRow(
            client_id="CLT-001",
            portfolio_version=1,
            sim_session=5,
            cash_balance=2_000_000.0,
            accrued_interest_breakdown=0.0,
            nav=2_000_000.0,
            peak_nav=2_000_000.0,
            hhi=0.0,
            duration=0.0,
            liquidity_ratio=1.0,
            rolling_drawdown=0.0,
        )
    )
    session.flush()

    session.add(
        InstrumentPriceRow(
            sim_session=5,
            instrument_id="INS-CORP-01",
            snapshot_id="MKT-005",
            clean_price=980.0,
            accrued_interest=0.0,
            dirty_price=980.0,
            coupon_cash_paid=0.0,
            principal_or_recovery_paid=0.0,
            default_recovery_ref_price=None,
            daily_return=0.001,
            yield_to_maturity=0.082,
            credit_rating="AA",
            credit_tier=2,
            credit_spread_bps=55.0,
            modified_duration=1.2,
            convexity=1.8,
            effective_spread_bps=20.0,
            liquidity_factor=0.88,
            quote_as_of_session=5,
            quote_age_sessions=0,
            is_tradable=True,
            defaulted=False,
            is_stale=False,
        )
    )
    session.flush()


def _create_approved_order_and_token(
    session: Session,
    *,
    action: str = "BUY",
    quantity: float = 50.0,
    portfolio_version: int = 1,
    mandate_version: int = 1,
    sim_session: int = 5,
    snapshot_id: str = "MKT-005",
    expires_at_session: int = 5,
    idempotency_key: str = "idemp-key-00000001",
    compliance_status: str = "APPROVED",
    dirty_price: float = 980.0,
) -> tuple[Order, AuthorizationToken]:
    delib_id = uuid4()
    pct_id = uuid4()
    trade_id = uuid4()
    token_id = uuid4()
    order_id = uuid4()

    session.add(
        DeliberationRow(
            deliberation_id=delib_id,
            simulation_run_id="RUN-TEST",
            client_id="CLT-001",
            sim_session=sim_session,
            mandate_version=mandate_version,
            snapshot_id=snapshot_id,
            deliberation_level=1,
            trigger_codes=["T1_DRIFT"],
            outcome="ACCEPT",
        )
    )
    session.flush()
    pct = ProofCarryingTrade(
        pct_id=pct_id,
        trade_id=trade_id,
        idempotency_key=idempotency_key,
        client_id="CLT-001",
        mandate_version=mandate_version,
        portfolio_version=portfolio_version,
        market_snapshot_id=snapshot_id,
        policy_version="1.0.0",
        deliberation_id=delib_id,
        original_proposal_version=1,
        selected_proposal_version=1,
        adjudication_outcome="ACCEPT",
        evidence_ids=["EV-MKT-005"],
        deliberation_summary={"rationale": "Test approved allocation"},
        action=action,  # type: ignore[arg-type]
        instrument_id="INS-CORP-01",
        quantity=quantity,
        expected_execution_price=dirty_price,
        estimated_total_cost=100.0,
        counterfactual={"pre_nav": 2_000_000.0, "post_nav": 2_000_000.0},
        suitability_verification_mode="COUNTERFACTUAL_BASELINE",
        suitability_report_id=None,
    )
    session.add(
        ProofCarryingTradeRow(
            pct_id=pct_id,
            trade_id=trade_id,
            idempotency_key=idempotency_key,
            client_id="CLT-001",
            mandate_version=mandate_version,
            portfolio_version=portfolio_version,
            market_snapshot_id=snapshot_id,
            policy_version="1.0.0",
            deliberation_id=delib_id,
            suitability_verification_mode="COUNTERFACTUAL_BASELINE",
            suitability_report_id=None,
            payload_sha256=pct.payload_sha256,
            compliance_status=compliance_status,
            payload=pct.model_dump(mode="json"),
        )
    )
    session.flush()
    sig = compute_authorization_hmac(
        secret=TEST_HMAC_SECRET,
        token_id=token_id,
        pct_id=pct_id,
        payload_sha256=pct.payload_sha256,
        trade_id=trade_id,
        client_id="CLT-001",
        portfolio_version=portfolio_version,
        mandate_version=mandate_version,
        market_snapshot_id=snapshot_id,
        expires_at_session=expires_at_session,
    )
    session.add(
        AuthorizationRow(
            token_id=token_id,
            pct_id=pct_id,
            trade_id=trade_id,
            client_id="CLT-001",
            portfolio_version=portfolio_version,
            mandate_version=mandate_version,
            market_snapshot_id=snapshot_id,
            payload_sha256=pct.payload_sha256,
            hmac_signature=sig,
            expires_at_session=expires_at_session,
        )
    )
    session.flush()

    token = AuthorizationToken(
        token_id=token_id,
        pct_id=pct_id,
        payload_sha256=pct.payload_sha256,
        trade_id=trade_id,
        client_id="CLT-001",
        portfolio_version=portfolio_version,
        mandate_version=mandate_version,
        market_snapshot_id=snapshot_id,
        expires_at_session=expires_at_session,
        hmac_signature=sig,
    )
    order = Order(
        order_id=order_id,
        trade_id=trade_id,
        pct_id=pct_id,
        client_id="CLT-001",
        sim_session=sim_session,
        action=action,  # type: ignore[arg-type]
        instrument_id="INS-CORP-01",
        quantity=quantity,
        ref_dirty_price=dirty_price,
        idempotency_key=idempotency_key,
        authorization_token=sig,
    )
    return order, token


def test_execution_buy_idempotency_sell_realized_pnl_and_audit_chain(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'exec_d24.db'}")
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    simulator = ExecutionSimulator(hmac_secret=TEST_HMAC_SECRET)

    with session_scope(factory) as session:
        _seed_db(session)
        order_buy, token_buy = _create_approved_order_and_token(
            session,
            action="BUY",
            quantity=50.0,
            idempotency_key="idemp-buy-00000001",
        )
        outcome1 = simulator.execute_authorized_order(
            session,
            order=order_buy,
            token=token_buy,
            simulation_run_id="RUN-TEST",
            sim_date="2025-01-08",
        )
        assert outcome1.idempotent_replay is False
        assert outcome1.portfolio_after.portfolio_version == 2
        assert outcome1.portfolio_after.holdings["INS-CORP-01"] == pytest.approx(50.0)
        assert outcome1.execution.realized_pnl == 0.0

        # Verify single-use consumption stamped in DB.
        auth_row = session.scalar(select(AuthorizationRow).where(AuthorizationRow.token_id == token_buy.token_id))
        assert auth_row is not None and auth_row.consumed_at is not None

        # Duplicate delivery with identical (client_id, idempotency_key) -> clean idempotent no-op.
        outcome_dup = simulator.execute_authorized_order(
            session,
            order=order_buy,
            token=token_buy,
            simulation_run_id="RUN-TEST",
            sim_date="2025-01-08",
        )
        assert outcome_dup.idempotent_replay is True
        assert outcome_dup.execution.execution_id == outcome1.execution.execution_id
        assert outcome_dup.portfolio_after.cash_balance == pytest.approx(outcome1.portfolio_after.cash_balance)
        assert session.scalar(select(func.count()).select_from(OrderRow)) == 1
        assert session.scalar(select(func.count()).select_from(ExecutionRow)) == 1
        assert session.scalar(select(func.count()).select_from(OutboxEventRow)) == 1

        # Token replay attack against a NEW order / idempotency_key must raise UnauthorizedExecutionError.
        replayed_order = order_buy.model_copy(update={"order_id": uuid4(), "idempotency_key": "idemp-replay-attack1"})
        with pytest.raises(UnauthorizedExecutionError, match="already been consumed"):
            simulator.execute_authorized_order(
                session,
                order=replayed_order,
                token=token_buy,
                simulation_run_id="RUN-TEST",
                sim_date="2025-01-08",
            )

        # Next session price drops to 900.0; SELL 20 units verifies exact negative signed realized_pnl.
        session.add(
            MarketSnapshotRow(
                snapshot_id="MKT-006",
                sim_session=6,
                sim_date="2025-01-09",
                regime="NORMAL",
                split_tag="DEV",
                policy_rate_pct=0.0625,
                yield_2y_pct=0.0660,
                yield_10y_pct=0.0715,
                credit_spread_bbb_bps=120.0,
                equity_index_level=995.0,
                market_stress_index=0.15,
            )
        )
        session.flush()
        session.add(
            InstrumentPriceRow(
                sim_session=6,
                instrument_id="INS-CORP-01",
                snapshot_id="MKT-006",
                clean_price=900.0,
                accrued_interest=0.0,
                dirty_price=900.0,
                coupon_cash_paid=0.0,
                principal_or_recovery_paid=0.0,
                default_recovery_ref_price=None,
                daily_return=-0.0816,
                yield_to_maturity=0.12,
                credit_rating="AA",
                credit_tier=2,
                credit_spread_bps=90.0,
                modified_duration=1.2,
                convexity=1.8,
                effective_spread_bps=20.0,
                liquidity_factor=0.88,
                quote_as_of_session=6,
                quote_age_sessions=0,
                is_tradable=True,
                defaulted=False,
                is_stale=False,
            )
        )
        session.flush()

        order_sell, token_sell = _create_approved_order_and_token(
            session,
            action="SELL",
            quantity=20.0,
            portfolio_version=2,
            sim_session=6,
            snapshot_id="MKT-006",
            expires_at_session=6,
            idempotency_key="idemp-sell-00000002",
            dirty_price=900.0,
        )
        outcome_sell = simulator.execute_authorized_order(
            session,
            order=order_sell,
            token=token_sell,
            simulation_run_id="RUN-TEST",
            sim_date="2025-01-09",
        )
        q_sell = compute_execution_quote("SELL", 20.0, 900.0, 20.0, 5.0)
        cost_basis_before = outcome1.execution.fill_price
        expected_pnl = 20.0 * ((q_sell.fill_price - (q_sell.fee / 20.0)) - cost_basis_before)
        assert outcome_sell.execution.realized_pnl == pytest.approx(expected_pnl, abs=1e-6)
        assert outcome_sell.execution.realized_pnl < 0.0
        assert outcome_sell.portfolio_after.holdings["INS-CORP-01"] == pytest.approx(30.0)
        assert outcome_sell.portfolio_after.portfolio_version == 3

        # Outbox sequence monotonic & Audit chain unbroken.
        outbox_seqs = session.scalars(
            select(OutboxEventRow.client_event_seq).order_by(OutboxEventRow.client_event_seq)
        ).all()
        assert list(outbox_seqs) == [1, 2]
        audits = session.scalars(select(AuditLedgerRow).order_by(AuditLedgerRow.sequence_no)).all()
        assert len(audits) == 2
        assert audits[0].prev_hash == GENESIS_AUDIT_HASH
        assert audits[1].prev_hash == audits[0].record_hash


def test_execution_rejects_missing_forged_expired_stale_and_tampered_orders(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'exec_sec_d24.db'}")
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    simulator = ExecutionSimulator(hmac_secret=TEST_HMAC_SECRET)

    with session_scope(factory) as session:
        _seed_db(session)
        order, token = _create_approved_order_and_token(
            session,
            portfolio_version=1,
            expires_at_session=5,
            idempotency_key="idemp-sec-00000001",
        )

        # 1. Missing token rejected
        with pytest.raises(UnauthorizedExecutionError, match="without an AuthorizationToken"):
            simulator.execute_authorized_order(
                session, order=order, token=None, simulation_run_id="RUN-TEST", sim_date="2025-01-08"
            )

        # 2. Forged HMAC signature rejected
        forged_sig = "f" * 64
        forged_token = token.model_copy(update={"hmac_signature": forged_sig})
        forged_order = order.model_copy(update={"authorization_token": forged_sig})
        with pytest.raises(UnauthorizedExecutionError, match="Invalid AuthorizationToken HMAC"):
            simulator.execute_authorized_order(
                session, order=forged_order, token=forged_token, simulation_run_id="RUN-TEST", sim_date="2025-01-08"
            )

        # 3. Wrong server secret rejected
        wrong_secret_sim = ExecutionSimulator(hmac_secret="attacker-guessed-secret")
        with pytest.raises(UnauthorizedExecutionError, match="Invalid AuthorizationToken HMAC"):
            wrong_secret_sim.execute_authorized_order(
                session, order=order, token=token, simulation_run_id="RUN-TEST", sim_date="2025-01-08"
            )

        # 4. Tampered order quantity diverging from approved PCT rejected
        tampered_order = order.model_copy(update={"quantity": 999.0})
        with pytest.raises(UnauthorizedExecutionError, match="diverges from approved PCT"):
            simulator.execute_authorized_order(
                session, order=tampered_order, token=token, simulation_run_id="RUN-TEST", sim_date="2025-01-08"
            )

        # 5. Expired token rejected
        order_exp, token_exp = _create_approved_order_and_token(
            session,
            sim_session=6,
            expires_at_session=5,
            idempotency_key="idemp-exp-00000001",
        )
        with pytest.raises(UnauthorizedExecutionError, match="expired"):
            simulator.execute_authorized_order(
                session, order=order_exp, token=token_exp, simulation_run_id="RUN-TEST", sim_date="2025-01-09"
            )

        # 6. Stale portfolio_version rejected
        p_row = session.scalar(select(PortfolioRow).where(PortfolioRow.client_id == "CLT-001"))
        assert p_row is not None
        p_row.portfolio_version = 99
        session.flush()
        with pytest.raises(UnauthorizedExecutionError, match="Stale portfolio_version"):
            simulator.execute_authorized_order(
                session, order=order, token=token, simulation_run_id="RUN-TEST", sim_date="2025-01-08"
            )

        # Zero executions occurred during any rejected attempt.
        assert session.scalar(select(func.count()).select_from(ExecutionRow)) == 0


def test_d2_4_execution_has_no_generator_dependency() -> None:
    tree = ast.parse(Path("src/apms/simulation/execution.py").read_text(encoding="utf-8"))
    mods = [
        *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
        *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
    ]
    assert not any(m.startswith("apms.data.generator") for m in mods)
