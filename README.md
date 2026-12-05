# Autonomous Portfolio Management System (APMS)

An **Evidence-Grounded Adversarial Multi-Agent System with Proof-Carrying Trades** for continuous autonomous portfolio management across `50` client accounts over a two-year horizon, driven and verified by a deterministic, zero-lookahead financial market and client dataset.

## 1. The Problem

Autonomous portfolio management sits between two competing failure modes:

- **Rigid deterministic rebalancers** maintain clean arithmetic and policy compliance, yet fail to adapt to macro-economic regime shifts, idiosyncratic issuer credit deterioration, or sudden client life-event liquidity needs.
- **Unconstrained multi-agent LLM systems** reason over qualitative signals, yet hallucinate asset valuations, drift from client mandates, accept stale evidence, and converge on sycophantic groupthink when agents agree without adversarial scrutiny.

Solving this problem requires an architecture where multi-agent reasoning is structurally separated from deterministic verification and execution authority, and validated against a reproducible, zero-lookahead multi-year financial environment.

## 2. Solution Architecture: Evidence-Grounded Adversarial Multi-Agent System

Rather than running `50` duplicated agent processes or allowing agents to approve their own trades, `APMS` ([`src/apms/`](src/apms/), [`src/frontend/`](src/frontend/)) enforces a strict **three-way separation of powers**:

1. **Decision Formulation:** Six specialized logical agent roles (`Client Intelligence`, `Market Analyst`, `Portfolio Manager`, `Risk & Suitability Analyst`, `Challenger`, and `Decision Adjudicator`) operate over shared infrastructure with strictly isolated per-client state partitions and adaptive event-driven triggering.
2. **Adversarial Scrutiny (`PCAP v1.0`):** Every material trade proposal enters a bounded `LangGraph` workflow (`Propose -> Challenge -> Revise -> Adjudicate`) where an independent `Challenger` audits assumptions against fresh evidence and a deterministic counterfactual simulation (`Portfolio_after = Portfolio_before + ProposedTrade`).
3. **Deterministic Authorization (`PCT`):** A non-agentic, zero-LLM compliance gate independently recomputes all invariants from authoritative PostgreSQL state across twelve policies (`POL-001`–`POL-012`), minting an HMAC-signed SHA-256 **Proof-Carrying Trade (`PCT`)** before atomic double-entry settlement and hash-chained audit logging.

Across the runtime, this separation is implemented in six modular layers:
- **Deterministic Financial Kernel:** Exact `ACT/365F` discounted cash flow pricing, Brent root-finding (`brentq`) yield-to-maturity, double-entry NAV conservation, Ledoit-Wolf shrinkage covariance, and `CVXPY`/`CLARABEL` convex portfolio optimization.
- **Bounded Deliberation (`PCAP v1.0`):** Stateful `LangGraph` deliberation bounded to at most one adversarial revision per trigger to eliminate infinite debate loops and bound latency.
- **Zero-Trust Compliance & Audit:** Independent `POL-001`–`POL-012` rule evaluation, optimistic version locking (`POL-012`), HMAC-signed `PCT` tokens, and an append-only SHA-256 hash-chained `AuditLedger`.
- **Causal Event-Driven Persistence:** 32-table PostgreSQL 16 schema with a `FOR UPDATE SKIP LOCKED` transactional outbox bridged to a protocol-identical `EventBus` (Apache Kafka 3.7.0 KRaft or In-Memory) delivering bit-identical simulation parity.
- **Anti-Loophole Evaluation & Scenario Oracle:** Automated comparative benchmarks (`Config A/B/C`), five structural ablations, and a `24`-scenario adversarial oracle measuring genuine decision quality (`MPI`, `PRR`).
- **Read-Only Control Tower UI:** Five-view React/TypeScript operational interface (`Overview`, `Clients & Portfolios`, `Deliberations Inspector`, `Governance & Audit`, `Evaluation & Benchmarks`) streamed over Server-Sent Events (`SSE`) with zero manual trade-override endpoints.

### Governing Domain Environment & Adversarial Proving Ground
To govern and stress-test the Multi-Agent System without lookahead bias, `APMS` executes over a deterministic, SHA-256 manifest-verified two-year market and client dataset ([`datasets/`](datasets/), specified in [`dataset_specification/`](dataset_specification/README.md)):
- **50 heterogeneous clients** across `5` risk archetypes with `52` versioned mandates (including mid-horizon mandate changes), cash-flow events, and life-event shocks.
- **36 multi-asset instruments** across `13` issuers (`28` direct cash, money-market, government, and corporate bonds; `4` bond ETFs; `4` equity ETFs) across `5` correlated macroeconomic regimes and `17` discrete market/credit events.
- **500 daily trading sessions** (`501` including Day `0` initialization), `1,254` corporate actions, explicit bid-ask liquidity tiers, and `24` ground-truth adversarial oracle scenarios — strictly isolated from the MAS runtime via static AST zero-import boundary tests.

## 3. Empirical Evidence

All metrics below are reproduced directly from committed artifacts in [`reports/`](reports/).

### Why Adversarial Scrutiny Matters (`30`-Session Controlled Benchmark, `50` Accounts)

| Evaluation Metric | Scheduled Baseline (`Config A`) | Collaborative MAS, No PCAP (`Config B`) | APMS (`Config C`: `PCAP` + `PCT`) |
| :--- | :---: | :---: | :---: |
| Adversarial Trap Pass-Through | `100.00%` | `81.82%` | **`0.00%`** |
| Stale-Evidence Approval Rate | `100.00%` | `100.00%` | **`0.00%`** |
| Material Proposal Improvement (`MPI`) | `0.00%` | `0.00%` | **`6.90%`** (`46` qualified) |
| Productive Revision Rate (`PRR`) | `0.00%` | `0.47%` | **`1.05%`** |
| Sharpe Ratio | `1.7792` | `1.7794` | `1.7745` |
| Compliance Breaches | `0` | `0` | **`0`** |

### Full-Horizon Parity, Safety & Runtime Summary

| Metric | Verified Result | Source Artifact |
| :--- | :--- | :--- |
| Full Simulation Parity (Kafka & Memory) | `50` clients x `500` sessions (`25,000` client-days), `2,246` trades, `6,639` deliberations | [`reports/benchmark_runtime.json`](reports/benchmark_runtime.json) |
| Fiduciary & Accounting Safety | `0` compliance breaches, `0` unsuitable trades, `0` auth bypasses, max NAV error `1.1176e-08` | [`reports/benchmark_runtime.json`](reports/benchmark_runtime.json) |
| Cryptographic Audit Integrity | `audit_chain_valid = true` across full `50 x 500` ledger | [`reports/benchmark_runtime.json`](reports/benchmark_runtime.json) |
| Clean-Checkout Runtime (Kafka Profile 1) | `168.812 s` (within `180 s` SLA); Memory fallback `105.352 s` | [`reports/benchmark_runtime.json`](reports/benchmark_runtime.json) |
| Adversarial Scenario Oracle | `24 / 24` (`100.0%`) passed | [`reports/scenario_oracle_report.json`](reports/scenario_oracle_report.json) |
| Containerized Live Test Suite | `123 passed, 0 failed, 0 skipped` | [`reports/benchmark_runtime.json`](reports/benchmark_runtime.json) |

## 4. Quickstart

### Prerequisites
- Docker Desktop (or Docker Engine with `docker compose` v2) running locally.
- For local non-container development: Python `3.12+`, `uv`, and Node.js `20+`.

### One-Command Execution (Full Stack: Postgres + Kafka KRaft + API + Control Tower UI)

Run the command for your shell from the repository root:

- **Linux / macOS / WSL:**
  ```sh
  make run
  ```
- **Windows PowerShell:**
  ```powershell
  .\make.bat run
  ```
  *(or directly: `.\scripts\apms.ps1 run`)*
- **Windows Command Prompt (CMD):**
  ```cmd
  make run
  ```
- **Git Bash (Windows):**
  ```sh
  ./make.bat run
  ```

Once healthy, open the Control Tower UI at `http://localhost:8000` (REST API at `http://localhost:8000/api/v1/health`, OpenAPI docs at `http://localhost:8000/docs`).

### What `make run` / `.\make.bat run` Executes & Produces

Executing the single-command entrypoint runs the entire verified pipeline end-to-end:

1. **Container & Infrastructure Startup:** Builds the production `app` image and brings up **PostgreSQL 16** and **Apache Kafka 3.7.0 (KRaft)** until both pass health checks.
2. **Schema & Dataset Initialization:** Applies Alembic migrations, verifies the dataset SHA-256 manifest, and seeds the `50`-client, `52`-mandate, `36`-instrument, `501`-snapshot domain state into PostgreSQL.
3. **Full-Horizon Simulation (`RUN-V1-20261203`):** Simulates all `500` daily trading sessions across all `50` portfolios over the live Kafka event bus (`25,000` client-day snapshots, `6,639` deliberations, `2,246` executed trades, `0` breaches), verifying double-entry NAV conservation and cryptographic audit-chain integrity.
4. **Automated Evaluation & Reports:** Runs the `24`-scenario adversarial oracle, `Config A/B/C` benchmarks, and `5`-variant ablations, persisting results to PostgreSQL and regenerating the JSON/Markdown artifacts in [`reports/`](reports/) (alongside live run telemetry in `reports/last_run_runtime.json`).
5. **Control Tower Outcome:** Starts the FastAPI + React Control Tower on `http://localhost:8000`. The top **Run** selector lists all four persisted run records (`RUN-V1-20261203`, `RUN-V1-20261203-ORACLE`, `RUN-V1-20261203-BENCH`, and `RUN-V1-20261203-ABL`) with the `500`-session run active by default. *(Triggering a shorter ad-hoc simulation via the UI **Run Sim** modal resets the database to Session `0` for that new `RUN-API-...` run to preserve accounting conservation; re-running `make run` / `.\make.bat run` restores the full `500`-session baseline and all four runs.)*

To run the full containerized verification suite (unit, financial, integration, API/SSE, and live Kafka KRaft parity):
- **Linux / macOS / WSL:** `make test`
- **Windows PowerShell:** `.\make.bat test`

To tear down containers and volumes cleanly:
- **Linux / macOS / WSL:** `make down`
- **Windows PowerShell:** `.\make.bat down`

### User Guide & Operations Runbook
- **System Capabilities & User Guide ([`docs/03_User_Guide_And_System_Capabilities.md`](docs/03_User_Guide_And_System_Capabilities.md)):** Explains what the system produces across the `50`-client population, how to navigate all five Control Tower views (`Overview`, `Clients & Portfolios`, `Deliberations Inspector`, `Governance & Audit`, and `Evaluation & Benchmarks`), how live `SSE` event streaming works, and how to execute simulations via **Run Sim**.
- **Operations & Verification Runbook ([`docs/06_Operations_And_Verification_Runbook.md`](docs/06_Operations_And_Verification_Runbook.md)):** Provides end-to-end deployment prerequisites, cross-platform startup commands (`make run`, `.\make.bat run`, `.\scripts\apms.ps1 run`, Docker Compose), the five-gate verification checklist (containerized live `pytest`, Kafka/Memory parity, Scenario Oracle, `Config A/B/C` benchmarks, and audit-chain integrity), and troubleshooting procedures.

## 5. Documentation Suite

The repository provides a numbered specification suite covering the Multi-Agent System and its governing dataset:

| Document | Scope |
| :--- | :--- |
| [`SUBMISSION.md`](SUBMISSION.md) | Concise technical report summarizing problem, solution, architecture, invariants, empirical benchmarks, trade-offs, and AI audit log. |
| [`APMS_Solution_Specification.md`](APMS_Solution_Specification.md) | Master solution specification detailing end-to-end financial, agentic, and governance requirements. |
| [`docs/README.md`](docs/README.md) | Central index and reading guide for the engineering documentation suite. |
| [`docs/00_System_Architecture_Specification.md`](docs/00_System_Architecture_Specification.md) | Six-layer MAS runtime topology, dataset boundary, mathematical kernel, bounded `PCAP v1.0`, 32-table DB schema, causal outbox/Kafka topology, and 10x scaling plan. |
| [`docs/01_Architecture_Decision_Records.md`](docs/01_Architecture_Decision_Records.md) | Twelve formal Architecture Decision Records (`ADR-001` through `ADR-012`) documenting design choices, rejected alternatives, and consequences. |
| [`docs/02_API_And_Governance_Specification.md`](docs/02_API_And_Governance_Specification.md) | Complete REST/SSE API contract, read-only security model, canonical `POL-001`–`POL-012` fiduciary rules, and cryptographic `PCT`/`AuditLedger` protocol. |
| [`docs/03_User_Guide_And_System_Capabilities.md`](docs/03_User_Guide_And_System_Capabilities.md) | Operator guide to the 50-client population, all five Control Tower views, live SSE monitoring, and simulation execution workflows. |
| [`docs/04_UI_UX_Design_System.md`](docs/04_UI_UX_Design_System.md) | Light Steel visual design system, layout tokens, typography, component hierarchy, and accessibility standards. |
| [`docs/05_Empirical_Evaluation_Dossier.md`](docs/05_Empirical_Evaluation_Dossier.md) | Anti-loophole metrics (`MPI`/`PRR`), `Config A/B/C` benchmarks, 5-variant structural ablations, 24-scenario oracle, and runtime breakdown. |
| [`docs/06_Operations_And_Verification_Runbook.md`](docs/06_Operations_And_Verification_Runbook.md) | Step-by-step deployment, cross-platform execution, five-gate verification checklist, and troubleshooting playbook. |
| [`dataset_specification/README.md`](dataset_specification/README.md) | Complete mathematical, schema, and oracle specification of the deterministic 2-year financial dataset governing the MAS. |

## 6. Repository Layout

```text
.
├── datasets/                  # Deterministic 2-year financial market & client CSV/Parquet artifacts
├── dataset_specification/     # Governing dataset design, schema, macro regimes, and oracle validation specs
├── docs/                      # MAS engineering specifications (00–06) and delivery plans (docs/delivery/)
├── reports/                   # Verified runtime, benchmark, ablation, and scenario oracle JSON artifacts
├── scripts/                   # Cross-platform orchestration scripts (apms.ps1, benchmark & verification helpers)
├── src/
│   ├── apms/                  # Python 3.12 backend: financial kernel, PCAP agents, governance, DB, messaging, API
│   └── frontend/              # React 18 / TypeScript / Vite / Recharts Control Tower UI
├── tests/                     # 123 automated unit, financial, governance, API/SSE, and live Kafka parity tests
├── compose.yaml               # Multi-container orchestration (Postgres 16, Kafka 3.7.0 KRaft, app, tester)
├── Dockerfile                 # Digest-pinned multi-stage build (Node frontend + Python uv backend)
├── Makefile & make.bat        # Cross-platform command entrypoints (run, test, eval, down, clean)
├── APMS_Solution_Specification.md
└── SUBMISSION.md
```
