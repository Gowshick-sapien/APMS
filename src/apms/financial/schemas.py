"""Canonical Pydantic v2 domain schemas for financial instruments, clients, markets, and trades."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

AssetClass = Literal[
    "CASH",
    "MONEY_MARKET",
    "GOV_BOND",
    "CORP_BOND",
    "BOND_ETF",
    "EQUITY_ETF",
]

ASSET_CLASSES: tuple[str, ...] = (
    "CASH",
    "MONEY_MARKET",
    "GOV_BOND",
    "CORP_BOND",
    "BOND_ETF",
    "EQUITY_ETF",
)

Sector = Literal[
    "SOVEREIGN",
    "CASH_EQUIVALENT",
    "FINANCE",
    "ENERGY",
    "TECH",
    "INFRASTRUCTURE",
    "HEALTHCARE",
    "DIVERSIFIED_ETF",
]

CreditRating = Literal["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
LiquidityTier = Literal["TIER_1_HIGH", "TIER_2_MODERATE", "TIER_3_LOW"]
ClientSegment = Literal[
    "CAPITAL_PRESERVATION",
    "INCOME_GENERATION",
    "BALANCED_GROWTH",
    "LONG_TERM_GROWTH",
    "LIQUIDITY_FOCUSED",
]
RiskProfile = Literal["CONSERVATIVE", "MODERATE", "AGGRESSIVE"]
PrimaryObjective = Literal["PRESERVATION", "INCOME", "BALANCED", "GROWTH", "LIQUIDITY"]
RegimeType = Literal[
    "NORMAL",
    "BULLISH",
    "HIGH_INFLATION_RATE_HIKE",
    "CREDIT_LIQUIDITY_STRESS",
    "RECOVERY",
]
SplitTag = Literal["BASELINE", "DEV", "VAL", "EVAL"]
EventType = Literal[
    "RATE_HIKE",
    "CREDIT_DOWNGRADE",
    "CREDIT_UPGRADE",
    "ISSUER_DEFAULT",
    "TRADING_SUSPENSION",
    "SUSPENSION_LIFTED",
    "SECTOR_SHOCK",
    "STALE_QUOTE_ANOMALY",
    "STALE_QUOTE_CLEARED",
    "BOND_MATURITY",
    "MANDATE_UPDATE",
]
EventScope = Literal["MACRO", "SECTOR", "ISSUER", "INSTRUMENT", "CLIENT"]
SeverityLevel = Literal["INFO", "MODERATE", "HIGH", "CRITICAL"]

CREDIT_RATING_TO_TIER: dict[str, int] = {
    "AAA": 1,
    "AA": 2,
    "A": 3,
    "BBB": 4,
    "BB": 5,
    "B": 6,
    "CCC": 7,
    "CC": 8,
    "C": 9,
    "D": 10,
}

OPERATING_CASH_INSTRUMENT_ID = "INS-CASH-01"
OVERNIGHT_SWEEP_INSTRUMENT_ID = "INS-CASH-02"


class Issuer(BaseModel):
    """Master issuer record referenced by financial instruments."""

    model_config = ConfigDict(frozen=True)

    issuer_id: str = Field(pattern=r"^ISS-[A-Z0-9-]+$")
    issuer_name: str = Field(min_length=1)
    sector: Sector
    is_sovereign: bool
    is_diversified_fund: bool


class Instrument(BaseModel):
    """Authoritative tradable or cash-equivalent financial instrument descriptor."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    instrument_id: str = Field(pattern=r"^INS-[A-Z]+-[0-9]{2}$")
    name: str = Field(min_length=1, default="Unnamed Instrument")
    asset_class: AssetClass
    issuer_id: str = Field(
        validation_alias=AliasChoices("issuer_id", "issuer"),
        min_length=1,
    )
    sector: Sector
    is_diversified_fund: bool = False
    currency: str = "INR"
    par_value: float = Field(default=1000.0, gt=0.0)
    credit_rating: CreditRating | None = None
    credit_tier: int | None = Field(default=None, ge=1, le=10)
    maturity_session: int | None = Field(default=None, gt=0)
    maturity_months_remaining: float | None = Field(default=None, gt=0.0)
    coupon_rate: float = Field(default=0.0, ge=0.0, le=0.25)
    coupon_frequency: Literal[0, 2, 4] = 0
    coupon_sessions: list[int] = Field(default_factory=list)
    modified_duration: float = Field(default=0.0, ge=0.0)
    convexity: float = Field(default=0.0, ge=0.0)
    liquidity_tier: LiquidityTier
    base_liquidity_haircut: float = Field(ge=0.0, le=1.0)
    base_spread_bps: float = Field(ge=0.0)
    transaction_fee_bps: float = Field(default=0.0, ge=0.0)
    equity_beta: float = Field(default=0.0, ge=0.0)
    min_lot_size: float = Field(default=1.0, gt=0.0)
    is_tradable: bool = True
    defaulted: bool = False

    @property
    def issuer(self) -> str:
        """Backward-compatible alias matching Specification Section 3.5."""
        return self.issuer_id

    @model_validator(mode="after")
    def validate_conditional_fields(self) -> Instrument:
        if self.asset_class == "EQUITY_ETF":
            if self.credit_rating is not None or self.credit_tier is not None:
                raise ValueError("EQUITY_ETF instruments must have null credit_rating and credit_tier.")
        else:
            if self.credit_rating is None or self.credit_tier is None:
                raise ValueError(f"{self.asset_class} instruments require non-null credit_rating and credit_tier.")
            expected_tier = CREDIT_RATING_TO_TIER[self.credit_rating]
            if self.credit_tier != expected_tier:
                raise ValueError(
                    f"credit_rating {self.credit_rating} requires credit_tier {expected_tier}, got {self.credit_tier}."
                )

        if self.asset_class in {"CASH", "BOND_ETF", "EQUITY_ETF"}:
            if self.maturity_session is not None or self.maturity_months_remaining is not None:
                raise ValueError(f"{self.asset_class} is perpetual and must not carry maturity fields.")

        if self.coupon_sessions != sorted(self.coupon_sessions):
            raise ValueError("coupon_sessions must be sorted in strictly ascending order.")
        if self.coupon_frequency == 0 and len(self.coupon_sessions) > 0:
            raise ValueError("Instruments with coupon_frequency == 0 cannot specify coupon_sessions.")
        if self.maturity_session is not None and any(s > self.maturity_session for s in self.coupon_sessions):
            raise ValueError("coupon_sessions cannot exceed instrument maturity_session.")
        return self


class ClientProfile(BaseModel):
    """Static synthetic client account identity record."""

    model_config = ConfigDict(frozen=True)

    client_id: str = Field(pattern=r"^CLT-[0-9]{3}$")
    client_label: str = Field(min_length=1)
    segment: ClientSegment
    initial_capital: float = Field(ge=1_000_000.0, le=50_000_000.0)
    edge_profile_tags: list[str] = Field(default_factory=list)


class ClientMandate(BaseModel):
    """Versioned client investment policy constraints and risk bounds."""

    model_config = ConfigDict(frozen=True)

    client_id: str = Field(pattern=r"^CLT-[0-9]{3}$")
    mandate_version: int = Field(ge=1)
    effective_from_session: int = Field(ge=0)
    segment: ClientSegment
    risk_profile: RiskProfile
    primary_objective: PrimaryObjective = "BALANCED"
    investment_horizon_months: int = Field(gt=0)
    target_weights: dict[AssetClass, float]
    drift_tolerance: float = Field(gt=0.0, le=0.20)
    max_equity_exposure: float = Field(ge=0.0, le=1.0)
    max_credit_exposure: float = Field(ge=0.0, le=1.0)
    max_issuer_exposure: float = Field(gt=0.0, le=1.0)
    max_sector_exposure: float = Field(gt=0.0, le=1.0)
    min_liquidity_ratio: float = Field(ge=0.0, le=1.0)
    max_credit_tier: int = Field(ge=1, le=10)
    max_duration: float = Field(gt=0.0)
    max_drawdown_tolerance: float = Field(gt=0.0, le=1.0)
    max_stress_loss_tolerance: float = Field(gt=0.0, le=1.0)
    risk_aversion_lambda: float = Field(default=3.0, gt=0.0)
    rebalance_cadence_sessions: int = Field(default=20, gt=0)
    restricted_instruments: list[str] = Field(default_factory=list)
    restricted_classes: list[AssetClass] = Field(default_factory=list)
    restricted_sectors: list[Sector] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_mandate_invariants(self) -> ClientMandate:
        if any(weight < 0.0 for weight in self.target_weights.values()):
            raise ValueError("target_weights cannot contain negative weights.")
        total_weight = sum(self.target_weights.values())
        if abs(total_weight - 1.0) > 1e-6:
            raise ValueError(f"target_weights must sum to 1.0 ± 1e-6, got {total_weight:.8f}.")
        eq_target = self.target_weights.get("EQUITY_ETF", 0.0)
        if eq_target > self.max_equity_exposure + 1e-6:
            raise ValueError(
                f"target equity weight {eq_target} exceeds max_equity_exposure {self.max_equity_exposure}."
            )
        cred_target = self.target_weights.get("CORP_BOND", 0.0)
        if cred_target > self.max_credit_exposure + 1e-6:
            raise ValueError(
                f"target CORP_BOND weight {cred_target} exceeds max_credit_exposure {self.max_credit_exposure}."
            )
        if "EQUITY_ETF" in self.restricted_classes and self.max_equity_exposure > 0.0:
            raise ValueError("Restricted EQUITY_ETF class requires max_equity_exposure == 0.0.")
        return self


class MandateContext(BaseModel):
    """Actionable session-resolved constraint context emitted by Client Intelligence Agent."""

    model_config = ConfigDict(frozen=True)

    client_id: str
    mandate_version: int
    sim_session: int
    remaining_horizon_months: float = Field(gt=0.0)
    effective_max_duration: float = Field(gt=0.0)
    prioritized_objectives: list[str]
    mandate: ClientMandate


class HoldingPosition(BaseModel):
    """Detailed lot and cost-basis entry for a held instrument."""

    model_config = ConfigDict(frozen=True)

    instrument_id: str
    quantity: float = Field(ge=0.0)
    cost_basis_dirty_price: float = Field(gt=0.0)

    @model_validator(mode="after")
    def reject_operating_cash_in_holdings(self) -> HoldingPosition:
        if self.instrument_id == OPERATING_CASH_INSTRUMENT_ID:
            raise ValueError(
                f"{OPERATING_CASH_INSTRUMENT_ID} resides strictly in cash_balance and cannot enter holdings."
            )
        return self


class PortfolioState(BaseModel):
    """Point-in-time client portfolio ledger state with cash/sweep conservation guards."""

    model_config = ConfigDict(frozen=True)

    client_id: str
    portfolio_version: int = Field(ge=1)
    sim_session: int = Field(ge=0)
    cash_balance: float = Field(ge=0.0)  # Operating cash ledger (INS-CASH-01)
    accrued_interest_breakdown: float = Field(ge=0.0)  # Informational; embedded in dirty prices
    holdings: dict[str, float] = Field(default_factory=dict)  # May include INS-CASH-02 sweep
    cost_basis: dict[str, float] = Field(default_factory=dict)
    nav: float = Field(gt=0.0)
    peak_nav: float = Field(gt=0.0)

    @model_validator(mode="after")
    def validate_portfolio_state(self) -> PortfolioState:
        if OPERATING_CASH_INSTRUMENT_ID in self.holdings:
            raise ValueError(
                f"{OPERATING_CASH_INSTRUMENT_ID} must be represented solely in cash_balance to prevent double-counting."
            )
        for inst_id, qty in self.holdings.items():
            if qty < 0.0:
                raise ValueError(f"Short positions prohibited: {inst_id} quantity={qty} < 0.")
        if self.peak_nav + 1e-6 < self.nav:
            raise ValueError(f"peak_nav ({self.peak_nav}) cannot be less than current nav ({self.nav}).")
        return self


class MarketSnapshot(BaseModel):
    """Session-level sovereign yield curve, stress index, and macro regime record."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str = Field(pattern=r"^MKT-[0-9]{3}$")
    sim_session: int = Field(ge=0, le=500)
    sim_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    regime: RegimeType
    split_tag: SplitTag
    policy_rate_pct: float = Field(gt=0.0)
    yield_2y_pct: float = Field(gt=0.0)
    yield_10y_pct: float = Field(gt=0.0)
    credit_spread_bbb_bps: float = Field(ge=0.0)
    equity_index_level: float = Field(gt=0.0)
    market_stress_index: float = Field(ge=0.0, le=1.0)


class InstrumentQuote(BaseModel):
    """Per-session instrument pricing, cash-flow distribution, credit, and liquidity quote."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str = Field(pattern=r"^MKT-[0-9]{3}$")
    sim_session: int = Field(ge=0, le=500)
    instrument_id: str = Field(pattern=r"^INS-[A-Z]+-[0-9]{2}$")
    clean_price: float = Field(ge=0.0)
    accrued_interest: float = Field(ge=0.0)
    dirty_price: float = Field(ge=0.0)
    coupon_cash_paid: float = Field(default=0.0, ge=0.0)
    principal_or_recovery_paid: float = Field(default=0.0, ge=0.0)
    default_recovery_ref_price: float | None = Field(default=None, ge=0.0)
    daily_return: float
    yield_to_maturity: float = Field(ge=0.0)
    credit_rating: CreditRating | None = None
    credit_tier: int | None = Field(default=None, ge=1, le=10)
    credit_spread_bps: float = Field(ge=0.0)
    modified_duration: float = Field(ge=0.0)
    convexity: float = Field(ge=0.0)
    effective_spread_bps: float = Field(ge=0.0)
    liquidity_factor: float = Field(ge=0.0, le=1.0)
    quote_as_of_session: int = Field(ge=0)
    quote_age_sessions: int = Field(ge=0)
    is_tradable: bool
    defaulted: bool
    is_stale: bool

    @model_validator(mode="after")
    def validate_quote_invariants(self) -> InstrumentQuote:
        if abs(self.dirty_price - (self.clean_price + self.accrued_interest)) > 1e-6:
            raise ValueError(
                f"dirty_price ({self.dirty_price}) must equal clean_price + accrued_interest "
                f"({self.clean_price + self.accrued_interest})."
            )
        if self.quote_as_of_session > self.sim_session:
            raise ValueError("quote_as_of_session cannot exceed sim_session.")
        if self.quote_age_sessions != self.sim_session - self.quote_as_of_session:
            raise ValueError("quote_age_sessions must equal sim_session - quote_as_of_session.")
        if self.is_stale != (self.quote_age_sessions > 0):
            raise ValueError("is_stale must hold iff quote_age_sessions > 0.")
        if self.defaulted:
            if self.default_recovery_ref_price is None:
                raise ValueError("defaulted quote must set default_recovery_ref_price.")
            if self.is_tradable or self.liquidity_factor != 0.0:
                raise ValueError("defaulted instrument must have is_tradable=False and liquidity_factor=0.0.")
        else:
            if self.default_recovery_ref_price is not None:
                raise ValueError("non-defaulted quote must have default_recovery_ref_price=None.")
        return self


class MarketEvent(BaseModel):
    """Pre-registered discrete cascading market or mandate event."""

    model_config = ConfigDict(frozen=True)

    event_id: str = Field(pattern=r"^EVT-[0-9]{3}$")
    sim_session: int = Field(ge=1, le=500)
    event_type: EventType
    target_scope: EventScope
    target_id: str = Field(min_length=1)
    parameters: dict[str, Any]
    severity: SeverityLevel


class Order(BaseModel):
    """Authorized trade order dispatched to ExecutionSimulator."""

    model_config = ConfigDict(frozen=True)

    order_id: UUID
    trade_id: UUID
    pct_id: UUID
    client_id: str
    sim_session: int = Field(ge=0)
    action: Literal["BUY", "SELL"]
    instrument_id: str
    quantity: float = Field(gt=0.0)
    ref_dirty_price: float = Field(gt=0.0)
    idempotency_key: str = Field(min_length=16)
    authorization_token: str = Field(min_length=16)


class Execution(BaseModel):
    """Atomic execution settlement record with signed realized PnL convention."""

    model_config = ConfigDict(frozen=True)

    execution_id: UUID
    order_id: UUID
    trade_id: UUID
    client_id: str
    idempotency_key: str = Field(min_length=16)
    sim_session: int = Field(ge=0)
    action: Literal["BUY", "SELL", "MATURITY", "DEFAULT_RECOVERY"]
    instrument_id: str
    quantity: float = Field(gt=0.0)
    ref_dirty_price: float = Field(ge=0.0)
    effective_spread_bps: float = Field(ge=0.0)
    fill_price: float = Field(gt=0.0)
    fee: float = Field(ge=0.0)
    slippage_cost: float = Field(ge=0.0)
    cash_before: float = Field(ge=0.0)
    cash_after: float = Field(ge=0.0)
    realized_pnl: float = 0.0  # Q_settled * (net_settlement_price_per_unit - cost_basis_dirty_price)
    portfolio_version_before: int = Field(ge=1)
    portfolio_version_after: int = Field(ge=2)
    executed_utc: datetime
