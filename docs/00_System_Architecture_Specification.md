# 00 — System Architecture Specification

**System Designation:** APMS — Autonomous Portfolio Management System  
**Architecture Style:** Modular Six-Layer Python Monolith + PostgreSQL 16 + Dual-Mode Event Backbone + Read-Only React Control Tower  
**Related Documents:** [01_Architecture_Decision_Records.md](01_Architecture_Decision_Records.md) | [02_API_And_Governance_Specification.md](02_API_And_Governance_Specification.md) | [03_User_Guide_And_System_Capabilities.md](03_User_Guide_And_System_Capabilities.md) | [dataset_specification/README.md](../dataset_specification/README.md)

---

## 1. System Overview & Governing Environment Boundary

`APMS` is an **Evidence-Grounded Adversarial Multi-Agent System with Proof-Carrying Trades** (`src/apms/`, `src/frontend/`) built on a strict **three-way separation of powers**: **Decision Formulation** (six specialized logical agent roles over `50` isolated client states), **Adversarial Scrutiny** (`PCAP v1.0` + deterministic counterfactual trade simulation), and **Deterministic Authorization** (an independent, non-agentic compliance gate and HMAC-signed `PCT` engine).

The MAS operates over a strictly decoupled, deterministic domain environment:

1. **Evidence-Grounded Adversarial Multi-Agent Runtime (`src/apms/`, `src/frontend/`):**  
   The core architectural solution. It ingests verified market and client state into PostgreSQL 16 and manages all `50` portfolios autonomously over the `500`-session horizon. Static AST boundary tests enforce zero runtime imports from [src/apms/data/generator/](../src/apms/data/generator/), ensuring agents observe only live market quotes and persisted portfolio state.
2. **Governing Financial Market & Client Dataset (`datasets/`, [dataset_specification/](../dataset_specification/)):**  
   Provides the immutable, SHA-256 manifest-verified two-year financial environment and adversarial proving ground (`501` trading sessions covering Day `0` initialization plus `500` daily weekday ticks) that drives, constrains, and validates the MAS. It defines `36` multi-asset instruments across `13` issuers (`28` direct cash, money-market, government, and corporate bonds; `4` bond ETFs; `4` equity ETFs), `50` diverse client accounts across `5` institutional/retail segments with `52` versioned mandates (including mid-horizon mandate changes), `5` correlated macro regimes, `17` discrete market/credit events, and `24` ground-truth adversarial oracle scenarios (`SCN-001`–`SCN-024`).

---

## 2. Six-Layer Runtime Topology

```mermaid
flowchart TD
    subgraph ENV["Governing Domain Environment (Zero-Import Boundary)"]
        GEN["Deterministic Data Artifacts (datasets/ + SHA-256 manifest.json)"]
    end

    subgraph L1["Layer 1: Authoritative Persistence (PostgreSQL 16 + Alembic 0001..0002)"]
        PG[("PostgreSQL 16 (32 Normalized ORM Tables, Native UUID & DOUBLE)")]
    end

    subgraph L2["Layer 2: Deterministic Financial Kernel"]
        VAL["ACT/365F Bond Pricing + Brent YTM + Corporate Action Settlement"]
        OPT["CVXPY / CLARABEL Constrained Optimizer + Global Covariance"]
        ACC["Double-Entry NAV Conservation Ledger Guards"]
    end

    subgraph L3["Layer 3: Bounded PCAP v1.0 Deliberation (LangGraph)"]
        TRG["8-Trigger Adaptive Evaluator (Level 0 HOLD / Level 1 / Level 2)"]
        DEB["PM -> Analyst -> Challenger -> PM Response -> Evidence -> Adjudicator"]
        CF["Deterministic Counterfactual Trade Simulator"]
    end

    subgraph L4["Layer 4: Zero-Trust Governance & Atomic Settlement"]
        PCT["Canonical SHA-256 ProofCarryingTrade Assembler"]
        CMP["ComplianceGate (POL-001..POL-012 + POL-012 Optimistic Version Lock)"]
        AUTH["HMAC-SHA256 AuthorizationEngine (Isolated Signing Secret)"]
        EXEC["Idempotent ExecutionSimulator + Hash-Chained AuditLedger"]
    end

    subgraph L5["Layer 5: Causal Messaging & Empirical Evaluation"]
        OBX["Transactional Outbox (SKIP LOCKED) + Pipelined OutboxRelay"]
        BUS["Protocol EventBus: KafkaEventBus (KRaft) | InMemoryEventBus"]
        EVL["3-Track Evaluation Engine (Oracle 24, Config A/B/C, 5 Ablations)"]
    end

    subgraph L6["Layer 6: Read-Only Observability Console (:8000)"]
        API["FastAPI REST (/api/v1/*) + RFC 8895 SSE (/api/v1/stream/events)"]
        UI["React + TypeScript + Recharts Control Tower (5 Views)"]
    end

    GEN --> PG
    PG --> VAL --> ACC --> TRG
    OPT --> DEB
    TRG --> DEB --> CF --> PCT
    PCT --> CMP --> AUTH --> EXEC
    EXEC --> PG
    EXEC --> OBX --> BUS
    PG --> EVL --> API --> UI
    BUS --> API
```

---

## 3. End-to-End Decision and Transaction Lifecycle

Every simulated trading session (`t = 1..500`) executes atomically inside [SimulationEngine.step_session](../src/apms/simulation/engine.py):

```mermaid
sequenceDiagram
    participant Clock as SimulationClock
    participant Fin as Financial Kernel
    participant PCAP as LangGraph PCAP
    participant Gate as Compliance & HMAC Auth
    participant Exec as Execution & AuditLedger
    participant Outbox as OutboxRelay and EventBus

    Clock->>Fin: Advance weekday session t and load MarketSnapshot & quotes
    Fin->>Fin: Settle coupons, maturities, and defaults, then revalue all 50 accounts
    Fin->>Fin: Verify Universal Return Reconciliation (drift < 1e-6)
    Fin->>PCAP: Evaluate 8 triggers per client (HOLD if inside bands)
    alt Triggered Client
        PCAP->>PCAP: PM Proposal v1 -> Risk/Analyst -> Counterfactual v1
        opt Level-2 Escalation
            PCAP->>PCAP: Challenger critique -> PM Response/v2 -> Counterfactual v2
        end
        PCAP->>PCAP: Evidence freshness + claim scoring + Non-Compensatory Adjudication
        opt Outcome in {ACCEPT, ACCEPT_MODIFIED}
            PCAP->>Gate: Assemble canonical SHA-256 ProofCarryingTrade
            Gate->>Gate: Recompute digest + evaluate POL-001..012 against live DB
            Gate->>Exec: Mint HMAC AuthorizationToken -> Idempotent settlement
            Exec->>Outbox: Append SHA-256 AuditLedger + OutboxEventRow in same TX
        end
    end
    Outbox->>Outbox: Pipelined asyncio.gather publish over EventBus (Kafka or Memory)
```

---

## 4. Subsystem Engineering Specifications

### 4.1 Financial Valuation, Accounting, & Optimization ([src/apms/financial/](../src/apms/financial/))
- **Fixed-Income & Multi-Asset Valuation (`pricing.py`):** Direct bonds price via `ACT/365F` discounted cash flows against daily 3-node piecewise yield curves, solved deterministically for Yield-to-Maturity via `scipy.optimize.brentq`. Bond and equity ETFs compound cleanly without negative-price distortion; defaulted bonds (`credit_tier == 10`) bypass spread loops and settle fractional recovery cash.
- **Universal Return Conservation (`accounting.py`):** On every session before trades execute, post-corporate-action NAV must match `(holdings_{t-1} * dirty_price_t + cash_{t-1} + coupon_cash_t + principal_or_recovery_t)`. Across `25,000` simulated client-days, maximum observed conservation drift is `1.1176e-08`.
- **Constrained Portfolio Optimization (`optimization.py`):** Solves target rebalance weights via disciplined convex programming (`CVXPY` + `CLARABEL` solver) over a shared tick covariance matrix (`36 x 36`), falling back deterministically to analytical constraint projection when stressed mandates tighten feasible interiors.

### 4.2 Bounded Multi-Agent `PCAP v1.0` Protocol ([src/apms/agents/](../src/apms/agents/), [src/apms/deliberation/](../src/apms/deliberation/))
- **Shared Six-Role Graph over Isolated Client States:** Rather than spawning 50 separate agent processes, six stateless logical roles execute over strictly isolated per-client `DeliberationState` objects in `LangGraph`.
- **Adaptive Three-Tier Triggering (`Level 0 / 1 / 2`):** Calm in-band portfolios return `HOLD` (`Level 0`), reducing `25,000` theoretical ticks to `6,639` active deliberations. Material drift, volatility shocks (`z >= 2.5`), cash drag (`>= 3%`), periodic reviews, downgrades, or drawdown warnings escalate to `Level 1` (fast counterfactual) or `Level 2` (adversarial `Challenger` review + single bounded `PM` revision + `Adjudicator`).
- **Non-Compensatory Safety Vetoes (`pcap_scoring.py`):** An unresolved `CRITICAL` challenge, stale market evidence (`age > 0` sessions), or counterfactual policy breach cannot be averaged away by high heuristic confidence; adjudication deterministically outputs `REJECT` or `DEFER`.
- **Pluggable Reasoning Boundary ([src/apms/llm/](../src/apms/llm/)):** Deterministic analytical engines power the zero-key baseline while typed `ReasoningProvider` protocols allow future LLM enrichment without modifying governance boundaries.

### 4.3 Authoritative Relational Schema ([src/apms/db/models.py](../src/apms/db/models.py))
State persists across **32 normalized SQLAlchemy 2.0 ORM tables** managed by Alembic migrations (`0001_initial_schema` -> `0002_widen_eval_split_tag`):

| Domain | Tables | Integrity Guarantees |
| :--- | :--- | :--- |
| **1. Client & Mandate** | `clients`, `client_mandates`, `client_restrictions` | Composite `(client_id, mandate_version)` primary key; historical mandate versioning |
| **2. Instrument Master** | `issuers`, `instruments`, `instrument_rating_history` | Foreign keys to issuer, sector, credit tier, liquidity tier, and lot size |
| **3. Market Environment** | `market_snapshots`, `instrument_prices`, `market_events` | Immutable daily quotes, bid-ask spreads, accrued interest, corporate actions |
| **4. Portfolio State** | `portfolios`, `holdings`, `portfolio_daily_snapshots` | Monotonic `portfolio_version` lock; non-negative cash & quantity constraints |
| **5. PCAP Deliberation** | `deliberations`, `proposals`, `challenges`, `challenge_responses`, `evidence_records`, `claim_assessments`, `adjudications` | Complete causal lineage from `Proposal v1` through `Adjudication` |
| **6. Governance & Exec** | `policies`, `proof_carrying_trades`, `compliance_checks`, `authorizations`, `orders`, `executions` | `CheckConstraint` on `suitability_verification_mode`; unique `order_id` idempotency |
| **7. Event & Outbox** | `outbox_events`, `processed_events` | Monotonic `(simulation_run_id, client_id, client_event_seq)`; `(consumer_group, event_id)` dedup |
| **8. Run & Evaluation** | `simulation_runs`, `evaluation_reports`, `ablation_results`, `scenario_results` | `VARCHAR(64)` benchmark/split tags; persisted 24-case oracle and 5-variant ablations |
| **9. Tamper-Evident Audit** | `audit_ledger` | Append-only sequential `sequence_no` with canonical SHA-256 `prev_hash -> record_hash` chain |

### 4.4 Causal Messaging & Transactional Outbox ([src/apms/messaging/](../src/apms/messaging/))
Every committed trade and simulation milestone persists an `OutboxEventRow` inside the caller's database transaction. `OutboxRelay.flush_once` polls committed unpublished rows via PostgreSQL `FOR UPDATE SKIP LOCKED`, dispatches batches concurrently via `asyncio.gather(..., return_exceptions=True)`, tracks per-row exponential retry backoffs on transient faults, and guarantees identical numerical outcomes across `KafkaEventBus` (`aiokafka`) and `InMemoryEventBus`.

---

## 5. Scalability Profile & 10x Remediation Architecture

Under clean-checkout Reference Profile 1 (`4 vCPU / 8 GB RAM`), single-process PostgreSQL 16 + Kafka KRaft execution completes `50` accounts x `500` sessions in `94.235 s` (`168.812 s` total end-to-end including warm image build, infrastructure startup, dataset verification, full evaluation suite, and UI readiness).

Scaling to **10x capacity (`500` accounts / `250,000` client-days)** encounters two predictable bottlenecks and direct architectural remediations:
1. **Sequential Per-Session Optimization & ORM Flushes:** Solving `CVXPY` programs and committing SQLAlchemy ORM objects inside a single worker scales linearly with client count.  
   *Remediation:* Horizontally shard clients by `hash(client_id) % W` across stateless worker processes sharing read-only tick market/covariance snapshots, and write daily snapshots via PostgreSQL `COPY` bulk streams.
2. **Single-Partition Broker Throughput:** Routing `500` accounts onto single-partition Kafka topics saturates single-broker disk flush latency.  
   *Remediation:* Configure multi-partition Kafka topics keyed by `client_id` paired with parallel consumer-group workers and concurrent `OutboxRelay` pollers (already lock-safe via `FOR UPDATE SKIP LOCKED`).
