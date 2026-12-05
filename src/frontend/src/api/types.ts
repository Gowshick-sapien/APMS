export interface HealthResponse {
  status: "ok" | "degraded";
  db_connected: boolean;
  event_bus_backend: "memory" | "kafka";
  policy_version: string;
  data_schema_version: string;
  clients_count: number;
  latest_run_id: string | null;
  frontend_dist_available: boolean;
}

export interface StartRunRequest {
  run_id?: string | null;
  num_sessions: number;
  reset: boolean;
  backend?: "memory" | "kafka" | null;
  execute_sync: boolean;
  evaluate_after: boolean;
}

export interface RunTelemetryResponse {
  run_id: string;
  status: string;
  seed: number;
  event_bus_backend: string;
  execution_duration_sec: number;
  sessions_executed: number;
  latest_sim_session: number;
  latest_regime: string;
  total_aum: number;
  total_executed_trades: number;
  total_rejected_or_deferred: number;
  deliberations_count: number;
  compliance_breaches: number;
  unsuitable_trades: number;
  authorization_bypasses: number;
  max_nav_conservation_error: number;
  audit_chain_valid: boolean;
  summary_metrics: Record<string, unknown>;
}

export interface ClientSummaryItem {
  client_id: string;
  client_label: string;
  segment: string;
  risk_profile: string;
  initial_capital: number;
  current_nav: number;
  cash_balance: number;
  liquidity_ratio: number;
  duration: number;
  hhi: number;
  rolling_drawdown: number;
  portfolio_version: number;
  mandate_version: number;
}

export interface ClientListResponse {
  total: number;
  limit: number;
  offset: number;
  items: ClientSummaryItem[];
}

export interface HoldingPositionItem {
  instrument_id: string;
  name: string;
  asset_class: string;
  issuer_id: string;
  sector: string;
  credit_rating: string | null;
  liquidity_tier: string;
  quantity: number;
  cost_basis_dirty_price: number;
  latest_dirty_price: number;
  market_value: number;
  weight: number;
}

export interface ClientPortfolioDetailResponse {
  client_id: string;
  client_label: string;
  segment: string;
  risk_profile: string;
  primary_objective: string;
  mandate_version: number;
  portfolio_version: number;
  sim_session: number;
  cash_balance: number;
  nav: number;
  peak_nav: number;
  hhi: number;
  duration: number;
  liquidity_ratio: number;
  rolling_drawdown: number;
  drift_tolerance: number;
  target_weights: Record<string, number>;
  actual_weights: Record<string, number>;
  mandate_bounds: Record<string, unknown>;
  holdings: HoldingPositionItem[];
}

export interface ClientHistoryPoint {
  sim_session: number;
  sim_date: string | null;
  regime: string | null;
  nav: number;
  cash_balance: number;
  duration: number;
  liquidity_ratio: number;
  rolling_drawdown: number;
  asset_class_weights: Record<string, number>;
}

export interface ClientExecutionMarker {
  execution_id: string;
  sim_session: number;
  action: string;
  instrument_id: string;
  quantity: number;
  fill_price: number;
  fee: number;
  slippage_cost: number;
  realized_pnl: number;
}

export interface ClientHistoryResponse {
  client_id: string;
  run_id: string | null;
  initial_capital: number;
  points: ClientHistoryPoint[];
  executions: ClientExecutionMarker[];
}

export interface DeliberationSummaryItem {
  deliberation_id: string;
  simulation_run_id: string;
  client_id: string;
  sim_session: number;
  deliberation_level: number;
  outcome: string;
  trigger_codes: string[];
  proposal_count: number;
  challenge_count: number;
  decision_rationale: string | null;
  created_utc: string;
}

export interface DeliberationListResponse {
  total: number;
  limit: number;
  offset: number;
  items: DeliberationSummaryItem[];
}

export interface DeliberationDetailResponse {
  deliberation_id: string;
  simulation_run_id: string;
  client_id: string;
  sim_session: number;
  mandate_version: number;
  snapshot_id: string;
  deliberation_level: number;
  outcome: string;
  trigger_codes: string[];
  proposals: Array<Record<string, unknown>>;
  challenges: Array<Record<string, unknown>>;
  responses: Array<Record<string, unknown>>;
  evidence_records: Array<Record<string, unknown>>;
  claim_assessments: Array<Record<string, unknown>>;
  suitability_report: Record<string, unknown> | null;
  counterfactual_v1: Record<string, unknown> | null;
  counterfactual_v2: Record<string, unknown> | null;
  adjudication: Record<string, unknown> | null;
}

export interface GovernanceTradeItem {
  pct_id: string;
  trade_id: string;
  deliberation_id: string;
  client_id: string;
  mandate_version: number;
  portfolio_version: number;
  market_snapshot_id: string;
  policy_version: string;
  action: string;
  instrument_id: string;
  quantity: number;
  expected_execution_price: number;
  suitability_verification_mode: string;
  payload_sha256: string;
  compliance_status: string;
  digest_valid: boolean | null;
  reason_codes: string[];
  policy_check_results: Array<Record<string, unknown>>;
  executed: boolean;
  execution_id: string | null;
  fill_price: number | null;
}

export interface GovernanceTradesResponse {
  total: number;
  limit: number;
  offset: number;
  items: GovernanceTradeItem[];
}

export interface AuditRecordItem {
  sequence_no: number;
  event_id: string;
  simulation_run_id: string;
  sim_session: number;
  sim_date: string;
  client_id: string | null;
  actor: string;
  event_type: string;
  payload: Record<string, unknown>;
  prev_hash: string;
  record_hash: string;
}

export interface ClientAuditTrailResponse {
  client_id: string;
  run_id: string | null;
  audit_chain_valid: boolean;
  records_count: number;
  items: AuditRecordItem[];
}

export interface EvaluationSummaryResponse {
  run_id: string | null;
  reports: Array<Record<string, unknown>>;
  benchmark: Record<string, unknown> | null;
}

export interface ScenarioResultsResponse {
  run_id: string | null;
  total_scenarios: number;
  passed_count: number;
  failed_count: number;
  pass_rate_pct: number;
  outcomes: Array<Record<string, unknown>>;
}

export interface AblationResultsResponse {
  run_id: string | null;
  variants_count: number;
  baseline_config_c: Record<string, unknown> | null;
  ablations: Array<Record<string, unknown>>;
}

export interface StreamEventItem {
  id: string;
  event: string;
  receivedAt: string;
  data: Record<string, unknown>;
}
