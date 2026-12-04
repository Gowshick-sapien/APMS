# APMS Track 2 Software Development Life Cycle (SDLC) Plan

**System:** APMS - Autonomous Portfolio Management System (`APMS`)  
**Workstream:** Track 2 — Fundamental Sub-Task 2: Multi-Agent System, Governance, and Simulation Core (`D2.1`–`D2.14`)  
---

## 1. SDLC Scope, Independence Charter, and Engineering Principles

Track 2 constructs the entire runtime decision, mathematical pricing, adversarial deliberation (`PCAP v1.0`), deterministic compliance, cryptographic authorization, atomic execution, event backbone, and simulation orchestration engine inside `src/apms/`.

> [!IMPORTANT]
> **Sub-Task 2 Independence Mandate:** Every deliverable in Track 2 (`D2.1`–`D2.14`) MUST compile, execute, and pass automated verification against lightweight, self-contained fixtures (`tests/unit/`, `tests/financial/`, `tests/governance/`, `tests/integration/`) without requiring Track 1's 50-account / 500-session dataset in `datasets/`. Convergence against Track 1's frozen artifacts occurs in Track 3.

### Core Engineering Principles
1. **Strict Separation of Privilege:** Intelligence and proposing agents (`portfolio_manager`, `market_analyst`, `client_agent`, `risk_suitability`, `challenger`, `adjudicator`) hold zero direct bindings to `ComplianceEngine`, `AuthorizationEngine`, `ExecutionSimulator`, or database cash/holding mutation paths.
2. **Synchronous Financial Critical Path:** Accounting conservation, counterfactual computation, `POL-001`–`POL-012` compliance, single-use `AuthorizationToken` verification/consumption, and ledger commits run synchronously inside PostgreSQL ACID transactions—never via eventual consistency over Kafka.
3. **Deterministic Zero-LLM MVP Core:** All optimization (`CVXPY`), pricing, statistical signal extraction, `PCAP` scoring, and template narratives run offline with zero API keys via typed `ReasoningProvider` protocols.
4. **Cross-Boundary Reuse:** Track 2 builds directly atop Track 0 contracts (`src/apms/config.py`, `src/apms/*/schemas.py`, `src/apms/governance/policies.py`, `src/apms/db/models.py`, `src/apms/db/session.py`) and consumes Track 1 repositories (`src/apms/data/repositories/`) at runtime via `D2.14` / Track 3 wiring without circular imports.

---

## 2. SDLC Phase Breakdown and Dependency Architecture

Track 2 proceeds strictly bottom-up across four cohesive build stages (`2A` -> `2B` -> `2C` -> `2D`), ensuring lower mathematical and governance invariants are verified before higher agentic and messaging layers consume them.

```mermaid
flowchart TD
    T0["Track 0 Foundation (config, schemas, POL-001..012, ORM)"]
    PRE["Stage 2.0: Branch Checkout & cvxpy Dependency Pin"]

    subgraph S2A["Stage 2A: Financial & Execution Core (D2.1 - D2.4)"]
        D21["D2.1 Pricing, Accrual & Corporate Actions (pricing.py)"]
        D22["D2.2 Vectorized NAV & Accounting Engine (portfolio.py, accounting.py)"]
        D23["D2.3 Risk Analytics & CVXPY Optimizer (risk.py, optimization.py)"]
        D24["D2.4 Idempotent Execution Simulator (execution.py)"]
    end

    subgraph S2B["Stage 2B: Governance, Counterfactuals & Audit (D2.5 - D2.8)"]
        D25["D2.5 Counterfactual Portfolio Evaluator (counterfactual.py)"]
        D26["D2.6 Proof-Carrying Trade Assembler (proof_carrying_trade.py)"]
        D27["D2.7 Compliance Gate & HMAC Auth Engine (compliance.py, authorization.py)"]
        D28["D2.8 Hash-Chained Audit Ledger (audit_ledger.py)"]
    end

    subgraph S2C["Stage 2C: Agents & PCAP v1.0 (D2.9 - D2.12)"]
        D29["D2.9 ReasoningProvider Protocols & MVP Stubs (src/apms/llm/)"]
        D210["D2.10 Six Logical Agents & Tool Registries (src/apms/agents/)"]
        D211["D2.11 PCAP Evidence, Scoring & Resolution (src/apms/deliberation/)"]
        D212["D2.12 LangGraph Subgraph & T1-T8 Triggers (graph.py, triggers.py, orchestrator.py)"]
    end

    subgraph S2D["Stage 2D: Event Backbone & Simulation Loop (D2.13 - D2.14)"]
        D213["D2.13 Dual-Mode EventBus, Outbox Relay & Kafka (src/apms/messaging/)"]
        D214["D2.14 SimulationClock & 14-Step Engine Loop (clock.py, market.py, events.py, engine.py)"]
    end

    GATE["Track 2 Independent Sign-Off Gate & Merge to main"]

    T0 --> PRE
    PRE --> D21
    PRE --> D22
    D21 --> D22
    D22 --> D23
    D21 --> D24
    D22 --> D24

    D21 --> D25
    D22 --> D25
    D25 --> D26
    D25 --> D27
    D26 --> D27
    D27 --> D24
    D27 --> D28

    D23 --> D210
    D25 --> D210
    D29 --> D210
    D210 --> D211
    D26 --> D211
    D211 --> D212
    D27 --> D212

    D28 --> D213
    D212 --> D214
    D213 --> D214
    D24 --> D214
    D214 --> GATE
```

---

## 3. Pre-Implementation Readiness Gate (Stage 2.0)

Before writing `D2.1` code on branch `track-2-mas`:
1. **Branch Activation:** Switch from `main` to `track-2-mas` (`git switch track-2-mas`) and verify clean working tree against commit `5fcaf94`.
2. **Dependency Resolution (`cvxpy`):** Local environment inspection showed `cvxpy` is not yet installed or pinned in `pyproject.toml`. Install `cvxpy` (alongside its default bundled solver `clarabel` / `osqp` / `scs` verified via `python -c "import cvxpy as cp; print(cp.installed_solvers())"`) and pin exact `==` versions in `pyproject.toml` before `D2.3`.
3. **Tooling Baseline:** Confirm baseline `python -m ruff format --check src tests`, `python -m ruff check src tests`, `python -m mypy src`, and `python -m pytest -q` pass before adding Stage `2A` modules.

---

## 4. Detailed Stage-by-Stage Implementation Plan

### Stage 2A — Deterministic Financial, Accounting & Execution Core

#### Deliverable `D2.1` — Pricing, Accrual & Corporate Action Processor
- **File:** `src/apms/financial/pricing.py`
- **Design Scope:**
  - **Sovereign Curve & DCF Valuation:** Linear tenor interpolation across `(policy_rate_pct, yield_2y_pct, yield_10y_pct)`; exact `ACT/365F` calendar-day discount cash flow pricing (`dirty_price`, `clean_price = dirty_price - AI`, analytical `modified_duration`, `convexity`).
  - **Frozen YTM Solver (`F-03`):** `scipy.optimize.brentq` over `[0.0001, 1.0000]` (`xtol=1e-10`, `maxiter=100`) with single bracket widening `[-0.05, 5.00]` before raising `ValueError`.
  - **Positivity-Preserving Funds (`F-01`):** Exponential return compounding `P_t = P_{t-1} * exp(r_log)` for `BOND_ETF` and `EQUITY_ETF` (zero artificial price clamps).
  - **Credit Spread & Stress Multipliers (`F-06`):** Explicit `1e-4` bps-to-decimal unit scaling and `tier_stress_mult = 1.40` for `TIER_3_LOW` under `CREDIT_LIQUIDITY_STRESS`.
  - **Corporate Actions (`F-02`, `F-08`, `F-10`):**
    - Schedule-driven `ACT/365F` period coupon distribution (`Par * coupon_rate * CalendarDays(D_last, D_t) / 365`) resetting end-of-session accrued interest to `0.0`.
    - Bond maturity settlement (`Par` principal + final coupon -> cash, zeroing position units).
    - Immediate default settlement (`credit_tier == 10` bypasses DCF/spread loops, credits `0.45 * Par` cash recovery, records negative `realized_pnl`, zeroes holding units).
  - **Execution Slippage Formula:** `P_exec = P_dirty * (1 + s * effective_spread_bps / 20_000)` (`s = +1` BUY, `s = -1` SELL) + fee (`notional_exec * transaction_fee_bps / 10_000`).
- **Verification Target (`tests/financial/test_d2_1_pricing.py`):** Exact coupon payout & accrual reset, maturity liquidation parity, default write-down & negative `realized_pnl`, DCF rate-shock sensitivity matching duration/convexity, and `brentq` root recovery.

#### Deliverable `D2.2` — Vectorized Portfolio Valuation & Accounting Conservation Engine
- **Files:** `src/apms/financial/portfolio.py`, `src/apms/financial/accounting.py`
- **Design Scope:**
  - Vectorized NumPy batch valuation across $N$ client accounts (`NAV = cash_balance + sum(Q * dirty_price)`), operating cash (`INS-CASH-01` strictly via `cash_balance`) vs. overnight sweep (`INS-CASH-02` inside `holdings` with liquidity factor `1.0`).
  - Computes per-client asset-class weights, exempt-aware corporate issuer weights (`is_issuer_cap_applicable`), corporate sector weights (`is_sector_cap_applicable`), portfolio modified duration $D_{c,t}$, concentration index $HHI_{c,t}$ (excluding `CASH`), dynamic Liquidity-Adjusted Reserve $L_{c,t}$, `peak_nav`, and rolling peak-to-trough drawdown $DD_{c,t} = 1 - NAV_{c,t} / \text{peak\_nav}$.
  - Enforces hard accounting assertions (`|NAV - (Cash + sum(Q * dirty_price))| < 1e-6`, `Cash >= 0`, `Q >= 0`, universal `CashFlowPaid` return reconciliation).
- **Verification Target (`tests/financial/test_d2_2_accounting.py`):** Randomized property-style sequences over 1,000+ valid buys, sells, coupons, maturities, and defaults proving zero `NAV` drift (`< 1e-6`) and strict non-negativity.

#### Deliverable `D2.3` — Risk Analytics & `CVXPY` Constrained Optimizer with Feasibility Fallback
- **Files:** `src/apms/financial/risk.py`, `src/apms/financial/optimization.py`
- **Design Scope:**
  - `RiskEngine`: Computes rolling EWMA/sample expected returns $\hat{\boldsymbol{\mu}}_t$, shrinkage-stabilized covariance $\hat{\Sigma}_t$ (computed **once globally per simulation tick** and cached to prevent redundant $O(|\mathcal{I}|^3)$ solves across 50 clients), Sharpe/Sortino ratios, max drawdown, and counterfactual one-step stress losses (`+100 bps` curve shock, `+150 bps` credit-spread shock).
  - `OptimizationService`: Builds a `CVXPY` DPP pre-parameterized convex QP maximizing expected return minus variance penalty ($\frac{\lambda_c}{2} \mathbf{w}^T \hat{\Sigma}_t \mathbf{w}$), proportional transaction cost drag, and target drift penalty, subject to hard linear client bounds (`POL-001`–`POL-006`, `POL-009`).
  - Suppresses economically trivial micro-trades below `min_rebalance_notional_pct` (`1.0%` NAV) and switches to **de-risking priority** when `DRAWDOWN_DEFENSE` (`T8`) is active.
  - **Deterministic Feasibility-Projection Fallback:** If exogenous downgrades or stress push an account temporarily infeasible for standard QP, solves minimum-cost liquidation / $L_1$-projection to generate compliant sell-down orders restoring feasibility first.
- **Verification Target (`tests/financial/test_d2_3_optimization.py`):** All 5 risk archetypes return feasible targets; downgraded/overweight initial state triggers projection fallback and emits valid de-risking sell order; micro-trades `< 1%` NAV suppressed.

#### Deliverable `D2.4` — Idempotent Simulated Execution Engine
- **File:** `src/apms/simulation/execution.py`
- **Design Scope:**
  - **Security Gate:** Requires a non-null `AuthorizationToken` verified strictly inside PostgreSQL/SQLAlchemy `SELECT ... FOR UPDATE` transaction via:
    1. HMAC-SHA256 signature verification against isolated `Settings.apms_auth_hmac_secret`;
    2. Exact claim parity (`pct_id`, `payload_sha256`, `trade_id`, `client_id`, `portfolio_version`, `mandate_version`, `market_snapshot_id`, `sim_session <= expires_at_session`);
    3. Atomic single-use token consumption: `UPDATE authorizations SET consumed_at = NOW() WHERE token_id = :id AND consumed_at IS NULL` affecting exactly `1` row (raising `UnauthorizedExecutionError` on forged, expired, mismatched, or already-consumed tokens).
  - **Idempotent Ledger Settlement:** Enforces `UNIQUE(client_id, idempotency_key)` on `executions`: duplicate `(client_id, idempotency_key)` delivery acknowledges cleanly as an idempotent no-op without mutating cash or holdings.
  - **Atomic Multi-Table Commit:** Updates `portfolios` (`portfolio_version = portfolio_version + 1`, `cash_balance`, metrics), updates `holdings`, computes signed `realized_pnl = Q_settled * (net_settlement_price_per_unit - cost_basis_dirty_price)`, inserts `orders` + `executions`, writes committed `outbox_events` with monotonic `client_event_seq`, and appends hash-chained `audit_ledger` entry in a single transaction.
- **Verification Target (`tests/governance/test_d2_4_execution.py`):** Direct bypass attempt without token fails; replayed token rejected; stale `portfolio_version` rejected; duplicate `idempotency_key` leaves cash, holdings, and `portfolio_version` unchanged; signed `realized_pnl` verified.

---

### Stage 2B — Transaction Governance, Counterfactuals & Proof-Carrying Trades

#### Deliverable `D2.5` — Deterministic Counterfactual Portfolio Evaluator
- **File:** `src/apms/governance/counterfactual.py`
- **Design Scope:**
  - Pure, side-effect-free `CounterfactualEvaluator.evaluate(...)` operating strictly on deep-copied `PortfolioState` inputs.
  - Simulates execution price, bid-ask slippage, fee deduction, lot rounding, post-trade weights (`asset_class`, pre/post `issuer`, pre/post `sector`), `pre_nav`/`post_nav`, `pre_cash`/`post_cash`, `estimated_spread_cost_bps`, `estimated_net_yield`, `pre_liquidity_ratio`/`post_liquidity_ratio`, `pre_duration`/`post_duration`, `pre_hhi`/`post_hhi`, `pre_drawdown`/`post_stressed_drawdown`, and exact `+100/+150 bps` one-step stress losses matching `CounterfactualResult` (25 fields).
- **Verification Target (`tests/governance/test_d2_5_counterfactual.py`):** Source `PortfolioState` immutability verified; predicted post-trade `NAV`, cash, and exposures match `ExecutionSimulator` settlement outputs to `< 1e-6`.

#### Deliverable `D2.6` — Proof-Carrying Trade (`PCT`) Assembler & Integrity Verifier
- **File:** `src/apms/governance/proof_carrying_trade.py`
- **Design Scope:**
  - Packages adjudicated proposal (`ACCEPT` or `ACCEPT_MODIFIED`), version locks (`mandate_version`, `portfolio_version`, `market_snapshot_id`, `policy_version`), deliberation evidence IDs, `CounterfactualResult`, `suitability_verification_mode` (`COUNTERFACTUAL_BASELINE` vs. `ANALYST_LEVEL_2`), and nullable `suitability_report_id` into `ProofCarryingTrade`.
  - Computes and verifies canonical `payload_sha256` (`canonical_json_dumps` with `1e-8` float normalization over `PCT_IMMUTABLE_HASH_FIELDS`), rejecting any post-deliberation alteration to trade or evidence payload while permitting downstream mutation of `compliance_status`, `policy_check_results`, and `authorization_token`.
- **Verification Target (`tests/governance/test_d2_6_pct.py`):** Tampering with any immutable field (`quantity`, `instrument_id`, `counterfactual`, `suitability_verification_mode`, `evidence_ids`) immediately triggers digest rejection.

#### Deliverable `D2.7` — Zero-Trust Compliance Gate & Single-Use Authorization Engine
- **Files:** `src/apms/governance/compliance.py`, `src/apms/governance/authorization.py`
- **Design Scope:**
  - **Zero-Trust Verification (`compliance.py`):** Fetches committed `ClientMandate`, `PortfolioState`, `Instrument`, and `MarketSnapshot`/`InstrumentQuote` directly from the DB transaction; verifies `PCT.verify_payload_sha256()`; **independently recomputes** `CounterfactualResult` from scratch (ignoring agent self-assertions); evaluates `POL-001`–`POL-012` via `evaluate_policy_catalog`; handles `REQUIRES_REVISION` (`POL-012`), `DEFERRED` (`POL-011` stale), and `REJECTED` (`FAIL` / tampered digest / mode inconsistency) cleanly.
  - **Cryptographic Token Issuance (`authorization.py`):** Uses server-side `APMS_AUTH_HMAC_SECRET` (accessible exclusively at Governance boundary) to sign `(token_id, pct_id, payload_sha256, trade_id, client_id, portfolio_version, mandate_version, market_snapshot_id, expires_at_session)` with HMAC-SHA256 only when all 12 rules pass, persisting `AuthorizationRow` with `consumed_at = None`.
  - Persists full `ComplianceCheckRow` and `ProofCarryingTradeRow` verdicts in DB.
- **Verification Target (`tests/governance/test_d2_7_compliance_and_auth.py`):** Positive acceptance control; rejection of every single rule `POL-001`–`POL-012`, tampered `PCT` falsely claiming `PASS`, `DRAWDOWN_DEFENSE` buy block vs. de-risking sell allowance, forged HMAC signature rejection, and single-use consumption check.

#### Deliverable `D2.8` — Append-Only Hash-Chained Audit Ledger
- **File:** `src/apms/governance/audit_ledger.py`
- **Design Scope:**
  - Append-only repository writing every monitoring heartbeat, proposal, challenge, response, adjudication, compliance verdict, rejection, and execution using `record_hash_n = SHA256(record_hash_{n-1} || canonical_json_dumps(event_payload_n))` (genesis `prev_hash = "0" * 64`), with monotonic DB `sequence_no`.
  - Exposes `verify_audit_chain(session, simulation_run_id) -> bool` verifying genesis, `prev_hash` linkage, and recomputed `record_hash` across all records (exposing zero `UPDATE`/`DELETE` methods).
- **Verification Target (`tests/governance/test_d2_8_audit_ledger.py`):** Full chain verifies `True`; simulated SQL row modification or deletion immediately breaks `verify_audit_chain()`.

---

### Stage 2C — Multi-Agent Ecosystem & `PCAP v1.0` Deliberation Protocol

#### Deliverable `D2.9` — Future-Compatible `ReasoningProvider` Protocols & MVP Deterministic Implementations
- **Files:** `src/apms/llm/__init__.py`, `src/apms/llm/interface.py`, `src/apms/llm/deterministic.py`
- **Design Scope:**
  - `MandateExtractorProtocol`, `MarketNarrativeProviderProtocol`, `DecisionExplainerProtocol` matching `APMS_Solution_Specification.md` Section 4.3.
  - Deterministic MVP classes (`DeterministicRuleMandateParser`, `DeterministicRegimeNarrator`, `TemplateAuditExplainer`) referencing strictly verified evidence/indicator IDs (`MKT-*`, `EVT-*`, `CF-*`) with zero external network calls.
- **Verification Target (`tests/unit/test_d2_9_llm_protocols.py`):** Structural `Protocol` conformance and deterministic repeatability across repeated offline invocations.

#### Deliverable `D2.10` — Six Logical Agents & Least-Privilege Tool Registries
- **Files:** `src/apms/agents/__init__.py`, `client_agent.py`, `market_analyst.py`, `portfolio_manager.py`, `risk_suitability.py`, `challenger.py`, `adjudicator.py`
- **Design Scope:**
  - Explicit per-role `ALLOWED_TOOLS` registries tested for strict least-privilege isolation (no agent possesses `execute_order`, `approve_compliance`, `issue_token`, `alter_cash`, or `override_mandate`).
  - `client_agent`: Resolves `MandateContext` & remaining horizon duration constraint.
  - `market_analyst`: Synthesizes `MarketAssessment` (regime label, rate curve shifts, credit spread alerts, liquidity flags, affected issuers/instruments, cited evidence).
  - `portfolio_manager`: Invokes `OptimizationService` to propose `InvestmentProposal (v1)` (or `HOLD`) with `StructuredClaim`s + assumptions + rejected alternatives, and responds in Stage 3 (`ChallengeResponse` + optional `v2` quantity cut or instrument substitution).
  - `risk_suitability`: Invoked strictly on Level 2 Enhanced Challenges (`suitability_verification_mode = "ANALYST_LEVEL_2"`) to produce `SuitabilityReport` (`RISK_TOLERANCE`, `HORIZON_ALIGNMENT`, `DRAWDOWN_HEADROOM`, `LIQUIDITY_STRESS`, `DURATION_RISK`).
  - `challenger`: Operates directly on raw `MarketSnapshot`, raw holdings/cash, `ClientMandate`, and `CounterfactualEvaluator` (never trusting PM summaries) across all 6 standardized axes (`EVIDENCE`, `ASSUMPTION`, `MARKET`, `PORTFOLIO`, `SUITABILITY`, `ALTERNATIVE`), flagging concrete peer substitutions (`ALTERNATIVE`) and concentration/liquidity/shock anomalies with calibrated severity (`CRITICAL`, `HIGH`, `MODERATE`, `LOW`).
  - `adjudicator`: Applies non-compensatory evaluation (`E`) and constructive revision preference.
- **Verification Target (`tests/unit/test_d2_10_agents.py`):** Architectural tests fail if forbidden execution/compliance symbols appear in agent registries; adversarial tests confirm `challenger` catches intentionally misleading PM claims (e.g., `SCN-020`, `SCN-021`, `SCN-024` patterns).

#### Deliverable `D2.11` — `PCAP v1.0` Evidence, Scoring & Non-Compensatory Resolution
- **Files:** `src/apms/deliberation/evidence.py`, `proposal.py`, `challenge.py`, `response.py`, `scoring.py`, `resolution.py`
- **Design Scope:**
  - `EvidenceRegistry`: Validates SHA-256 `payload_digest` and tracks `freshness_age_sessions`.
  - **6-Dimension Claim Scoring (`scoring.py`):** Computes $E = 0.25V + 0.20R + 0.15F + 0.20A + 0.20M$ with explicit claim deduplication key `(source_metric, affected_constraints)` preventing echo-chamber score inflation.
  - **Non-Compensatory Safety Rules (`resolution.py`):**
    1. Verified unresolved `CRITICAL` challenge forces immediate `REJECT` (never averaged away by return claims);
    2. Missing/stale decision-critical evidence forces immediate `DEFER` (`PCAP_INSUFFICIENT_EVIDENCE`);
    3. Valid `HIGH`/`MODERATE` objection resolved cleanly via `v2` revision improving counterfactual risk/economic metrics without regression resolves as `ACCEPT_MODIFIED`.
- **Verification Target (`tests/unit/test_d2_11_pcap_scoring.py`):** Verifies duplicate claim suppression, non-compensatory `CRITICAL` rejection, missing-evidence `DEFER`, and constructive `ACCEPT_MODIFIED` priority over false rejection.

#### Deliverable `D2.12` — `LangGraph` Bounded Workflow Subgraph & 8-Trigger Classifier
- **Files:** `src/apms/deliberation/state.py`, `graph.py`, `triggers.py`, `src/apms/agents/orchestrator.py`
- **Design Scope:**
  - **`TriggerEvaluator` (`triggers.py`):** Evaluates all 8 deterministic triggers (`T1` Drift, `T2` Approach Limit `0.90`, `T3` Credit Migration/Default, `T4` Liquidity Buffer Erosion, `T5` Market Shock `2.5 sigma` / Regime Shift, `T6` Cash Drag `> 0.03`, `T7` Periodic Review `20` sessions, `T8` Drawdown Tolerance Defense `0.85 * max_drawdown_tolerance`) and assigns `Level 0` (calm bypass), `Level 1` (`COUNTERFACTUAL_BASELINE`, 1 cycle, 1 revision), or `Level 2` (`ANALYST_LEVEL_2`, up to 2 cycles, `SuitabilityReport` injection, up to 2 evidence re-probes).
  - **`LangGraph` `StateGraph` (`graph.py`):** Compiles bounded stateful workflow (`Propose -> Challenge -> Respond -> Adjudicate -> Govern` with conditional edges enforcing hard cycle caps and immediate fast-path bypass to deterministic Governance rejection upon pre-deliberation hard constraint breaches).
  - **`ClientOrchestrator` (`orchestrator.py`):** Invokes isolated per-client `DeliberationState` runs with zero mutable cross-client shared state.
- **Verification Target (`tests/integration/test_d2_12_langgraph_workflow.py`):** Bounded termination under cyclic challenger mocks, Level 0 bypass speed/correctness, Level 1 single-cycle `ACCEPT_MODIFIED`, Level 2 `ANALYST_LEVEL_2` suitability injection, and zero cross-client leakage across sequential/concurrent accounts.

---

### Stage 2D — Event Backbone & Deterministic Simulation Loop

#### Deliverable `D2.13` — Dual-Mode `EventBus`, Outbox Relay & Optional Kafka KRaft
- **Files:** `src/apms/messaging/__init__.py`, `schemas.py`, `event_bus.py`, `outbox.py`, `kafka_producer.py`, `kafka_consumer.py`
- **Design Scope:**
  - **Causal Envelope (`schemas.py`):** Standardized event wrapper carrying `(simulation_run_id, client_id, client_event_seq, event_id, causation_id, topic, event_type, payload)`.
  - **Protocol-Identical `EventBus` (`event_bus.py`):** Abstract `EventBus` protocol implemented identically by `InMemoryEventBus` (`EVENT_BUS_BACKEND=memory`) and `KafkaEventBus` (`EVENT_BUS_BACKEND=kafka` over topics `market.events`, `portfolio.events`, `trade.proposals`, `trade.decisions`, `trade.executions`, `system.audit` partitioned by `client_id`).
  - **Transactional Outbox Relay (`outbox.py`):** Allocates monotonic per-client `client_event_seq` inside PostgreSQL at commit time; independent relay polls strictly **committed, unpublished** (`published_at IS NULL`) rows (`FOR UPDATE SKIP LOCKED` on PostgreSQL), awaits `EventBus.publish()` acknowledgement before stamping `published_at`, tracks bounded exponential retry backoff (`retry_count`, `last_error`), and prevents uncommitted mutations from ever being relayed.
  - **Consumer Deduplication & Sequence Continuity:** `processed_events` enforces `(consumer_group, event_id)` deduplication alongside per-client `client_event_seq` gap/out-of-order detection across multi-topic subscriptions (recognizing Kafka preserves ordering strictly per single topic partition, never globally across topics).
- **Verification Target (`tests/integration/test_d2_13_messaging.py`):** Tests duplicate message delivery (`0` double processing), simulated out-of-order cross-topic arrival & `client_event_seq` gap detection, uncommitted transaction isolation from outbox relay, bounded retry tracking, and parity between `InMemoryEventBus` and `KafkaEventBus` (live Kafka verified against `apache/kafka:3.7.0` container).

#### Deliverable `D2.14` — Deterministic Simulation Clock & 14-Step Engine Loop
- **Files:** `src/apms/simulation/__init__.py`, `clock.py`, `market.py`, `events.py`, `engine.py`
- **Design Scope:**
  - Executes the frozen **14-step chronological loop** (`dataset_specification/03_Market_Simulator_And_Events_Spec.md` Section 5.2): advancing `SimulationClock`, applying discrete corporate/market events (`events.py`), updating market snapshot/quotes (`market.py`), settling scheduled coupons/maturities/defaults, batch-revaluing all active portfolios, computing `RiskEngine` tick analytics once per session, evaluating `T1`–`T8` triggers, invoking `ClientOrchestrator` -> `PCAP` -> `ComplianceEngine` -> `ExecutionSimulator` only on triggered clients, persisting `portfolio_daily_snapshots`, logging Level 0 heartbeats, and flushing `AuditLedger` / `OutboxRelay`.
- **Verification Target (`tests/simulation/test_d2_14_mini_simulation.py`):** Executes an isolated 5-client, 20-session fixture end-to-end (including a synthetic downgrade, coupon payout, drift rebalance, stale quote deferral, and Level 0 calm sessions) verifying exact `NAV` conservation (`< 1e-6`), zero breaches, complete audit hash chain integrity, and identical outcomes across repeated seeded runs.

---

## 5. Comprehensive Verification & Validation (V&V) Plan

Every stage must satisfy four mandatory quality gates prior to advancing:

| Quality Gate | Tool / Scope | Pass Requirement |
| :--- | :--- | :--- |
| **Formatting & Static Lint** | `python -m ruff format --check src tests` & `python -m ruff check src tests` | Zero lint errors; `0` unused imports/ignores; `0` emojis or non-`APMS` branding strings |
| **Strict Static Typing** | `python -m mypy src` (`strict = true`) | `Success: no issues found` across all modules in `src/` |
| **Stage Unit, Governance & Simulation Tests** | `python -m pytest tests/ -v` | `100%` pass across isolated fixtures (`InMemoryEventBus` + SQLite + live PostgreSQL 16 + live Kafka when containers active) |
| **Architectural Boundary Audit** | AST / registry inspection tests | Zero circular imports; zero agent access to execution/auth tokens; zero `apms.data.generator` dependency in runtime `src/apms/{financial,governance,deliberation,agents}` |

### Fault-Injection & Adversarial Verification Matrix
- **Tampered `PCT` Injection:** Modify quantity/counterfactual after digest computation -> `ComplianceEngine` rejects (`PCT_DIGEST_MISMATCH`).
- **Forged / Replayed `AuthorizationToken`:** Submit invalid HMAC or reuse previously consumed token -> `ExecutionSimulator` raises `UnauthorizedExecutionError`.
- **Stale Version Race (`POL-012`):** Advance DB `portfolio_version` or `mandate_version` between `PCAP` and Governance -> returns `REQUIRES_REVISION` without ledger mutation.
- **Drawdown Breach De-Risking Asymmetry (`POL-010` + `T8`):** Trigger `DRAWDOWN_DEFENSE` -> risk-increasing BUY fails (`POL-010_DRAWDOWN_DEFENSE_RISK_INCREASE_BLOCKED`) while duration/risk-reducing SELL passes.
- **Messaging Replay & Out-of-Order Delivery:** Re-deliver `TRADE_AUTHORIZED` / `OutboxEvent` and invert cross-topic sequence -> `processed_events` deduplicates, `executions` enforces `(client_id, idempotency_key)` uniqueness, and `client_event_seq` detects out-of-order events safely.

---

## 6. Track 2 Independent Sign-Off Gate & Merge Protocol

Track 2 closes cleanly on `track-2-mas` **only when all criteria below pass simultaneously**:
1. Complete `D2.1`–`D2.14` implementation across `src/apms/{financial,governance,deliberation,agents,llm,messaging,simulation}/` with zero dependency on Track 1's 50-account dataset (`datasets/`).
2. `ruff format --check`, `ruff check`, and `mypy src` pass cleanly (`0` issues).
3. Full `pytest -v` passes with `0` failures across all Track 0, Track 1, and Track 2 tests (including live PostgreSQL 16 + Kafka parity test cleanly verified).
4. Mini-simulation (`D2.14`, 5 clients x 20 sessions) passes with `0` breaches, `0` unsuitable trades, `< 1e-6` `NAV` drift, and intact `verify_audit_chain()`.
5. Update AI Assistance Audit Log notes in `SUBMISSION.md` (Section 8) with any subtle bugs encountered during Track 2 construction.
6. Merge `track-2-mas` cleanly back into `main` (`git switch main && git merge --no-ff track-2-mas`), verify clean tests on `main`, and push `main` prior to cutting Track 3.
