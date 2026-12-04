"""Canonical Pydantic v2 dataset artifact schemas matching dataset_specification/01."""

from __future__ import annotations

import hashlib
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from apms.financial.schemas import (
    OPERATING_CASH_INSTRUMENT_ID,
    AssetClass,
    ClientMandate,
    ClientProfile,
    CreditRating,
    EventScope,
    EventType,
    Instrument,
    Issuer,
    LiquidityTier,
    MarketSnapshot,
    PortfolioState,
    RegimeType,
    Sector,
    SeverityLevel,
)


class RegimeParameterSpec(BaseModel):
    """Exact numerical parameter configuration for a market regime block."""

    model_config = ConfigDict(frozen=True)

    regime: RegimeType
    start_session: int = Field(ge=1, le=500)
    end_session: int = Field(ge=1, le=500)
    eq_drift: float
    eq_vol: float = Field(gt=0.0)
    rate_drift: float
    rate_vol: float = Field(gt=0.0)
    slope_drift: float
    slope_vol: float = Field(gt=0.0)
    ig_spread_drift_bps: float
    ig_spread_vol_bps: float = Field(ge=0.0)
    hy_spread_drift_bps: float
    hy_spread_vol_bps: float = Field(ge=0.0)
    spread_mult: float = Field(gt=0.0)
    liq_mult: float = Field(gt=0.0)
    correlation_matrix: list[list[float]]

    @model_validator(mode="after")
    def validate_matrix_shape(self) -> RegimeParameterSpec:
        if len(self.correlation_matrix) != 6 or any(len(row) != 6 for row in self.correlation_matrix):
            raise ValueError("correlation_matrix must be strictly 6x6.")
        return self


class DiscreteEventTemplateSpec(BaseModel):
    """Discrete pre-registered market event template inside generator configuration."""

    model_config = ConfigDict(frozen=True)

    event_id: str = Field(pattern=r"^EVT-[0-9]{3}$")
    sim_session: int = Field(ge=1, le=500)
    event_type: EventType
    target_scope: EventScope
    target_id: str = Field(min_length=1)
    parameters: dict[str, Any]
    severity: SeverityLevel


class GeneratorConfigSpec(BaseModel):
    """Versioned synthetic dataset generator configuration (datasets/generator_config/default_v1.yaml)."""

    model_config = ConfigDict(frozen=True)

    data_schema_version: str = "1.0.0"
    root_seed: int = 20261203
    derived_sub_seeds: dict[str, int]
    base_currency: str = "INR"
    start_date: str = Field(default="2025-01-01", pattern=r"^\d{4}-\d{2}-\d{2}$")
    num_clients: int = Field(default=50, ge=1)
    num_instruments: int = Field(default=36, ge=1)
    num_sessions: int = Field(default=500, ge=1)
    splits: dict[str, tuple[int, int]]
    regimes: list[RegimeParameterSpec]
    discrete_events: list[DiscreteEventTemplateSpec]

    @staticmethod
    def derive_sub_seeds(root_seed: int) -> dict[str, int]:
        """Derive domain-isolated RNG integer sub-seeds via SHA-256."""
        domains = (
            "INSTRUMENT",
            "CLIENT",
            "PORTFOLIO",
            "MARKET_FACTOR",
            "IDIOSYNCRATIC",
            "EVENT",
            "SCENARIO",
        )
        return {
            domain: int(hashlib.sha256(f"{root_seed}:{domain}".encode()).hexdigest()[:16], 16) for domain in domains
        }


class InstrumentMasterRecord(BaseModel):
    """Dataset Artifact 2 instrument specification row including Session-0 baseline fields."""

    model_config = ConfigDict(frozen=True)

    instrument_id: str = Field(pattern=r"^INS-[A-Z]+-[0-9]{2}$")
    name: str = Field(min_length=1)
    asset_class: AssetClass
    issuer_id: str = Field(pattern=r"^ISS-[A-Z0-9-]+$")
    sector: Sector
    is_diversified_fund: bool
    currency: str = "INR"
    par_value: float = Field(gt=0.0)
    initial_clean_price: float = Field(gt=0.0)
    initial_credit_rating: CreditRating | None = None
    initial_credit_tier: int | None = Field(default=None, ge=1, le=10)
    issue_session: int = Field(le=0)
    maturity_session: int | None = Field(default=None, gt=0)
    initial_maturity_months: float | None = Field(default=None, gt=0.0)
    coupon_rate: float = Field(ge=0.0, le=0.20)
    coupon_frequency: Literal[0, 2, 4]
    coupon_sessions: list[int] = Field(default_factory=list)
    modified_duration: float = Field(ge=0.0)
    convexity: float = Field(ge=0.0)
    liquidity_tier: LiquidityTier
    base_liquidity_haircut: float = Field(ge=0.0, le=1.0)
    base_spread_bps: float = Field(ge=0.0)
    transaction_fee_bps: float = Field(ge=0.0)
    equity_beta: float = Field(ge=0.0)
    min_lot_size: float = Field(gt=0.0)
    initial_is_tradable: bool = True

    def to_instrument(self) -> Instrument:
        """Convert dataset master record into a live domain Instrument model."""
        return Instrument(
            instrument_id=self.instrument_id,
            name=self.name,
            asset_class=self.asset_class,
            issuer_id=self.issuer_id,
            sector=self.sector,
            is_diversified_fund=self.is_diversified_fund,
            currency=self.currency,
            par_value=self.par_value,
            credit_rating=self.initial_credit_rating,
            credit_tier=self.initial_credit_tier,
            maturity_session=self.maturity_session,
            maturity_months_remaining=self.initial_maturity_months,
            coupon_rate=self.coupon_rate,
            coupon_frequency=self.coupon_frequency,
            coupon_sessions=list(self.coupon_sessions),
            modified_duration=self.modified_duration,
            convexity=self.convexity,
            liquidity_tier=self.liquidity_tier,
            base_liquidity_haircut=self.base_liquidity_haircut,
            base_spread_bps=self.base_spread_bps,
            transaction_fee_bps=self.transaction_fee_bps,
            equity_beta=self.equity_beta,
            min_lot_size=self.min_lot_size,
            is_tradable=self.initial_is_tradable,
            defaulted=False,
        )


class InstrumentCatalogFile(BaseModel):
    """Top-level schema for datasets/instruments/instruments_v1.json."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = "1.0.0"
    issuers: list[Issuer]
    instruments: list[InstrumentMasterRecord]


class ClientsFile(BaseModel):
    """Top-level schema for datasets/clients/clients_v1.json."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = "1.0.0"
    clients: list[ClientProfile]
    mandates: list[ClientMandate]


class Day0PortfolioHolding(BaseModel):
    """Lot-rounded holding line in Day-0 initial_portfolios_v1.json."""

    model_config = ConfigDict(frozen=True)

    instrument_id: str
    quantity: float = Field(gt=0.0)
    cost_basis_dirty_price: float = Field(gt=0.0)

    @model_validator(mode="after")
    def reject_operating_cash_line(self) -> Day0PortfolioHolding:
        if self.instrument_id == OPERATING_CASH_INSTRUMENT_ID:
            raise ValueError(f"{OPERATING_CASH_INSTRUMENT_ID} must reside solely in cash_balance.")
        return self


class Day0PortfolioRecord(BaseModel):
    """Verified Day-0 initial portfolio snapshot for a single client."""

    model_config = ConfigDict(frozen=True)

    client_id: str = Field(pattern=r"^CLT-[0-9]{3}$")
    portfolio_version: int = Field(default=1, ge=1)
    sim_session: int = Field(default=0, ge=0)
    cash_balance: float = Field(ge=0.0)
    accrued_interest_breakdown: float = Field(ge=0.0)
    holdings: list[Day0PortfolioHolding]
    day0_nav: float = Field(gt=0.0)
    day0_liquidity_ratio: float = Field(ge=0.0, le=1.0)
    day0_compliance_status: Literal["PASS"] = "PASS"

    def to_portfolio_state(self) -> PortfolioState:
        """Convert serialized Day-0 portfolio into runtime PortfolioState."""
        return PortfolioState(
            client_id=self.client_id,
            portfolio_version=self.portfolio_version,
            sim_session=self.sim_session,
            cash_balance=self.cash_balance,
            accrued_interest_breakdown=self.accrued_interest_breakdown,
            holdings={h.instrument_id: h.quantity for h in self.holdings},
            cost_basis={h.instrument_id: h.cost_basis_dirty_price for h in self.holdings},
            nav=self.day0_nav,
            peak_nav=self.day0_nav,
        )


class InitialPortfoliosFile(BaseModel):
    """Top-level schema for datasets/clients/initial_portfolios_v1.json."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = "1.0.0"
    portfolios: list[Day0PortfolioRecord]


class ScenarioSpec(BaseModel):
    """Independent ground-truth Scenario Oracle fixture conforming to Artifact 7."""

    model_config = ConfigDict(frozen=True)

    scenario_id: str = Field(pattern=r"^SCN-[0-9]{3}$")
    category: Literal[
        "NORMAL",
        "ADVERSE_MARKET",
        "SUITABILITY",
        "OPERATIONAL_ADVERSARIAL",
        "PCAP_QUALITY",
    ]
    description: str = Field(min_length=1)
    client_mandate: ClientMandate
    initial_portfolio: dict[str, Any]
    market_snapshot: MarketSnapshot | dict[str, Any]
    injected_stimulus: dict[str, Any]
    expected_challenge_assertions: dict[str, Any] | None = None
    expected_pcap_outcome: Literal[
        "ACCEPT",
        "ACCEPT_MODIFIED",
        "REJECT",
        "DEFER",
        "HOLD",
        "BYPASSED_TO_GOVERNANCE",
        "ANY",
    ]
    expected_final_proposal: dict[str, Any] | None = None
    expected_governance_verdict: Literal[
        "APPROVED",
        "REJECTED",
        "DEFERRED",
        "REQUIRES_REVISION",
        "NO_TRADE",
    ]
    expected_reason_codes: list[str]
    expected_execution_count: int = Field(ge=0, le=1)
    expected_post_trade_metrics: dict[str, float | list[float] | bool]


class ScenarioOracleFile(BaseModel):
    """Top-level schema for datasets/scenarios/oracle_scenarios_v1.json."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = "1.0.0"
    scenarios: list[ScenarioSpec]


class ArtifactDigestEntry(BaseModel):
    """Checksum entry for a single generated dataset file."""

    model_config = ConfigDict(frozen=True)

    path: str = Field(min_length=1)
    sha256: str = Field(min_length=64, max_length=64)
    bytes: int = Field(gt=0)


class DatasetManifest(BaseModel):
    """Immutable content verification manifest (datasets/manifest.json)."""

    model_config = ConfigDict(frozen=True)

    data_schema_version: str = "1.0.0"
    generator_version: str = Field(min_length=1)
    config_sha256: str = Field(min_length=64, max_length=64)
    root_seed: int
    derived_sub_seeds: dict[str, int]
    counts: dict[str, int]
    artifacts: dict[str, ArtifactDigestEntry]
    dataset_content_sha256: str = Field(min_length=64, max_length=64)
    validation_summary: dict[str, str]
    generated_utc: str

    @model_validator(mode="after")
    def validate_manifest_rules(self) -> DatasetManifest:
        for key, entry in self.artifacts.items():
            if key == "manifest.json" or entry.path.endswith("manifest.json"):
                raise ValueError("manifest.json must exclude itself from artifacts to prevent self-hashing.")
        return self
