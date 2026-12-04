# APMS Track 3 Software Development Life Cycle (SDLC) Plan

**System:** APMS - Autonomous Portfolio Management System (`APMS`)  
**Workstream:** Track 3 — Combined System Convergence, Evaluation, Dashboard & Submission Freeze (`D3.1`–`D3.9`)  
---

## 1. SDLC Scope, Convergence Objectives, and Architectural Principles

Track 3 integrates Track 1's frozen deterministic synthetic market/client dataset (`datasets/`) with Track 2's financial, adversarial `PCAP v1.0`, compliance, execution, and event-backbone engine (`src/apms/`), then exposes full observability, executes the three-track empirical proof suite, packages reproducible containers, validates the `<= 180 s` Reference Profile 1 execution target, and freezes all submission artifacts cleanly on `main`.

> [!IMPORTANT]
> **Governing Mandates Prior to Code Freeze:**
> 1. **Zero Breaches Without No-Trade Loophole:** Combined 50-account, 500-session execution MUST preserve `0` compliance breaches, `0` unsuitable executed trades, `0` authorization bypasses, `< 1e-6` accounting NAV drift, and non-trivial positive rebalancing activity (`24 / 24` Scenario Oracle fidelity).
> 2. **Strict Frontend & Agent Autonomy Boundary:** The FastAPI/SSE gateway and 5-view React dashboard provide telemetry, trace inspection, and run controls (`start`, `inspect`, `compare runs`) only—never manual trade entry, manual approval buttons, or direct browser-to-Kafka exposure.
> 3. **Exact Packaging & Reference SLA:** All Python dependencies (`pyproject.toml` + `uv.lock`), Node dependencies (`src/frontend/package.json` + `package-lock.json`), and base container images (`Dockerfile`, `compose.yaml`) must be strictly pinned with zero `:latest` tags or unverified floating ranges, and `make run` must complete end-to-end under Reference Profile 1 in `<= 180 s`.

---

## 2. SDLC Stage Breakdown and Dependency Architecture

Track 3 proceeds sequentially through three cohesive implementation stages (`3A` -> `3B` -> `3C`) culminating in the Final System Freeze Gate.

```mermaid
flowchart TD
    M["Post-Track-2 Baseline on main (adafc87)"]
    S30["Stage 3.0: PCAP Trace Persistence"]

    subgraph S3A["Stage 3A: Cross-Track Integration & Parity (D3.1 - D3.2)"]
        D31["D3.1 Combined Dataset -> Engine -> Ledger CLI (src/apms/main.py)"]
        D32["D3.2 Memory vs. Kafka Parity & Fault-Injection Suite"]
    end

    subgraph S3B["Stage 3B: Evaluation Suite, API & 5-View UI (D3.3 - D3.6)"]
        D33["D3.3 2-Year Metrics & 24-Case Scenario Oracle Runner"]
        D34["D3.4 Config A/B/C Benchmark & 5-Variant Ablation Harness"]
        D35["D3.5 FastAPI REST + SSE Telemetry Gateway (src/apms/api/)"]
        D36["D3.6 Five-View Dark-Industrial React UI (src/frontend/)"]
    end

    subgraph S3C["Stage 3C: Containerization, 180s Proof & Submission (D3.7 - D3.9)"]
        D37["D3.7 Pinned uv.lock, Dockerfile, compose.yaml, Makefile"]
        D38["D3.8 Reference Profile 1 <= 180s & Clean-Checkout Proof"]
        D39["D3.9 README.md, <= 800-Word SUBMISSION.md & Defense Freeze"]
    end

    GATE["Track 3 Sign-Off Gate & Final Merge to main"]

    M --> S30
    S30 --> D31
    D31 --> D32
    D31 --> D33
    D31 --> D34
    D33 --> D35
    D34 --> D35
    D35 --> D36
    D32 --> D37
    D36 --> D37
    D37 --> D38
    D38 --> D39
    D39 --> GATE
```

---


## 3. Detailed Stage-by-Stage Implementation Plan

### Stage 3A — Cross-Track Integration & Parity Validation (Phase 6)

#### Deliverable `D3.1` — Combined `Dataset -> Engine -> Governance -> Ledger` Pipeline
- **Target Artifacts:** `src/apms/main.py`, `src/apms/simulation/market.py`, `src/apms/deliberation/graph.py`
- **Design Scope:**
  - Implement unified CLI and programmatic runner entrypoint `src/apms/main.py` (`load-dataset`, `simulate`, `evaluate`, `run-all`, and FastAPI `serve` subcommands via `argparse`).
  - Wire Track 1's checksum-verified bulk loader (`src/apms/data/repositories/loader.py`, validating `datasets/manifest.json` SHA-256 digests and `DATA_SCHEMA_VERSION`) directly into `SimulationEngine` (`src/apms/simulation/engine.py`) across all **50 distinct client accounts** and **500 trading sessions** (`25,000` client-days), driving `DatabaseMarketFeed`, `DiscreteEventDispatcher` (loading all 17 pre-registered `MarketEvent` records), `SimulationClock`, `PCAPWorkflowRunner`, `ComplianceEngine`, `ExecutionSimulator`, `AuditLedger`, and `OutboxRelay`.
  - Persist `SimulationRunRow` metadata (`run_id`, `seed`, `config_hash`, `event_bus_backend`, `execution_duration_sec`, `status`, `summary_metrics`) and full `PCAP` deliberation child records atomically.
  - Ensure cold/re-run idempotency (`--reset` or unique `simulation_run_id` handling cleanly without orphan constraint collisions).
- **Verification Target (`tests/scenarios/test_combined_pipeline.py`):**
  - End-to-end 50-account x 500-session run passes against PostgreSQL 16 (and fast SQLite smoke profile) with `0` executed compliance breaches, `0` unsuitable trades, `0` authorization bypasses, `< 1e-6` NAV conservation error across all `25,000` client-days, intact `verify_audit_chain()`, active positive rebalancing turnover, and wall-clock profiling confirming `500`-session runtime within budget.

#### Deliverable `D3.2` — Event-Backbone Dual-Mode Parity & Fault-Injection Verification
- **Target Artifacts:** `tests/scenarios/test_event_parity.py`
- **Design Scope:**
  - Execute identical seeded simulation slices under `EVENT_BUS_BACKEND=memory` (`InMemoryEventBus`) and `EVENT_BUS_BACKEND=kafka` (`KafkaEventBus`), asserting exact equality across final per-client `cash_balance`, `holdings`, `nav`, executed trade count, `OrderRow`/`ExecutionRow` records, and `AuditLedgerRow` `record_hash` sequences.
  - Execute deterministic fault-injection checks:
    - Inject duplicate `TRADE_AUTHORIZED` / `OutboxEvent` deliveries to prove `ProcessedEventRow` (`(consumer_group, event_id)`) deduplication and `ExecutionRow` `(client_id, idempotency_key)` idempotency (`0` double cash/position mutations).
    - Deliver synthetic cross-topic events out of `client_event_seq` order to confirm gap/out-of-order detection without mutating portfolio ledgers.
    - Inject transient broker publish failures mid-flight to verify `OutboxRelay` backoff (`retry_count`, `last_error`) and full recovery without losing committed events.

---

### Stage 3B — Three-Track Empirical Evaluation, API & 5-View Observability Dashboard (Phase 7)

#### Deliverable `D3.3` — Track 1 & Track 2 Evaluators (2-Year Telemetry + 24-Case Scenario Oracle Runner)
- **Target Artifacts:** `src/apms/evaluation/__init__.py`, `src/apms/evaluation/metrics.py`, `src/apms/evaluation/scenarios.py`, `tests/scenarios/test_oracle_suite.py`
- **Design Scope:**
  - **`metrics.py` (2-Year Performance & Safety Evaluator):**
    - Computes per-client, per-segment, and AUM-weighted aggregate metrics cleanly over both **Full Horizon (`1–500`)** and **Held-Out Evaluation Split (`376–500` / Months 19–24)**: Total Return, Annualized Return, Sharpe Ratio, Sortino Ratio, Annualized Volatility, Maximum Drawdown, Target Drift MAE, Turnover, Transaction Cost Drag, Executed Compliance Breaches (`0`), Executed Unsuitable Trades (`0`), Authorization Bypasses (`0`), Max Accounting Drift (`< 1e-6`), and `verify_audit_chain()`.
    - Computes deliberate **PCAP** impact metrics separately from raw `CounterfactualResult` / `Adjudication` payloads using exact fixed criteria (`APMS_Solution_Specification.md` Section 11.4):
      - `PRR`: `Count(REJECT on verified HIGH/CRITICAL claims) / Count(Total proposals subjected to PCAP) * 100%`.
      - `MPI`: `Count(ACCEPT_MODIFIED passing all 4 fixed improvement + no-regression criteria) / Count(Total proposals subjected to PCAP) * 100%`.
      - Also tabulates Overlooked-Risk Detection Rate, Challenge Validity Rate, False Challenge Rate, False Rejection Rate, and Decision Reversal Rate.
    - Persists results to `EvaluationReportRow`.
  - **`scenarios.py` (24-Case Adversarial Scenario Oracle Runner):**
    - Loads `datasets/scenarios/oracle_scenarios_v1.json` (`SCN-001` through `SCN-024`), constructs isolated transactional test state matching each `ScenarioSpec`, applies `injected_stimulus` (rate hikes, issuer downgrades, stale quotes, version bumps, PCT digest tampering, forged/replayed tokens, or `SCN-024` policy-compliant misleading-claim traps), executes the live Track 2 `PCAPWorkflowRunner` + `ComplianceEngine` + `AuthorizationEngine` + `ExecutionSimulator`, compares actual verdicts, reason codes, challenge assertions, `execution_count`, and numerical post-trade bounds against oracle expectations, and writes `ScenarioResultRow` records plus JSON/Markdown summaries.
- **Verification Target (`tests/scenarios/test_oracle_suite.py`):**
  - Enforces `24 / 24` oracle fidelity (`100%` positive acceptance on valid scenarios, `100%` deterministic block/deferral on invalid/adversarial scenarios, `0` hardcoded lookups).

#### Deliverable `D3.4` — Track 3 Comparative Benchmark & 5-Variant Ablation Harness
- **Target Artifacts:** `src/apms/evaluation/benchmark.py`, `src/apms/evaluation/ablation.py`, `reports/`
- **Design Scope:**
  - **`benchmark.py` (Configurations A, B, C):** Runs identical market series, Day-0 portfolios, mandates, and deterministic `ComplianceEngine` gate across:
    - `Config A (Baseline)`: Scheduled threshold rebalancing (`optimization.py` / drift rule) + deterministic compliance gate (no multi-agent pipeline, no `PCAP`).
    - `Config B (Collaborative Multi-Agent)`: `ClientIntelligenceAgent`, `MarketAnalystAgent`, `PortfolioManagerAgent`, `RiskSuitabilityAnalyst` + deterministic compliance gate (`ChallengerAgent`, revision loop, and `Adjudicator` bypassed).
    - `Config C (APMS PCAP)`: Complete 6-role `PCAP v1.0` subgraph + `CounterfactualEvaluator` + `ProofCarryingTrade` + deterministic compliance gate.
  - **`ablation.py` (Five Controlled Ablation Variants):** Runs identical market/client baselines with the downstream execution `ComplianceEngine` enforced while toggling individual upstream protections:
    1. `Ablation A (No Challenger)`
    2. `Ablation B (No Evidence Verification)`
    3. `Ablation C (No Revision Loop)`
    4. `Ablation D (No Structured Adjudicator)`
    5. `Ablation E (No Counterfactual Evaluation)`
    Measures upstream invalid-proposal rates, false rejection shifts, overlooked concentration/liquidity/duration traps, `MPI`, and `PRR` deltas cleanly, persisting `AblationResultRow` records and structured `reports/*.json` + `reports/*.md` artifacts within the `<= 45 s` evaluation SLA using cached immutable market series.
- **Verification Target (`tests/scenarios/test_benchmark_and_ablation.py`):**
  - Verifies `MPI > 0` and `PRR > 0` for `Config C`, verifies `0` executed compliance breaches across all benchmark & ablation variants, verifies upstream risk-detection degrades measurably when Challenger/Evidence/Counterfactual protections are removed, and validates JSON/Markdown report schema completeness under `reports/`.

#### Deliverable `D3.5` — FastAPI REST & Server-Sent Events (SSE) Gateway
- **Target Artifacts:** `src/apms/api/__init__.py`, `src/apms/api/app.py`, `src/apms/api/schemas.py`, `src/apms/api/sse.py`, `src/apms/api/routes/{system,clients,deliberations,governance,evaluation}.py`
- **Design Scope:**
  - Expose versioned REST endpoints backed by PostgreSQL SQLAlchemy sessions (`APMS_Solution_Specification.md` Section 10.1):
    - System & Runs: `GET /api/v1/health`, `POST /api/v1/runs`, `GET /api/v1/runs/{run_id}` (reporting `event_bus_backend`, `Profile 1` telemetry, aggregate counts).
    - Clients: `GET /api/v1/clients`, `GET /api/v1/clients/{client_id}/portfolio`, `GET /api/v1/clients/{client_id}/history` (filterable across segments/risk profiles, NAV vs. baseline curves, target vs. actual weights).
    - Deliberations: `GET /api/v1/deliberations`, `GET /api/v1/deliberations/{delib_id}` (`Proposal v1 -> Challenges -> Response/v2 -> Evidence Scores -> Counterfactual v1/v2 -> Adjudication`).
    - Governance & Audit: `GET /api/v1/governance/trades`, `GET /api/v1/governance/rejections`, `GET /api/v1/audit/{client_id}` (including live `verify_audit_chain` integrity flag).
    - Evaluation: `GET /api/v1/evaluation/summary`, `GET /api/v1/evaluation/scenarios`, `GET /api/v1/evaluation/ablation`.
  - Implement SSE stream `GET /api/v1/stream/events` translating persisted DB/Outbox run telemetry and `EventBus` updates into clean `text/event-stream` JSON frames without exposing Kafka directly to browsers.
  - Serve built static frontend assets from `src/frontend/dist/` when present so port `8000` serves both UI and API from a single FastAPI container.
  - Expose zero order-submission or trade-override POST endpoints.
- **Verification Target (`tests/integration/test_d3_5_api_and_sse.py`):**
  - OpenAPI route validation, pagination/filtering over seeded 50-account PostgreSQL/SQLite runs, SSE `text/event-stream` framing tests, audit integrity endpoint check, and rejection of unsupported manual trade mutation methods (`404`/`405`).

#### Deliverable `D3.6` — Five-View Dark-Industrial React Observability Dashboard
- **Target Artifacts:** `src/frontend/package.json`, `src/frontend/package-lock.json`, `src/frontend/tsconfig.json`, `src/frontend/vite.config.ts`, `src/frontend/src/`
- **Design Scope:**
  - Vite + React + TypeScript + Recharts dark-industrial observability console with clean tabular numeric typography, high-contrast status indicators (`PASS`, `APPROVED`, `ACCEPT_MODIFIED`, `REJECTED`, `DEFERRED`), and zero manual trade buttons:
    1. **System Overview:** Total AUM/NAV across 50 accounts, current session clock & regime timeline, executed vs. rejected vs. deferred telemetry, active `EVENT_BUS_BACKEND`, SSE live stream ticker, and **Safety Invariant Status Panel** (`Compliance Breaches: 0`, `Unsuitable Trades: 0`, `Accounting Drift < 1e-6`).
    2. **Client Portfolio Monitor:** Filterable 50-account grid by segment & risk profile, drill-down per-client NAV & rolling drawdown Recharts trajectory, target-vs-actual allocation bars with drift tolerance markers, holdings table, and active mandate bounds.
    3. **Agent Activity & PCAP Inspector:** Filterable deliberation ledger opening step-by-step `Proposal v1 -> Challenger findings & severity -> PM Response & Proposal v2 -> Evidence scores -> Adjudication -> Counterfactual pre/post metric deltas`.
    4. **Trade Governance & Audit Trail:** Searchable `ProofCarryingTrade` ledger (`suitability_verification_mode`, SHA-256 verification status), expandable `POL-001`–`POL-012` matrix, rejection reason codes, optimistic version-lock events, and cryptographic `AuditLedger` chain verification badge.
    5. **Evaluation & Benchmarks:** `24 / 24` Scenario Oracle scorecard, `Config A/B/C` comparison charts highlighting `MPI` vs. `PRR`, Sharpe/Max Drawdown, 5-variant Ablation table, and Reference Profile 1 runtime breakdown.
- **Verification Target:**
  - `npm.cmd ci && npm.cmd run build` passes with zero TypeScript errors cleanly emitting `src/frontend/dist/`; backend static-serving smoke test verifies HTTP `200` UI bundle delivery alongside live `/api/v1/*` JSON hydration.

---

### Stage 3C — Containerization, 180-Second Reference Sign-Off & Submission Freeze (Phase 8)

#### Deliverable `D3.7` — Strict Dependency Pinning & Containerized Orchestration
- **Target Artifacts:** `pyproject.toml`, `uv.lock`, `Dockerfile`, `compose.yaml`, `Makefile`, `.env.example`, `.dockerignore`
- **Design Scope:**
  - Generate and commit exact `uv.lock` locking all direct and transitive Python dependencies alongside `src/frontend/package-lock.json`.
  - Author multi-stage `Dockerfile`:
    - Stage 1 (`frontend-builder`): SHA-256 digest-pinned `node:20-bookworm-slim@sha256:...` running `npm ci && npm run build`.
    - Stage 2 (`runtime`): SHA-256 digest-pinned `python:3.12-slim-bookworm@sha256:...` installing exact production wheels via `uv sync --frozen --no-dev` and copying `src/`, `datasets/`, `alembic.ini`, `reports/`, and built static UI into runtime image.
  - Author `compose.yaml` defining digest-pinned `postgres:16-bookworm@sha256:...`, optional single-node KRaft `apache/kafka:3.7.0@sha256:...` (controlled via profile/service dependency so both `EVENT_BUS_BACKEND=kafka` and Kafka-less `EVENT_BUS_BACKEND=memory` modes work cleanly), `app` FastAPI + runner service, `pg_isready` / broker / `/api/v1/health` health checks, and named volumes.
  - Author `Makefile` implementing:
    - `make run`: starts infra -> Alembic upgrade -> dataset load/verify -> 500-session simulation -> Scenario Oracle + `A/B/C` + 5 ablations -> reports -> launches FastAPI + React UI on port `8000` (with wall-clock timing output written to `reports/benchmark_runtime.json`).
    - `make test`: executes full `pytest` suite inside clean app container against live containers.
    - `make down` / `make clean`: graceful teardown and volume cleanup.
  - Author `.env.example` containing explicit non-secret dev defaults (`DATABASE_URL`, `KAFKA_BOOTSTRAP_SERVERS`, `EVENT_BUS_BACKEND`, `APMS_AUTH_HMAC_SECRET`).

#### Deliverable `D3.8` — Reference Environment Execution & Warm-Image 180-Second Sign-Off
- **Target Artifacts:** `reports/benchmark_runtime.json`, clean-checkout runtime verification log
- **Design Scope & Reference Environment Profiles:**
  - Execute a clean verification checkout (`git archive` / temporary fresh clone directory with empty volumes, zero host virtualenvs, zero pre-cached reports, zero LLM API keys) matching the bounded reference allocation:
    - **Profile 1 — Warm-Image Clean-Checkout (`<= 180 s` Hard Target):** Base images pre-cached locally; verify stage timings (`Containers/Health <= 25 s`, `Migrate/Dataset Load <= 10 s`, `500-Session Simulation <= 60 s`, `Oracle + A/B/C + Ablations <= 45 s`, `Reports + UI Ready <= 10 s`, total `<= 150 s` target / `<= 180 s` hard limit). Verify both `EVENT_BUS_BACKEND=kafka` and `EVENT_BUS_BACKEND=memory` profiles cleanly.
    - **Profile 2 — Cold-Start Build:** Record uncached build/pull timing telemetry cleanly if needed while keeping Profile 1 timings reproducible inside `reports/benchmark_runtime.json`.

#### Deliverable `D3.9` — Final Documentation, `SUBMISSION.md` (`<= 800` Words) & Defense Artifacts
- **Target Artifacts:** `README.md`, `SUBMISSION.md`, `docs/architecture.md` (relative path references only, zero emojis)
- **Design Scope:**
  - **`README.md`:** Concise operational guide covering system overview, six-layer execution flow, repository layout, one-command `make run` / `make test`, Kafka vs. In-Memory profiles, and explicit modeling assumptions.
  - **`SUBMISSION.md` (`<= 800` words strict ceiling):** Must follow every required heading from `The_Governing_Doc.md` Section `"SUBMISSION.md Write-Up Specification"`, populate Section 6 strictly from verified `reports/` measurements (never extrapolated), document concrete AI-introduced bugs caught and fixed during development in Section 8 (*AI Assistance Audit Log*, e.g., `PortfolioDailySnapshotRow` NAV drift/price alignment or SQLAlchemy foreign-key ordering in `PCAP` governance persistence), and fill Target Commit Hash after verification prior to freeze.
  - Add an automated test or verification script checking `SUBMISSION.md` word count `<= 800` and verifying zero emojis across `src/`, `tests/`, `README.md`, `SUBMISSION.md`, and `docs/`.

---

## 4. Comprehensive Verification & Track 3 Sign-Off Matrix

| Verification Gate | Command / Check | Acceptance Threshold |
| :--- | :--- | :--- |
| **Static Lint & Formatting** | `python -m ruff format --check src tests && python -m ruff check src tests` | `0` formatting diffs, `0` lint issues |
| **Strict Static Typing** | `python -m mypy src` | `Success: no issues found` |
| **Full Automated Suite** | `python -m pytest -v` (plus live PostgreSQL 16 & Kafka KRaft flags) | `100%` pass, `0` skipped in live verification |
| **50 x 500 Invariants** | `D3.1` telemetry + `AuditLedger` check | `0` breaches, `0` unsuitable trades, `< 1e-6` NAV error, valid chain |
| **Scenario Oracle** | `D3.3` suite (`SCN-001`–`SCN-024`) | `24 / 24` exact verdict, reason-code, and numerical match |
| **Benchmark & Ablations** | `D3.4` reports in `reports/` | `MPI > 0`, `PRR > 0`, `0` breaches across all configs & ablations |
| **Frontend Build & API** | `npm.cmd ci && npm.cmd run build` + API/SSE tests | Clean bundle build; all 5 UI views render persisted data |
| **Reference `make run`** | Clean checkout Profile 1 (`4 vCPU / 8 GB RAM` budget) | End-to-end completion in `<= 180 s`, dashboard live on `:8000` |
| **Submission Audit** | Word count & relative-path / zero-emoji lint | `SUBMISSION.md <= 800` words; `0` emojis; exact metrics match `reports/` |

---

## 5. Track 3 Final Merge & Release Freeze Protocol

1. Verify `track-3-convergence` passes all gates cleanly including warm-image `make run` (`<= 180 s`) and `make test`.
2. Switch to `main` (`git switch main`) and merge `--no-ff track-3-convergence`.
3. Update `SUBMISSION.md` Target Commit Hash cleanly on the freeze commit if required by submission rules without altering code hashes, re-verify word count (`<= 800`) and full suite, and tag/push `main` prior to evaluation cutoff.
