# APMS - Autonomous Portfolio Management System: Complete Deliverables Plan

**Governing Specification Reference:** `APMS_Solution_Specification.md` (Section 14 & Cross-Cutting Technical Sections)  
**Problem & Evaluation Authority:** `The_Governing_Doc.md` (Problem Statement 5)  
**System Designation:** APMS - Autonomous Portfolio Management System (`APMS`)  

---

## 1. Execution Strategy: Dual-Workstream Independence and Convergence

To maximize modularity, isolate failure modes, and guarantee parallel progress without integration drift, the `APMS` implementation is structured around **two fundamental, independently solvable engineering sub-tasks** anchored by a thin upfront **Shared Contract Foundation (Track 0)** and united at a formal **Combined System Convergence & Evaluation Stage (Track 3)**:

1. **Track 0 — Shared Domain Contracts & Persistence Schema (Phase 1):** Freezes the canonical Pydantic v2 models, declarative policy IDs (`POL-001` through `POL-012`), dataset manifest schema, and PostgreSQL/Alembic schema up front so Sub-Task 1 and Sub-Task 2 build against identical typed interfaces.
2. **Track 1 — Fundamental Sub-Task 1: Synthetic Financial Data Environment & Scenario Oracle (Phase 2):** Executed and verified **100% independently** of the multi-agent system, grounded in `dataset_specification/`. Produces versioned, sub-seed-isolated, validated synthetic datasets (50 LP-feasible individualized client profiles, 36 instruments, `501` macro / `18,036` quote rows across 5 regimes and 17 discrete events, Day-0 compliant portfolios, and the 24-case Scenario Oracle) backed by a 5-Layer + Corporate-Action Data Validation Suite.
3. **Track 2 — Fundamental Sub-Task 2: Multi-Agent Portfolio Management, Governance & Execution Engine (Phases 3, 4, 5 & Messaging Core):** Executed and verified **100% independently** of Track 1's full dataset generator using deterministic unit/mock fixtures conforming to Track 0 contracts. Delivers the financial/accounting engine, `CVXPY` optimizer, counterfactual evaluator, Proof-Carrying Trades (`PCT`), zero-trust compliance gate, six logical agents, `PCAP v1.0` deliberation subgraph, and `EventBus` / simulation clock.
4. **Track 3 — Combined System Convergence, Evaluation, Dashboard & Submission Freeze (Phases 6, 7, 8):** Connects Track 1's frozen dataset artifacts directly into Track 2's runtime engine, runs the full 50-account two-year simulation, executes the 3-track benchmark & ablation evaluation suite, exposes the FastAPI/SSE + React observability dashboard, enforces strict container/dependency pinning, and validates Reference Profile 1 (Warm-Image Clean-Checkout) `make run` execution within 180 seconds.

### Workstream Dependency Graph

```mermaid
flowchart LR
    subgraph T0["Track 0: Shared Contracts (Phase 1)"]
        D01["D0.1 Domain Pydantic Schemas"]
        D02["D0.2 Policy Catalog POL-001..012"]
        D03["D0.3 PostgreSQL ORM & Alembic"]
    end

    subgraph T1["Track 1: Sub-Task 1 - Dataset Generation (Phase 2)"]
        D11["D1.1 Seed Config"]
        D12["D1.2 36 Instruments"]
        D13["D1.3 50 Clients & Day-0 Portfolios"]
        D14["D1.4 501-Snapshot 3-Layer Market & 17 Events"]
        D15["D1.5 5-Layer + Accounting Validator & Manifest"]
        D16["D1.6 24-Case Scenario Oracle"]
        D17["D1.7 Bulk DB Loader & Repos"]
    end

    subgraph T2["Track 2: Sub-Task 2 - Multi-Agent System (Phases 3-5)"]
        D2A["D2.1-D2.4 Pricing, Accounting, CVXPY, Exec"]
        D2B["D2.5-D2.8 Counterfactual, PCT, Compliance, Ledger"]
        D2C["D2.9-D2.12 LLM Protocols, 6 Agents, PCAP v1.0"]
        D2D["D2.13-D2.14 EventBus, Outbox Relay, SimClock"]
    end

    subgraph T3["Track 3: Combined Integration & Delivery (Phases 6-8)"]
        D31["D3.1-D3.2 E2E Wiring & Event Parity"]
        D32["D3.3-D3.4 3-Track Eval, Oracle, Ablation"]
        D33["D3.5-D3.6 FastAPI SSE & React Dashboard"]
        D34["D3.7-D3.9 Pinned Docker, 180s Run, SUBMISSION.md"]
    end

    D01 --> D02
    D01 --> D03
    D01 --> D11
    D02 --> D13
    D11 --> D12
    D12 --> D13
    D12 --> D14
    D13 --> D15
    D14 --> D15
    D15 --> D16
    D03 --> D17
    D15 --> D17

    D01 --> D2A
    D02 --> D2B
    D03 --> D2B
    D2A --> D2B
    D2B --> D2C
    D03 --> D2D
    D2C --> D2D

    D17 --> D31
    D2D --> D31
    D16 --> D32
    D31 --> D32
    D31 --> D33
    D32 --> D33
    D32 --> D34
    D33 --> D34
```

---

## 2. Track 0 — Shared Interface Contracts and Persistence Foundation (Phase 1)

Track 0 establishes the shared typed boundaries that permit Sub-Task 1 and Sub-Task 2 to be developed, tested, and signed off in strict isolation.

### Deliverable D0.1 — Canonical Domain Schemas & Runtime Configuration
- **Mapped Spec Phase:** Phase 1 (Task 1.1)
- **Target Artifacts:** `src/apms/config.py`, `src/apms/financial/schemas.py`, `src/apms/deliberation/schemas.py`, `src/apms/governance/schemas.py`, `src/apms/data/schemas.py`
- **Technical Scope:**
  - Define immutable/version-locked Pydantic v2 models matching `APMS_Solution_Specification.md` Sections 3.5, 4.2, 5.4, 6.1, 6.2, 6.3 and `dataset_specification/01_Data_Schemas_And_Dictionaries.md`: `Instrument` (including `is_diversified_fund`, nullable `credit_tier` on `EQUITY_ETF`, `base_liquidity_haircut`, schedule-driven `coupon_sessions`), `ClientProfile`, `ClientMandate` (including `max_drawdown_tolerance` and `max_stress_loss_tolerance`), `MandateContext`, `MarketAssessment`, `PortfolioState` (dirty-price `NAV` with operating cash `cash_balance` (`INS-CASH-01`), `holdings` including `INS-CASH-02` sweep, and informational `accrued_interest_breakdown`), `MarketSnapshot` (`policy_rate_pct`, `yield_2y_pct`, `yield_10y_pct`), `InstrumentQuote` (`convexity`, `coupon_cash_paid`, `principal_or_recovery_paid`, `default_recovery_ref_price`, `liquidity_factor`, `quote_as_of_session`, `quote_age_sessions`), `MarketEvent`, `EvidenceRecord`, `StructuredClaim`, `InvestmentProposal`, `SuitabilityReport`, `Challenge`, `ChallengeResponse`, `AdjudicationResult`, `CounterfactualResult` (including `pre_drawdown`, `post_stressed_drawdown`, `pre_issuer_weights`, `pre_sector_weights`, `estimated_spread_cost_bps`, `estimated_net_yield`), `ProofCarryingTrade` (with `suitability_verification_mode` and nullable `suitability_report_id`), `PolicyEvaluationRecord`, `ComplianceCheck`, `AuthorizationToken`, `Order`, `Execution` (signed `realized_pnl`), `AuditLedgerRecord`, and `ScenarioSpec`.
  - Implement typed `Settings` in `src/apms/config.py` covering deterministic trigger defaults (`approach_limit_ratio = 0.90`, `shock_zscore_threshold = 2.5`, `cash_drag_threshold = 0.03`, `periodic_review_interval = 20`, `drawdown_warning_ratio = 0.85`, `min_rebalance_notional_pct = 0.01`, `max_execution_staleness_sessions = 0`, `stress_rate_shock_bps = 100`, `stress_spread_shock_bps = 150`), DB DSN, isolated `APMS_AUTH_HMAC_SECRET`, optional Kafka bootstrap servers, and first-class `EVENT_BUS_BACKEND` selector (`memory` or `kafka`).
- **Acceptance Criteria:**
  - Zero circular imports across packages.
  - Unit tests verify conditional nullability (`credit_tier` `1..10` on debt or `null` on `EQUITY_ETF`), `ProofCarryingTrade` mutual consistency (`suitability_report_id` non-null iff `ANALYST_LEVEL_2`), non-negative quantities/cash, asset weights summing to `1.0 ± 1e-6`, signed `realized_pnl`, and strict enum validation.

### Deliverable D0.2 — Declarative Compliance Policy Catalog (`POL-001` through `POL-012`)
- **Mapped Spec Phase:** Phase 1 (Task 1.2)
- **Target Artifacts:** `src/apms/governance/policies.py`
- **Technical Scope:**
  - Encode the 12 machine-readable policy specifications (`POL-001` Restricted Asset/Category through `POL-012` Optimistic Version & State Lock) with version tags (`policy_version = "1.0.0"`), explicit `max_drawdown_tolerance` `DRAWDOWN_DEFENSE` logic inside `POL-010` (blocking risk-increasing trades at `>= 0.85 * max_drawdown_tolerance` or in market breach while permitting risk-reducing sells), canonical reason codes (e.g., `POL-004_ISSUER_EXPOSURE_EXCEEDED`), and structured `PolicyEvaluationRecord` outputs (`PASS`, `FAIL`, `DEFER`, `REQUIRES_REVISION`).
- **Acceptance Criteria:**
  - Every policy ID (`POL-001`–`POL-012`) maps to a pure, stateless evaluation signature usable independently by Track 1's Day-0 validator (`POL-001`–`POL-010`) and Track 2's Compliance Gate; unit tests prove `POL-010` `DRAWDOWN_DEFENSE` rejects risk-increasing trades while permitting de-risking sells.

### Deliverable D0.3 — Authoritative PostgreSQL ORM Schema & Initial Alembic Migrations
- **Mapped Spec Phase:** Phase 1 (Task 1.2)
- **Target Artifacts:** `src/apms/db/models.py`, `src/apms/db/session.py`, `src/apms/db/migrations/`
- **Technical Scope:**
  - Implement SQLAlchemy 2.0 ORM models across all 9 domains defined in Section 9.1 of `APMS_Solution_Specification.md`:
    1. Client & Mandates (`clients`, `client_mandates` keyed by `(client_id, mandate_version)`, `client_restrictions`)
    2. Instruments (`issuers`, `instruments`, `instrument_rating_history`)
    3. Market Data (`market_snapshots`, `instrument_prices`, `market_events`)
    4. Portfolios (`portfolios` with `portfolio_version`, `holdings`, `portfolio_daily_snapshots`)
    5. PCAP Deliberation (`deliberations`, `proposals`, `challenges`, `challenge_responses`, `evidence_records`, `claim_assessments`, `adjudications`)
    6. Governance & PCT (`policies`, `proof_carrying_trades` with `suitability_verification_mode` and nullable `suitability_report_id`, `compliance_checks`, `authorizations` with `token_id`, `expires_at_session`, `consumed_at`)
    7. Execution & Events (`orders`, `executions` with `UNIQUE(client_id, idempotency_key)` and signed `realized_pnl`, `outbox_events` with `client_event_seq`, `causation_id`, `retry_count`, `last_error`, `published_at`, `processed_events`)
    8. Simulation & Eval (`simulation_runs`, `evaluation_reports`, `ablation_results`, `scenario_results`)
    9. Audit Ledger (`audit_ledger` append-only sequence with `prev_hash`, `record_hash`)
  - Generate and verify clean Alembic `upgrade head` and `downgrade base` migrations.
- **Acceptance Criteria:**
  - Migrations execute cleanly on an empty PostgreSQL 16 instance; uniqueness, check, and foreign-key constraints are enforced at DB level.

### Track 0 Sign-Off Gate (Unlocks Parallel Track 1 & Track 2 Execution)
- `D0.1`, `D0.2`, and `D0.3` unit and migration tests pass cleanly.
- Schema contracts and `POL-001`–`POL-012` signatures are frozen so Sub-Task 1 and Sub-Task 2 proceed concurrently with zero shared state dependencies.

---

## 3. Track 1 — Fundamental Sub-Task 1: Synthetic Dataset Generation & Scenario Oracle (Phase 2)

**Sub-Task Independence Guarantee:** Track 1 produces a self-contained, seed-reproducible financial world and ground-truth scenario library. Every deliverable below executes via standalone CLI/Python modules and is empirically validated by `tests/simulation/` without importing or running any LangGraph agent or deliberation module.

### Deliverable D1.1 — Deterministic Generator Configuration & Seed Orchestrator
- **Mapped Spec Phase:** Phase 2 (Task 2.1)
- **Target Artifacts:** `datasets/generator_config/default_v1.yaml`, `src/apms/data/generator/config.py`, `src/apms/data/generator/cli.py`
- **Technical Scope:**
  - Define immutable generator configuration (`ROOT_SEED = 20261203`, `DATA_SCHEMA_VERSION = "1.0.0"`, `num_clients = 50`, `num_instruments = 36`, `num_sessions = 500`, `start_date = "2025-01-01"`).
  - Derive 7 independent SHA-256 domain sub-seeds (`INSTRUMENT`, `CLIENT`, `PORTFOLIO`, `MARKET_FACTOR`, `IDIOSYNCRATIC`, `EVENT`, `SCENARIO`) so modifying one generator stream never alters another's random draws.
- **Acceptance Criteria:**
  - Running the CLI generator twice with identical config produces identical `dataset_content_sha256` digests across all data artifacts.

### Deliverable D1.2 — Fixed-Income-Dominant Instrument Master Dataset (36 Instruments, 13 Issuers)
- **Mapped Spec Phase:** Phase 2 (Task 2.1)
- **Target Artifacts:** `src/apms/data/generator/instruments.py`, `datasets/instruments/instruments_v1.json`
- **Technical Scope:**
  - Generate 36 validated instruments across 13 issuers and 6 classes (`28` direct cash/MM/bonds + `4` bond ETFs + `4` equity ETFs) conforming strictly to `dataset_specification/02_Universe_And_Client_Population_Spec.md`:
    - `2` Cash Equivalents (`INS-CASH-01` operating cash ledger vs `INS-CASH-02` overnight sweep fund in `holdings`), `4` Money-Market Instruments, `8` Government Securities, `14` Corporate Bonds (`INS-CORP-01` maturing at `360`; `ISS-FIN-B` holding `AA` `INS-CORP-04` and `A` `INS-CORP-07`), `4` Bond ETFs (`is_diversified_fund = true`), `4` Equity ETFs (`is_diversified_fund = true`, `credit_tier = null`).
  - Precompute deterministic `ACT/365F` business-calendar `coupon_sessions` schedules, par values, `base_liquidity_haircut`, minimum lot sizes, and base spreads.
- **Acceptance Criteria:**
  - Every instrument validates against `Instrument` schema; issuer-to-instrument mapping matches `dataset_specification/02_Universe_And_Client_Population_Spec.md` 1:1.

### Deliverable D1.3 — 50 Heterogeneous Client Profiles, Versioned Mandates & Day-0 Portfolios
- **Mapped Spec Phase:** Phase 2 (Task 2.1)
- **Target Artifacts:** `src/apms/data/generator/clients.py`, `src/apms/data/generator/portfolios.py`, `datasets/clients/clients_v1.json`, `datasets/clients/initial_portfolios_v1.json`
- **Technical Scope:**
  - Construct 50 individualized accounts across 5 segments (`12 / 10 / 12 / 10 / 6`) with explicit `target <= max_cap - 0.03` safety margin, `max_drawdown_tolerance`, `max_stress_loss_tolerance`, all mandatory edge-case archetypes (`Section 2.2` of `02_Universe_And_Client_Population_Spec.md`), and two mid-run `mandate_version = 2` transitions (`CLT-025` at Session `180`, `CLT-015` at Session `300`).
  - Execute explicit LP feasibility solve across the full constraint polytope (including `POL-004`, `POL-005`, `POL-006`, `POL-009`, and `POL-010` stress-loss bounds) for all 52 mandate versions (`v1` + `v2`) before accepting any mandate.
  - Execute the deterministic 8-step Day-0 initialization contract (post-rounding metric recalculation, residual adjustment, `cost_basis_dirty_price`, `POL-001`–`POL-010` verification).
- **Acceptance Criteria:**
  - Constraint diversity checks (`VAL-STA-05`: `min_dist > 0.02`, segment separation) and `52 / 52` LP feasibility (`VAL-CRD-04`) pass.
  - All 50 post-rounding Day-0 portfolios pass `POL-001`–`POL-010` with zero initial breaches and exact dirty-price `NAV` reconciliation.

### Deliverable D1.4 — Three-Layer Correlated 501-Snapshot Market & 17-Event Generator
- **Mapped Spec Phase:** Phase 2 (Task 2.2)
- **Target Artifacts:** `src/apms/data/generator/market.py`, `src/apms/data/generator/events.py`, `datasets/market/macro_snapshots_v1.parquet`, `datasets/market/instrument_quotes_v1.parquet`, `datasets/market/market_events_v1.json`
- **Technical Scope:**
  - **Layer A (Factor-Correlated Dynamics & DCF Bond Pricing):** Orthogonal innovations $`\boldsymbol{\varepsilon}_t \sim \mathcal{N}(\mathbf{0}, \mathbf{I}_6)`$ -> correlated factors $`\mathbf{z}_t = \mathbf{L}_{R_t}\boldsymbol{\varepsilon}_t`$ driving 3-node yield curve (`policy_rate_pct`, `yield_2y_pct`, `yield_10y_pct`), tier/sector spreads (explicit `1e-4` bps-to-decimal scaling and `tier_stress_mult = 1.40` for `TIER_3_LOW` under `CREDIT_LIQUIDITY_STRESS`), deterministic DCF bond pricing (`credit_tier == 10` bypassed) with frozen `scipy.optimize.brentq` YTM solver (`[0.0001, 1.0000]`, `xtol=1e-10`, `maxiter=100`, single fallback `[-0.05, 5.00]`), discount MM pricing, positivity-preserving exponential compounding (`exp(r)`) for `BOND_ETF` and `EQUITY_ETF` (zero artificial price floor clamping), dynamic `liquidity_factor` $`h_{i,t}`$, and `effective_spread_bps`.
  - **Layer B (5 Macroeconomic Regimes across `501` snapshots `0..500`):** Exact verified positive-definite $6 \times 6$ matrices and numerical parameters from `dataset_specification/03_Market_Simulator_And_Events_Spec.md`, with splits `DEV (1–250)`, `VAL (251–375)`, `EVAL (376–500)`.
  - **Layer C (17 Discrete Cascading Events + Schedule-Driven Corporate Actions):** Pre-registered `EVT-001`–`EVT-017` executed per the frozen 14-step session chronology, including schedule-driven `ACT/365F` period coupon cash (`coupon_cash_paid`), maturities (`principal_or_recovery_paid` at `120`, `240`, `360`), immediate default recovery settlement (`EVT-015`, `recovery = 0.45`, `default_recovery_ref_price`), universal return `CashFlowPaid` identity, and stale-quote price freezing (`quote_as_of_session`, `quote_age_sessions`).
- **Acceptance Criteria:**
  - Exact `501` macro rows and `18,036` quote rows generated via vectorized NumPy/Arrow with zero non-finite values; controlled `+100 bps` rate-shock test and all empirical correlation/volatility checks pass.

### Deliverable D1.5 — Five-Layer + Corporate-Action Validation Suite & Manifest
- **Mapped Spec Phase:** Phase 2 (Task 2.2)
- **Target Artifacts:** `src/apms/data/validation/structural.py`, `financial.py`, `statistical.py`, `temporal.py`, `cross_domain.py`, `accounting.py`, `runner.py`, `datasets/manifest.json`
- **Technical Scope:**
  - Implement all validation checks specified in `dataset_specification/04_Validation_Metrics_And_Oracle_Spec.md` (`VAL-STR-01..04`, `VAL-FIN-01..04`, `VAL-STA-01..05`, `VAL-TMP-01..03`, `VAL-CRD-01..04`, `VAL-ACT-01..07`), including schema-driven conditional nullability, strict PD matrix verification ($`\lambda_{\min} \ge 10^{-4}`$), and continuous corporate-action cash/NAV parity.
  - Emit `datasets/manifest.json` storing `config_sha256`, `root_seed`, `derived_sub_seeds`, exact counts, artifact SHA-256 table (excluding `manifest.json` itself), canonical `dataset_content_sha256`, and non-deterministic `generated_utc` metadata.
- **Acceptance Criteria:**
  - Validation suite exits `0` on `v1` dataset and fails deterministically under negative corruption tests.

### Deliverable D1.6 — Independent 24-Case Adversarial Scenario Oracle (`SCN-001`–`SCN-024`)
- **Mapped Spec Phase:** Phase 2 (Task 2.3)
- **Target Artifacts:** `src/apms/data/generator/scenarios.py`, `datasets/scenarios/oracle_scenarios_v1.json`
- **Technical Scope:**
  - Author all 24 ground-truth scenarios (`SCN-001`..`SCN-024`) conforming to `dataset_specification/04_Validation_Metrics_And_Oracle_Spec.md` Part B across Normal (`001–004`), Adverse Market (`005–008`), Suitability (`009–013`), Operational/Adversarial (`014–018`), and 6 unambiguous `PCAP` Quality (`019–024`, including `SCN-024` policy-compliant `INS-CORP-10` blocked strictly by unresolved `CRITICAL` decision-quality/sector-shock challenge) cases.
  - Compute all expected post-trade metrics (`issuer_weight`, `liquidity_ratio`, `duration`, `stress_loss`, fixed 4-part `MPI` improvement thresholds, and `PRR` hazard blocks) using standalone closed-form oracle arithmetic independent of `src/apms/governance/`.
- **Acceptance Criteria:**
  - Every scenario passes Track 0 schema validation and defines unambiguous numerical ground truth.

### Deliverable D1.7 — High-Speed Bulk Loader & Data Repositories
- **Mapped Spec Phase:** Phase 2 (Bridge Deliverable)
- **Target Artifacts:** `src/apms/data/repositories/loader.py`, `client_repo.py`, `market_repo.py`, `portfolio_repo.py`
- **Technical Scope:**
  - Implement `dataset_content_sha256`-verified bulk loading from `datasets/` into PostgreSQL via `COPY` / chunked batches (`batch_size = 2,000`).
  - Provide clean typed repositories enforcing client isolation and optimistic version checks (`WHERE portfolio_version = :expected_version`).
- **Acceptance Criteria:**
  - Bulk load completes cleanly; tampered dataset checksum aborts load immediately.

### Track 1 Independent Sign-Off Gate (Sub-Task 1 Complete)
- Standalone execution of `src/apms/data/generator/cli.py` produces deterministic artifacts with identical `dataset_content_sha256` across repeated runs.
- All 5 validation layers + 7 corporate-action checks (`VAL-ACT-01..07`) pass across 50 clients, 36 instruments, `501` macro / `18,036` quote rows, and 24 Scenario Oracle specs without importing `src/apms/agents/` or `src/apms/deliberation/`.
- Bulk PostgreSQL load completes cleanly and verifies foreign-key, LP feasibility, and Day-0 `NAV` invariants.

---

## 4. Track 2 — Fundamental Sub-Task 2: Multi-Agent System, Governance & Simulation Engine (Phases 3, 4, 5 & Messaging)

**Sub-Task Independence Guarantee:** Track 2 implements the complete financial calculation core, independent deterministic compliance gate, six logical agents, `PCAP v1.0` LangGraph deliberation engine, and event/simulation backbone. Every deliverable is verified independently against minimal, deterministic in-memory/test PostgreSQL fixtures (`tests/unit/`, `tests/financial/`, `tests/governance/`) without requiring the full Track 1 50-account / 500-session dataset.

### Stage 2A — Deterministic Financial, Accounting & Execution Core (Phase 3)

#### Deliverable D2.1 — Pricing, Accrual & Corporate Action Processor
- **Mapped Spec Phase:** Phase 3 (Task 3.1)
- **Target Artifacts:** `src/apms/financial/pricing.py`
- **Technical Scope:**
  - Implement clean/dirty DCF bond pricing, frozen `brentq` YTM solver, positivity-preserving `exp(r)` fund compounding, `ACT/365F` calendar-day coupon accrual calculations, schedule-driven period coupon cash distribution (`Par * coupon_rate * CalendarDays(D_last, D_t) / 365`) + AI reset, bond maturity principal settlement + position zeroing, and immediate deterministic default cash recovery settlement (`0.45 * Par`, `credit_tier == 10` DCF bypass).
  - Implement regime-aware effective bid-ask spread calculation (`effective_spread_bps`).
- **Acceptance Criteria:**
  - Unit tests verify exact coupon payouts, maturity liquidation math, default write-downs, and clean/dirty parity across edge dates.

#### Deliverable D2.2 — Vectorized Portfolio Valuation & Accounting Conservation Engine
- **Mapped Spec Phase:** Phase 3 (Task 3.1)
- **Target Artifacts:** `src/apms/financial/portfolio.py`, `src/apms/financial/accounting.py`
- **Technical Scope:**
  - Implement vectorized NumPy batch valuation across $N$ client portfolios per tick, computing `NAV = Cash + Sum(Q * P_dirty)`, asset-class/non-diversified-issuer/sector weights, portfolio duration, `HHI`, dynamic liquidity-adjusted reserve $`L_{c,t}`$, and rolling peak drawdown.
  - Enforce hard accounting assertions (`|NAV - (Cash + Sum(Q*P_dirty))| < 1e-6` and `Cash >= 0`, `Q >= 0`).
- **Acceptance Criteria:**
  - Property-based tests (`hypothesis` or randomized valid trade sequences) confirm zero accounting drift across 1,000+ random buys, sells, coupons, and maturities.

#### Deliverable D2.3 — Risk Analytics & `CVXPY` Constrained Optimizer with Feasibility Fallback
- **Mapped Spec Phase:** Phase 3 (Task 3.2)
- **Target Artifacts:** `src/apms/financial/risk.py`, `src/apms/financial/optimization.py`
- **Technical Scope:**
  - Implement rolling EWMA/sample return, volatility, covariance estimator, Sharpe/Sortino/max-drawdown metrics, and one-step stress drawdown calculators (`+100 bps` rate shock, `+150 bps` spread shock).
  - Implement the convex QP rebalancing model (`CVXPY`, pre-parameterized via DPP and consuming per-tick globally cached `mu_t`/`Sigma_t`) subject to client feasible polytope $`\mathcal{W}_c`$, turnover penalty, and `min_rebalance_notional_pct` trade suppression, prioritizing risk-reducing/liquidity-raising sells whenever `DRAWDOWN_DEFENSE` (`T8`) is active.
  - Implement deterministic feasibility-projection fallback for edge states where exogenous downgrades leave a portfolio temporarily outside constraints (prioritizing minimum-cost sell-downs to restore compliance).
- **Acceptance Criteria:**
  - Solver returns mandate-feasible target weights across all 5 risk archetypes; infeasible initial states trigger the projection fallback and cleanly generate compliant sell-down orders.

#### Deliverable D2.4 — Idempotent Simulated Execution Engine
- **Mapped Spec Phase:** Phase 3 (Task 3.2)
- **Target Artifacts:** `src/apms/simulation/execution.py`
- **Technical Scope:**
  - Implement `ExecutionSimulator` inside a `SELECT ... FOR UPDATE` PostgreSQL transaction verifying an unconsumed HMAC-SHA256 `AuthorizationToken` against the Governance-boundary secret (`APMS_AUTH_HMAC_SECRET`), live DB state locks, and `PCT` `payload_sha256`, atomically stamping `consumed_at = NOW() WHERE consumed_at IS NULL` before mutating any ledger state.
  - Apply regime-adjusted slippage and brokerage fees, increment `portfolio_version`, update holdings/cash/signed `realized_pnl = Q_settled * (net_settlement_price_per_unit - cost_basis_dirty_price)` and unrealized PnL, and insert `executions` with `UNIQUE(client_id, idempotency_key)` protection.
- **Acceptance Criteria:**
  - Attempting to execute without an `AuthorizationToken` raises an unbypassable `UnauthorizedExecutionError`.
  - Re-submitting an identical `(client_id, idempotency_key)` yields a clean no-op with zero duplicate ledger impact.

### Stage 2B — Transaction Governance, Counterfactuals & Proof-Carrying Trades (Phase 4)

#### Deliverable D2.5 — Deterministic Counterfactual Portfolio Evaluator
- **Mapped Spec Phase:** Phase 4 (Task 4.1)
- **Target Artifacts:** `src/apms/governance/counterfactual.py`
- **Technical Scope:**
  - Build pure, side-effect-free `CounterfactualEvaluator` operating on an isolated copy of `PortfolioState` to produce `CounterfactualResult` (pre/post `NAV`, `Cash`, `rolling_drawdown` / `stressed_drawdown`, dynamic `liquidity_ratio` $`L_{c,t}`$, `Duration`, `HHI`, asset-class/pre-post issuer/pre-post sector weights, spread/fee bps costs, expected net yield, and `+100/+150 bps` stress drawdowns).
  - Callable both during `PCAP` deliberation (by `Challenger` and `Adjudicator`) and independently inside the final Compliance Gate.
- **Acceptance Criteria:**
  - Zero mutation of source `PortfolioState`; calculated post-trade metrics match post-execution accounting to `< 1e-6`.

#### Deliverable D2.6 — Proof-Carrying Trade (`PCT`) Assembler & Cryptographic Integrity Verifier
- **Mapped Spec Phase:** Phase 4 (Task 4.2)
- **Target Artifacts:** `src/apms/governance/proof_carrying_trade.py`
- **Technical Scope:**
  - Package selected proposal, state version locks (`mandate_version`, `portfolio_version`, `market_snapshot_id`, `policy_version`), deliberation evidence lineage, counterfactual snapshot, and `suitability_verification_mode` (`COUNTERFACTUAL_BASELINE` with `suitability_report_id = None` vs `ANALYST_LEVEL_2` with non-null `UUID`) into `ProofCarryingTrade`.
  - Compute canonical SHA-256 `payload_sha256` over deterministic canonical JSON serialization (`sort_keys=True, separators=(",", ":"), ensure_ascii=True`, normalized `Decimal` rounding `1e-8`) of immutable `PCT` fields (explicitly excluding `payload_sha256`, `compliance_status`, `policy_check_results`, and `authorization_token`); implement independent digest verification at gate entry.
- **Acceptance Criteria:**
  - Modifying any field (quantity, price, client ID, evidence reference, or self-reported flag) invalidates `payload_sha256` and causes immediate Gate rejection.

#### Deliverable D2.7 — Independent Zero-Trust Compliance Gate & Single-Use Authorization Engine
- **Mapped Spec Phase:** Phase 4 (Task 4.2)
- **Target Artifacts:** `src/apms/governance/compliance.py`, `src/apms/governance/authorization.py`
- **Technical Scope:**
  - Implement zero-trust `ComplianceEngine` that fetches committed `ClientMandate`, `PortfolioState`, `Instrument`, and `MarketSnapshot` directly from DB, verifies `payload_sha256` and `suitability_verification_mode` consistency, **independently recomputes** counterfactual post-trade exposures, and evaluates all 12 rules (`POL-001`–`POL-012`, including `POL-010` `max_drawdown_tolerance` `DRAWDOWN_DEFENSE` enforcement).
  - Implement HMAC-SHA256 single-use `AuthorizationToken` issuer (`authorization.py`) using the Governance-exclusive `APMS_AUTH_HMAC_SECRET` bound to `(token_id, pct_id, payload_sha256, trade_id, client_id, portfolio_version, mandate_version, market_snapshot_id, expires_at_session)` only when all 12 rules pass.
- **Acceptance Criteria:**
  - Dedicated `tests/governance/` tests verify every single policy (`POL-001` through `POL-012`, including market drawdown breach allowing de-risking sells while blocking risk-increasing buys), forged/replayed token rejection, optimistic version mismatch rejection, stale snapshot deferral, and rejection of tampered `PCT`s falsely claiming `PASS`.

#### Deliverable D2.8 — Append-Only Hash-Chained Audit Ledger
- **Mapped Spec Phase:** Phase 4 (Task 4.2)
- **Target Artifacts:** `src/apms/governance/audit_ledger.py`
- **Technical Scope:**
  - Implement append-only repository writing every monitoring, proposal, challenge, adjudication, compliance verdict, execution, and rejection event with `record_hash_n = SHA256(record_hash_{n-1} || canonical_json(payload_n))`.
  - Expose chain-verification utility `verify_audit_chain()` checking cryptographic continuity across all records.
- **Acceptance Criteria:**
  - Chain verification passes on full event streams and detects simulated row modification or deletion inside PostgreSQL.

### Stage 2C — Multi-Agent Ecosystem & `PCAP v1.0` Deliberation Protocol (Phase 5)

#### Deliverable D2.9 — Future-Compatible `ReasoningProvider` Protocols & Deterministic MVP Backings
- **Mapped Spec Phase:** Phase 5 (Task 5.1)
- **Target Artifacts:** `src/apms/llm/interface.py`, `src/apms/llm/deterministic.py`
- **Technical Scope:**
  - Implement Python `Protocol` definitions (`MandateExtractorProtocol`, `MarketNarrativeProviderProtocol`, `DecisionExplainerProtocol`) and MVP deterministic implementations (`DeterministicRuleMandateParser`, `DeterministicRegimeNarrator`, `TemplateAuditExplainer`) adhering strictly to verified evidence IDs.
- **Acceptance Criteria:**
  - Full agent suite runs offline with zero external LLM API keys and satisfies schema contracts identically across runs.

#### Deliverable D2.10 — Six Specialized Logical Agents & Least-Privilege Tool Registries
- **Mapped Spec Phase:** Phase 5 (Task 5.2)
- **Target Artifacts:** `src/apms/agents/client_agent.py`, `market_analyst.py`, `portfolio_manager.py`, `risk_suitability.py`, `challenger.py`, `adjudicator.py`
- **Technical Scope:**
  - Implement all six logical roles with isolated tool registries ensuring no proposing/deliberating agent can invoke execution or compliance authorization functions:
    - `client_agent`: resolves `MandateContext` & remaining horizon bounds.
    - `market_analyst`: produces `MarketAssessment` (regimes, spread/rate alerts, liquidity flags, impacted accounts).
    - `portfolio_manager`: runs `OptimizationService` to propose `InvestmentProposal (v1)` (or `HOLD`) with `StructuredClaim`s + `assumptions` + `alternatives_considered`, and handles Stage 3 `ChallengeResponse` / `v2` revisions.
    - `risk_suitability`: produces mandatory pre-adjudication `SuitabilityReport` during Level 2 Enhanced Challenges (`suitability_verification_mode = "ANALYST_LEVEL_2"`); Level 1 establishes suitability deterministically via counterfactual stress checks paired with Challenger's `SUITABILITY` probe (`"COUNTERFACTUAL_BASELINE"`).
    - `challenger`: executes independent raw-data verification across all 6 challenge axes (`EVIDENCE`, `ASSUMPTION`, `MARKET`, `PORTFOLIO`, `SUITABILITY`, `ALTERNATIVE`), computing independent counterfactuals and concrete peer alternatives.
    - `adjudicator`: implements claim evaluation and non-compensatory resolution.
- **Acceptance Criteria:**
  - Architectural tests inspect bound tool lists per agent and fail if any agent possesses execution/authorization privileges; `Challenger` tests prove it catches intentionally injected concentration/liquidity errors even when `PM` summary claims safety.

#### Deliverable D2.11 — `PCAP v1.0` Protocol Modules: Evidence, Scoring & Resolution
- **Mapped Spec Phase:** Phase 5 (Task 5.3)
- **Target Artifacts:** `src/apms/deliberation/proposal.py`, `challenge.py`, `response.py`, `evidence.py`, `scoring.py`, `resolution.py`
- **Technical Scope:**
  - Implement `EvidenceRegistry` validating `payload_digest` and `freshness_age_sessions`.
  - Implement 6-dimension claim scoring ($V, R, F, A, M, \text{Independence}$) with $E = 0.25V + 0.20R + 0.15F + 0.20A + 0.20M$, claim deduplication preventing echo-chamber inflation, non-compensatory `CRITICAL` hard-breach veto rules, and `ACCEPT_MODIFIED` constructive preference when revision improves counterfactual metrics without regression.
- **Acceptance Criteria:**
  - Unit tests prove: (a) duplicate claims do not increase score; (b) critical restriction challenges cannot be averaged away by high yield claims; (c) missing critical evidence forces `DEFER`.

#### Deliverable D2.12 — `LangGraph` Bounded Workflow Subgraph & 3-Tier Trigger Classifier
- **Mapped Spec Phase:** Phase 5 (Task 5.3)
- **Target Artifacts:** `src/apms/deliberation/state.py`, `graph.py`, `triggers.py`, `src/apms/agents/orchestrator.py`
- **Technical Scope:**
  - Implement `DeliberationState` `TypedDict` and `LangGraph` `StateGraph` wiring `Propose -> Challenge -> Respond -> Adjudicate -> Govern` with conditional edges enforcing Level 0 (bypass), Level 1 (max 1 cycle, 1 revision, `suitability_verification_mode = "COUNTERFACTUAL_BASELINE"`), and Level 2 (max 2 cycles, `Risk & Suitability` injection yielding `ANALYST_LEVEL_2`, max 2 targeted evidence probes).
  - Implement `TriggerEvaluator` for all 8 triggers (`T1`–`T8`, adding `T8` Drawdown Tolerance Defense at `DD_{c,t} >= 0.85 * max_drawdown_tolerance`) aligned with the 14-step session chronology and level assignment (`Level 0` / `1` / `2`).
  - Enforce hard-violation fast-path: detected `POL` breaches skip pointless negotiation straight to deterministic rejection logging.
- **Acceptance Criteria:**
  - StateGraph execution tests confirm bounded termination across cyclic adversarial mocks, zero cross-client leakage across concurrent/sequential invocations, and deterministic Level 0 skipping on calm accounts.

### Stage 2D — Event Backbone & Simulation Clock (Pre-Integration Core)

#### Deliverable D2.13 — `EventBus` Abstraction, Transactional Outbox & Kafka Integration
- **Mapped Spec Phase:** Phase 6 (Task 6.1)
- **Target Artifacts:** `src/apms/messaging/event_bus.py`, `kafka_producer.py`, `kafka_consumer.py`, `outbox.py`, `schemas.py`
- **Technical Scope:**
  - Implement unified `EventBus` protocol with two first-class, protocol-identical implementations: `InMemoryEventBus` (`EVENT_BUS_BACKEND=memory` for unit/CI testing, offline runs, and lightweight execution) and optional `KafkaEventBus` (`EVENT_BUS_BACKEND=kafka`, single-node KRaft topics `market.events`, `portfolio.events`, `trade.proposals`, `trade.decisions`, `trade.executions`, `system.audit` partitioned by `client_id`). Kafka provides per-partition ordering **only within a single topic** (never across multiple topics), so every event carries PostgreSQL-allocated `client_event_seq` + `causation_id`, consumers verify sequence continuity, and PostgreSQL row-version locks remain sole state-ordering authority.
  - Implement transactional `OutboxRelay` reading **only committed, unpublished** (`published_at IS NULL`) rows from `outbox_events` after transaction commit, awaiting broker ack before stamping `published_at`, enforcing bounded retry backoff (`retry_count`, `last_error`), and tracking consumer deduplication via `processed_events`.
- **Acceptance Criteria:**
  - Tests simulate consumer crashes, out-of-order cross-topic deliveries, and duplicate Kafka deliveries; zero double-processing occurs, sequence gaps trigger recovery/alerting, and per-partition ordering + PostgreSQL version invariants hold.

#### Deliverable D2.14 — Deterministic Simulation Clock & Daily Engine Loop
- **Mapped Spec Phase:** Phase 6 (Task 6.2)
- **Target Artifacts:** `src/apms/simulation/clock.py`, `market.py`, `events.py`, `engine.py`
- **Technical Scope:**
  - Implement daily chronological simulation loop following the frozen 14-step chronology in `dataset_specification/03_Market_Simulator_And_Events_Spec.md`: advancing `SimulationClock`, applying discrete corporate/market events, triggering vectorized revaluation of all portfolios, running `TriggerEvaluator`, invoking `Orchestrator` only for triggered accounts, and logging monitoring heartbeats.
- **Acceptance Criteria:**
  - End-to-end mini-simulation over a 5-client, 20-session fixture completes deterministically with exact accounting parity and complete audit trail.

### Track 2 Independent Sign-Off Gate (Sub-Task 2 Complete)
- All `tests/unit/`, `tests/financial/`, and `tests/governance/` suites pass against isolated mock/minimal fixtures with zero dependency on Track 1 generated datasets.
- Zero-trust Compliance Gate passes positive controls and rejects every synthetic violation (`POL-001`–`POL-012`, including `POL-010` `DRAWDOWN_DEFENSE` asymmetric risk filtering), tampered `PCT`, stale snapshot, version mismatch, forged/replayed `AuthorizationToken` (`APMS_AUTH_HMAC_SECRET` isolation + atomic `consumed_at`), and duplicate execution key.
- `PCAP v1.0` bounded LangGraph workflow demonstrates Level 0 bypass, Level 1 single-cycle revision (`COUNTERFACTUAL_BASELINE`, `ACCEPT_MODIFIED`), Level 2 enhanced challenge (`ANALYST_LEVEL_2`), and non-compensatory `CRITICAL` vetoes, while confirming dual-mode `InMemoryEventBus` / `KafkaEventBus` readiness.

---

## 5. Track 3 — Combined System Convergence, Evaluation, Dashboard & Submission Freeze (Phases 6, 7, 8)

Track 3 integrates Track 1's frozen synthetic environment with Track 2's multi-agent & governance ecosystem and produces all empirical proof, observability views, and reproducible packaging.

### Stage 3A — Cross-Track Integration & Parity Validation (Phase 6)

#### Deliverable D3.1 — Combined `Dataset -> Engine -> Governance -> Ledger` Pipeline
- **Mapped Spec Phase:** Phase 6 (Task 6.2)
- **Target Artifacts:** `src/apms/main.py` (CLI orchestration entrypoint)
- **Technical Scope:**
  - Wire Track 1's `datasets/` bulk loader directly into Track 2's `SimulationEngine`, running all **50 distinct client accounts** across all **500 trading sessions** with `PCAP v1.0`, counterfactual evaluation, `PCT` assembly, deterministic governance, and hash-chained auditing active.
- **Acceptance Criteria:**
  - Full 50-account, 500-session combined simulation completes cleanly with `0` compliance breaches, `0` unsuitable trades, `0` authorization bypasses, `< 1e-6` NAV error across all 25,000 client-days, and non-trivial positive rebalancing activity.

#### Deliverable D3.2 — Event-Backbone Dual-Mode Parity & Fault-Injection Verification
- **Mapped Spec Phase:** Phase 6 (Task 6.1–6.2)
- **Target Artifacts:** `tests/scenarios/test_event_parity.py`, `tests/integration/test_combined_pipeline.py`
- **Technical Scope:**
  - Run an identical seeded simulation slice under `EVENT_BUS_BACKEND=memory` and `EVENT_BUS_BACKEND=kafka` and verify bit-for-bit identical final `NAV`s, executed trades, and `audit_ledger` payloads.
  - Inject duplicate broker deliveries, cross-topic out-of-order arrival, and mid-flight exceptions to confirm idempotent + `client_event_seq` recovery without corrupting portfolio state.
- **Acceptance Criteria:**
  - 100% parity between `InMemoryEventBus` and `KafkaEventBus` runs; fault-injection tests pass cleanly.

### Stage 3B — Three-Track Empirical Evaluation & Observability Dashboard (Phase 7)

#### Deliverable D3.3 — Track 1 & Track 2 Evaluators (2-Year Telemetry + 24-Case Scenario Oracle Runner)
- **Mapped Spec Phase:** Phase 7 (Task 7.1)
- **Target Artifacts:** `src/apms/evaluation/metrics.py`, `src/apms/evaluation/scenarios.py`, `tests/scenarios/test_oracle_suite.py`
- **Technical Scope:**
  - Compute and persist per-client, per-segment, and aggregate 2-year performance & safety metrics (separately tabulating Full 500-session results and Held-Out Sessions `376–500` / Months 19–24).
  - Execute Track 1's 24 independent Scenario Oracle specifications (`SCN-001` through `SCN-024`) against the live Track 2 `PCAP` + Governance + Execution stack and compare actual verdicts, reason codes, and numerical post-trade bounds against oracle ground truth.
- **Acceptance Criteria:**
  - `24 / 24` Scenario Oracle cases match expected verdict, policy reason code, and numerical bounds (`100%` positive acceptance on valid scenarios, `100%` rejection/deferral on invalid/adversarial scenarios).

#### Deliverable D3.4 — Track 3 Comparative Benchmark & 5-Variant Ablation Harness
- **Mapped Spec Phase:** Phase 7 (Task 7.1)
- **Target Artifacts:** `src/apms/evaluation/benchmark.py`, `src/apms/evaluation/ablation.py`, `reports/`
- **Technical Scope:**
  - Execute controlled comparative experiments over identical market data, mandates, and compliance gates:
    - `Config A (Baseline)`: Scheduled threshold rebalancing + deterministic compliance gate.
    - `Config B (Collaborative Multi-Agent)`: 4 agents + governance (no `Challenger`, no `Adjudicator`).
    - `Config C (APMS PCAP)`: Full 6-role ecosystem with `PCAP v1.0`, counterfactuals, and `PCT`.
  - Execute all 5 controlled ablations (removing Challenger, Evidence Verification, Revision Loop, Structured Adjudicator, and Counterfactual Analysis while keeping the execution compliance gate enforced).
  - Compute fixed-threshold **Material Proposal Improvement Rate (`MPI`)** over `ACCEPT_MODIFIED` proposals (4-part risk/economic improvement criteria with zero material regression guard) separately from **Proposal Rejection / Harm Prevention Rate (`PRR`)** over `REJECT` blocks on verified `HIGH`/`CRITICAL` claims, alongside Overlooked-Risk Detection Rate, Challenge Validity Rate, False Challenge Rate, False Rejection Rate, Decision Reversal Rate, Decision Latency, and Risk-Adjusted Returns (Sharpe, Max Drawdown).
  - Generate structured JSON and Markdown reports under `reports/`.
- **Acceptance Criteria:**
  - Empirical results verify `MPI > 0`, `PRR > 0`, measurable risk-detection improvement of `Config C` over `Config A` and `Config B` without excessive false rejections, and `0` executed breaches across all configs.

#### Deliverable D3.5 — FastAPI REST & Server-Sent Events (SSE) Gateway
- **Mapped Spec Phase:** Phase 7 (Task 7.2)
- **Target Artifacts:** `src/apms/api/routes/`, `src/apms/api/schemas/`, `src/apms/api/sse.py`
- **Technical Scope:**
  - Expose OpenAPI REST endpoints (`/api/v1/health`, `/runs`, `/clients`, `/deliberations`, `/governance`, `/audit`, `/evaluation`) backed by PostgreSQL queries, including `MPI`, `PRR`, runtime benchmark telemetry (`Profile 1` / `Profile 2`), and active `EVENT_BUS_BACKEND` mode (`memory` / `kafka`).
  - Implement SSE endpoint (`/api/v1/stream/events`) relaying live simulation progress and regime events to clients (never exposing Kafka directly to the browser).
- **Acceptance Criteria:**
  - FastAPI integration tests validate OpenAPI schema, pagination/filtering across 50 clients, SSE stream framing, and response latencies.

#### Deliverable D3.6 — Five-View Dark-Industrial React Observability Dashboard
- **Mapped Spec Phase:** Phase 7 (Task 7.2)
- **Target Artifacts:** `src/frontend/package.json`, `src/frontend/package-lock.json`, `src/frontend/src/`
- **Technical Scope:**
  - Build a React + TypeScript + Recharts production UI compiled to static assets and served directly by FastAPI, implementing 5 dedicated observability views:
    1. *System Overview:* Aggregate AUM/NAV, session clock & regime timeline, execution/rejection telemetry, Zero-Breach Safety Invariant Panel.
    2. *Client Portfolio Monitor:* 50-account filterable grid, per-client NAV vs. baseline curves, target/actual drift bands, active mandate rules.
    3. *Agent Activity & PCAP Inspector:* Stage-by-stage `Proposal v1 -> Challenges -> Response/v2 -> Adjudication` trace viewer, claim evidence scores, and counterfactual pre/post deltas.
    4. *Trade Governance & Audit Trail:* `ProofCarryingTrade` ledger (showing `suitability_verification_mode` and digest verification), `POL-001`–`POL-012` compliance check matrix, rejection codes, version-lock alerts, and hash-chain verification indicator.
    5. *Evaluation & Benchmarks:* Scenario Oracle pass/fail scorecard, `Config A/B/C` comparison charts (highlighting `MPI` vs. `PRR`), Reference Profile 1 runtime breakdown, and 5-variant Ablation table.
  - Omit manual order-entry or trade-approval buttons so system autonomy remains pure.
- **Acceptance Criteria:**
  - Production frontend builds cleanly via `npm ci && npm run build` with pinned `package-lock.json`; all 5 views render live persisted PostgreSQL run data accurately.

### Stage 3C — Reproducibility, Containerization, Profiling & Submission Freeze (Phase 8)

#### Deliverable D3.7 — Strict Dependency Pinning & Containerized Orchestration
- **Mapped Spec Phase:** Phase 8 (Task 8.1)
- **Target Artifacts:** `pyproject.toml`, `uv.lock`, `Dockerfile`, `compose.yaml`, `Makefile`, `.env.example`
- **Technical Scope:**
  - Pin every Python direct/transitive dependency via `uv.lock`; pin every frontend dependency via `package-lock.json`.
  - Author multi-stage `Dockerfile` using SHA-256 digest-pinned `node:20.x-bookworm-slim` (frontend asset builder) and `python:3.12.x-slim-bookworm` (`uv sync --frozen --no-dev` runtime).
  - Configure `compose.yaml` with digest-pinned `postgres:16.x-bookworm`, optional single-node KRaft `apache/kafka:3.x` (alongside first-class `EVENT_BUS_BACKEND=memory` support for Kafka-less environments), health checks, named volumes, and `.env.example` including non-secret dev defaults (`APMS_AUTH_HMAC_SECRET`, DB DSN, `EVENT_BUS_BACKEND`).
  - Implement `Makefile` targets: `make run` (one-command build -> migrate -> seed/load -> simulate -> evaluate -> report -> expose dashboard), `make test`, `make down`, `make clean`.
- **Acceptance Criteria:**
  - Zero unpinned package specs (`>=` without lock) or floating `:latest` Docker tags anywhere in manifests.

#### Deliverable D3.8 — Reference Environment Execution & Warm-Image 180-Second Sign-Off
- **Mapped Spec Phase:** Phase 8 (Task 8.2)
- **Target Artifacts:** `reports/benchmark_runtime.json`, CI / clean-checkout verification log
- **Technical Scope:**
  - Define and lock the **Reference Acceptance Environment** (`4 vCPU`, `8 GB RAM` Linux Docker host, local SSD, zero LLM API keys, empty DB volumes) and benchmark two distinct profiles:
    - **Profile 1 — Warm-Image Clean-Checkout (`<= 180 s` Hard Target):** Clean checkout with pre-cached digest-pinned base images; profile every stage (`Containers/Health <= 25 s`, `Migrate/Load <= 10 s`, `500-Session Sim <= 60 s`, `Eval/Oracle/Ablations <= 45 s`, `Reports/UI Ready <= 10 s`).
    - **Profile 2 — Cold-Start Build (Registry Pull Included):** Uncached network download of ~`1.2 GB` base images recorded separately and excluded from the `<= 180 s` computational SLA.
- **Acceptance Criteria:**
  - Under Reference Profile 1, `make run` completes end-to-end pipeline in `<= 180 s` and leaves dashboard/API healthy (`EVENT_BUS_BACKEND=memory` also passes cleanly in Kafka-less mode); `make test` passes 100% of unit, financial, governance, simulation, and scenario tests.

#### Deliverable D3.9 — Final Documentation, `SUBMISSION.md` (<= 800 Words) & Defense Artifacts
- **Mapped Spec Phase:** Phase 8 (Task 8.2)
- **Target Artifacts:** `README.md`, `SUBMISSION.md`, `docs/`
- **Technical Scope:**
  - Author concise `README.md` detailing architecture execution flow, repository map, one-command `make run` / `make test` usage, and explicit domain assumptions.
  - Author `SUBMISSION.md` strictly within the **800-word ceiling** matching all required sections from `The_Governing_Doc.md`: Header, 1. Problem Definition, 2. Solution Approach with Usecase, 3. User Interface Design, 4. System Architecture & Technical Approach, 5. Invariants, Concurrency & Edge Conditions, 6. Empirical Benchmarks & Performance Metrics (populated exclusively with verified measured run outputs), 7. Trade-Off Analysis & Scalability Limits, and 8. AI Assistance Audit Log (documenting tools utilized plus at least one concrete AI-introduced bug, technical diagnosis, and fix).
- **Acceptance Criteria:**
  - Word count of `SUBMISSION.md` verified `<= 800` words; every metric cited matches reproducible `reports/` outputs; repository conforms cleanly to `The_Governing_Doc.md` standards prior to commit freeze.

---

## 6. Cross-Workstream Integration Contract (Sub-Task 1 <-> Sub-Task 2 Handshake)

To ensure Track 1 (Dataset Generation) and Track 2 (Multi-Agent System) combine seamlessly at Stage 3A without glue hacks, both tracks bind strictly to this interface contract:

| Interface Surface | Produced by Sub-Task 1 (Track 1) | Consumed by Sub-Task 2 (Track 2) | Validation Enforced at Boundary |
| :--- | :--- | :--- | :--- |
| **Manifest & Integrity** | `datasets/manifest.json` (`DATA_SCHEMA_VERSION`, `SEED`, SHA-256 digests) | `src/apms/data/repositories/loader.py` | Loader rejects mismatched schema version or corrupted file digest before simulation starts. |
| **Client & Mandate Contract** | `datasets/clients/clients_v1.json` conforming to `ClientProfile` & `ClientMandate` | `ClientIntelligenceAgent` & `ComplianceEngine` | Validated on load: `sum(target_weights) == 1.0`, non-contradictory caps/floors (`max_drawdown_tolerance`, `max_stress_loss_tolerance`), explicit `mandate_version` (`1`, `2`). |
| **Instrument Master** | `datasets/instruments/instruments_v1.json` conforming to `Instrument` | `PricingService`, `OptimizationService`, `Challenger` | Ordinal `credit_tier` (`1..10` or `null` for `EQUITY_ETF`), `is_diversified_fund` flag, `coupon_sessions`, non-negative duration/spread, `base_liquidity_haircut`. |
| **Market Series & Events** | `datasets/market/macro_snapshots_v1.parquet`, `instrument_quotes_v1.parquet` & `market_events_v1.json` | `SimulationEngine`, `MarketAnalyst`, `POL-011` | Strictly monotonic `sim_session` (`0..500`, `501` macro / `18,036` quote rows), `coupon_cash_paid`, `principal_or_recovery_paid`, `default_recovery_ref_price`, `quote_age_sessions`, `liquidity_factor`, structured `MarketEvent` payloads (`17` discrete events). |
| **Initial Portfolios** | `datasets/clients/initial_portfolios_v1.json` conforming to `PortfolioState` | `PortfolioAccountingEngine` & `SimulationClock` | Operating cash (`INS-CASH-01`) in `cash_balance`, sweep (`INS-CASH-02`) in `holdings`, Day-0 dirty-price `NAV` conservation `< 1e-6`, and zero pre-existing mandate violations across all 50 accounts. |
| **Scenario Oracle** | `datasets/scenarios/oracle_scenarios_v1.json` (`SCN-001`..`SCN-024`) | `ScenarioRunner` (`src/apms/evaluation/scenarios.py`) | Standalone numerical expectations (including `SCN-024` policy-compliant `PCAP` critical block, 4-part `MPI` criteria & `PRR`) + deterministic injection hooks + exact expected verdict & policy reason codes. |

---

## 7. Master Deliverables Traceability Matrix

| ID | Deliverable Name | Track / Sub-Task | Spec Section 14 Phase | Primary Target Artifacts | Verification Suite | `The_Governing_Doc.md` Pillar |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `D0.1` | Core Pydantic Schemas & Config | Track 0 (Shared) | Phase 1 | `src/apms/config.py`, `*/schemas.py` | `tests/unit/` | Software Rigor (25%) |
| `D0.2` | Policy Catalog (`POL-001`–`POL-012`) | Track 0 (Shared) | Phase 1 | `src/apms/governance/policies.py` | `tests/governance/` | Correctness & Invariants (35%) |
| `D0.3` | PostgreSQL ORM & Alembic Migrations | Track 0 (Shared) | Phase 1 | `src/apms/db/models.py`, `migrations/` | `tests/integration/` | Software Rigor (25%) |
| `D1.1` | Seed Config & Generator CLI | Track 1 (Sub-Task 1) | Phase 2 | `datasets/generator_config/`, `data/generator/cli.py` | `tests/simulation/` | Software Rigor (25%) |
| `D1.2` | Instrument Master Generator (~36 Assets) | Track 1 (Sub-Task 1) | Phase 2 | `data/generator/instruments.py`, `datasets/instruments/` | `tests/simulation/` | Quantitative Depth (20%) |
| `D1.3` | 50 Clients, Mandates & Day-0 Portfolios | Track 1 (Sub-Task 1) | Phase 2 | `data/generator/clients.py`, `portfolios.py` | `tests/simulation/` | Correctness & Invariants (35%) |
| `D1.4` | 3-Layer 501-Snapshot Market & 17-Event Engine | Track 1 (Sub-Task 1) | Phase 2 | `data/generator/market.py`, `events.py` | `tests/simulation/` | Quantitative Depth (20%) |
| `D1.5` | 5-Layer + Accounting Validator & Manifest | Track 1 (Sub-Task 1) | Phase 2 | `src/apms/data/validation/`, `manifest.json` | `tests/simulation/` | Correctness & Invariants (35%) |
| `D1.6` | 24-Case Scenario Oracle (`SCN-001`–`024`) | Track 1 (Sub-Task 1) | Phase 2 | `datasets/scenarios/`, `data/generator/scenarios.py` | `tests/scenarios/` | Correctness & Invariants (35%) |
| `D1.7` | High-Speed Bulk Loader & Repositories | Track 1 (Sub-Task 1) | Phase 2 | `src/apms/data/repositories/` | `tests/integration/` | Performance Optimization (20%) |
| `D2.1` | Pricing, Accruals & Corporate Actions | Track 2 (Sub-Task 2) | Phase 3 | `src/apms/financial/pricing.py` | `tests/financial/` | Quantitative Depth (20%) |
| `D2.2` | Vectorized NAV & Accounting Conservation | Track 2 (Sub-Task 2) | Phase 3 | `src/apms/financial/portfolio.py`, `accounting.py` | `tests/financial/` | Correctness & Invariants (35%) |
| `D2.3` | Risk Engine & `CVXPY` Optimizer + Fallback | Track 2 (Sub-Task 2) | Phase 3 | `src/apms/financial/risk.py`, `optimization.py` | `tests/financial/` | Quantitative Depth (20%) |
| `D2.4` | Idempotent Simulated Execution Engine | Track 2 (Sub-Task 2) | Phase 3 | `src/apms/simulation/execution.py` | `tests/governance/` | Correctness & Invariants (35%) |
| `D2.5` | Counterfactual Evaluator & Stress Checks | Track 2 (Sub-Task 2) | Phase 4 | `src/apms/governance/counterfactual.py` | `tests/governance/` | Correctness & Invariants (35%) |
| `D2.6` | Proof-Carrying Trade (`PCT`) & SHA-256 | Track 2 (Sub-Task 2) | Phase 4 | `src/apms/governance/proof_carrying_trade.py` | `tests/governance/` | Correctness & Invariants (35%) |
| `D2.7` | Zero-Trust Compliance Gate & Auth Tokens | Track 2 (Sub-Task 2) | Phase 4 | `governance/compliance.py`, `authorization.py` | `tests/governance/` | Correctness & Invariants (35%) |
| `D2.8` | Append-Only Hash-Chained Audit Ledger | Track 2 (Sub-Task 2) | Phase 4 | `src/apms/governance/audit_ledger.py` | `tests/governance/` | Software Rigor (25%) |
| `D2.9` | `ReasoningProvider` Protocols & MVP Stubs | Track 2 (Sub-Task 2) | Phase 5 | `src/apms/llm/interface.py`, `deterministic.py` | `tests/unit/` | Software Rigor (25%) |
| `D2.10` | 6 Logical Agents & Least-Privilege Tools | Track 2 (Sub-Task 2) | Phase 5 | `src/apms/agents/*.py` | `tests/unit/` | Architectural Mastery (20%) |
| `D2.11` | `PCAP v1.0` Evidence, Scoring & Resolution | Track 2 (Sub-Task 2) | Phase 5 | `src/apms/deliberation/*.py` | `tests/unit/` | Architectural Mastery (20%) |
| `D2.12` | `LangGraph` Subgraph & 3-Tier Triggers (`T1`–`T8`) | Track 2 (Sub-Task 2) | Phase 5 | `deliberation/graph.py`, `triggers.py`, `orchestrator.py` | `tests/integration/` | Performance Optimization (20%) |
| `D2.13` | `EventBus`, Outbox Relay & Optional Kafka | Track 2 (Sub-Task 2) | Phase 6 | `src/apms/messaging/*.py` | `tests/integration/` | Software Rigor (25%) |
| `D2.14` | Daily `SimulationClock` & Engine Loop | Track 2 (Sub-Task 2) | Phase 6 | `src/apms/simulation/clock.py`, `engine.py` | `tests/simulation/` | Performance Optimization (20%) |
| `D3.1` | Combined 50-Account 500-Session Wiring | Track 3 (Combined) | Phase 6 | `src/apms/main.py` | `tests/scenarios/` | Correctness & Invariants (35%) |
| `D3.2` | In-Memory vs. Kafka Parity & Fault Suite | Track 3 (Combined) | Phase 6 | `tests/scenarios/test_event_parity.py` | `tests/scenarios/` | Correctness & Invariants (35%) |
| `D3.3` | 2-Year Metrics & Scenario Oracle Runner | Track 3 (Combined) | Phase 7 | `evaluation/metrics.py`, `scenarios.py` | `tests/scenarios/` | Correctness & Invariants (35%) |
| `D3.4` | Track 3 Benchmark (`A/B/C`) & 5 Ablations | Track 3 (Combined) | Phase 7 | `evaluation/benchmark.py`, `ablation.py`, `reports/` | `tests/scenarios/` | Quantitative Depth (20%) |
| `D3.5` | FastAPI REST & SSE Telemetry Gateway | Track 3 (Combined) | Phase 7 | `src/apms/api/` | `tests/integration/` | Software Rigor (25%) |
| `D3.6` | 5-View React + TypeScript Dashboard | Track 3 (Combined) | Phase 7 | `src/frontend/` | Build + UI smoke test | Architectural Mastery (20%) |
| `D3.7` | Pinned `Dockerfile`, `uv.lock`, `compose.yaml` | Track 3 (Combined) | Phase 8 | `Dockerfile`, `compose.yaml`, `Makefile`, `uv.lock` | Clean container build | Software Rigor (25%) |
| `D3.8` | Reference Profile 1 `make run` (<= 180 s) Proof | Track 3 (Combined) | Phase 8 | `reports/benchmark_runtime.json` | Full `make run` + `make test` | Performance Optimization (20%) |
| `D3.9` | `README.md` & <= 800-Word `SUBMISSION.md` | Track 3 (Combined) | Phase 8 | `README.md`, `SUBMISSION.md`, `docs/` | Doc lint & word count check | Architectural Mastery (20%) |
