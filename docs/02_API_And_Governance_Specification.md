# 02 — API, Security, & Governance Specification

**Gateway Entrypoint:** `apms.api.app:create_app` (HTTP `:8000`)  
**Policy Engine:** [src/apms/governance/policies.py](../src/apms/governance/policies.py) (`POLICY_VERSION = "1.0.0"`)

---

## 1. Security Model & Read-Only Gateway Contract

The `APMS` HTTP and streaming gateway enforces a non-bypassable boundary between observability and trading authority:

- **Zero Manual Trading Surface:** No API route permits manual order entry, compliance override, mandate editing, or balance adjustment. Requests to mutation paths such as `POST /api/v1/orders`, `POST /api/v1/trades`, `POST /api/v1/approve`, or `POST /api/v1/override` return HTTP `404 Not Found` or `405 Method Not Allowed`.
- **Single-Origin Static UI Delivery:** When `src/frontend/dist/index.html` is present, FastAPI serves the compiled React Control Tower across all non-API browser routes while guaranteeing that unmatched `/api/*` paths always return JSON `404` rather than fallback HTML.
- **Simulation Baseline Guard (`POST /api/v1/runs`):** Triggering a new autonomous simulation when persisted portfolios have already progressed beyond session `0` (`max(PortfolioRow.sim_session) > 0`) without `reset=true` returns **`HTTP 409 Conflict`**, preventing valuation drift against session-0 starting prices.

---

## 2. REST & Server-Sent Events Endpoint Contract

### 2.1 System Telemetry & Simulation Control
| Method & Path | Parameters / Payload | Status Codes | Contract |
| :--- | :--- | :--- | :--- |
| `GET /api/v1/health` | — | `200` | Reports PostgreSQL/SQLite connectivity, active `event_bus_backend` (`kafka`/`memory`), policy & schema versions, loaded client count, primary `latest_run_id`, and UI bundle availability (`frontend_dist_available`). |
| `GET /api/v1/runs` | — | `200` | Lists persisted `SimulationRunRow` telemetry records ordered by `started_utc` descending. |
| `GET /api/v1/runs/{run_id}` | Path: `run_id` | `200`, `404` | Returns AUM, market regime, session clock, executed/rejected counts, safety invariant counters, and live `audit_chain_valid` verification. |
| `POST /api/v1/runs` | JSON `StartRunRequest`: `run_id?`, `num_sessions (1..500)`, `reset`, `backend?`, `execute_sync`, `evaluate_after` | `201`, `409` | Executes a deterministic autonomous simulation + optional evaluation metrics and broadcasts lifecycle SSE events. Returns `409 Conflict` if `reset=false` on an already-advanced database. |

### 2.2 Client Portfolio Monitor (`/api/v1/clients`)
| Method & Path | Parameters | Status Codes | Contract |
| :--- | :--- | :--- | :--- |
| `GET /api/v1/clients` | `segment?`, `risk_profile?`, `limit (1..200)`, `offset (>=0)` | `200` | Returns paginated roster across the 50 monitored accounts with NAV, cash balance, liquidity ratio, duration, HHI, rolling drawdown, and mandate/portfolio versions. |
| `GET /api/v1/clients/{client_id}/portfolio` | Path: `client_id` | `200`, `404` | Returns complete mandate constraints, `target_weights` vs. `actual_weights`, `drift_tolerance`, and enriched holdings with latest dirty prices. |
| `GET /api/v1/clients/{client_id}/history` | Path: `client_id`; Query: `run_id?`, `start_session`, `end_session` | `200`, `404` | Returns chronological daily NAV/drawdown/weight snapshots paired with settled `ExecutionRow` trade markers. |

### 2.3 PCAP Deliberation Inspector (`/api/v1/deliberations`)
| Method & Path | Parameters | Status Codes | Contract |
| :--- | :--- | :--- | :--- |
| `GET /api/v1/deliberations` | `run_id?`, `client_id?`, `outcome?` (`ACCEPT` \| `ACCEPT_MODIFIED` \| `REJECT` \| `DEFER` \| `HOLD`), `level (1..2)?`, `limit`, `offset` | `200` | Lists filterable `PCAP` deliberations ordered descending by session and creation time, with proposal and challenge counts. |
| `GET /api/v1/deliberations/{delib_id}` | Path: `delib_id` (UUID) | `200`, `404` | Returns complete six-stage causal provenance: `proposals` (`v1`/`v2`), `challenges`, `responses`, `evidence_records`, `claim_assessments`, `counterfactual_v1`/`v2`, and `adjudication`. |

### 2.4 Trade Governance & Cryptographic Audit (`/api/v1`)
| Method & Path | Parameters | Status Codes | Contract |
| :--- | :--- | :--- | :--- |
| `GET /api/v1/governance/trades` | `run_id?`, `client_id?`, `compliance_status?`, `verification_mode?` (`ANALYST_LEVEL_2` \| `COUNTERFACTUAL_BASELINE`), `limit`, `offset` | `200` | Lists `ProofCarryingTrade` records alongside SHA-256 digest verdicts, `POL-001`–`POL-012` compliance matrices, and `ExecutionRow` settlement linkage. |
| `GET /api/v1/governance/rejections` | `run_id?`, `client_id?`, `limit`, `offset` | `200` | Filters to governance-blocked `ProofCarryingTrade` records (`REJECTED`, `DEFERRED`, `REQUIRES_REVISION`). |
| `GET /api/v1/audit/{client_id}` | Path: `client_id` (or `ALL`); Query: `run_id?`, `limit` | `200` | Returns sequential `AuditLedger` records plus live cryptographic chain recomputation (`audit_chain_valid: bool`). |

### 2.5 Evaluation, Oracle, Benchmarks, & Live SSE Stream
| Method & Path | Parameters | Status Codes | Contract |
| :--- | :--- | :--- | :--- |
| `GET /api/v1/evaluation/summary` | `run_id?` | `200` | Returns persisted Track 1/2 `FULL` & `EVAL_376_500` metrics plus `Config A/B/C` comparative benchmarks (with fallback to `reports/*.json`). |
| `GET /api/v1/evaluation/scenarios` | `run_id?` | `200` | Returns `24`-case Scenario Oracle outcomes (`SCN-001`–`SCN-024`) and aggregate pass rate. |
| `GET /api/v1/evaluation/ablation` | `run_id?` | `200` | Returns 5-variant controlled `PCAP` ablation metrics (`Ablation A`–`E`) and deltas vs. `Config C`. |
| `GET /api/v1/stream/events` | `run_id?`, `replay_limit (0..200)`, `max_events (1..500)?`, `heartbeat_sec` | `200` | RFC 8895 `text/event-stream` (`Cache-Control: no-cache`) replaying `OutboxEventRow` tail + `TelemetryStreamHub` history, emitting `STREAM_CONNECTED`, live `EventBus` frames across all 6 topics, and `HEARTBEAT` keep-alives. |

---

## 3. Normative Policy Catalog (`POL-001` through `POL-012`)

Every policy evaluator in [src/apms/governance/policies.py](../src/apms/governance/policies.py) is a pure, stateless deterministic function shared across Day-0 static dataset validation (`POL-001`–`POL-010`) and runtime transaction compliance (`POL-001`–`POL-012`).

| Code | Canonical Policy Name | Scope | Normative Enforcement Rule |
| :--- | :--- | :--- | :--- |
| `POL-001` | Restricted Asset / Category Prohibition | Day-0 & Trade | Blocks purchases of restricted instruments, asset classes, or sectors per `client_restrictions`; de-risking `SELL` orders remain exempt. |
| `POL-002` | Minimum Credit Quality Floor | Day-0 & Trade | Enforces `credit_tier <= mandate.max_credit_tier` on buys (`BUY`); exempts cash, sovereign/diversified ETFs, and risk-reducing sells. |
| `POL-003` | Post-Trade Asset-Class Ceiling | Day-0 & Trade | Enforces post-trade `equity_weight <= max_equity_exposure` and `credit_weight <= max_credit_exposure` (except risk-reducing sells). |
| `POL-004` | Single-Issuer Concentration Cap | Day-0 & Trade | Bounds non-exempt corporate single-issuer exposure `<= mandate.max_issuer_exposure`. |
| `POL-005` | Sector Concentration Cap | Day-0 & Trade | Bounds non-exempt industry sector exposure `<= mandate.max_sector_exposure`. |
| `POL-006` | Dynamic Liquidity-Adjusted Reserve | Day-0 & Trade | Ensures post-trade `liquidity_ratio >= mandate.min_liquidity_ratio`. |
| `POL-007` | Cash & Position Sufficiency | Day-0 & Trade | Prohibits negative post-trade cash (`cash >= 0`) and short selling (`quantity_held >= sell_quantity`). |
| `POL-008` | Tradability & Lot Size Compliance | Day-0 & Trade | Rejects orders on defaulted/suspended instruments and enforces positive integer multiples of `instrument.min_lot_size`. |
| `POL-009` | Horizon & Portfolio Duration Bound | Day-0 & Trade | Enforces post-trade fixed-income portfolio `duration <= mandate.max_duration` on buys and maturity alignment. |
| `POL-010` | Risk Tolerance, Drawdown Defense & Stress Loss Bound | Day-0 & Trade | Enforces `stress_loss <= max_stress_loss_tolerance`; during active drawdown defense, permits de-risking sells (`ALLOW_DERISKING`) while blocking risk-increasing buys. |
| `POL-011` | Market Snapshot Freshness & Validity | Trade Gate | Confirms snapshot exists and `quote_age_sessions <= max_execution_staleness_sessions` (default `0`). |
| `POL-012` | Optimistic Version & State Lock | Trade Gate | Rejects (`REQUIRES_REVISION`) any trade whose embedded `mandate_version`, `portfolio_version`, or `market_snapshot_id` diverges from live PostgreSQL state. |

---

## 4. Cryptographic Verification & Audit Trail

1. **Canonical `ProofCarryingTrade` Digest:** [src/apms/governance/proof_carrying_trade.py](../src/apms/governance/proof_carrying_trade.py) serializes normalized trade payload fields (`sorted_keys=True`, compact separators, rounded floats) into `payload_sha256`. `ComplianceGate` independently recomputes the digest and rejects any tampered payload regardless of spoofed input statuses.
2. **Isolated HMAC Authorization Token:** Upon `APPROVED` compliance status, `AuthorizationEngine` signs `(auth_id, pct_id, trade_id, client_id, action, instrument_id, quantity, snapshot_id, expires_utc)` using `APMS_AUTH_HMAC_SECRET`. Deliberating agents hold zero access to this secret.
3. **Append-Only `AuditLedger` Chain:** `record_hash = SHA256(canonical_json(sequence_no, event_id, run_id, sim_session, sim_date, client_id, actor, event_type, event_payload, prev_hash))`. `verify_audit_chain` recalculates every sequential link from genesis (`"0" * 64`); tampering any stored payload invalidates verification immediately.
