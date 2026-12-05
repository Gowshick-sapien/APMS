"""Strictly typed Pydantic v2 REST and SSE schemas for APMS Gateway (D3.5)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """System health, DB connectivity, and runtime configuration telemetry."""

    status: Literal["ok", "degraded"]
    db_connected: bool
    event_bus_backend: Literal["memory", "kafka"]
    policy_version: str
    data_schema_version: str
    clients_count: int
    latest_run_id: str | None = None
    frontend_dist_available: bool = False


class StartRunRequest(BaseModel):
    """Permitted control-plane payload to trigger an autonomous dataset simulation run."""

    run_id: str | None = Field(default=None, min_length=3, max_length=64)
    num_sessions: int = Field(default=50, ge=1, le=500)
    reset: bool = False
    backend: Literal["memory", "kafka"] | None = None
    execute_sync: bool = True
    evaluate_after: bool = True


class RunTelemetryResponse(BaseModel):
    """Run status, execution telemetry, and zero-breach safety counters."""

    run_id: str
    status: str
    seed: int
    event_bus_backend: str
    execution_duration_sec: float
    sessions_executed: int
    latest_sim_session: int
    latest_regime: str
    total_aum: float
    total_executed_trades: int
    total_rejected_or_deferred: int
    deliberations_count: int
    compliance_breaches: int
    unsuitable_trades: int
    authorization_bypasses: int
    max_nav_conservation_error: float
    audit_chain_valid: bool
    summary_metrics: dict[str, Any] = Field(default_factory=dict)


class ClientSummaryItem(BaseModel):
    """Tabular portfolio account summary for 50-client monitor views."""

    client_id: str
    client_label: str
    segment: str
    risk_profile: str
    initial_capital: float
    current_nav: float
    cash_balance: float
    liquidity_ratio: float
    duration: float
    hhi: float
    rolling_drawdown: float
    portfolio_version: int
    mandate_version: int


class ClientListResponse(BaseModel):
    """Paginated & filterable client account listing."""

    total: int
    limit: int
    offset: int
    items: list[ClientSummaryItem] = Field(default_factory=list)


class HoldingPositionItem(BaseModel):
    """Enriched per-instrument position held in a client's portfolio."""

    instrument_id: str
    name: str
    asset_class: str
    issuer_id: str
    sector: str
    credit_rating: str | None = None
    liquidity_tier: str
    quantity: float
    cost_basis_dirty_price: float
    latest_dirty_price: float
    market_value: float
    weight: float


class ClientPortfolioDetailResponse(BaseModel):
    """Complete client profile, mandate constraints, target-vs-actual weights, and holdings."""

    client_id: str
    client_label: str
    segment: str
    risk_profile: str
    primary_objective: str
    mandate_version: int
    portfolio_version: int
    sim_session: int
    cash_balance: float
    nav: float
    peak_nav: float
    hhi: float
    duration: float
    liquidity_ratio: float
    rolling_drawdown: float
    drift_tolerance: float
    target_weights: dict[str, float] = Field(default_factory=dict)
    actual_weights: dict[str, float] = Field(default_factory=dict)
    mandate_bounds: dict[str, Any] = Field(default_factory=dict)
    holdings: list[HoldingPositionItem] = Field(default_factory=list)


class ClientHistoryPoint(BaseModel):
    """One chronological session snapshot along a client's historical trajectory."""

    sim_session: int
    sim_date: str | None = None
    regime: str | None = None
    nav: float
    cash_balance: float
    duration: float
    liquidity_ratio: float
    rolling_drawdown: float
    asset_class_weights: dict[str, float] = Field(default_factory=dict)


class ClientExecutionMarker(BaseModel):
    """Executed trade or corporate action along a client's timeline."""

    execution_id: str
    sim_session: int
    action: str
    instrument_id: str
    quantity: float
    fill_price: float
    fee: float
    slippage_cost: float
    realized_pnl: float


class ClientHistoryResponse(BaseModel):
    """Chronological client portfolio series and trade execution markers."""

    client_id: str
    run_id: str | None = None
    initial_capital: float
    points: list[ClientHistoryPoint] = Field(default_factory=list)
    executions: list[ClientExecutionMarker] = Field(default_factory=list)


class DeliberationSummaryItem(BaseModel):
    """Summary entry for filterable PCAP deliberation trace lists."""

    deliberation_id: str
    simulation_run_id: str
    client_id: str
    sim_session: int
    deliberation_level: int
    outcome: str
    trigger_codes: list[str] = Field(default_factory=list)
    proposal_count: int
    challenge_count: int
    decision_rationale: str | None = None
    created_utc: datetime


class DeliberationListResponse(BaseModel):
    """Paginated PCAP deliberation summaries."""

    total: int
    limit: int
    offset: int
    items: list[DeliberationSummaryItem] = Field(default_factory=list)


class DeliberationDetailResponse(BaseModel):
    """Complete stage-by-stage PCAP deliberation trace."""

    deliberation_id: str
    simulation_run_id: str
    client_id: str
    sim_session: int
    mandate_version: int
    snapshot_id: str
    deliberation_level: int
    outcome: str
    trigger_codes: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)
    challenges: list[dict[str, Any]] = Field(default_factory=list)
    responses: list[dict[str, Any]] = Field(default_factory=list)
    evidence_records: list[dict[str, Any]] = Field(default_factory=list)
    claim_assessments: list[dict[str, Any]] = Field(default_factory=list)
    suitability_report: dict[str, Any] | None = None
    counterfactual_v1: dict[str, Any] | None = None
    counterfactual_v2: dict[str, Any] | None = None
    adjudication: dict[str, Any] | None = None


class GovernanceTradeItem(BaseModel):
    """ProofCarryingTrade + ComplianceCheck POL matrix + execution linkage."""

    pct_id: str
    trade_id: str
    deliberation_id: str
    client_id: str
    mandate_version: int
    portfolio_version: int
    market_snapshot_id: str
    policy_version: str
    action: str
    instrument_id: str
    quantity: float
    expected_execution_price: float
    suitability_verification_mode: str
    payload_sha256: str
    compliance_status: str
    digest_valid: bool | None = None
    reason_codes: list[str] = Field(default_factory=list)
    policy_check_results: list[dict[str, Any]] = Field(default_factory=list)
    executed: bool = False
    execution_id: str | None = None
    fill_price: float | None = None


class GovernanceTradesResponse(BaseModel):
    """Paginated Proof-Carrying Trade & compliance ledger listing."""

    total: int
    limit: int
    offset: int
    items: list[GovernanceTradeItem] = Field(default_factory=list)


class AuditRecordItem(BaseModel):
    """Tamper-evident hash-chained AuditLedger entry."""

    sequence_no: int
    event_id: str
    simulation_run_id: str
    sim_session: int
    sim_date: str
    client_id: str | None = None
    actor: str
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    prev_hash: str
    record_hash: str


class ClientAuditTrailResponse(BaseModel):
    """Audit trail alongside live cryptographic hash-chain integrity verification."""

    client_id: str
    run_id: str | None = None
    audit_chain_valid: bool
    records_count: int
    items: list[AuditRecordItem] = Field(default_factory=list)


class EvaluationSummaryResponse(BaseModel):
    """Combined Track 1/2/3 evaluation summary + comparative Config A/B/C metrics."""

    run_id: str | None = None
    reports: list[dict[str, Any]] = Field(default_factory=list)
    benchmark: dict[str, Any] | None = None


class ScenarioResultsResponse(BaseModel):
    """24-case Scenario Oracle scorecard and per-case outcomes."""

    run_id: str | None = None
    total_scenarios: int
    passed_count: int
    failed_count: int
    pass_rate_pct: float
    outcomes: list[dict[str, Any]] = Field(default_factory=list)


class AblationResultsResponse(BaseModel):
    """Five-variant controlled ablation summary and deltas vs Config C."""

    run_id: str | None = None
    variants_count: int
    baseline_config_c: dict[str, Any] | None = None
    ablations: list[dict[str, Any]] = Field(default_factory=list)
