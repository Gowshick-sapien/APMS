"""Zero-trust ComplianceEngine (POL-001..POL-012) and AuthorizationEngine tests (D2.7)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Literal
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from apms.config import Settings
from apms.data.repositories.market_repo import MarketRepository
from apms.data.repositories.portfolio_repo import PortfolioRepository
from apms.db.models import (
    AuthorizationRow,
    Base,
    ClientMandateRow,
    ClientRow,
    ComplianceCheckRow,
    DeliberationRow,
    HoldingRow,
    InstrumentPriceRow,
    InstrumentRow,
    IssuerRow,
    MarketSnapshotRow,
    PortfolioRow,
)
from apms.db.session import create_db_engine, create_session_factory
from apms.deliberation.schemas import AdjudicationResult, InvestmentProposal, StructuredClaim
from apms.financial.schemas import Order
from apms.governance.authorization import AuthorizationEngine, AuthorizationError
from apms.governance.compliance import ComplianceEngine
from apms.governance.counterfactual import CounterfactualEvaluator
from apms.governance.proof_carrying_trade import ProofCarryingTradeAssembler
from apms.governance.schemas import ProofCarryingTrade
from apms.simulation.execution import ExecutionSimulator

TEST_HMAC_SECRET = "governance-d27-test-hmac-secret-key"


def _build_engine_and_seed(
    tmp_path: Path, name: str = "d27.db"
) -> tuple[ComplianceEngine, ExecutionSimulator, Session]:
    db_engine = create_db_engine(f"sqlite+pysqlite:///{tmp_path / name}")
    Base.metadata.create_all(db_engine)
    factory = create_session_factory(db_engine)
    session = factory()

    session.add(
        ClientRow(
            client_id="CLT-001",
            client_label="D27 Governance Client",
            segment="BALANCED_GROWTH",
            initial_capital=2_000_000.0,
            edge_profile_tags=[],
        )
    )
    session.add_all(
        [
            IssuerRow(
                issuer_id="ISS-SOV-IN",
                issuer_name="Sovereign",
                sector="SOVEREIGN",
                is_sovereign=True,
                is_diversified_fund=False,
            ),
            IssuerRow(
                issuer_id="ISS-FIN-A",
                issuer_name="Finance A",
                sector="FINANCE",
                is_sovereign=False,
                is_diversified_fund=False,
            ),
            IssuerRow(
                issuer_id="ISS-INF-B",
                issuer_name="Infra B",
                sector="INFRASTRUCTURE",
                is_sovereign=False,
                is_diversified_fund=False,
            ),
            IssuerRow(
                issuer_id="ISS-ETF-EQ",
                issuer_name="Equity ETF",
                sector="DIVERSIFIED_ETF",
                is_sovereign=False,
                is_diversified_fund=True,
            ),
        ]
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
            equity_index_level=1000.0,
            market_stress_index=0.1,
        )
    )
    session.flush()

    session.add(
        ClientMandateRow(
            client_id="CLT-001",
            mandate_version=1,
            effective_from_session=0,
            segment="BALANCED_GROWTH",
            risk_profile="CONSERVATIVE",
            primary_objective="BALANCED",
            investment_horizon_months=36,
            target_weights={"CASH": 0.25, "GOV_BOND": 0.40, "CORP_BOND": 0.25, "EQUITY_ETF": 0.10},
            drift_tolerance=0.05,
            max_equity_exposure=0.15,
            max_credit_exposure=0.35,
            max_issuer_exposure=0.15,
            max_sector_exposure=0.25,
            min_liquidity_ratio=0.40,
            max_credit_tier=4,
            max_duration=3.5,
            max_drawdown_tolerance=0.12,
            max_stress_loss_tolerance=0.06,
            risk_aversion_lambda=3.0,
            restricted_instruments=["INS-CORP-99"],
        )
    )

    inst_specs = [
        InstrumentRow(
            instrument_id="INS-GOV-01",
            name="Sovereign 2Y",
            asset_class="GOV_BOND",
            issuer_id="ISS-SOV-IN",
            sector="SOVEREIGN",
            is_diversified_fund=False,
            currency="INR",
            par_value=1000.0,
            initial_clean_price=1000.0,
            credit_rating="AAA",
            credit_tier=1,
            issue_session=0,
            maturity_session=240,
            initial_maturity_months=12.0,
            coupon_rate=0.07,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.5,
            convexity=2.8,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.97,
            base_spread_bps=4.0,
            transaction_fee_bps=2.0,
            equity_beta=0.0,
            min_lot_size=1.0,
        ),
        InstrumentRow(
            instrument_id="INS-CORP-01",
            name="Finance A Bond",
            asset_class="CORP_BOND",
            issuer_id="ISS-FIN-A",
            sector="FINANCE",
            is_diversified_fund=False,
            currency="INR",
            par_value=1000.0,
            initial_clean_price=1000.0,
            credit_rating="AA",
            credit_tier=2,
            issue_session=0,
            maturity_session=240,
            initial_maturity_months=12.0,
            coupon_rate=0.08,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.8,
            convexity=3.2,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.88,
            base_spread_bps=18.0,
            transaction_fee_bps=5.0,
            equity_beta=0.0,
            min_lot_size=5.0,
        ),
        InstrumentRow(
            instrument_id="INS-CORP-02",
            name="Infra B HY Bond",
            asset_class="CORP_BOND",
            issuer_id="ISS-INF-B",
            sector="INFRASTRUCTURE",
            is_diversified_fund=False,
            currency="INR",
            par_value=1000.0,
            initial_clean_price=950.0,
            credit_rating="BB",
            credit_tier=5,
            issue_session=0,
            maturity_session=400,
            initial_maturity_months=60.0,
            coupon_rate=0.11,
            coupon_frequency=2,
            coupon_sessions=[125, 250, 400],
            modified_duration=6.5,
            convexity=35.0,
            liquidity_tier="TIER_3_LOW",
            base_liquidity_haircut=0.50,
            base_spread_bps=60.0,
            transaction_fee_bps=5.0,
            equity_beta=0.0,
            min_lot_size=1.0,
        ),
        InstrumentRow(
            instrument_id="INS-CORP-99",
            name="Restricted Bond",
            asset_class="CORP_BOND",
            issuer_id="ISS-FIN-A",
            sector="FINANCE",
            is_diversified_fund=False,
            currency="INR",
            par_value=1000.0,
            initial_clean_price=1000.0,
            credit_rating="AA",
            credit_tier=2,
            issue_session=0,
            maturity_session=240,
            initial_maturity_months=12.0,
            coupon_rate=0.08,
            coupon_frequency=2,
            coupon_sessions=[125, 240],
            modified_duration=1.5,
            convexity=2.0,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.85,
            base_spread_bps=20.0,
            transaction_fee_bps=5.0,
            equity_beta=0.0,
            min_lot_size=1.0,
        ),
        InstrumentRow(
            instrument_id="INS-EQ-01",
            name="Core Equity ETF",
            asset_class="EQUITY_ETF",
            issuer_id="ISS-ETF-EQ",
            sector="DIVERSIFIED_ETF",
            is_diversified_fund=True,
            currency="INR",
            par_value=100.0,
            initial_clean_price=100.0,
            credit_rating=None,
            credit_tier=None,
            issue_session=0,
            maturity_session=None,
            initial_maturity_months=None,
            coupon_rate=0.0,
            coupon_frequency=0,
            coupon_sessions=[],
            modified_duration=0.0,
            convexity=0.0,
            liquidity_tier="TIER_1_HIGH",
            base_liquidity_haircut=0.95,
            base_spread_bps=6.0,
            transaction_fee_bps=3.0,
            equity_beta=1.0,
            min_lot_size=1.0,
        ),
    ]
    session.add_all(inst_specs)
    session.add(
        PortfolioRow(
            client_id="CLT-001",
            portfolio_version=1,
            sim_session=10,
            cash_balance=1_200_000.0,
            accrued_interest_breakdown=0.0,
            nav=2_000_000.0,
            peak_nav=2_000_000.0,
            hhi=0.10,
            duration=0.70,
            liquidity_ratio=0.95,
            rolling_drawdown=0.0,
        )
    )
    session.flush()

    session.add(
        HoldingRow(
            client_id="CLT-001",
            instrument_id="INS-GOV-01",
            quantity=800.0,
            cost_basis_dirty_price=1000.0,
        )
    )
    for row in inst_specs:
        px = row.initial_clean_price
        session.add(
            InstrumentPriceRow(
                sim_session=10,
                instrument_id=row.instrument_id,
                snapshot_id="MKT-010",
                clean_price=px,
                accrued_interest=0.0,
                dirty_price=px,
                coupon_cash_paid=0.0,
                principal_or_recovery_paid=0.0,
                default_recovery_ref_price=None,
                daily_return=0.0005,
                yield_to_maturity=0.075 if row.asset_class != "EQUITY_ETF" else 0.0,
                credit_rating=row.credit_rating,
                credit_tier=row.credit_tier,
                credit_spread_bps=50.0,
                modified_duration=row.modified_duration,
                convexity=row.convexity,
                effective_spread_bps=row.base_spread_bps,
                liquidity_factor=row.base_liquidity_haircut,
                quote_as_of_session=10,
                quote_age_sessions=0,
                is_tradable=True,
                defaulted=False,
                is_stale=False,
            )
        )
    session.flush()

    settings = Settings(apms_auth_hmac_secret=TEST_HMAC_SECRET)
    comp = ComplianceEngine(settings=settings)
    exec_sim = ExecutionSimulator(hmac_secret=TEST_HMAC_SECRET)
    return comp, exec_sim, session


def _assemble_pct_from_db(
    session: Session,
    *,
    action: Literal["BUY", "SELL"],
    instrument_id: str,
    quantity: float,
    sim_session: int = 10,
    portfolio_version_override: int | None = None,
    mandate_version_override: int | None = None,
    snapshot_override: str | None = None,
) -> ProofCarryingTrade:
    p_repo = PortfolioRepository()
    m_repo = MarketRepository()
    state = p_repo.get_portfolio_state(session, "CLT-001")
    insts = m_repo.list_instruments(session)
    quotes = m_repo.get_quotes_for_session(session, sim_session)

    delib_id = uuid4()
    prop_id = uuid4()
    session.add(
        DeliberationRow(
            deliberation_id=delib_id,
            simulation_run_id="RUN-D27",
            client_id="CLT-001",
            sim_session=sim_session,
            mandate_version=mandate_version_override or 1,
            snapshot_id=snapshot_override or f"MKT-{sim_session:03d}",
            deliberation_level=1,
            trigger_codes=["T1_DRIFT"],
            outcome="ACCEPT",
        )
    )
    session.flush()

    pv = portfolio_version_override if portfolio_version_override is not None else state.portfolio_version
    mv = mandate_version_override if mandate_version_override is not None else 1
    snap_id = snapshot_override if snapshot_override is not None else f"MKT-{sim_session:03d}"

    state_locked = state.model_copy(update={"portfolio_version": pv})
    cf = CounterfactualEvaluator.evaluate(
        state_locked, action, instrument_id, quantity, insts, quotes, market_snapshot_id=snap_id
    )
    proposal = InvestmentProposal(
        proposal_id=prop_id,
        version=1,
        client_id="CLT-001",
        mandate_version=mv,
        portfolio_version=pv,
        market_snapshot_id=snap_id,
        action=action,
        instrument_id=instrument_id,
        quantity=quantity,
        estimated_price=quotes[instrument_id].dirty_price,
        objective="Governance test trade",
        supporting_claims=[
            StructuredClaim(
                claim_id="C1", assertion="Test claim", evidence_ids=["MKT-010"], source_agent="portfolio_manager"
            )
        ],
        evidence_ids=["MKT-010"],
    )
    adjudication = AdjudicationResult(
        deliberation_id=delib_id,
        proposal_id=prop_id,
        outcome="ACCEPT",
        accepted_claim_ids=["C1"],
        selected_proposal_version=1,
        decision_rationale="Accepted for governance test",
        evidence_ids=["MKT-010"],
        requires_governance_review=True,
    )
    return ProofCarryingTradeAssembler.assemble(
        selected_proposal=proposal,
        adjudication=adjudication,
        counterfactual=cf,
        simulation_run_id="RUN-D27",
        simulation_date="2025-01-15",
        deliberation_level=1,
        suitability_report_id=None,
    )


def test_d27_positive_approval_issues_token_and_executes(tmp_path: Path) -> None:
    comp, exec_sim, session = _build_engine_and_seed(tmp_path)
    with session:
        # 100 units of INS-CORP-01 (~5% weight <= 15% issuer cap, lot=5) -> passes all 12 rules.
        pct = _assemble_pct_from_db(session, action="BUY", instrument_id="INS-CORP-01", quantity=100.0)
        decision = comp.evaluate_and_authorize(
            session, pct=pct, sim_session=10, simulation_run_id="RUN-D27", sim_date="2025-01-15"
        )
        assert decision.status == "APPROVED"
        assert decision.authorization_token is not None
        assert decision.compliance_check.digest_valid is True
        assert all(r.status == "PASS" for r in decision.compliance_check.policy_check_results)

        order = Order(
            order_id=uuid4(),
            trade_id=pct.trade_id,
            pct_id=pct.pct_id,
            client_id="CLT-001",
            sim_session=10,
            action="BUY",
            instrument_id="INS-CORP-01",
            quantity=100.0,
            ref_dirty_price=1000.0,
            idempotency_key=pct.idempotency_key,
            authorization_token=decision.authorization_token.hmac_signature,
        )
        outcome = exec_sim.execute_authorized_order(
            session,
            order=order,
            token=decision.authorization_token,
            simulation_run_id="RUN-D27",
            sim_date="2025-01-15",
        )
        assert outcome.portfolio_after.portfolio_version == 2
        assert outcome.portfolio_after.holdings["INS-CORP-01"] == pytest.approx(100.0)


def test_d27_rejects_pol_001_through_009_and_tampered_pct(tmp_path: Path) -> None:
    comp, _, session = _build_engine_and_seed(tmp_path, "d27_policies.db")
    with session:
        cases: list[tuple[str, str, float, str]] = [
            # POL-001: Restricted instrument
            ("BUY", "INS-CORP-99", 5.0, "POL-001_RESTRICTED_INSTRUMENT"),
            # POL-002 + POL-009 + POL-010: BB (tier 5 > 4), maturity 60m > 36m, duration/stress
            ("BUY", "INS-CORP-02", 50.0, "POL-002_CREDIT_FLOOR_BREACH"),
            # POL-003: Equity exposure > 15% (4000 * 100 / 2M = 20%)
            ("BUY", "INS-EQ-01", 4000.0, "POL-003_EQUITY_CAP_EXCEEDED"),
            # POL-004 + POL-005: Issuer cap 15% & sector cap 25% (600 * 1000 / 2M = 30%)
            ("BUY", "INS-CORP-01", 600.0, "POL-004_ISSUER_EXPOSURE_EXCEEDED"),
            # POL-007: Insufficient cash (buy 1500 GOV = 1.5M > 1.2M cash)
            ("BUY", "INS-GOV-01", 1500.0, "POL-007_INSUFFICIENT_CASH"),
            # POL-007: Insufficient holding (SELL 900 GOV > 800 held)
            ("SELL", "INS-GOV-01", 900.0, "POL-007_INSUFFICIENT_HOLDING"),
            # POL-008: Invalid lot size (INS-CORP-01 min_lot_size == 5.0; buy 3.0)
            ("BUY", "INS-CORP-01", 3.0, "POL-008_INVALID_LOT_SIZE"),
        ]
        for action, iid, qty, expected_reason in cases:
            pct = _assemble_pct_from_db(session, action=action, instrument_id=iid, quantity=qty)  # type: ignore[arg-type]
            dec = comp.evaluate_and_authorize(
                session, pct=pct, sim_session=10, simulation_run_id="RUN-D27", sim_date="2025-01-15"
            )
            assert dec.status == "REJECTED"
            assert dec.authorization_token is None
            assert expected_reason in dec.reason_codes

        # POL-006: Liquidity breach when min_liquidity_ratio exceeds post-trade reserve.
        mandate_row = session.scalar(select(ClientMandateRow).where(ClientMandateRow.client_id == "CLT-001"))
        assert mandate_row is not None
        mandate_row.min_liquidity_ratio = 0.985
        session.flush()
        pct_liq = _assemble_pct_from_db(session, action="BUY", instrument_id="INS-CORP-01", quantity=100.0)
        dec_liq = comp.evaluate_and_authorize(
            session, pct=pct_liq, sim_session=10, simulation_run_id="RUN-D27", sim_date="2025-01-15"
        )
        assert dec_liq.status == "REJECTED"
        assert "POL-006_LIQUIDITY_BELOW_MINIMUM" in dec_liq.reason_codes
        mandate_row.min_liquidity_ratio = 0.40
        session.flush()

        # Tampered PCT falsely claiming APPROVED & fake counterfactual must fail digest + zero-trust gate.
        pct_valid = _assemble_pct_from_db(session, action="BUY", instrument_id="INS-CORP-01", quantity=100.0)
        tampered = pct_valid.model_copy(
            update={
                "quantity": 600.0,  # Tampered without updating payload_sha256
                "compliance_status": "APPROVED",
            }
        )
        dec_tampered = comp.evaluate_and_authorize(
            session, pct=tampered, sim_session=10, simulation_run_id="RUN-D27", sim_date="2025-01-15"
        )
        assert dec_tampered.status == "REJECTED"
        assert dec_tampered.compliance_check.digest_valid is False
        assert "PCT_DIGEST_MISMATCH" in dec_tampered.reason_codes
        assert "POL-004_ISSUER_EXPOSURE_EXCEEDED" in dec_tampered.reason_codes
        assert dec_tampered.authorization_token is None


def test_d27_drawdown_defense_pol011_stale_and_pol012_version_locks(tmp_path: Path) -> None:
    comp, _, session = _build_engine_and_seed(tmp_path, "d27_edge.db")
    with session:
        # 1. POL-012 REQUIRES_REVISION when PCT holds stale portfolio_version or mandate_version.
        pct_stale_pv = _assemble_pct_from_db(
            session, action="BUY", instrument_id="INS-CORP-01", quantity=100.0, portfolio_version_override=99
        )
        dec_pv = comp.evaluate_and_authorize(
            session, pct=pct_stale_pv, sim_session=10, simulation_run_id="RUN-D27", sim_date="2025-01-15"
        )
        assert dec_pv.status == "REQUIRES_REVISION"
        assert "POL-012_PORTFOLIO_VERSION_MISMATCH" in dec_pv.reason_codes
        assert dec_pv.authorization_token is None

        # 2. POL-011 DEFERRED when market quote is stale (quote_age_sessions > 0).
        q_row = session.scalar(
            select(InstrumentPriceRow).where(
                InstrumentPriceRow.sim_session == 10, InstrumentPriceRow.instrument_id == "INS-CORP-01"
            )
        )
        assert q_row is not None
        q_row.quote_as_of_session = 9
        q_row.quote_age_sessions = 1
        q_row.is_stale = True
        session.flush()
        pct_stale_q = _assemble_pct_from_db(session, action="BUY", instrument_id="INS-CORP-01", quantity=100.0)
        dec_q = comp.evaluate_and_authorize(
            session, pct=pct_stale_q, sim_session=10, simulation_run_id="RUN-D27", sim_date="2025-01-15"
        )
        assert dec_q.status == "DEFERRED"
        assert "POL-011_STALE_MARKET_SNAPSHOT" in dec_q.reason_codes
        assert dec_q.authorization_token is None
        q_row.quote_as_of_session = 10
        q_row.quote_age_sessions = 0
        q_row.is_stale = False
        session.flush()

        # 3. DRAWDOWN_DEFENSE asymmetry: risky BUY rejected, de-risking SELL approved.
        p_row = session.scalar(select(PortfolioRow).where(PortfolioRow.client_id == "CLT-001"))
        assert p_row is not None
        p_row.peak_nav = p_row.nav / (1.0 - 0.11)  # 11% DD >= 0.85 * 12% = 10.2%
        session.flush()

        pct_buy_dd = _assemble_pct_from_db(session, action="BUY", instrument_id="INS-CORP-01", quantity=50.0)
        dec_buy_dd = comp.evaluate_and_authorize(
            session, pct=pct_buy_dd, sim_session=10, simulation_run_id="RUN-D27", sim_date="2025-01-15"
        )
        assert dec_buy_dd.status == "REJECTED"
        assert "POL-010_DRAWDOWN_DEFENSE_RISK_INCREASE_BLOCKED" in dec_buy_dd.reason_codes

        pct_sell_dd = _assemble_pct_from_db(session, action="SELL", instrument_id="INS-GOV-01", quantity=200.0)
        dec_sell_dd = comp.evaluate_and_authorize(
            session, pct=pct_sell_dd, sim_session=10, simulation_run_id="RUN-D27", sim_date="2025-01-15"
        )
        assert dec_sell_dd.status == "APPROVED"
        assert dec_sell_dd.authorization_token is not None

        # Only APPROVED trades emitted AuthorizationRow rows.
        assert session.scalar(select(func.count()).select_from(AuthorizationRow)) == 1
        assert session.scalar(select(func.count()).select_from(ComplianceCheckRow)) == 4


def test_authorization_engine_guards_against_unapproved_pct_and_forgery(tmp_path: Path) -> None:
    _, _, session = _build_engine_and_seed(tmp_path, "d27_auth_guards.db")
    auth_engine = AuthorizationEngine(hmac_secret=TEST_HMAC_SECRET)
    with session:
        pct = _assemble_pct_from_db(session, action="BUY", instrument_id="INS-CORP-01", quantity=50.0)
        with pytest.raises(AuthorizationError, match="status='PENDING'"):
            auth_engine.issue_token(session, pct=pct, expires_at_session=10)

        tampered_approved = pct.model_copy(update={"quantity": 999.0, "compliance_status": "APPROVED"})
        with pytest.raises(AuthorizationError, match="tampered PCT"):
            auth_engine.issue_token(session, pct=tampered_approved, expires_at_session=10)


def test_d2_7_has_no_generator_dependency() -> None:
    for rel_path in ("src/apms/governance/compliance.py", "src/apms/governance/authorization.py"):
        tree = ast.parse(Path(rel_path).read_text(encoding="utf-8"))
        mods = [
            *(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names),
            *(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None),
        ]
        assert not any(m.startswith("apms.data.generator") for m in mods)
