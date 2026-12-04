"""Unit tests verifying Track 0 Deliverable D0.1 schemas, config, and zero circular imports."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from apms.config import Settings, get_settings
from apms.data.schemas import (
    ArtifactDigestEntry,
    DatasetManifest,
    Day0PortfolioHolding,
    GeneratorConfigSpec,
)
from apms.deliberation.schemas import (
    AdjudicationResult,
    Challenge,
    EvidenceRecord,
    InvestmentProposal,
    StructuredClaim,
    SuitabilityReport,
)
from apms.financial.schemas import (
    OPERATING_CASH_INSTRUMENT_ID,
    OVERNIGHT_SWEEP_INSTRUMENT_ID,
    ClientMandate,
    Execution,
    Instrument,
    InstrumentQuote,
    PortfolioState,
)
from apms.governance.schemas import (
    AuthorizationToken,
    CounterfactualResult,
    ProofCarryingTrade,
    compute_audit_record_hash,
)


def _sample_mandate(**overrides: object) -> ClientMandate:
    base: dict[str, object] = {
        "client_id": "CLT-001",
        "mandate_version": 1,
        "effective_from_session": 0,
        "segment": "BALANCED_GROWTH",
        "risk_profile": "MODERATE",
        "primary_objective": "BALANCED",
        "investment_horizon_months": 60,
        "target_weights": {
            "CASH": 0.05,
            "MONEY_MARKET": 0.05,
            "GOV_BOND": 0.30,
            "CORP_BOND": 0.25,
            "BOND_ETF": 0.10,
            "EQUITY_ETF": 0.25,
        },
        "drift_tolerance": 0.04,
        "max_equity_exposure": 0.35,
        "max_credit_exposure": 0.35,
        "max_issuer_exposure": 0.10,
        "max_sector_exposure": 0.25,
        "min_liquidity_ratio": 0.10,
        "max_credit_tier": 4,
        "max_duration": 5.5,
        "max_drawdown_tolerance": 0.15,
        "max_stress_loss_tolerance": 0.08,
    }
    base.update(overrides)
    return ClientMandate(**base)  # type: ignore[arg-type]


def _sample_counterfactual() -> CounterfactualResult:
    return CounterfactualResult(
        client_id="CLT-001",
        portfolio_version=1,
        market_snapshot_id="MKT-010",
        pre_nav=1_000_000.0,
        post_nav=999_850.0,
        pre_cash=150_000.0,
        post_cash=50_000.0,
        estimated_fee_and_slippage=150.0,
        estimated_spread_cost_bps=15.0,
        estimated_net_yield=0.072,
        pre_liquidity_ratio=0.35,
        post_liquidity_ratio=0.28,
        pre_duration=3.2,
        post_duration=3.6,
        pre_hhi=0.14,
        post_hhi=0.15,
        pre_drawdown=0.02,
        post_stressed_drawdown=0.06,
        pre_issuer_weights={"ISS-FIN-A": 0.05},
        pre_sector_weights={"FINANCE": 0.05},
        post_asset_class_weights={
            "CASH": 0.05,
            "GOV_BOND": 0.35,
            "CORP_BOND": 0.35,
            "EQUITY_ETF": 0.25,
        },
        post_issuer_weights={"ISS-FIN-A": 0.09},
        post_sector_weights={"FINANCE": 0.09},
        stress_drawdown_100bps_rate=0.036,
        stress_drawdown_150bps_spread=0.028,
    )


@pytest.mark.parametrize(
    "module_name",
    [
        "apms.config",
        "apms.financial.schemas",
        "apms.deliberation.schemas",
        "apms.governance.schemas",
        "apms.data.schemas",
        "apms.governance.policies",
        "apms.db.models",
        "apms.db.session",
    ],
)
def test_zero_circular_imports_in_isolated_import(module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Isolated import failed for {module_name}: {proc.stderr}"


def test_settings_defaults() -> None:
    settings = Settings()
    assert settings.approach_limit_ratio == 0.90
    assert settings.shock_zscore_threshold == 2.5
    assert settings.cash_drag_threshold == 0.03
    assert settings.periodic_review_interval == 20
    assert settings.drawdown_warning_ratio == 0.85
    assert settings.min_rebalance_notional_pct == 0.01
    assert settings.max_execution_staleness_sessions == 0
    assert settings.stress_rate_shock_bps == 100
    assert settings.stress_spread_shock_bps == 150
    assert settings.event_bus_backend in {"memory", "kafka"}
    assert "dev-only" not in repr(settings.apms_auth_hmac_secret)
    assert get_settings().policy_version == "1.0.0"


def test_instrument_conditional_nullability_and_aliases() -> None:
    equity = Instrument(
        instrument_id="INS-EETF-01",
        asset_class="EQUITY_ETF",
        issuer="ISS-ETF-EQ",
        sector="DIVERSIFIED_ETF",
        is_diversified_fund=True,
        liquidity_tier="TIER_2_MODERATE",
        base_liquidity_haircut=0.75,
        base_spread_bps=8.0,
        equity_beta=1.0,
    )
    assert equity.issuer == "ISS-ETF-EQ"
    assert equity.credit_tier is None

    with pytest.raises(ValidationError):
        Instrument(
            instrument_id="INS-EETF-02",
            asset_class="EQUITY_ETF",
            issuer_id="ISS-ETF-EQ",
            sector="DIVERSIFIED_ETF",
            is_diversified_fund=True,
            credit_rating="AAA",
            credit_tier=1,
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.75,
            base_spread_bps=8.0,
        )

    with pytest.raises(ValidationError):
        Instrument(
            instrument_id="INS-CORP-02",
            asset_class="CORP_BOND",
            issuer_id="ISS-FIN-A",
            sector="FINANCE",
            credit_rating="AA",
            credit_tier=3,  # mismatch: AA must map to tier 2
            liquidity_tier="TIER_2_MODERATE",
            base_liquidity_haircut=0.55,
            base_spread_bps=15.0,
        )


def test_mandate_weights_and_cap_invariants() -> None:
    mandate = _sample_mandate()
    assert abs(sum(mandate.target_weights.values()) - 1.0) <= 1e-6

    with pytest.raises(ValidationError):
        _sample_mandate(
            target_weights={
                "CASH": 0.50,
                "MONEY_MARKET": 0.10,
                "GOV_BOND": 0.10,
                "CORP_BOND": 0.10,
                "BOND_ETF": 0.10,
                "EQUITY_ETF": 0.05,
            }
        )

    with pytest.raises(ValidationError):
        _sample_mandate(max_equity_exposure=0.10)  # below target 0.25


def test_portfolio_state_prevents_operating_cash_duplication() -> None:
    # Operating cash belongs solely in cash_balance; overnight sweep INS-CASH-02 is allowed in holdings.
    valid = PortfolioState(
        client_id="CLT-001",
        portfolio_version=1,
        sim_session=0,
        cash_balance=50_000.0,
        accrued_interest_breakdown=1_200.0,
        holdings={OVERNIGHT_SWEEP_INSTRUMENT_ID: 25_000.0, "INS-GOV-02": 400.0},
        nav=1_000_000.0,
        peak_nav=1_000_000.0,
    )
    assert OVERNIGHT_SWEEP_INSTRUMENT_ID in valid.holdings

    with pytest.raises(ValidationError):
        PortfolioState(
            client_id="CLT-001",
            portfolio_version=1,
            sim_session=0,
            cash_balance=50_000.0,
            accrued_interest_breakdown=0.0,
            holdings={OPERATING_CASH_INSTRUMENT_ID: 50_000.0},
            nav=100_000.0,
            peak_nav=100_000.0,
        )

    with pytest.raises(ValidationError):
        Day0PortfolioHolding(
            instrument_id=OPERATING_CASH_INSTRUMENT_ID,
            quantity=100.0,
            cost_basis_dirty_price=1.0,
        )


def test_quote_invariants_and_default_recovery_rules() -> None:
    stale_quote = InstrumentQuote(
        snapshot_id="MKT-175",
        sim_session=175,
        instrument_id="INS-CORP-06",
        clean_price=980.0,
        accrued_interest=15.0,
        dirty_price=995.0,
        daily_return=0.0,
        yield_to_maturity=0.085,
        credit_rating="A",
        credit_tier=3,
        credit_spread_bps=125.0,
        modified_duration=3.1,
        convexity=11.0,
        effective_spread_bps=25.0,
        liquidity_factor=0.52,
        quote_as_of_session=174,
        quote_age_sessions=1,
        is_tradable=True,
        defaulted=False,
        is_stale=True,
    )
    assert stale_quote.is_stale is True

    defaulted_quote = InstrumentQuote(
        snapshot_id="MKT-365",
        sim_session=365,
        instrument_id="INS-CORP-14",
        clean_price=0.0,
        accrued_interest=0.0,
        dirty_price=0.0,
        coupon_cash_paid=0.0,
        principal_or_recovery_paid=450.0,
        default_recovery_ref_price=450.0,
        daily_return=-0.52,
        yield_to_maturity=0.0,
        credit_rating="D",
        credit_tier=10,
        credit_spread_bps=0.0,
        modified_duration=0.0,
        convexity=0.0,
        effective_spread_bps=0.0,
        liquidity_factor=0.0,
        quote_as_of_session=365,
        quote_age_sessions=0,
        is_tradable=False,
        defaulted=True,
        is_stale=False,
    )
    assert defaulted_quote.principal_or_recovery_paid == 450.0

    with pytest.raises(ValidationError):
        InstrumentQuote(
            snapshot_id="MKT-365",
            sim_session=365,
            instrument_id="INS-CORP-14",
            clean_price=0.0,
            accrued_interest=0.0,
            dirty_price=0.0,
            daily_return=-0.52,
            yield_to_maturity=0.0,
            credit_rating="D",
            credit_tier=10,
            credit_spread_bps=0.0,
            modified_duration=0.0,
            convexity=0.0,
            effective_spread_bps=0.0,
            liquidity_factor=0.0,
            quote_as_of_session=365,
            quote_age_sessions=0,
            is_tradable=False,
            defaulted=True,  # Missing default_recovery_ref_price
            is_stale=False,
        )


def test_pct_suitability_mode_and_canonical_digest() -> None:
    cf_dict = _sample_counterfactual().model_dump()
    report_id = uuid4()

    with pytest.raises(ValidationError):
        ProofCarryingTrade(
            pct_id=uuid4(),
            trade_id=uuid4(),
            idempotency_key="run1:CLT-001:010:abc1234567",
            client_id="CLT-001",
            mandate_version=1,
            portfolio_version=1,
            market_snapshot_id="MKT-010",
            deliberation_id=uuid4(),
            original_proposal_version=1,
            selected_proposal_version=1,
            adjudication_outcome="ACCEPT",
            evidence_ids=["MKT-010"],
            action="BUY",
            instrument_id="INS-CORP-02",
            quantity=100.0,
            expected_execution_price=1005.0,
            estimated_total_cost=150.0,
            counterfactual=cf_dict,
            suitability_verification_mode="ANALYST_LEVEL_2",
            suitability_report_id=None,  # invalid for Level 2
        )

    with pytest.raises(ValidationError):
        ProofCarryingTrade(
            pct_id=uuid4(),
            trade_id=uuid4(),
            idempotency_key="run1:CLT-001:010:abc1234568",
            client_id="CLT-001",
            mandate_version=1,
            portfolio_version=1,
            market_snapshot_id="MKT-010",
            deliberation_id=uuid4(),
            original_proposal_version=1,
            selected_proposal_version=1,
            adjudication_outcome="ACCEPT",
            evidence_ids=["MKT-010"],
            action="BUY",
            instrument_id="INS-CORP-02",
            quantity=100.0,
            expected_execution_price=1005.0,
            estimated_total_cost=150.0,
            counterfactual=cf_dict,
            suitability_verification_mode="COUNTERFACTUAL_BASELINE",
            suitability_report_id=report_id,  # invalid for Level 1
        )

    pct = ProofCarryingTrade(
        pct_id=uuid4(),
        trade_id=uuid4(),
        idempotency_key="run1:CLT-001:010:validkey999",
        client_id="CLT-001",
        mandate_version=1,
        portfolio_version=1,
        market_snapshot_id="MKT-010",
        deliberation_id=uuid4(),
        original_proposal_version=1,
        selected_proposal_version=1,
        adjudication_outcome="ACCEPT",
        evidence_ids=["MKT-010"],
        action="BUY",
        instrument_id="INS-CORP-02",
        quantity=100.0,
        expected_execution_price=1005.0,
        estimated_total_cost=150.0,
        counterfactual=cf_dict,
        suitability_verification_mode="COUNTERFACTUAL_BASELINE",
        suitability_report_id=None,
    )
    assert pct.verify_payload_sha256() is True

    # Mutating post-governance fields must NOT break payload_sha256.
    pct.compliance_status = "APPROVED"
    pct.policy_check_results = [{"policy_code": "POL-001", "status": "PASS"}]
    pct.authorization_token = "tok_12345"
    assert pct.verify_payload_sha256() is True

    # Tampering with immutable trade fields MUST invalidate payload_sha256.
    pct.quantity = 500.0
    assert pct.verify_payload_sha256() is False


def test_deliberation_audit_manifest_and_execution_models() -> None:
    claim = StructuredClaim(
        claim_id="CLM-1",
        assertion="Duration improves by -0.30y",
        evidence_ids=["CF-01"],
        source_agent="portfolio_manager",
    )
    prop = InvestmentProposal(
        proposal_id=uuid4(),
        client_id="CLT-001",
        mandate_version=1,
        portfolio_version=1,
        market_snapshot_id="MKT-010",
        action="BUY",
        instrument_id="INS-GOV-02",
        quantity=50.0,
        estimated_price=1000.0,
        objective="Deploy excess cash",
        supporting_claims=[claim],
        evidence_ids=["CF-01"],
    )
    assert prop.version == 1

    ev = EvidenceRecord(
        evidence_id="CF-01",
        source_type="COUNTERFACTUAL",
        reference_timestamp="2025-01-15",
        freshness_age_sessions=0,
        payload_digest="abcd1234",
        metrics={"delta_duration": -0.30},
    )
    ch = Challenge(
        challenge_id=uuid4(),
        proposal_id=prop.proposal_id,
        category="PORTFOLIO",
        severity="MODERATE",
        claim="Sector share approaches 24%",
        explanation="Verified independently",
        evidence_ids=[ev.evidence_id],
        recommended_action="REDUCE_QUANTITY",
    )
    sr = SuitabilityReport(
        suitability_report_id=uuid4(),
        proposal_id=prop.proposal_id,
        client_id="CLT-001",
        sim_session=10,
        checks={
            "RISK_TOLERANCE": "PASS",
            "HORIZON_ALIGNMENT": "PASS",
            "DRAWDOWN_HEADROOM": "PASS",
            "LIQUIDITY_STRESS": "PASS",
            "DURATION_RISK": "PASS",
        },
        recommendation="SUITABLE",
        evidence_ids=[ev.evidence_id],
    )
    adj = AdjudicationResult(
        deliberation_id=uuid4(),
        proposal_id=prop.proposal_id,
        outcome="ACCEPT",
        selected_proposal_version=1,
        decision_rationale="All material checks satisfied.",
        evidence_ids=[ev.evidence_id, str(ch.challenge_id), str(sr.suitability_report_id)],
        requires_governance_review=True,
    )
    assert adj.requires_governance_review is True

    # Execution signed realized_pnl check (loss below cost basis must be negative).
    default_exec = Execution(
        execution_id=uuid4(),
        order_id=uuid4(),
        trade_id=uuid4(),
        client_id="CLT-038",
        idempotency_key="run1:CLT-038:365:default",
        sim_session=365,
        action="DEFAULT_RECOVERY",
        instrument_id="INS-CORP-14",
        quantity=10.0,
        ref_dirty_price=450.0,
        effective_spread_bps=0.0,
        fill_price=450.0,
        fee=0.0,
        slippage_cost=0.0,
        cash_before=100_000.0,
        cash_after=104_500.0,
        realized_pnl=-5_650.0,
        portfolio_version_before=5,
        portfolio_version_after=6,
        executed_utc=datetime.now(UTC),
    )
    assert default_exec.realized_pnl < 0.0

    # Seed derivation & audit hash determinism.
    seeds = GeneratorConfigSpec.derive_sub_seeds(20261203)
    assert len(seeds) == 7
    assert len(set(seeds.values())) == 7
    h1 = compute_audit_record_hash("0" * 64, {"z": 1, "a": 2.000000001})
    h2 = compute_audit_record_hash("0" * 64, {"a": 2.0, "z": 1})
    assert h1 == h2

    # Authorization token contract.
    tok = AuthorizationToken(
        token_id=uuid4(),
        pct_id=uuid4(),
        payload_sha256="a" * 64,
        trade_id=uuid4(),
        client_id="CLT-001",
        portfolio_version=1,
        mandate_version=1,
        market_snapshot_id="MKT-010",
        expires_at_session=10,
        hmac_signature=hashlib.sha256(b"sig").hexdigest(),
    )
    assert tok.consumed_at is None

    # DatasetManifest must exclude itself from artifacts.
    with pytest.raises(ValidationError):
        DatasetManifest(
            generator_version="1.0.0",
            config_sha256="a" * 64,
            root_seed=20261203,
            derived_sub_seeds=seeds,
            counts={"clients": 50},
            artifacts={"manifest.json": ArtifactDigestEntry(path="datasets/manifest.json", sha256="b" * 64, bytes=10)},
            dataset_content_sha256="c" * 64,
            validation_summary={"structural": "PASS"},
            generated_utc="2026-12-04T00:00:00Z",
        )
