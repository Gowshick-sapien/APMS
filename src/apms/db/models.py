"""Authoritative 9-domain PostgreSQL ORM schema for APMS (Solution Spec Section 9.1)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Base declarative class with deterministic Alembic constraint naming."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# ---------------------------------------------------------------------------
# Domain 1: Client & Mandates
# ---------------------------------------------------------------------------


class ClientRow(Base):
    __tablename__ = "clients"

    client_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    client_label: Mapped[str] = mapped_column(String(128), nullable=False)
    segment: Mapped[str] = mapped_column(String(32), nullable=False)
    initial_capital: Mapped[float] = mapped_column(Float, nullable=False)
    edge_profile_tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)


class ClientMandateRow(Base):
    __tablename__ = "client_mandates"
    __table_args__ = (
        CheckConstraint("mandate_version >= 1", name="mandate_version_ge_1"),
        CheckConstraint("max_drawdown_tolerance > 0.0", name="max_drawdown_pos"),
        CheckConstraint("max_stress_loss_tolerance > 0.0", name="max_stress_pos"),
    )

    client_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("clients.client_id", ondelete="CASCADE"), primary_key=True
    )
    mandate_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    effective_from_session: Mapped[int] = mapped_column(Integer, nullable=False)
    segment: Mapped[str] = mapped_column(String(32), nullable=False)
    risk_profile: Mapped[str] = mapped_column(String(24), nullable=False)
    primary_objective: Mapped[str] = mapped_column(String(24), nullable=False)
    investment_horizon_months: Mapped[int] = mapped_column(Integer, nullable=False)
    target_weights: Mapped[dict[str, float]] = mapped_column(JSON, nullable=False)
    drift_tolerance: Mapped[float] = mapped_column(Float, nullable=False)
    max_equity_exposure: Mapped[float] = mapped_column(Float, nullable=False)
    max_credit_exposure: Mapped[float] = mapped_column(Float, nullable=False)
    max_issuer_exposure: Mapped[float] = mapped_column(Float, nullable=False)
    max_sector_exposure: Mapped[float] = mapped_column(Float, nullable=False)
    min_liquidity_ratio: Mapped[float] = mapped_column(Float, nullable=False)
    max_credit_tier: Mapped[int] = mapped_column(Integer, nullable=False)
    max_duration: Mapped[float] = mapped_column(Float, nullable=False)
    max_drawdown_tolerance: Mapped[float] = mapped_column(Float, nullable=False)
    max_stress_loss_tolerance: Mapped[float] = mapped_column(Float, nullable=False)
    risk_aversion_lambda: Mapped[float] = mapped_column(Float, nullable=False, default=3.0)
    rebalance_cadence_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    restricted_instruments: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    restricted_classes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    restricted_sectors: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)


class ClientRestrictionRow(Base):
    __tablename__ = "client_restrictions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["client_id", "mandate_version"],
            ["client_mandates.client_id", "client_mandates.mandate_version"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("client_id", "mandate_version", "restriction_type", "target_value"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[str] = mapped_column(String(16), nullable=False)
    mandate_version: Mapped[int] = mapped_column(Integer, nullable=False)
    restriction_type: Mapped[str] = mapped_column(String(24), nullable=False)
    target_value: Mapped[str] = mapped_column(String(64), nullable=False)


# ---------------------------------------------------------------------------
# Domain 2: Instruments
# ---------------------------------------------------------------------------


class IssuerRow(Base):
    __tablename__ = "issuers"

    issuer_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    issuer_name: Mapped[str] = mapped_column(String(128), nullable=False)
    sector: Mapped[str] = mapped_column(String(32), nullable=False)
    is_sovereign: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_diversified_fund: Mapped[bool] = mapped_column(Boolean, nullable=False)


class InstrumentRow(Base):
    __tablename__ = "instruments"

    instrument_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    asset_class: Mapped[str] = mapped_column(String(24), nullable=False)
    issuer_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("issuers.issuer_id", ondelete="RESTRICT"), nullable=False
    )
    sector: Mapped[str] = mapped_column(String(32), nullable=False)
    is_diversified_fund: Mapped[bool] = mapped_column(Boolean, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    par_value: Mapped[float] = mapped_column(Float, nullable=False)
    initial_clean_price: Mapped[float] = mapped_column(Float, nullable=False)
    credit_rating: Mapped[str | None] = mapped_column(String(8), nullable=True)
    credit_tier: Mapped[int | None] = mapped_column(Integer, nullable=True)
    issue_session: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    maturity_session: Mapped[int | None] = mapped_column(Integer, nullable=True)
    initial_maturity_months: Mapped[float | None] = mapped_column(Float, nullable=True)
    coupon_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    coupon_frequency: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coupon_sessions: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    modified_duration: Mapped[float] = mapped_column(Float, nullable=False)
    convexity: Mapped[float] = mapped_column(Float, nullable=False)
    liquidity_tier: Mapped[str] = mapped_column(String(24), nullable=False)
    base_liquidity_haircut: Mapped[float] = mapped_column(Float, nullable=False)
    base_spread_bps: Mapped[float] = mapped_column(Float, nullable=False)
    transaction_fee_bps: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    equity_beta: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    min_lot_size: Mapped[float] = mapped_column(Float, nullable=False)
    is_tradable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    defaulted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class InstrumentRatingHistoryRow(Base):
    __tablename__ = "instrument_rating_history"
    __table_args__ = (UniqueConstraint("instrument_id", "sim_session"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("instruments.instrument_id", ondelete="CASCADE"), nullable=False
    )
    sim_session: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_rating: Mapped[str | None] = mapped_column(String(8), nullable=True)
    new_rating: Mapped[str] = mapped_column(String(8), nullable=False)
    previous_tier: Mapped[int | None] = mapped_column(Integer, nullable=True)
    new_tier: Mapped[int] = mapped_column(Integer, nullable=False)
    event_id: Mapped[str | None] = mapped_column(String(16), nullable=True)


# ---------------------------------------------------------------------------
# Domain 3: Market Data
# ---------------------------------------------------------------------------


class MarketSnapshotRow(Base):
    __tablename__ = "market_snapshots"

    snapshot_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    sim_session: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    sim_date: Mapped[str] = mapped_column(String(16), nullable=False)
    regime: Mapped[str] = mapped_column(String(32), nullable=False)
    split_tag: Mapped[str] = mapped_column(String(16), nullable=False)
    policy_rate_pct: Mapped[float] = mapped_column(Float, nullable=False)
    yield_2y_pct: Mapped[float] = mapped_column(Float, nullable=False)
    yield_10y_pct: Mapped[float] = mapped_column(Float, nullable=False)
    credit_spread_bbb_bps: Mapped[float] = mapped_column(Float, nullable=False)
    equity_index_level: Mapped[float] = mapped_column(Float, nullable=False)
    market_stress_index: Mapped[float] = mapped_column(Float, nullable=False)


class InstrumentPriceRow(Base):
    __tablename__ = "instrument_prices"
    __table_args__ = (Index("ix_instrument_prices_snapshot", "snapshot_id"),)

    sim_session: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("instruments.instrument_id", ondelete="CASCADE"), primary_key=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("market_snapshots.snapshot_id", ondelete="CASCADE"), nullable=False
    )
    clean_price: Mapped[float] = mapped_column(Float, nullable=False)
    accrued_interest: Mapped[float] = mapped_column(Float, nullable=False)
    dirty_price: Mapped[float] = mapped_column(Float, nullable=False)
    coupon_cash_paid: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    principal_or_recovery_paid: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    default_recovery_ref_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    daily_return: Mapped[float] = mapped_column(Float, nullable=False)
    yield_to_maturity: Mapped[float] = mapped_column(Float, nullable=False)
    credit_rating: Mapped[str | None] = mapped_column(String(8), nullable=True)
    credit_tier: Mapped[int | None] = mapped_column(Integer, nullable=True)
    credit_spread_bps: Mapped[float] = mapped_column(Float, nullable=False)
    modified_duration: Mapped[float] = mapped_column(Float, nullable=False)
    convexity: Mapped[float] = mapped_column(Float, nullable=False)
    effective_spread_bps: Mapped[float] = mapped_column(Float, nullable=False)
    liquidity_factor: Mapped[float] = mapped_column(Float, nullable=False)
    quote_as_of_session: Mapped[int] = mapped_column(Integer, nullable=False)
    quote_age_sessions: Mapped[int] = mapped_column(Integer, nullable=False)
    is_tradable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    defaulted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_stale: Mapped[bool] = mapped_column(Boolean, nullable=False)


class MarketEventRow(Base):
    __tablename__ = "market_events"

    event_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    sim_session: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_scope: Mapped[str] = mapped_column(String(24), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)


# ---------------------------------------------------------------------------
# Domain 4: Portfolios
# ---------------------------------------------------------------------------


class PortfolioRow(Base):
    __tablename__ = "portfolios"
    __table_args__ = (
        CheckConstraint("portfolio_version >= 1", name="portfolio_version_ge_1"),
        CheckConstraint("cash_balance >= 0.0", name="cash_balance_non_neg"),
        CheckConstraint("nav > 0.0", name="nav_pos"),
    )

    client_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("clients.client_id", ondelete="CASCADE"), primary_key=True
    )
    portfolio_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sim_session: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cash_balance: Mapped[float] = mapped_column(Float, nullable=False)
    accrued_interest_breakdown: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    nav: Mapped[float] = mapped_column(Float, nullable=False)
    peak_nav: Mapped[float] = mapped_column(Float, nullable=False)
    hhi: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    duration: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    liquidity_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    rolling_drawdown: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class HoldingRow(Base):
    __tablename__ = "holdings"
    __table_args__ = (
        CheckConstraint("quantity >= 0.0", name="quantity_non_neg"),
        CheckConstraint("instrument_id <> 'INS-CASH-01'", name="exclude_operating_cash_from_holdings"),
    )

    client_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("portfolios.client_id", ondelete="CASCADE"), primary_key=True
    )
    instrument_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("instruments.instrument_id", ondelete="RESTRICT"), primary_key=True
    )
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    cost_basis_dirty_price: Mapped[float] = mapped_column(Float, nullable=False)


class PortfolioDailySnapshotRow(Base):
    __tablename__ = "portfolio_daily_snapshots"

    simulation_run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("clients.client_id", ondelete="CASCADE"), primary_key=True
    )
    sim_session: Mapped[int] = mapped_column(Integer, primary_key=True)
    portfolio_version: Mapped[int] = mapped_column(Integer, nullable=False)
    cash_balance: Mapped[float] = mapped_column(Float, nullable=False)
    nav: Mapped[float] = mapped_column(Float, nullable=False)
    hhi: Mapped[float] = mapped_column(Float, nullable=False)
    duration: Mapped[float] = mapped_column(Float, nullable=False)
    liquidity_ratio: Mapped[float] = mapped_column(Float, nullable=False)
    rolling_drawdown: Mapped[float] = mapped_column(Float, nullable=False)
    asset_class_weights: Mapped[dict[str, float]] = mapped_column(JSON, nullable=False)


# ---------------------------------------------------------------------------
# Domain 5: PCAP Deliberation
# ---------------------------------------------------------------------------


class DeliberationRow(Base):
    __tablename__ = "deliberations"

    deliberation_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    simulation_run_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("clients.client_id", ondelete="CASCADE"), nullable=False
    )
    sim_session: Mapped[int] = mapped_column(Integer, nullable=False)
    mandate_version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("market_snapshots.snapshot_id", ondelete="RESTRICT"), nullable=False
    )
    deliberation_level: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ProposalRow(Base):
    __tablename__ = "proposals"
    __table_args__ = (UniqueConstraint("deliberation_id", "version"),)

    proposal_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    deliberation_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("deliberations.deliberation_id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    client_id: Mapped[str] = mapped_column(String(16), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    instrument_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_price: Mapped[float] = mapped_column(Float, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ChallengeRow(Base):
    __tablename__ = "challenges"

    challenge_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    deliberation_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("deliberations.deliberation_id", ondelete="CASCADE"), nullable=False
    )
    proposal_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("proposals.proposal_id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    recommended_action: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ChallengeResponseRow(Base):
    __tablename__ = "challenge_responses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    deliberation_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("deliberations.deliberation_id", ondelete="CASCADE"), nullable=False
    )
    challenge_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("challenges.challenge_id", ondelete="CASCADE"), nullable=False
    )
    response_type: Mapped[str] = mapped_column(String(24), nullable=False)
    unresolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class EvidenceRecordRow(Base):
    __tablename__ = "evidence_records"

    evidence_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deliberation_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("deliberations.deliberation_id", ondelete="CASCADE"), primary_key=True
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    freshness_age_sessions: Mapped[int] = mapped_column(Integer, nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(128), nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ClaimAssessmentRow(Base):
    __tablename__ = "claim_assessments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    deliberation_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("deliberations.deliberation_id", ondelete="CASCADE"), nullable=False
    )
    claim_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_agent: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    accepted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    score_breakdown: Mapped[dict[str, float]] = mapped_column(JSON, nullable=False)


class AdjudicationRow(Base):
    __tablename__ = "adjudications"

    deliberation_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("deliberations.deliberation_id", ondelete="CASCADE"), primary_key=True
    )
    proposal_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("proposals.proposal_id", ondelete="RESTRICT"), nullable=False
    )
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    selected_proposal_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    requires_governance_review: Mapped[bool] = mapped_column(Boolean, nullable=False)
    decision_rationale: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


# ---------------------------------------------------------------------------
# Domain 6: Governance & Proof-Carrying Trades
# ---------------------------------------------------------------------------


class PolicyRow(Base):
    __tablename__ = "policies"

    policy_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    policy_version: Mapped[str] = mapped_column(String(16), primary_key=True)
    policy_name: Mapped[str] = mapped_column(String(128), nullable=False)
    day0_applicable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ProofCarryingTradeRow(Base):
    __tablename__ = "proof_carrying_trades"
    __table_args__ = (
        CheckConstraint(
            "(suitability_verification_mode = 'ANALYST_LEVEL_2' AND suitability_report_id IS NOT NULL) OR "
            "(suitability_verification_mode = 'COUNTERFACTUAL_BASELINE' AND suitability_report_id IS NULL)",
            name="suitability_mode_consistency",
        ),
    )

    pct_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    trade_id: Mapped[UUID] = mapped_column(Uuid, unique=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    client_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("clients.client_id", ondelete="CASCADE"), nullable=False
    )
    mandate_version: Mapped[int] = mapped_column(Integer, nullable=False)
    portfolio_version: Mapped[int] = mapped_column(Integer, nullable=False)
    market_snapshot_id: Mapped[str] = mapped_column(String(16), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(16), nullable=False)
    deliberation_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("deliberations.deliberation_id", ondelete="RESTRICT"), nullable=False
    )
    suitability_verification_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    suitability_report_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    compliance_status: Mapped[str] = mapped_column(String(24), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ComplianceCheckRow(Base):
    __tablename__ = "compliance_checks"

    check_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    pct_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("proof_carrying_trades.pct_id", ondelete="CASCADE"), nullable=False
    )
    trade_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    client_id: Mapped[str] = mapped_column(String(16), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(16), nullable=False)
    compliance_status: Mapped[str] = mapped_column(String(24), nullable=False)
    digest_valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    policy_check_results: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    checked_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class AuthorizationRow(Base):
    __tablename__ = "authorizations"

    token_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    pct_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("proof_carrying_trades.pct_id", ondelete="RESTRICT"), nullable=False
    )
    trade_id: Mapped[UUID] = mapped_column(Uuid, unique=True, nullable=False)
    client_id: Mapped[str] = mapped_column(String(16), nullable=False)
    portfolio_version: Mapped[int] = mapped_column(Integer, nullable=False)
    mandate_version: Mapped[int] = mapped_column(Integer, nullable=False)
    market_snapshot_id: Mapped[str] = mapped_column(String(16), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    hmac_signature: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at_session: Mapped[int] = mapped_column(Integer, nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# Domain 7: Execution & Events
# ---------------------------------------------------------------------------


class OrderRow(Base):
    __tablename__ = "orders"

    order_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    trade_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    pct_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("proof_carrying_trades.pct_id", ondelete="RESTRICT"), nullable=False
    )
    client_id: Mapped[str] = mapped_column(String(16), nullable=False)
    sim_session: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    instrument_id: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    authorization_token_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("authorizations.token_id", ondelete="RESTRICT"), nullable=False
    )


class ExecutionRow(Base):
    __tablename__ = "executions"
    __table_args__ = (UniqueConstraint("client_id", "idempotency_key"),)

    execution_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("orders.order_id", ondelete="RESTRICT"), nullable=False)
    trade_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    client_id: Mapped[str] = mapped_column(String(16), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    sim_session: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    instrument_id: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    fill_price: Mapped[float] = mapped_column(Float, nullable=False)
    fee: Mapped[float] = mapped_column(Float, nullable=False)
    slippage_cost: Mapped[float] = mapped_column(Float, nullable=False)
    cash_before: Mapped[float] = mapped_column(Float, nullable=False)
    cash_after: Mapped[float] = mapped_column(Float, nullable=False)
    realized_pnl: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    portfolio_version_before: Mapped[int] = mapped_column(Integer, nullable=False)
    portfolio_version_after: Mapped[int] = mapped_column(Integer, nullable=False)
    executed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class OutboxEventRow(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("simulation_run_id", "client_id", "client_event_seq"),
        Index("ix_outbox_events_unpublished", "published_at"),
    )

    event_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    simulation_run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(16), nullable=False)
    client_event_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    causation_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    topic: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ProcessedEventRow(Base):
    __tablename__ = "processed_events"
    __table_args__ = (UniqueConstraint("consumer_group", "event_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    consumer_group: Mapped[str] = mapped_column(String(64), nullable=False)
    event_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    client_id: Mapped[str] = mapped_column(String(16), nullable=False)
    client_event_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    processed_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


# ---------------------------------------------------------------------------
# Domain 8: Simulation & Evaluation
# ---------------------------------------------------------------------------


class SimulationRunRow(Base):
    __tablename__ = "simulation_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    event_bus_backend: Mapped[str] = mapped_column(String(16), nullable=False)
    execution_duration_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    summary_metrics: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    started_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class EvaluationReportRow(Base):
    __tablename__ = "evaluation_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("simulation_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    track_name: Mapped[str] = mapped_column(String(32), nullable=False)
    split_tag: Mapped[str] = mapped_column(String(64), nullable=False)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class AblationResultRow(Base):
    __tablename__ = "ablation_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("simulation_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    variant_name: Mapped[str] = mapped_column(String(64), nullable=False)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ScenarioResultRow(Base):
    __tablename__ = "scenario_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("simulation_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    scenario_id: Mapped[str] = mapped_column(String(16), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    observed_pcap_outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    observed_verdict: Mapped[str] = mapped_column(String(24), nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


# ---------------------------------------------------------------------------
# Domain 9: Append-Only Hash-Chained Audit Ledger
# ---------------------------------------------------------------------------


class AuditLedgerRow(Base):
    __tablename__ = "audit_ledger"

    sequence_no: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[UUID] = mapped_column(Uuid, unique=True, nullable=False)
    simulation_run_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    sim_session: Mapped[int] = mapped_column(Integer, nullable=False)
    sim_date: Mapped[str] = mapped_column(String(16), nullable=False)
    client_id: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    event_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    record_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
