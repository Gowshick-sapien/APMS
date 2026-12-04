# APMS - Autonomous Portfolio Management System: Governing Solution Specification

**Document Role:** Independent Engineering, Architecture, Data, Governance, and Evaluation Specification  
**Target Problem:** Problem Statement 5 — Autonomous Portfolio Management System (defined in `The_Governing_Doc.md`)  
**System Designation:** APMS - Autonomous Portfolio Management System (`APMS`)  
**Core Architectural Thesis:** Evidence-Grounded Adversarial Multi-Agent System for Governed Autonomous Portfolio Management  

---

## Executive Summary

**APMS - Autonomous Portfolio Management System (`APMS`)** is a policy-governed, multi-agent autonomous portfolio management and verification ecosystem engineered to manage **50 distinct, independently constrained client accounts** continuously across a **simulated two-year financial horizon (~500 trading sessions)** with **zero compliance breaches** and **zero unsuitable executed trades**.

Rather than instantiating 50 isolated agent runtimes or allowing autonomous agents to approve their own trades, `APMS` separates **decision formulation** from **adversarial scrutiny** and **deterministic transaction authorization**:

1. **Shared Multi-Agent Ecosystem over Isolated Client States:** Six specialized logical agent roles (`Client Intelligence`, `Market Analyst`, `Portfolio Manager`, `Risk & Suitability Analyst`, `Challenger`, and `Decision Adjudicator`) collaborate within a centralized, bounded `LangGraph` orchestration pipeline across strictly isolated per-client state partitions.
2. **Proposition–Challenge–Adjudication Protocol (`PCAP v1.0`):** Every material investment proposal must pass structured adversarial scrutiny (`Propose -> Challenge -> Respond -> Adjudicate`) before reaching execution governance. An independent `Challenger` agent interrogates assumptions, searches raw market and portfolio data for overlooked risks, and proposes alternatives; a `Decision Adjudicator` resolves competing claims via evidence-weighted evaluation and non-compensatory safety vetoes.
3. **Counterfactual Portfolio Evaluation & Proof-Carrying Trades (`PCT`):** Every candidate transaction is simulated deterministically against the current portfolio (`Portfolio_after = Portfolio_before + ProposedTrade`) to quantify post-trade exposures, liquidity, duration, fees, and stress impacts. The proposal, counterfactual results, deliberation trace, and state version locks are assembled into a self-contained Proof-Carrying Trade (`PCT`) record.
4. **Independent Deterministic Governance Gate:** A non-agentic, zero-LLM rule engine independently recomputes all post-trade invariants directly from authoritative PostgreSQL state (never trusting agent self-assertions) and enforces hard client mandates, suitability boundaries, data freshness, and optimistic version locks before issuing an execution token.
5. **Event-Driven Efficiency & Selective Kafka Integration:** A deterministic daily simulation clock updates markets and revalues all 50 portfolios synchronously, while an adaptive trigger evaluator routes only material events into multi-agent deliberation. Selected domain events flow across a protocol-identical `EventBus` interface (`InMemoryEventBus` or optional single-node Apache Kafka KRaft) backed by a transactional outbox, keeping Warm-Image Clean-Checkout execution (`Profile 1`) within the **180-second** ceiling.
6. **Deterministic MVP Core with Future-Compatible LLM Interfaces:** All core financial calculations, constraint optimization, PCAP logic, and compliance checks operate deterministically without external API keys or model downloads, while typed `ReasoningProvider` protocols expose clean extension points for future LLM qualitative enrichment.

| Architectural Dimension | Baseline Specification |
| :--- | :--- |
| **Managed Portfolio Scope** | 50 heterogeneous client accounts across 5 investment segments |
| **Simulation Horizon** | 2 simulated years (`500` trading sessions `1..500`, `501` snapshots with Day 0), 5 regimes, 17 discrete events |
| **Asset Universe** | Fixed-income-dominant multi-asset universe (~36 instruments across 6 classes) |
| **Agent Topology** | 6 specialized logical agent roles orchestrated via `LangGraph` (single backend) |
| **Core Architectural Novelty** | `PCAP v1.0` + Counterfactual Evaluation + Proof-Carrying Trades (`PCT`) |
| **Compliance Control Layer** | Independent deterministic policy gate (`POL-001` through `POL-012`), zero LLM authority |
| **Event Transport** | Protocol-identical `EventBus` (`InMemoryEventBus` / optional single-node Apache Kafka KRaft) + Transactional Outbox |
| **Authoritative Persistence** | PostgreSQL with SQLAlchemy, Alembic migrations, versioned mandates, hash-chained audit ledger |
| **LLM Strategy** | Future-compatible `ReasoningProvider` protocols; zero runtime LLM dependency in MVP |
| **Observability Interface** | React + TypeScript + Recharts dashboard via FastAPI REST + Server-Sent Events (SSE) |
| **Deployment & Runtime Target** | Pinned Docker Compose (`make run`), Reference Profile 1 Warm-Image Clean-Checkout completion in <= 180 seconds |

---

## 1. Problem Decomposition, Scope Boundaries, and Anti-Overkill Charter

### 1.1 Engineering Decomposition of Problem Statement 5

Problem Statement 5 in `The_Governing_Doc.md` requires:

> Engineer multi-agent systems to execute continuous asset management across 50 distinct client accounts over a simulated two-year horizon with zero compliance breaches or unsuitable trades.

Operationalizing this statement yields a clear separation between requirements explicitly mandated by the problem and engineering components required to make the system credible, testable, and verifiable:

| Requirement | Classification | Engineering Interpretation in `APMS` |
| :--- | :--- | :--- |
| Multi-agent system | Explicit | Specialized logical agents with distinct responsibilities collaborate via bounded stateful workflows. |
| 50 distinct client accounts | Explicit | 50 individualized client mandates and strictly isolated portfolio states managed concurrently. |
| Continuous two-year management | Explicit | ~500 daily trading sessions with continuous monitoring, event reaction, and stateful execution. |
| Autonomous execution | Explicit | Trades are proposed, scrutinized, authorized, and executed without human-in-the-loop approval. |
| Zero compliance breaches | Explicit | Hard deterministic policy gate rejects every transaction violating mandate or operational bounds. |
| Zero unsuitable trades | Explicit | Client-specific risk tolerance, horizon, liquidity, and concentration rules enforced pre-execution. |
| Reproducible synthetic environment | Required for Evaluation | Deterministic, correlated 2-year market generator, instrument master, and 50 validated profiles. |
| Portfolio accounting & reconciliation | Strongly Inferred | Exact NAV, cash, fee, coupon, maturity, and position conservation across every simulation step. |
| Decision provenance & audit trail | Strongly Inferred | Versioned state snapshots, deliberation claims, and tamper-evident audit records per decision. |
| Adversarial & empirical proof | Required by `The_Governing_Doc.md` | Scenario oracle, baseline comparisons, agent ablations, and invariant test suites. |
| Observability dashboard | Required Deliverable | Read/control inspection interface showing portfolios, PCAP traces, rejections, and benchmarks. |

### 1.2 Explicit Operational Assumptions

Because the problem statement leaves the specific asset universe, regulatory regime, and market data source unspecified, `APMS` establishes the following explicit, configurable domain assumptions:

1. **Asset Universe:** Fixed-income-dominant multi-asset universe (government securities, corporate bonds across credit tiers, bond ETFs, equity ETFs, money-market instruments, and cash equivalents) reflecting institutional debt-market realities while permitting multi-asset diversification. All rules operate declaratively over instrument attributes so an external catalog can replace the synthetic catalog without code changes.
2. **Simulation Granularity:** Daily trading sessions (`T = 500` sessions representing two simulated years, ~250 sessions/year). Market valuation and accounting execute every day; agent deliberation triggers adaptively on portfolio or market events.
3. **Currency & Costs:** Single functional base currency (INR, configurable) with deterministic proportional transaction costs (basis-point fee + liquidity-tier bid-ask spread slippage) and discrete lot sizing.
4. **Compliance Scope:** Zero compliance breaches and zero unsuitable trades are defined and mathematically verified over the explicit, versioned `APMS` policy catalog (`POL-001` through `POL-012`) and client mandate rules inside the simulated universe.

### 1.3 Anti-Overkill Scope Charter

Every component in `APMS` must justify its existence by enabling autonomous portfolio management, enforcing suitability/compliance, providing measurable proof of effectiveness, or exposing observability. Anything failing this criterion is excluded.

| Component Category | Included in `APMS` MVP | Explicitly Excluded (Anti-Overkill Guardrail) |
| :--- | :--- | :--- |
| **Compute & Deployment** | Modular Python monolith (`src/apms/`) + PostgreSQL + single-node Kafka KRaft via Docker Compose | Kubernetes, multi-broker Kafka clusters, per-agent microservices/containers, Redis |
| **Agent Topology** | 6 logical roles over shared infrastructure with isolated per-client state | 50 duplicated agent graphs/processes; unrestricted natural-language agent chat loops |
| **AI / ML Models** | Deterministic optimization (`CVXPY` + heuristic fallback), analytical rules, typed LLM extension protocols | Runtime LLM API dependency, custom LLM pretraining, RL trading policies, vector DBs / RAG |
| **Trading & Market Mechanics** | Deterministic fill simulator with spread/fee costs, corporate actions, liquidity tiers | Real brokerage APIs, live trading, full limit-order-book microstructure matching |
| **Audit & Governance** | Append-only PostgreSQL ledger with SHA-256 hash chaining and optimistic version locks | Blockchain / distributed ledgers, external regulatory reporting gateways |
| **User Interface** | Dark-industrial React + TypeScript observability dashboard (inspection & run control) | Manual trade execution terminal or human approval workflow blocking autonomy |

### 1.4 Alignment with `The_Governing_Doc.md` Mandates and Evaluation Pillars

`APMS` is engineered directly against the five non-negotiable mandates and four grading pillars in `The_Governing_Doc.md`:

- **One-Command Execution (< 3 minutes):** Under Reference Profile 1 (`4 vCPU`, `8 GB RAM`, pre-cached base images), `make run` executes clean image assembly, container health checks, database migrations, deterministic data verification, 2-year 50-account simulation, scenario/ablation evaluation, and report generation within 180 seconds, leaving the API and dashboard running for inspection.
- **Strict Dependency Pinning:** Container base images pinned by immutable SHA-256 digest; Python packages locked via `pyproject.toml` and `uv.lock` (`uv sync --frozen --no-dev`); frontend dependencies locked via `package-lock.json` (`npm ci`); data generator pinned by configuration version and fixed RNG seed.
- **Empirical Proof via Invariant Verification:** Automated `pytest` suites under `tests/` verify accounting parity, compliance boundary enforcement, suitability checks, idempotency, concurrency version locks, and scenario oracle outcomes.
- **Dynamic & Adversarial Generalization:** Zero hardcoded client IDs or scenario lookup tables in decision logic; evaluated on a chronological out-of-sample split (Months 19–24) and unseen multi-condition adversarial stress tests.
- **Evaluation Pillar Coverage:**
  - *Correctness & System Invariants (35%):* Hard deterministic gate, counterfactual re-computation, version locking, zero-breach invariants, and scenario oracle.
  - *Software Engineering Rigor & Maintainability (25%):* Strict `src/` + `tests/` repository layout, typed Pydantic v2 contracts, Alembic migrations, clean `EventBus` and `ReasoningProvider` abstractions, pinned reproducible Docker setup.
  - *Performance Optimization & Quantitative Depth (20%):* Vectorized NumPy valuation, adaptive event-driven triggering, `CVXPY` constrained optimization, and empirical 3-track benchmarking (Baseline vs. Collaborative Multi-Agent vs. `APMS` PCAP + 5 Ablations).
  - *Technical Defense & Architectural Mastery (20%):* Full decision provenance via `PCT`, explicit trade-off documentation, 10x scaling bottleneck remediation design, and concise 800-word `SUBMISSION.md` readiness.

---

## 2. End-to-End Logical and Runtime Architecture

### 2.1 Six-Layer Reference Architecture

`APMS` separates simulation mechanics, event routing, multi-agent deliberation, deterministic governance, execution accounting, and observability into six cohesive layers:

```mermaid
flowchart TD
    subgraph L1["Layer 1: Financial Simulation Environment"]
        CLK["Simulation Clock (500 Trading Sessions)"]
        MKT["Correlated 3-Layer Market & Event Engine"]
        CLM["50 Client Profiles & Versioned Mandates"]
    end

    subgraph L2["Layer 2: Event Backbone & Orchestration"]
        TRG["Adaptive Trigger Evaluator"]
        KFK["Selective Kafka KRaft / EventBus Abstraction"]
        LGR["LangGraph Bounded Workflow Orchestrator"]
    end

    subgraph L3["Layer 3: Multi-Agent Intelligence & PCAP Layer"]
        CIA["Client Intelligence Agent"]
        MAA["Market Analyst Agent"]
        PMA["Portfolio Manager Agent (Proposer / Respondent)"]
        RSA["Risk & Suitability Analyst"]
        CHL["Challenger Agent (Adversarial Investigator)"]
        ADJ["Decision Adjudicator (Evidence Scorer)"]
    end

    subgraph L4["Layer 4: Transaction Governance & Verification"]
        CFE["Counterfactual Portfolio Evaluator"]
        PCT["Proof-Carrying Trade (PCT) Assembler"]
        CMP["Deterministic Compliance & Authorization Gate (Zero-LLM)"]
    end

    subgraph L5["Layer 5: Execution, Accounting & Audit"]
        EXE["Idempotent Execution Simulator"]
        ACC["Portfolio Accounting & Conservation Engine"]
        AUD["Append-Only Hash-Chained Audit Ledger"]
    end

    subgraph L6["Layer 6: Persistence, Observability & Evaluation"]
        PG[("PostgreSQL Authoritative Store")]
        API["FastAPI REST + SSE Gateway"]
        DSH["React + TypeScript Observability Dashboard"]
        EVL["3-Track Evaluation & Scenario Oracle Runner"]
    end

    CLK --> MKT
    MKT --> TRG
    CLM --> TRG
    TRG -->|"Material Triggers"| KFK
    KFK --> LGR
    LGR --> CIA
    LGR --> MAA
    CIA --> PMA
    MAA --> PMA
    PMA -->|"Stage 1: Proposal"| CHL
    CHL -->|"Stage 2: Challenges"| PMA
    PMA -->|"Stage 3: Revision"| ADJ
    RSA -.->|"Level 2 Pre-Review"| ADJ
    ADJ -->|"Stage 4: Outcome"| CFE
    CFE --> PCT
    PCT --> CMP
    CMP -->|"Authorized Token"| EXE
    CMP -->|"Rejected / Deferred"| AUD
    EXE --> ACC
    ACC --> PG
    AUD --> PG
    PG --> API
    API --> DSH
    PG --> EVL
```

### 2.2 End-to-End Decision and Transaction Lifecycle

For every simulated trading day $t \in [1, 500]$, `APMS` executes a deterministic synchronization sweep across the universe, followed by selective asynchronous/bounded multi-agent deliberation only for triggered client accounts:

```mermaid
sequenceDiagram
    participant Clock as Simulation Clock
    participant Market as Market & Accounting Engine
    participant Trigger as Trigger Evaluator
    participant Bus as Kafka / EventBus
    participant Agents as LangGraph Agents (CI / MA / PM / RS)
    participant PCAP as PCAP (Challenger & Adjudicator)
    participant Gov as Deterministic Governance Gate
    participant Exec as Execution & Ledger (PostgreSQL)

    Clock->>Market: Advance session t, process coupons/maturities/events
    Market->>Market: Revalue all 50 portfolios (vectorized NAV & exposures)
    Market->>Trigger: Evaluate 8 deterministic drift/risk/drawdown/event triggers (T1-T8)
    alt No trigger fired for client c
        Trigger->>Exec: Record passive HOLD monitoring snapshot (Level 0)
    else Trigger fired for client c
        Trigger->>Bus: Publish PORTFOLIO_REVIEW_REQUIRED (key=client_id)
        Bus->>Agents: Invoke isolated per-client LangGraph workflow
        Agents->>Agents: Client Intelligence + Market Analyst build context
        Agents->>PCAP: Portfolio Manager emits InvestmentProposal (v1)
        PCAP->>PCAP: Challenger computes independent counterfactual & challenges
        opt Material Challenges Raised
            PCAP->>Agents: Portfolio Manager emits ChallengeResponse & Proposal (v2)
        end
        opt Level 2 Enhanced Trigger
            Agents->>PCAP: Risk & Suitability Analyst attaches pre-adjudication check
        end
        PCAP->>PCAP: Adjudicator scores evidence & selects outcome
        alt Outcome is REJECT / HOLD / DEFER
            PCAP->>Exec: Persist non-execution decision & deliberation trace
        else Outcome is ACCEPT or ACCEPT_MODIFIED
            PCAP->>Gov: Submit ProofCarryingTrade package
            Gov->>Gov: Recompute counterfactual & verify POL-001..POL-012 + version lock
            alt Any hard rule or version check fails
                Gov->>Exec: Emit REJECTED status & audit failure codes
            else All checks pass
                Gov->>Exec: Issue signed AuthorizationToken -> Idempotent fill & commit
            end
        end
    end
```

### 2.3 Separation of Concerns: Analytical Intelligence vs. Deterministic Governance

A non-negotiable invariant of `APMS` is architectural separation of privilege:

- **Proposing agents (`Portfolio Manager`)** formulate hypotheses and optimize weights, but hold **zero authority** to compute authoritative post-trade compliance, override suitability bounds, or call execution APIs.
- **Adversarial scrutiny (`Challenger` & `Adjudicator`)** improves decision quality by uncovering hidden exposures, stale assumptions, and superior alternatives, but **cannot authorize prohibited trades** or trade off hard restrictions against higher expected returns.
- **Governance (`Compliance & Authorization Engine`)** runs purely deterministic Python verification over raw PostgreSQL state and issues the sole cryptographic/versioned execution token required by the `Execution Simulator`.

---

## 3. Mathematical and Financial Domain Formulation

### 3.1 Instrument Universe and Risk Representation

Each instrument $i \in \mathcal{I}$ ($|\mathcal{I}| = 36$ in the baseline universe) belongs to one of six asset classes $\mathcal{C} = \{\text{CASH}, \text{MONEY\_MARKET}, \text{GOV\_BOND}, \text{CORP\_BOND}, \text{BOND\_ETF}, \text{EQUITY\_ETF}\}$ and carries an explicit structural descriptor:

- **Credit Rating Scale:** Ordinal mapping $R(i) \in \{1, \dots, 10\}$ where `AAA=1`, `AA=2`, `A=3`, `BBB=4` (Investment Grade cutoff $\le 4$), `BB=5`, `B=6`, `CCC=7`, `CC=8`, `C=9`, `D=10` (Defaulted). Government securities and sovereign cash carry $R(i)=1$.
- **Interest-Rate Sensitivity:** Modified duration $D_i \ge 0$ (years) and convexity $C_i \ge 0$ for fixed-income instruments ($D_i = 0$ for cash and pure equity ETFs).
- **Liquidity Classification & Dynamic Reserve ($L_{c,t}$):** Tier $L(i) \in \{\text{TIER\_1\_HIGH}, \text{TIER\_2\_MODERATE}, \text{TIER\_3\_LOW}\}$, coupled with a dynamic per-session liquidity factor $h_{i,t} \in [0, 1]$ (`liquidity_factor`) that shrinks as `effective_spread_bps` widens under stress and drops to `0.0` when suspended or defaulted.
- **ETF Issuer Exemption Tag:** `is_diversified_fund: bool` separates single-name credit issuers (`false`) from diversified index ETFs (`true`), preventing broad ETFs from tripping single-issuer credit caps in `POL-004`.
- **Tradability State:** Boolean flag `is_tradable` and minimum lot size $m_i > 0$. Trading suspensions or defaults immediately set `is_tradable = False` and zero `liquidity_factor`.

### 3.2 Pricing, Cash Flows, and Accounting Conservation Laws

Every client account $c \in \{1, \dots, 50\}$ maintains a strict ledger state $\mathcal{S}_{c,t} = (Cash_{c,t}, \{Q_{c,i,t}\}_{i \in \mathcal{I}_{\text{holdings}}}, \text{version}_{c})$ alongside informational `accrued_interest_breakdown` (embedded inside dirty prices, never double-counted). `Cash_{c,t}` represents operating cash (`INS-CASH-01`, liquidity factor `1.0`, never duplicated as a row in `holdings`), whereas overnight sweep holdings (`INS-CASH-02`) reside explicitly as positions $Q_{c,\text{INS-CASH-02},t}$ inside `holdings`.

**1. Canonical Portfolio Net Asset Value Identity (Continuous Invariant):**
Because all holdings mark using authoritative dirty prices ($P^{\text{dirty}}_{i,t} = P^{\text{clean}}_{i,t} + AI_{i,t}$):
$$NAV_{c,t} = Cash_{c,t} + \sum_{i \in \mathcal{I}_{\text{holdings}}} Q_{c,i,t} \cdot P^{\text{dirty}}_{i,t}$$
where $Q_{c,i,t} \ge 0$ (long-only portfolios; short selling prohibited in all client mandates) and $P^{\text{dirty}}_{i,t} > 0$ for active holdings.

**2. Post-Trade Cash Conservation Identity:**
For any executed trade on instrument $i$ with fill quantity $Q_{\text{fill}} > 0$, execution price $P_{\text{exec}} = P^{\text{dirty}}_{i,t} \cdot (1 + s \cdot \text{slippage}_{i,t})$, and explicit commission/fee $Fee_{i,t} \ge 0$:
$$Cash_{c,\text{after}} = Cash_{c,\text{before}} - s \cdot (Q_{\text{fill}} \cdot P_{\text{exec}}) - Fee_{i,t}$$
where $s = +1$ for `BUY` and $s = -1$ for `SELL`. Every execution must satisfy $Cash_{c,\text{after}} \ge 0$ and $Q_{c,i,\text{after}} \ge 0$. Signed `realized_pnl` across sells, maturities, and default settlements follows:
$$\text{realized\_pnl} = Q_{\text{settled}} \cdot (\text{net\_settlement\_price\_per\_unit} - \text{cost\_basis\_dirty\_price})$$
so asset disposal or default below cost yields a strictly negative realized loss.

**3. Corporate Actions and Universal Return Identity:**
All fixed-income coupons follow schedule-driven payment sessions (`instruments.coupon_sessions`) with exact `ACT/365F` period cash:
$$CashFlowPaid^{\text{coupon}}_{i,t} = \text{Par}_i \cdot \text{coupon\_rate}_i \cdot \frac{\text{CalendarDays}(D_{\text{last\_coupon}}, D_t)}{365}$$
crediting $Cash_{c,t} \leftarrow Cash_{c,t} + Q_{c,i,t} \cdot CashFlowPaid^{\text{coupon}}_{i,t}$ while resetting end-of-session $AI_{i,t}$ to `0.0`.
On maturity session $t = T_{\text{mat},i}$, final principal `Par_i` (plus any final scheduled coupon) populates `principal_or_recovery_paid` and settles into operating cash ($Cash_{c,t} \leftarrow Cash_{c,t} + Q_{c,i,t} \cdot \text{principal\_or\_recovery\_paid}$, $Q_{c,i,t} \leftarrow 0$).
On issuer default events (`credit_tier = 10`, $\rho_i = 0.45$), the defaulted instrument bypasses ordinary credit-spread evolution and DCF valuation, records `principal_or_recovery_paid = \rho_i \cdot \text{Par}_i` alongside `default_recovery_ref_price`, settles immediately into operating cash ($Cash_{c,t} \leftarrow Cash_{c,t} + Q_{c,i,t} \cdot \rho_i \cdot \text{Par}_i$, $Q_{c,i,t} \leftarrow 0$), and prevents double-counting defaulted claim value alongside recovery proceeds.
With $CashFlowPaid_{i,t} = \text{coupon\_cash\_paid}_{i,t} + \text{principal\_or\_recovery\_paid}_{i,t}$, total asset return uses the single continuous identity across coupons, maturities, defaults, and ordinary days:
$$R_{i,t} = \frac{P^{\text{dirty}}_{i,t} - P^{\text{dirty}}_{i,t-1} + CashFlowPaid_{i,t}}{P^{\text{dirty}}_{i,t-1}}$$

**4. Fixed-Income Cash-Flow Valuation & Positivity-Preserving Fund Dynamics:**
Direct fixed-income bonds (`GOV_BOND`, `CORP_BOND`) are priced via deterministic discounted cash flows (DCF) over actual calendar days (`ACT/365F`) across a 3-node interpolated sovereign curve (`policy_rate`, `yield_2y`, `yield_10y`) plus instrument credit spread:
$$P^{\text{dirty}}_{i,t} = \sum_{m: D_m > D_t} \frac{CF_m}{(1 + y_t(\tau_m) + s_{i,t})^{\tau_m}}, \qquad P^{\text{clean}}_{i,t} = P^{\text{dirty}}_{i,t} - AI_{i,t}$$
with analytical modified duration/convexity derived directly from cash flows, annualized YTM solved via frozen `scipy.optimize.brentq` (`[0.0001, 1.0000]`, `xtol=1e-10`, `maxiter=100`, single bracket widening `[-0.05, 5.00]`), and explicit `1e-4` bps-to-decimal unit scaling for spread drift/shocks (`tier_stress_mult = 1.40` for `TIER_3_LOW` under `CREDIT_LIQUIDITY_STRESS`). Perpetual funds (`BOND_ETF`, `EQUITY_ETF`) evolve via positivity-preserving exponential return compounding $P_{i,t} = P_{i,t-1} \cdot \exp(r_{i,t})$, guaranteeing strictly positive prices without arbitrary floor clamping.

### 3.3 Portfolio Risk and Performance Metrics

At every daily valuation step $t$, the deterministic `RiskEngine` computes per-client metrics:

- **Asset-Class & Issuer Weights:** $w_{c,k,t} = \frac{\sum_{i \in k} Q_{c,i,t} P^{\text{dirty}}_{i,t}}{NAV_{c,t}}$ and direct single-name issuer exposure $w_{c,\text{iss},t} = \frac{\sum_{i \in \text{iss},\; \neg \text{diversified}} Q_{c,i,t} P^{\text{dirty}}_{i,t}}{NAV_{c,t}}$.
- **Portfolio Modified Duration:** $D_{c,t} = \sum_{i \in \mathcal{I}} w_{c,i,t} D_{i,t}$.
- **Herfindahl-Hirschman Concentration Index:** $HHI_{c,t} = \sum_{i \in \mathcal{I} \setminus \{\text{CASH}\}} w_{c,i,t}^2$.
- **Dynamic Liquidity-Adjusted Reserve:** $L_{c,t} = \frac{Cash_{c,t} + \sum_{i \in \mathcal{I}_{\text{holdings}}} Q_{c,i,t} P^{\text{dirty}}_{i,t} \cdot h_{i,t}}{NAV_{c,t}}$ (where operating cash `INS-CASH-01` enters via $Cash_{c,t}$ with factor `1.0`, overnight sweep `INS-CASH-02` enters via `holdings` with $h = 1.0$, and market holdings reflect widened stress spreads and zeroed suspended holdings).
- **Rolling Drawdown:** $DD_{c,t} = 1 - \frac{NAV_{c,t}}{\max_{\tau \le t} NAV_{c,\tau}}$.
- **Risk-Adjusted Performance:** Annualized return $\mu_{c,\text{ann}}$, annualized volatility $\sigma_{c,\text{ann}}$, Sharpe ratio $\frac{\mu_{c,\text{ann}} - r_f}{\sigma_{c,\text{ann}}}$, Sortino ratio, and total turnover $\frac{\sum_t \text{TradedNotional}_{c,t}}{2 \cdot \overline{NAV}_c}$.

### 3.4 Constrained Portfolio Optimization Formulation

When a management trigger fires for client $c$, the `OptimizationService` inside the `Portfolio Manager` solves a convex quadratic rebalancing problem via `CVXPY`:

$$\max_{\mathbf{w} \in \mathbb{R}^{|\mathcal{I}|}} \left( \mathbf{w}^T \hat{\boldsymbol{\mu}}_t - \frac{\lambda_c}{2} \mathbf{w}^T \hat{\Sigma}_t \mathbf{w} - \kappa_{\text{tc}} \sum_{i \in \mathcal{I}} \tau_i |w_i - w_{c,i,t}| - \gamma_{\text{drift}} \|\mathbf{A}\mathbf{w} - \mathbf{w}^{\text{target}}_c\|_2^2 \right)$$

subject to client-mandate feasible polytope $\mathcal{W}_c$:
- $\sum_{i \in \mathcal{I}} w_i = 1$ and $w_i \ge 0 \;\; \forall i$ (fully invested long-only allocation including cash)
- $w_i = 0$ for all restricted instruments, non-tradable assets, or debt credit ratings $R(i) > R_{\max,c}$
- $\sum_{i \in \text{EQUITY}} w_i \le w^{\max}_{\text{eq},c}$ and $\sum_{i \in \text{CREDIT}} w_i \le w^{\max}_{\text{cred},c}$
- $\sum_{i \in \text{issuer}(u),\; \neg \text{diversified}} w_i \le w^{\max}_{\text{iss},c} \;\; \forall u$
- $w_{\text{CASH}} + \sum_{i \notin \text{CASH}} h_{i,t} w_i \ge L^{\min}_c$
- $\sum_{i \in \mathcal{I}} w_i D_i \le D^{\max}_c$

If `CVXPY` encounters numerical infeasibility (e.g., an exogenous downgrade forces an existing holding out of compliance and requires an immediate sell-down), a deterministic feasibility-projection fallback computes minimum-cost liquidations to restore mandate compliance first, then reallocates surplus cash within feasible bounds. Orders below a configurable minimum trade threshold (`min_rebalance_notional`) are suppressed to prevent economically wasteful micro-churn.

### 3.5 Canonical Core Domain Schemas

To eliminate schema ambiguity across modules, all domain objects conform to immutable or version-locked Pydantic v2 models (`src/apms/financial/`):

```python
from typing import Literal
from pydantic import BaseModel, Field

class Instrument(BaseModel):
    instrument_id: str
    asset_class: Literal[
        "CASH", "MONEY_MARKET", "GOV_BOND", "CORP_BOND", "BOND_ETF", "EQUITY_ETF"
    ]
    issuer: str
    sector: str
    is_diversified_fund: bool = False
    currency: str = "INR"
    credit_rating: str | None = None
    credit_tier: int | None = Field(default=None, ge=1, le=10)  # 1=AAA .. 4=BBB .. 10=D; null for EQUITY_ETF
    maturity_months_remaining: float | None = None
    coupon_rate: float = 0.0
    coupon_frequency: int = 0
    modified_duration: float = Field(ge=0.0)
    convexity: float = Field(ge=0.0)
    liquidity_tier: Literal["TIER_1_HIGH", "TIER_2_MODERATE", "TIER_3_LOW"]
    base_liquidity_haircut: float = Field(ge=0.0, le=1.0)
    base_spread_bps: float = Field(ge=0.0)
    min_lot_size: float = Field(gt=0.0)
    is_tradable: bool = True
    defaulted: bool = False

class ClientMandate(BaseModel):
    client_id: str
    mandate_version: int = Field(ge=1)
    effective_from_session: int
    segment: Literal[
        "CAPITAL_PRESERVATION", "INCOME_GENERATION",
        "BALANCED_GROWTH", "LONG_TERM_GROWTH", "LIQUIDITY_FOCUSED"
    ]
    risk_profile: Literal["CONSERVATIVE", "MODERATE", "AGGRESSIVE"]
    investment_horizon_months: int = Field(gt=0)
    target_weights: dict[str, float]  # Asset-class weights summing to 1.0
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
    restricted_instruments: list[str] = Field(default_factory=list)
    restricted_classes: list[str] = Field(default_factory=list)
    restricted_sectors: list[str] = Field(default_factory=list)

class PortfolioState(BaseModel):
    client_id: str
    portfolio_version: int = Field(ge=1)
    sim_session: int
    cash_balance: float = Field(ge=0.0)  # Operating cash ledger (INS-CASH-01)
    accrued_interest_breakdown: float = Field(ge=0.0)  # Embedded inside dirty prices; informational only
    holdings: dict[str, float]  # held non-operating-cash instruments (including INS-CASH-02 sweep) -> quantity >= 0
    nav: float = Field(gt=0.0)  # cash_balance + sum(quantity * dirty_price)
    peak_nav: float = Field(gt=0.0)
```

---

## 4. Multi-Agent System Specification

### 4.1 Orchestration Model and Client Isolation

`APMS` implements a **single shared multi-agent orchestration engine** (`LangGraph` `StateGraph`) parameterized by `client_id` and `simulation_date`. It does **not** spawn 50 long-lived agent processes.

- **Strict State Isolation:** Each graph invocation receives an immutable snapshot of one client's mandate, holdings, and cash balance, keyed by `(simulation_run_id, client_id, simulation_date)`. No mutable global portfolio state exists inside agent objects.
- **Bounded Execution:** Maximum iterations, challenge passes, and revision loops are enforced statically in `LangGraph` conditional edges (`max_revisions = 1` for Level 1, `max_cycles = 2` for Level 2).
- **Least-Privilege Tool Binding:** Each agent receives only tools aligned with its responsibility. No intelligence or strategy agent has tool bindings to `execute_order()`, `approve_compliance()`, `alter_cash()`, or `override_mandate()`.

### 4.2 Agent Role Specifications

#### 4.2.1 Client Intelligence Agent (`client_agent`)
- **Primary Responsibility:** Resolves the client's active versioned mandate into an unambiguous, actionable constraint & suitability context for session $t$.
- **Inputs:** Raw `ClientProfile`, `ClientMandate(version)`, current `simulation_date`, recent `MandateChangeEvent`s.
- **Outputs (`MandateContext`):** Active target weights, drift tolerance bands, maximum asset-class/sector/issuer ceilings, minimum liquidity reserve, maximum duration bound (dynamically constrained by remaining investment horizon), rating eligibility filter, and prioritized management objectives (e.g., `LIQUIDITY_PRESERVATION`, `INCOME_STABILITY`, `DE_RISKING`, `RETURN_SEEKING`).
- **Permitted Tools:** `get_client_profile()`, `get_active_mandate()`, `compute_horizon_bounds()`.
- **MVP Implementation:** Deterministic Pydantic schema normalizer and rule validator (extensible via `MandateExtractorProtocol`).

#### 4.2.2 Market Analyst Agent (`market_analyst`)
- **Primary Responsibility:** Interprets quantitative market metrics and discrete market events to identify macro regimes, asset risks, liquidity deterioration, and impacted client portfolios.
- **Inputs:** Market snapshot $t$, rolling price/yield/spread time series, discrete `MarketEvent`s, instrument metadata.
- **Outputs (`MarketAssessment`):** Detected regime label, rolling return/volatility statistics, yield-curve shift summary, credit spread alerts, liquidity deterioration flags, affected instrument/issuer list, and evidence IDs (`MKT-*`, `EVT-*`).
- **Permitted Tools:** `get_market_snapshot()`, `get_price_history()`, `get_credit_spread_series()`, `get_market_events()`, `get_liquidity_metrics()`.
- **MVP Implementation:** Deterministic statistical analytics engine (NumPy/pandas EWMA, z-score anomaly detection, spread widening detection), extensible via `MarketNarrativeProviderProtocol`.

#### 4.2.3 Portfolio Manager Agent (`portfolio_manager`)
- **Primary Responsibility:** Formulates financially defensible investment actions (or explicit `HOLD`) tailored to the client's `MandateContext`, current holdings, trigger events, and `MarketAssessment`, and responds with revisions/counter-evidence during PCAP Stage 3.
- **Inputs:** `MandateContext`, `MarketAssessment`, current portfolio holdings & cash, trigger payload, admissible asset universe.
- **Outputs (`InvestmentProposal` / `ChallengeResponse`):** Proposed trade(s) or `HOLD`, structured supporting claims, explicit underlying assumptions, alternatives evaluated and rejected, expected post-trade impact, and cited evidence IDs.
- **Permitted Tools:** `run_constrained_optimizer()`, `estimate_transaction_cost()`, `query_eligible_instruments()`, `compute_portfolio_metrics()`.
- **Constraint:** Cannot mark its own proposal as `APPROVED` or `SUITABLE`.

#### 4.2.4 Risk & Suitability Analyst (`risk_suitability`)
- **Primary Responsibility:** Performs independent pre-adjudication analytical suitability and risk evaluation against client-specific drawdown tolerance, horizon, credit-migration risk, and stress behavior during Level 2 Enhanced Challenges (`suitability_verification_mode = "ANALYST_LEVEL_2"`). For Level 1 Standard Challenges, baseline suitability is established via deterministic `CounterfactualEvaluator` stress/drawdown checks paired with the Challenger's `SUITABILITY` probe (`suitability_verification_mode = "COUNTERFACTUAL_BASELINE"`), while the deterministic Governance Gate independently enforces all mandatory rules across both tiers.
- **Inputs:** `InvestmentProposal`, `MandateContext`, current portfolio state, `CounterfactualResult`, `MarketAssessment`.
- **Outputs (`SuitabilityReport`):** Multi-dimensional suitability checks (`RISK_TOLERANCE`, `HORIZON_ALIGNMENT`, `DRAWDOWN_HEADROOM`, `LIQUIDITY_STRESS`, `DURATION_RISK`), identified vulnerabilities, and independent recommendation (`SUITABLE`, `CONCERNS_IDENTIFIED`, `UNSUITABLE`).
- **Permitted Tools:** `run_stress_scenario()`, `compute_var_and_drawdown()`, `check_horizon_maturity_fit()`.
- **Role Distinction:** Evaluates client suitability and quantitative risk metrics; does not replace the Challenger's broader reasoning critique or the Governance Gate's binary compliance enforcement.

#### 4.2.5 Challenger Agent (`challenger`)
- **Primary Responsibility:** Acts as the independent adversarial investigator in PCAP Stage 2, actively hunting for unsupported assumptions, overlooked portfolio-level risks, contradictory evidence, and superior alternative actions.
- **Inputs:** Raw `InvestmentProposal`, raw `MarketSnapshot`, raw holdings & cash ledger, `MandateContext`, `InstrumentMaster` (explicitly NOT restricted to the Portfolio Manager's summary).
- **Outputs (`list[Challenge]`):** Evidence-grounded objections categorized across 6 standardized axes with calibrated severity (`CRITICAL`, `HIGH`, `MODERATE`, `LOW`), independently recomputed exposure numbers, and actionable alternative suggestions (`REDUCE_QUANTITY`, `SUBSTITUTE_INSTRUMENT`, `SPLIT_ORDER`, `DEFER`, `HOLD`).
- **Permitted Tools:** `recompute_post_trade_exposures()`, `run_counterfactual()`, `query_comparable_instruments()`, `check_liquidity_trend()`, `check_correlation_cluster()`, `check_data_freshness()`.
- **Independence Invariant:** Must independently recompute cited portfolio ratios from raw holdings rather than echoing the Portfolio Manager's claims.

#### 4.2.6 Decision Adjudicator (`adjudicator`)
- **Primary Responsibility:** Resolves competing claims between Proposer and Challenger using evidence verification, multi-dimensional scoring, counterfactual comparison, and non-compensatory safety rules.
- **Inputs:** Original and revised `InvestmentProposal`s, `Challenge` list, `ChallengeResponse` list, `SuitabilityReport` (when applicable), `CounterfactualResult`s for both original and revised variants, `EvidenceRecord`s.
- **Outputs (`AdjudicationResult`):** Selected resolution (`ACCEPT`, `ACCEPT_MODIFIED`, `REJECT`, `DEFER`, `HOLD`), accepted/rejected claim IDs, unresolved challenges, selected proposal version, rationale, and flag for Governance Gate submission.
- **Constraint:** Evaluates quality and independence of evidence (never mere agent headcount/voting) and cannot override or negotiate hard policy constraints.

### 4.3 Future-Compatible LLM Integration Interfaces

`APMS` executes **100% deterministically with zero LLM calls in the MVP**, ensuring offline container reproducibility, deterministic backtesting, zero API key requirements, and sub-180s execution. To support future qualitative intelligence cleanly without refactoring the multi-agent architecture, `APMS` defines strict Python `Protocol` interfaces under `src/apms/llm/`:

```python
from typing import Protocol

class MandateExtractorProtocol(Protocol):
    def extract_mandate_candidates(
        self, raw_policy_text: str, client_id: str
    ) -> dict:
        """Parse unstructured investment policy statements into candidate schema
        subject to deterministic Pydantic validation before activation."""
        ...

class MarketNarrativeProviderProtocol(Protocol):
    def synthesize_assessment(
        self, market_snapshot_id: str, indicators: dict, events: list[dict]
    ) -> dict:
        """Produce structured qualitative market regime commentary strictly
        referencing verified indicator IDs."""
        ...

class DecisionExplainerProtocol(Protocol):
    def explain_decision(
        self, proof_carrying_trade: dict, adjudication: dict
    ) -> str:
        """Render human-readable audit rationale strictly grounded in fields
        present inside the verified ProofCarryingTrade and AdjudicationResult."""
        ...
```

- **MVP Bindings:** Implemented by `DeterministicRuleMandateParser`, `DeterministicRegimeNarrator`, and `TemplateAuditExplainer`.
- **Future LLM Guardrails:** Any future `OpenAI` / `Gemini` / `Anthropic` / `Ollama` adapter implementing these protocols is constrained to temperature `0`, strict JSON schema validation via Pydantic v2, explicit timeouts, fallback to the deterministic implementation on error, and zero access to Category A (financial math) or Category C (compliance/execution) operations.

---

## 5. Proposition–Challenge–Adjudication Protocol (`PCAP v1.0`)

### 5.1 Protocol Objectives and Design Boundary

`PCAP v1.0` is the central architectural contribution of `APMS`: **no material investment proposal may advance to execution governance solely on the reasoning of the agent that proposed it.**

**Critical Architectural Boundary:** `PCAP` is a **decision-quality and risk-discovery mechanism**, not a compliance gate.
- `PCAP` improves proposals by catching subtle risks (e.g., liquidity deterioration, duration clustering, correlated holdings, superior alternative instruments, stale assumptions) that technically pass binary compliance rules yet represent inferior portfolio management.
- Any hard-constraint violation detected at any point bypasses deliberation and routes directly to deterministic governance rejection; adversarial debate can never delay, average out, or overturn a mandatory hard compliance block.

### 5.2 Four-Stage Bounded Lifecycle

`PCAP` operates as a `LangGraph` subgraph inside the client workflow, progressing through four strictly typed stages (`Propose -> Challenge -> Respond -> Adjudicate`) before handoff to `Govern`:

```mermaid
stateDiagram-v2
    [*] --> Stage1_Proposition: Material Trigger Fired
    Stage1_Proposition --> Stage2_Challenge: InvestmentProposal (v1) Emitted
    Stage2_Challenge --> Stage4_Adjudication: Zero Material Challenges
    Stage2_Challenge --> Stage3_Response: Material Challenges Found
    Stage3_Response --> Stage2_Challenge: Level 2 Targeted Re-probe (cycle < 2)
    Stage3_Response --> Stage4_Adjudication: Revised Proposal (v2) / Contested Claims
    Stage4_Adjudication --> Governance_Gate: ACCEPT or ACCEPT_MODIFIED
    Stage4_Adjudication --> Decision_Recorded: REJECT / HOLD / DEFER
    Governance_Gate --> Execution_Engine: APPROVED (Token Issued)
    Governance_Gate --> Decision_Recorded: REJECTED / DEFERRED
    Execution_Engine --> Decision_Recorded: Committed to Ledger
    Decision_Recorded --> [*]
```

### 5.3 Three-Tier Selective Activation Policy

Running adversarial deliberation on passive valuation ticks or every client every day would violate runtime budgets and create pointless overhead. `APMS` uses a three-tier activation policy governed by `src/apms/deliberation/triggers.py`:

| Activation Level | Triggering Operations | Protocol Behavior |
| :--- | :--- | :--- |
| **Level 0 — No Deliberation** | Daily price ingestion, portfolio NAV valuation, coupon/maturity cash accounting, monitoring with all metrics inside client drift bands. | No `PCAP` cycle invoked. Deterministic monitoring heartbeat logged. |
| **Level 1 — Standard Challenge** | Routine drift-band rebalancing, standard single-instrument buy/sell adjustments within normal liquidity and concentration margins. | Bounded single cycle: `1 Proposal -> 1 Challenge Pass (including deterministic Counterfactual + Challenger SUITABILITY check; mode = COUNTERFACTUAL_BASELINE) -> 1 PM Response/Revision -> 1 Adjudication`, followed by independent deterministic Governance Gate (`POL-001..012`). |
| **Level 2 — Enhanced Challenge** | Allocation shift exceeding client materiality threshold, issuer credit downgrade, liquidity tier deterioration (`TIER_2`/`TIER_3`), new issuer introduction, drawdown approaching tolerance (`T8`), high cross-asset correlation alert, or `Market Analyst` / `Portfolio Manager` risk divergence. | Up to 2 targeted counterfactual/evidence retrieval probes, mandatory pre-adjudication `Risk & Suitability` `SuitabilityReport` (`mode = ANALYST_LEVEL_2`), max 2 challenge cycles. Missing decision-critical data forces immediate `DEFER`. |

### 5.4 Canonical Pydantic Data Contracts

Every message exchanged across `PCAP` is validated via strict Pydantic v2 models (`src/apms/deliberation/`):

```python
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, Field

class EvidenceRecord(BaseModel):
    evidence_id: str
    source_type: Literal[
        "MARKET_SNAPSHOT", "PORTFOLIO_STATE", "MANDATE_RULE",
        "COUNTERFACTUAL", "MARKET_EVENT", "RISK_CALCULATION"
    ]
    reference_timestamp: str
    freshness_age_sessions: int
    payload_digest: str
    metrics: dict[str, float | str | bool]

class StructuredClaim(BaseModel):
    claim_id: str
    assertion: str
    evidence_ids: list[str]
    source_agent: str
    assumption_dependencies: list[str] = Field(default_factory=list)
    quantified_effect: dict[str, float] = Field(default_factory=dict)

class InvestmentProposal(BaseModel):
    proposal_id: UUID
    version: int = 1
    client_id: str
    mandate_version: int
    portfolio_version: int
    market_snapshot_id: str
    action: Literal["BUY", "SELL", "HOLD"]
    instrument_id: str | None
    quantity: float = Field(ge=0.0)
    estimated_price: float = Field(ge=0.0)
    objective: str
    supporting_claims: list[StructuredClaim]
    assumptions: list[str]
    alternatives_considered: list[dict[str, str]]
    expected_impact: dict[str, float]
    evidence_ids: list[str]

class Challenge(BaseModel):
    challenge_id: UUID
    proposal_id: UUID
    category: Literal[
        "EVIDENCE", "ASSUMPTION", "MARKET",
        "PORTFOLIO", "SUITABILITY", "ALTERNATIVE"
    ]
    severity: Literal["CRITICAL", "HIGH", "MODERATE", "LOW"]
    claim: str
    explanation: str
    independently_computed_metrics: dict[str, float | str]
    evidence_ids: list[str]
    affected_constraints: list[str]
    recommended_action: Literal[
        "RETAIN", "REDUCE_QUANTITY", "SUBSTITUTE_INSTRUMENT",
        "SPLIT_ORDER", "DEFER", "HOLD", "REJECT"
    ]
    alternative_instrument_id: str | None = None
    alternative_quantity: float | None = None

class ChallengeResponse(BaseModel):
    challenge_id: UUID
    response_type: Literal["ACCEPT", "CONTEST", "INVESTIGATE"]
    explanation: str
    evidence_ids: list[str]
    revised_quantity: float | None = None
    revised_instrument_id: str | None = None
    unresolved: bool = False

class AdjudicationResult(BaseModel):
    deliberation_id: UUID
    proposal_id: UUID
    outcome: Literal["ACCEPT", "ACCEPT_MODIFIED", "REJECT", "DEFER", "HOLD"]
    accepted_claim_ids: list[str]
    rejected_claim_ids: list[str]
    unresolved_challenge_ids: list[str]
    selected_proposal_version: int | None
    decision_rationale: str
    claim_scores: dict[str, float]
    evidence_ids: list[str]
    requires_governance_review: bool
```

#### Canonical `LangGraph` `DeliberationState`

```python
from typing import TypedDict

class DeliberationState(TypedDict):
    simulation_run_id: str
    client_id: str
    sim_session: int
    deliberation_level: int  # 0=None, 1=Standard, 2=Enhanced
    mandate_context: dict
    market_assessment: dict
    proposal: InvestmentProposal | None
    proposal_history: list[InvestmentProposal]
    challenges: list[Challenge]
    responses: list[ChallengeResponse]
    suitability_report: dict | None
    evidence: list[EvidenceRecord]
    counterfactual_results: list[dict]
    cycle_count: int
    revision_count: int
    adjudication: AdjudicationResult | None
    status: str
```

### 5.5 Challenger Independence and Standardized Challenge Categories

To prevent circular "echo-chamber" reasoning, the `Challenger` executes independent verification across six standardized probe categories:

| Challenge Category | Investigation Target | Deterministic Probe & Example Finding |
| :--- | :--- | :--- |
| **`EVIDENCE`** | Validity, completeness, and freshness of cited inputs | Verifies `freshness_age_sessions <= max_staleness_limit`; flags missing/stale price snapshots. |
| **`ASSUMPTION`** | Unverified implicit premises in the proposal | Checks whether assumed liquidity or low volatility actually holds over recent rolling sessions. |
| **`MARKET`** | Contradictory market regime or spread dynamics | Detects widening issuer credit spreads or adverse rate regime shifts contradicting a buy thesis. |
| **`PORTFOLIO`** | Aggregate post-trade exposure and correlation clustering | Independently runs counterfactual allocation to expose issuer/sector concentration spikes or maturity bunching. |
| **`SUITABILITY`** | Client-specific mandate alignment beyond basic thresholds | Checks whether bond maturity exceeds remaining investment horizon or duration spike harms conservative drawdown buffer. |
| **`ALTERNATIVE`** | Opportunity cost against eligible peer instruments | Scans peer instruments in the admissible universe for superior yield-per-unit-risk, lower spread cost, or higher liquidity. |

Severity reflects **potential financial or mandate consequence**, not subjective probability:
- `CRITICAL`: Potential breach of hard restriction, acute suitability mismatch, stale/missing valuation data, or severe liquidity/default hazard.
- `HIGH`: Material risk degradation or dominant superior alternative that warrants quantity reduction or instrument substitution.
- `MODERATE`: Secondary risk trade-off (e.g., modest duration extension or elevated transaction fee) justifying targeted tightening.
- `LOW`: Informational observation logged for audit without blocking or modifying the trade.

### 5.6 Evidence-Weighted Claim Evaluation and Non-Compensatory Rules

In Stage 4, the `Decision Adjudicator` evaluates each material claim across six normalized dimensions in $[0, 1]$:
- **Validity ($V$):** Is the underlying `EvidenceRecord` present, hash-verified, and accurately reproduced?
- **Relevance ($R$):** Does the evidence directly measure the claim's causal mechanism?
- **Freshness ($F$):** Decays monotonically with `freshness_age_sessions` relative to the active simulation tick.
- **Analytical Validity ($A$):** Does independent deterministic recalculation confirm the cited numeric delta?
- **Materiality ($M$):** Magnitude of portfolio impact (e.g., $\Delta \text{Weight}$, $\Delta \text{Duration}$, $\Delta \text{Liquidity}$ relative to client thresholds).
- **Independence Check:** Claims derived from the exact same unverified assumption or repeating the same single metric are deduplicated so multi-agent repetition never inflates weight.

Claims are prioritized via the composite evidence score:
$$E = 0.25 V + 0.20 R + 0.15 F + 0.20 A + 0.20 M$$

**Non-Compensatory Adjudication Rules (Hard Safety Safeguards):**
1. **Zero Averaging Over Hard Violations:** A verified `CRITICAL` challenge indicating a hard restriction breach immediately forces `REJECT` regardless of high expected return or high $E$ scores on proposer claims.
2. **Absence of Evidence Is Not Safety:** Unresolved `HIGH`/`CRITICAL` challenges lacking valid counter-evidence force `DEFER` or `REJECT`, never optimistic acceptance.
3. **Constructive Modification Precedence:** When a proposal resolves a valid `HIGH`/`MODERATE` concern via quantity reduction or instrument substitution (`ACCEPT_MODIFIED`) and counterfactual evaluation confirms improved risk-adjusted post-trade metrics without regression, `ACCEPT_MODIFIED` is preferred over blanket rejection—preventing false rejections.

### 5.7 Bounded Deliberation Limits and Termination Rules

| Control Parameter | `APMS` Protocol Limit | Enforcement Behavior |
| :--- | :--- | :--- |
| Initial proposals per trigger | `1` | Single structured `InvestmentProposal (v1)`. |
| Challenger passes | `1` (Level 1) / max `2` (Level 2) | Deduplicates identical challenges via `(category, affected_constraints)` key. |
| Portfolio Manager revisions | `1` | Emits `ChallengeResponse` and optional `InvestmentProposal (v2)`. |
| Targeted evidence retrievals | Max `2` (Level 2 only) | Bounded counterfactual/liquidity re-queries before final adjudication. |
| Unresolved critical challenge | Terminal `REJECT` or `DEFER` | Never retries endlessly. |
| Missing decision-critical data | Immediate `DEFER` | Blocks trade until valid market snapshot is restored. |

---

## 6. Transaction Governance: Counterfactual Evaluation, Proof-Carrying Trades, and Compliance Gate

### 6.1 Deterministic Counterfactual Portfolio Evaluator

Before any candidate trade enters compliance authorization (and also callable by the `Challenger` and `Adjudicator` during `PCAP`), `src/apms/governance/counterfactual.py` creates an isolated in-memory deep copy of the client's committed portfolio and simulates the exact post-trade state:

$$\text{Portfolio}_{\text{after}} = \text{ApplyTrade}(\text{Portfolio}_{\text{before}}, \text{ProposedTrade}, \text{MarketSnapshot}_t)$$

It deterministically computes:
- Pre-trade and post-trade `NAV`, `Cash`, and dynamic `liquidity_ratio` ($L_{c,t}$, accounting for execution price, bid-ask slippage, transaction fees, and dynamic liquidity haircuts $h_{i,t}$).
- Exact post-trade weights by asset class, sector, issuer, and credit rating tier.
- Pre/post portfolio modified duration $\Delta D_c$, concentration $\Delta HHI_c$, and weighted-average credit score.
- **One-Step Stress Sensitivity:** Hypothetical portfolio drawdown under a `+100 bps` parallel yield-curve shock and `+150 bps` corporate credit-spread shock, verifying that the post-trade portfolio remains resilient relative to client drawdown limits.

```python
class CounterfactualResult(BaseModel):
    client_id: str
    portfolio_version: int
    market_snapshot_id: str
    pre_nav: float
    post_nav: float
    pre_cash: float
    post_cash: float
    estimated_fee_and_slippage: float
    estimated_spread_cost_bps: float
    estimated_net_yield: float
    pre_liquidity_ratio: float
    post_liquidity_ratio: float
    pre_duration: float
    post_duration: float
    pre_hhi: float
    post_hhi: float
    pre_drawdown: float
    post_stressed_drawdown: float
    pre_issuer_weights: dict[str, float]
    pre_sector_weights: dict[str, float]
    post_asset_class_weights: dict[str, float]
    post_issuer_weights: dict[str, float]
    post_sector_weights: dict[str, float]
    stress_drawdown_100bps_rate: float
    stress_drawdown_150bps_spread: float
```

### 6.2 Proof-Carrying Trade (`PCT`) Specification

When `PCAP` yields `ACCEPT` or `ACCEPT_MODIFIED`, the `ProofCarryingTrade` assembler (`src/apms/governance/proof_carrying_trade.py`) packages the selected proposal together with its full evidentiary chain and cryptographic state digest:

```python
class ProofCarryingTrade(BaseModel):
    pct_id: UUID
    trade_id: UUID
    idempotency_key: str
    client_id: str

    # Authoritative State Locks
    mandate_version: int
    portfolio_version: int
    market_snapshot_id: str
    policy_version: str

    # Deliberation Lineage
    deliberation_id: UUID
    original_proposal_version: int
    selected_proposal_version: int
    adjudication_outcome: Literal["ACCEPT", "ACCEPT_MODIFIED"]
    evidence_ids: list[str]
    deliberation_summary: dict

    # Trade Specification
    action: Literal["BUY", "SELL"]
    instrument_id: str
    quantity: float
    expected_execution_price: float
    estimated_total_cost: float

    # Deterministic Counterfactual Snapshot & Suitability Verification Mode
    counterfactual: dict[str, float | dict[str, float]]
    suitability_verification_mode: Literal["COUNTERFACTUAL_BASELINE", "ANALYST_LEVEL_2"]
    suitability_report_id: UUID | None = None  # Required non-null when mode == ANALYST_LEVEL_2; null under Level 1 COUNTERFACTUAL_BASELINE

    # Tamper-Evident Integrity Digest
    payload_sha256: str

    # Mutated ONLY by Deterministic Governance Engine
    compliance_status: Literal["PENDING", "APPROVED", "REJECTED", "DEFERRED"] = "PENDING"
    policy_check_results: list[dict] = Field(default_factory=list)
    authorization_token: str | None = None
```

**Canonical `payload_sha256` Serialization Contract:** `ProofCarryingTrade` validation enforces exact field correspondence: `suitability_report_id` must be present when `suitability_verification_mode == "ANALYST_LEVEL_2"` and `None` when `COUNTERFACTUAL_BASELINE"`. The cryptographic digest `payload_sha256` is computed via canonical JSON (`json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=True)` with standardized Decimal rounding to `1e-8`) over the immutable pre-governance body (`pct_id`, `trade_id`, `idempotency_key`, `client_id`, `mandate_version`, `portfolio_version`, `market_snapshot_id`, `policy_version`, `deliberation_id`, `original_proposal_version`, `selected_proposal_version`, `adjudication_outcome`, `evidence_ids`, `deliberation_summary`, `action`, `instrument_id`, `quantity`, `expected_execution_price`, `estimated_total_cost`, `counterfactual`, `suitability_verification_mode`, and `suitability_report_id`), explicitly **excluding** `payload_sha256` itself and the mutable post-governance fields (`compliance_status`, `policy_check_results`, `authorization_token`). Any post-assembly mutation to trade attributes, locks, or counterfactual metrics invalidates `payload_sha256` and triggers immediate `REJECTED` inside the Governance Gate.

### 6.3 Independent Zero-Trust Compliance and Authorization Gate

The `Compliance & Authorization Engine` (`src/apms/governance/compliance.py` and `authorization.py`) operates on a **zero-trust principle**:
- It **ignores** any self-reported `suitability` or `expected_impact` summary inside the `PCT` as an authority source.
- It fetches the latest committed `ClientMandate`, `Portfolio`, `Holdings`, `Instrument`, and `MarketSnapshot` directly inside a PostgreSQL transaction, recomputes the counterfactual post-trade portfolio from scratch, verifies `payload_sha256`, and evaluates every policy in the declarative catalog below:

| Policy Code | Rule Name | Deterministic Enforcement Condition | Breach Outcome |
| :--- | :--- | :--- | :--- |
| **`POL-001`** | Restricted Asset / Category Prohibition | `instrument_id not in mandate.restricted_instruments` and `asset_class not in mandate.restricted_classes` and `sector not in mandate.restricted_sectors` | `REJECTED` |
| **`POL-002`** | Minimum Credit Quality Floor | For debt/credit BUY (or net exposure increase): `instrument.credit_tier <= mandate.max_credit_tier` (`EQUITY_ETF` exempt via null credit tier); downgraded holdings blocked from BUY | `REJECTED` |
| **`POL-003`** | Post-Trade Asset-Class Ceiling | Post-trade equity weight $\le w^{\max}_{\text{eq},c}$ and credit weight $\le w^{\max}_{\text{cred},c}$ (for every capped class) | `REJECTED` |
| **`POL-004`** | Single-Issuer Concentration Cap | Post-trade direct single-name weight of `instrument.issuer` (`is_diversified_fund == false`) $\le w^{\max}_{\text{iss},c}$ (unless SELL reduces an existing excess) | `REJECTED` |
| **`POL-005`** | Sector Concentration Cap | Post-trade weight of `instrument.sector` $\le w^{\max}_{\text{sec},c}$ (unless SELL reducing excess) | `REJECTED` |
| **`POL-006`** | Dynamic Liquidity-Adjusted Reserve | Post-trade $L_{c,t} \ge \text{mandate.min\_liquidity\_ratio}$ (unless SELL increases $L_{c,t}$ toward target) | `REJECTED` |
| **`POL-007`** | Cash & Position Sufficiency | BUY: `Cash_before >= notional + fee`; SELL: `Q_held >= Q_sell`; `Cash_after >= 0` | `REJECTED` |
| **`POL-008`** | Tradability & Lot Size Compliance | `instrument.is_tradable == True` and `not instrument.defaulted` and `quantity >= min_lot_size` and lot-multiple valid | `REJECTED` |
| **`POL-009`** | Horizon & Portfolio Duration Bound | Post-trade `portfolio_duration <= mandate.max_duration` and BUY bond remaining maturity compatible with `mandate.investment_horizon_months` | `REJECTED` |
| **`POL-010`** | Risk Tolerance, Drawdown Defense & Stress Loss Bound | (a) Volatility tier allowed by `mandate.risk_profile`; (b) worst counterfactual 1-step stress loss $\max(\text{stress\_100bps\_rate}, \text{stress\_150bps\_spread}) \le \text{mandate.max\_stress\_loss\_tolerance}$; (c) **`max_drawdown_tolerance` Rule:** if pre-trade rolling drawdown $DD_{c,t} \ge 0.85 \cdot \text{mandate.max\_drawdown\_tolerance}$ (or already in market-driven breach, triggering `DRAWDOWN_DEFENSE`), reject any risk-increasing trade ($\Delta D_c > 0$, $\Delta w_{\text{eq},c} > 0$, $\Delta \text{stress\_loss} > 0$, or $\Delta L_{c,t} < 0$) while permitting risk-reducing / liquidity-raising sells; otherwise reject any trade whose stressed post-trade drawdown exceeds `mandate.max_drawdown_tolerance`. | `REJECTED` |
| **`POL-011`** | Market Snapshot Freshness & Validity | Snapshot exists, `dirty_price > 0`, `not is_stale`, `quote_age_sessions <= max_execution_staleness_sessions` (`0` sessions) | `DEFERRED` / `REJECTED` |
| **`POL-012`** | Optimistic Version & State Lock | Active DB `mandate_version == pct.mandate_version`, `portfolio_version == pct.portfolio_version`, `current_snapshot_id == pct.market_snapshot_id` | `REQUIRES_REVISION` (re-enter workflow) |

**`AuthorizationToken` Trust Boundary & Single-Use Consumption:** Only when all 12 policies pass does `ComplianceEngine` transition status to `APPROVED` and invoke `AuthorizationEngine` (`src/apms/governance/authorization.py`). `AuthorizationEngine` signs the single-use `AuthorizationToken` using HMAC-SHA256 with a server-side signing secret (`APMS_AUTH_HMAC_SECRET`) isolated exclusively at the Governance boundary (inaccessible to `PM`, `Challenger`, `Adjudicator`, or simulation callers), binding `(token_id, pct_id, payload_sha256, trade_id, client_id, portfolio_version, mandate_version, market_snapshot_id, expires_at_session)`, and persists the record in `authorizations` with `consumed_at = NULL`. Before mutating cash or holdings, `ExecutionSimulator` inside a `SELECT ... FOR UPDATE` PostgreSQL transaction verifies: (1) valid HMAC signature, (2) token claims match the locked DB `PortfolioState`, `Mandate`, and `PCT` `payload_sha256`, and (3) atomic `UPDATE authorizations SET consumed_at = NOW() WHERE token_id = :id AND consumed_at IS NULL` updates `1` row—blocking any forged, replayed, or stale token.

### 6.4 Stale-State Revalidation and Idempotent Execution

- **Version-Drift Protection (`POL-012`):** If a coupon payment, corporate downgrade, or mandate update advances `portfolio_version` or `mandate_version` between `PCAP` adjudication and governance authorization, `POL-012` halts execution immediately. The proposal is invalidated and returned for fresh counterfactual computation and re-deliberation against the new state.
- **Idempotent Execution:** Every authorized order carries a deterministic `idempotency_key` (`SHA256(simulation_run_id || client_id || simulation_date || trade_id)`). PostgreSQL enforces a `UNIQUE` constraint on `(client_id, idempotency_key)` in the `executions` table; duplicate message deliveries are cleanly acknowledged without re-mutating holdings or cash.

---

## 7. Continuous Two-Year Simulation and Selective Event-Driven Backbone

### 7.1 Daily Simulation Clock and Adaptive Decision Triggers

`APMS` simulates 500 daily trading sessions ($\approx 2$ years) via a deterministic `SimulationClock` (`src/apms/simulation/clock.py`). Evaluating full multi-agent deliberation for 50 accounts on every day would generate $50 \times 500 = 25,000$ unnecessary workflows. Instead, `APMS` separates **continuous daily monitoring** from **event-driven portfolio action**:

Every session $t$:
1. Market state advances; discrete events (coupons, maturities, rate shocks, downgrades, defaults, liquidity stress, suspensions) apply deterministically.
2. Vectorized NumPy accounting revalues all 50 portfolios (`NAV`, weights, duration, liquidity, drawdown).
3. The `TriggerEvaluator` checks eight deterministic conditions per client $c$:
   - **T1 (Allocation Drift):** $\max_k |w_{c,k,t} - w^{\text{target}}_{c,k}| > \text{drift\_threshold}_c$
   - **T2 (Approaching Concentration/Exposure Limit):** Any exposure $\ge 90\%$ of hard client limit (proactive warning before breach)
   - **T3 (Credit Migration / Downgrade):** Held or eligible instrument experiences rating change or default
   - **T4 (Liquidity Buffer Erosion):** $L_{c,t} < L^{\min}_c + \text{buffer}_c$
   - **T5 (Market/Volatility Shock):** Daily asset price move $> 2.5 \sigma_i$ or regime transition detected
   - **T6 (Cash-Flow Event):** Coupon inflow or bond maturity creates uninvested cash above cash-drag threshold
   - **T7 (Scheduled Periodic Review):** Configurable periodic check (e.g., every 20 trading sessions) if no event-driven trigger fired recently
   - **T8 (Drawdown Tolerance Defense):** Rolling drawdown $DD_{c,t} \ge 0.85 \cdot \text{mandate.max\_drawdown\_tolerance}$, activating `DRAWDOWN_DEFENSE` Level 2 review and permitting risk-reducing rebalances while blocking risk-increasing additions

Only triggered accounts enter the `LangGraph` + `PCAP` workflow, preserving continuous two-year management responsiveness while ensuring fast execution within the Warm-Image Clean-Checkout 180-second target.

**Configurable Baseline Trigger & Simulation Defaults (`config.py`):**

| Parameter | Default Baseline Value | Scope / Configurability |
| :--- | :--- | :--- |
| `approach_limit_ratio` (T2) | `0.90` (90% of hard ceiling) | Global setting; triggers proactive review before limit breach |
| `shock_zscore_threshold` (T5) | `2.5` standard deviations | Rolling 20-session asset volatility anomaly threshold |
| `cash_drag_threshold` (T6) | `0.03` (3% excess cash above liquidity floor) | Prevents uninvested coupon/maturity cash drag |
| `periodic_review_interval` (T7) | `20` trading sessions | Guarantees scheduled check even in calm markets |
| `drawdown_warning_ratio` (T8) | `0.85` (85% of `max_drawdown_tolerance`) | Activates `DRAWDOWN_DEFENSE` Level 2 scrutiny & de-risking filter |
| `min_rebalance_notional_pct` | `0.01` (1.0% of portfolio NAV) | Suppresses economically trivial micro-trades |
| `max_execution_staleness_sessions` | `0` sessions | Hard freshness ceiling for `POL-011` trade execution |
| `stress_rate_shock_bps` / `spread_shock_bps` | `+100 bps` / `+150 bps` | Counterfactual one-step adverse scenario evaluation |

### 7.2 Simulated Execution, Transaction Cost, and Settlement Model

The `ExecutionSimulator` (`src/apms/simulation/execution.py`) enforces realistic financial execution mechanics:
- **Execution Gate Verification:** Rejects any call lacking a valid, unconsumed `AuthorizationToken` verified against `compliance_checks`.
- **Execution Price & Slippage:** Incorporates regime-dependent half-spread cost:
  $$P_{\text{exec}} = P_{i,t} \cdot \left(1 + s \cdot \frac{\text{effective\_spread\_bps}_{i,t}}{20000}\right)$$
  where $\text{effective\_spread\_bps}_{i,t}$ scales upward under `LIQUIDITY_STRESS`.
- **Explicit Transaction Fees:** Fixed-income vs. ETF brokerage/clearing bps fee deducted from cash.
- **Atomic Settlement:** Cash, holding quantity, realized/unrealized PnL, `portfolio_version = portfolio_version + 1`, outbox event, and audit hash-chain record all commit in a single PostgreSQL `SERIALIZABLE`/`READ COMMITTED` transaction with `SELECT ... FOR UPDATE` row lock on the client portfolio.

### 7.3 Selective Apache Kafka Event Backbone (Optional Transport)

Apache Kafka (deployed as a lightweight single-node KRaft container without ZooKeeper when `EVENT_BUS_BACKEND=kafka`) distributes domain events asynchronously for decoupled lifecycle tracking, asynchronous triggers, and live dashboard streaming, without introducing distributed consensus headaches or correctness dependencies into financial commits:

| Kafka Topic | Partition Key | Emitted Events | Primary Consumers |
| :--- | :--- | :--- | :--- |
| `market.events` | `instrument_id` / `global` | `SIMULATION_DAY_ADVANCED`, `MARKET_STATE_UPDATED`, `MARKET_EVENT_OCCURRED` | Market Analyst, Valuation Engine |
| `portfolio.events` | `client_id` | `PORTFOLIO_REVALUED`, `PORTFOLIO_REVIEW_REQUIRED`, `PORTFOLIO_UPDATED` | LangGraph Orchestrator, Dashboard SSE |
| `trade.proposals` | `client_id` | `TRADE_PROPOSED`, `PCAP_CHALLENGE_ISSUED`, `PCAP_ADJUDICATED` | Governance Gateway, Audit Stream |
| `trade.decisions` | `client_id` | `TRADE_AUTHORIZED`, `TRADE_REJECTED`, `TRADE_DEFERRED` | Execution Service, Audit Stream |
| `trade.executions` | `client_id` | `TRADE_EXECUTED`, `CORPORATE_ACTION_SETTLED` | Accounting Reconciliation, Dashboard SSE |
| `system.audit` | `client_id` | `INVARIANT_CHECKED`, `MANDATE_VERSION_UPDATED`, `SIMULATION_COMPLETED` | Evaluation Reporter, Dashboard SSE |

**Per-Topic Ordering Boundary & Cross-Topic Causal Sequencing:** Partitioning client-scoped topics by `client_id` guarantees ordering **only within a single partition of a single topic**—Kafka provides **no global causal order across multiple topics** (`portfolio.events`, `trade.proposals`, `trade.decisions`, `trade.executions`, `system.audit`). To guarantee end-to-end causality cleanly:
1. Every event envelope carries `(simulation_run_id, client_id, client_event_seq, event_id, causation_id)`, where `client_event_seq` is allocated strictly monotonically per client inside PostgreSQL at commit time.
2. Consumers maintain `processed_events` deduplication alongside last-seen `client_event_seq` gap/out-of-order checks.
3. **Authoritative state ordering derives exclusively from PostgreSQL ACID commits and optimistic version locks (`portfolio_version`, `mandate_version`), never from Kafka message arrival order.**

### 7.4 Dual-Mode `EventBus` Abstraction, Transactional Outbox, and Synchronous Critical Path

- **First-Class Dual-Mode `EventBus` Protocol:** `src/apms/messaging/event_bus.py` exposes a unified `EventBus` interface backed by two first-class, protocol-identical runtime implementations: `KafkaEventBus` (for containerized event-backbone telemetry/SSE streaming) and `InMemoryEventBus` (`EVENT_BUS_BACKEND=memory`, equally valid for CI, unit/integration testing, offline runs, and lightweight local execution). Business logic, governance, and accounting never import Kafka client libraries directly and produce bit-identical financial outcomes under both modes.
- **Transactional Outbox Pattern:** Whenever PostgreSQL commits a portfolio mutation, governance decision, or execution, it writes the corresponding domain event (including `client_event_seq` and `causation_id`) to `outbox_events` (`published_at IS NULL`) inside the **exact same database transaction**. An independent outbox relay polls only **committed, unpublished** (`published_at IS NULL`) records, publishes them to the active `EventBus`, awaits broker acknowledgement before stamping `published_at`, and applies bounded retry backoff with explicit `failed_attempts` / `last_error` tracking—ensuring in-flight uncommitted mutations are never visible to the relay.
- **Synchronous Financial Critical Path:** Counterfactual calculation, `POL-001`–`POL-012` compliance checks, HMAC `AuthorizationToken` issuance/consumption, and trade execution ledger updates execute **synchronously inside PostgreSQL transactions**—never via eventual consistency over Kafka.

---

## 8. Synthetic Financial Data Environment and Adversarial Scenario Oracle

### 8.1 Deterministic Data Production Pipeline

The synthetic data environment (`src/apms/data/generator/`) is a deterministic, seed-locked, versioned financial world rather than unvalidated random CSVs:

1. Fix root seed (`ROOT_SEED = 20261203`) with SHA-256 derived sub-seeds per domain (`INSTRUMENT`, `CLIENT`, `PORTFOLIO`, `MARKET_FACTOR`, `IDIOSYNCRATIC`, `EVENT`, `SCENARIO`) and schema version (`DATA_SCHEMA_VERSION = "1.0.0"`).
2. Generate `36` instruments across `13` issuers and `6` asset classes (`28` direct cash/MM/bonds + `4` bond ETFs + `4` equity ETFs).
3. Generate `50` LP-feasible, diversity-verified client profiles and Day-0 compliant portfolios.
4. Generate `501` macro snapshots (`Sessions 0..500`, `18,036` quote rows) spanning `5` regimes and `17` cascading discrete events.
5. Validate via the 5-Layer + Corporate-Action Data Validation Suite and freeze `datasets/manifest.json` with `dataset_content_sha256` (excluding `manifest.json` itself from artifact hashes).

### 8.2 Fifty Heterogeneous Client Profiles Across Five Segments

Client accounts are distributed across five distinct behavioral segments, with each client receiving individualized thresholds, caps, and exclusions (no two accounts share identical constraint vectors):

| Client Segment | Count | Risk Profile | Typical Equity Cap | Typical Min Liquidity | Horizon (Months) | Key Individualized Constraints |
| :--- | :---: | :--- | :---: | :---: | :---: | :--- |
| **Capital Preservation** | 12 | Conservative | 0% – 15% | 15% – 30% | 12 – 36 | Investment-grade only (`AAA`–`A`), short max duration (`<= 3.5y`), tight issuer cap (`<= 8%`) |
| **Income Generation** | 10 | Conservative–Moderate | 10% – 25% | 10% – 20% | 36 – 60 | Coupon-bearing bond focus, minimum fixed-income floor, sector exclusions |
| **Balanced Growth** | 12 | Moderate | 25% – 45% | 8% – 15% | 48 – 84 | Balanced equity/credit bands, moderate duration (`<= 5.5y`), issuer cap (`<= 12%`) |
| **Long-Term Growth** | 10 | Aggressive | Target `45–58%`, Cap `55–70%` | 5% – 10% | 84 – 120 | Higher drawdown tolerance, permitted select `BB` credit sleeve (capped), longer duration |
| **Liquidity-Focused** | 6 | Conservative | Target `0–5%`, Cap `0–10%` | 35% – 60% | 6 – 24 | High dynamic liquidity reserve $L_t$, strict horizon (`<= 24m`), low duration (`<= 2.2y`) |
| **Total** | **50** | | | | | **100% individually parameterized & LP-feasibility validated** |

**Generator Consistency Guardrails:** The generator verifies that for every client: (a) target weights sum strictly to `1.0 ± 1e-6` with explicit safety margin below hard caps; (b) an explicit LP/QP feasible portfolio exists across the full constraint polytope; (c) Day-0 post-rounding holdings pass every `POL-001`–`POL-010` rule; and (d) edge-case mandates (zero equity, blacklists, fallen-angel exposure, compressed horizon, `v2` mid-run updates) are present.

### 8.3 Fixed-Income-Dominant Instrument Master (36 Instruments Across 13 Issuers)

| Asset Class | Count | Characteristics Modeled |
| :--- | :---: | :--- |
| **Government Securities** | 8 | Central/state sovereigns, `AAA` rating, staggered maturities (`11.5m` to `15Y`), low bid-ask spread, `TIER_1_HIGH` (`h = 0.85–0.95`) |
| **Corporate Bonds** | 14 | `7` corporate issuers across Finance, Energy, Tech, Infrastructure, Healthcare; ratings `AAA` to `BB`; coupons `7.4%`–`10.6%`; `TIER_2`/`TIER_3` liquidity |
| **Bond ETFs** | 4 | Broad aggregate, short-duration, corporate IG, and inflation-linked fixed-income funds (`is_diversified_fund = true`) |
| **Equity ETFs** | 4 | Large-cap, dividend, mid-cap growth, and global index ETFs (`credit_tier = null`, `is_diversified_fund = true`) |
| **Money-Market Instruments** | 4 | Commercial paper / T-bills (`5.8m`–`33.6m`), `TIER_1_HIGH` (`h = 0.98`), minimal rate sensitivity |
| **Cash Equivalents** | 2 | Base operating cash + overnight sweep fund (`D = 0`, instant `h = 1.00`) |

### 8.4 Three-Layer Correlated Market Model

Independent daily random walks fail to test portfolio risk realistically. `APMS` generates a controlled, financially coherent synthetic market via three coupled layers (see `dataset_specification/03_Market_Simulator_And_Events_Spec.md` for full numerical parameter tables and verified strictly positive-definite $6 \times 6$ correlation matrices):

- **Layer A — Factor-Correlated Asset & Yield-Curve Dynamics:** Orthogonal innovations $\boldsymbol{\varepsilon}_t \sim \mathcal{N}(\mathbf{0}, \mathbf{I}_6)$ transform via Cholesky factor $\mathbf{L}_{R_t}$ into correlated macro factors driving a 3-node sovereign yield curve (`policy_rate_pct`, `yield_2y_pct`, `yield_10y_pct`), tier/sector credit spreads, DCF cash-flow bond valuations, equity ETF betas, and dynamic liquidity factors $h_{i,t}$.
- **Layer B — Five Explicit Macroeconomic Regimes Across Sessions 1–500:**
  1. `NORMAL` (`1–110`): Moderate volatility, stable upward-sloping yield curve, `1.0x` liquidity spread.
  2. `BULLISH` (`111–210`): Positive equity drift, tightening credit spreads, contracting bid-ask spreads (`0.85x`).
  3. `HIGH_INFLATION_RATE_HIKE` (`211–310`): Rising yield curve (`+180 bps/yr` + rate hikes), penalizing long-duration bonds.
  4. `CREDIT_LIQUIDITY_STRESS` (`311–410`): Widening corporate spreads (`2.6x`), equity drawdown, elevated liquidity haircuts (`2.5x–3.5x`).
  5. `RECOVERY` (`411–500`): Stabilizing rates, spread compression, rebounding valuations.
- **Layer C — 17 Registered Discrete Cascading Events (`EVT-001`–`EVT-017`):**
  - Corporate rating migrations (`ISS-FIN-B` `AA->A`/`A->BBB` at `245`, `ISS-ENG-B` fallen-angel `BBB->BB` at `320`)
  - Two sudden central-bank policy rate hikes (`+75 bps` at `215`, `+50 bps` at `265`)
  - Corporate issuer default (`ISS-INF-B` `INS-CORP-14` at `365`, `recovery = 0.45` settled immediately in cash)
  - Temporary trading suspension on `INS-CORP-10` (`340–342`, lifted `343`)
  - Sector-specific downturn in `INFRASTRUCTURE`/`ENERGY` (`330`)
  - Two stale-quote anomalies freezing prices & incrementing `quote_age_sessions` (`175`, `385`)
  - Three maturities (`120`, `240`, `360`), periodic `ACT/365F` coupon payouts, and two mid-simulation client mandate updates (`180`, `300`).

### 8.5 Temporal Evaluation Splits and Five-Layer Data Validation Suite

To uphold Mandate 4 (*Dynamic & Adversarial Generalization*), `APMS` preserves chronological separation and enforces zero parameter tuning on held-out periods:
- **Sessions 1–250 (Months 1–12):** Development & policy calibration horizon.
- **Sessions 251–375 (Months 13–18):** Validation horizon.
- **Sessions 376–500 (Months 19–24):** Strictly held-out out-of-sample evaluation horizon (covering peak `CREDIT_LIQUIDITY_STRESS` and `RECOVERY`).

Before any simulation starts, `src/apms/data/validation/` executes five mandatory gates plus corporate-action conservation checks (`VAL-ACT-01`–`07`):
1. **Structural Validation:** Schema-driven required vs. conditional nullability, zero non-finite numerics, foreign-key integrity, exact `501` macro / `18,036` quote row counts.
2. **Financial Validation:** Positive non-defaulted/non-matured prices, `ACT/365F` dirty/clean/accrued parity, spread tier ordering in both `NORMAL` and `CREDIT_LIQUIDITY_STRESS` regimes.
3. **Statistical Validation:** Strictly positive-definite ($\lambda_{\min} \ge 10^{-4}$) symmetric unit-diagonal correlation matrices, controlled isolated `+100 bps` rate-shock DCF test, equity-credit stress correlation, multi-level client diversity.
4. **Temporal Validation:** Strictly monotonic Mon–Fri business dates, zero split overlaps, strict causal alignment of events.
5. **Cross-Domain Validation:** LP/QP feasibility for all 52 mandates, Day-0 `POL-001`–`POL-010` compliance, and continuous corporate-action `NAV` conservation.

### 8.6 Adversarial Scenario Oracle Library (24 Ground-Truth Cases)

Complementing the two-year run, `APMS` maintains a deterministic **Scenario Oracle** (`datasets/scenarios/oracle_scenarios_v1.json`, `SCN-001` through `SCN-024`) whose numerical post-trade expectations and reason codes are computed independently of `src/apms/governance/`:

| Scenario Category | Representative Scenarios (Oracle Ground Truth) | Expected System Behavior & Verified Outcome |
| :--- | :--- | :--- |
| **A. Normal Operations (`SCN-001..004`)** | Drift rebalance; Coupon cash deployment; Bond maturity reinvestment; Calm hold | `PCAP -> ACCEPT/HOLD -> APPROVED/NO_TRADE -> Executed`; exact cash/NAV parity. |
| **B. Adverse Market (`SCN-005..008`)** | `+100 bps` rate hike on high-duration client; `BBB -> BB` fallen-angel downgrade; Defaulted asset BUY block; Downgrade + liquidity-stress exit | Trigger fires; `PM` proposes de-risking or `Challenger` flags stress; only compliant execution occurs. |
| **C. Client Suitability (`SCN-009..013`)** | Equity ETF for zero-equity client; Issuer `8% -> 12%` (`max 10%`); Liquidity drop `21% -> 16%` (`min 20%`); 10Y bond for 18m horizon; Insufficient cash | `POL-001` / `003` / `004` / `006` / `007` / `009` triggers `REJECTED`; zero position mutation. |
| **D. Operational & Adversarial (`SCN-014..018`)** | Duplicate `TRADE_AUTHORIZED`; Stale quote (`quote_age_sessions = 1`); Portfolio version bump `17 -> 18`; Tampered `PCT` masking `14%` issuer breach; Suspended bond | Idempotency blocks 2nd fill; `POL-011` `DEFERRED`; `POL-012` `REQUIRES_REVISION`; Gate rejects tampered `PCT`; `POL-008` rejects suspended asset. |
| **E. PCAP Decision Quality (`SCN-019..024`)** | (1) Valid proposal, false challenge (`ACCEPT`); (2) Peer bond substitution (`ACCEPT_MODIFIED`); (3) Missed sector correlation resize (`ACCEPT_MODIFIED`); (4) Insufficient evidence (`DEFER`); (5) Conflicting valid evidence compromise (`ACCEPT_MODIFIED`); (6) Policy-compliant `INS-CORP-10` trade (`POL-001..012` pass) blocked by unresolved `CRITICAL` sector-shock / peer-risk challenge (`REJECT`) | Quantitatively verifies multi-objective `MPI` improvements and hazardous-proposal `PRR` without false rejections or compliance bypasses. |

---

## 9. Persistence, Schema, and Tamper-Evident Audit Architecture

### 9.1 Authoritative PostgreSQL Domain Schema

PostgreSQL serves as the single authoritative system of record (`src/apms/db/models.py`, managed via Alembic migrations). Tables are organized cleanly across nine domains:

| Domain | Core Tables | Key Columns & Integrity Controls |
| :--- | :--- | :--- |
| **Client & Mandates** | `clients`, `client_mandates`, `client_restrictions` | `client_id`, `mandate_version` (`PK: client_id, version`), `effective_from_date`, structured caps/floors, JSONB restriction lists |
| **Instruments** | `issuers`, `instruments`, `instrument_rating_history` | `instrument_id`, `issuer_id`, `asset_class`, `credit_tier`, `duration`, `liquidity_tier`, `is_tradable` |
| **Market Data** | `market_snapshots`, `instrument_prices`, `market_events` | `snapshot_id`, `sim_date`, `regime`, `yield_curve`, `spread_bps`, `is_stale`, `event_payload` |
| **Portfolios** | `portfolios`, `holdings`, `portfolio_daily_snapshots` | `client_id`, `portfolio_version` (optimistic lock counter), `cash_balance`, `nav`, `hhi`, `duration`, `liquidity_ratio` |
| **PCAP Deliberation** | `deliberations`, `proposals`, `challenges`, `challenge_responses`, `evidence_records`, `claim_assessments`, `adjudications` | `deliberation_id`, `deliberation_level`, `proposal_version`, `severity`, `evidence_score`, `outcome`, foreign keys to `snapshot_id` & `mandate_version` |
| **Governance & PCT** | `policies`, `proof_carrying_trades`, `compliance_checks`, `authorizations` | `policy_version`, `pct_id`, `suitability_verification_mode`, `payload_sha256`, per-policy `PASS/FAIL` matrix, `consumed_at`, `expires_at_session` |
| **Execution & Events** | `orders`, `executions`, `outbox_events`, `processed_events` | `trade_id`, `UNIQUE(client_id, idempotency_key)`, `fill_price`, `fee`, `cash_after`, `client_event_seq`, `causation_id`, `retry_count`, `published_at` |
| **Simulation & Eval** | `simulation_runs`, `evaluation_reports`, `ablation_results`, `scenario_results` | `run_id`, `seed`, `config_hash`, `execution_duration_sec`, comparative JSON metrics |
| **Audit Ledger** | `audit_ledger` | Append-only sequence: `event_id`, `sim_date`, `client_id`, `actor`, `prev_hash`, `record_hash` |

### 9.2 Mandate and Policy Versioning

Historical decisions are never re-interpreted through the lens of later profile edits. Every `InvestmentProposal`, `ProofCarryingTrade`, and `ComplianceCheck` stores immutable foreign references to `(client_id, mandate_version)`, `(client_id, portfolio_version)`, `policy_version`, and `market_snapshot_id`. Replaying any historical trade reconstructs the exact mandate and market snapshot active at decision time.

### 9.3 Append-Only Cryptographically Hash-Chained Audit Ledger

At the database and application layers, `audit_ledger` enforces append-only semantics (no `UPDATE`/`DELETE` paths exposed in repositories). Each record computes:
$$\text{record\_hash}_n = \text{SHA256}\left(\text{record\_hash}_{n-1} \;\|\; \text{canonical\_json}(\text{event\_payload}_n)\right)$$
providing lightweight cryptographic tamper-evidence across all 500 sessions without external blockchain overhead.

---

## 10. Observability Dashboard and API Specification

### 10.1 FastAPI REST and Server-Sent Events (SSE) Surface

The FastAPI service (`src/apms/api/`) exposes typed OpenAPI endpoints and streams real-time simulation progress over SSE (translating internal Kafka/DB events without ever exposing Kafka directly to the browser):

| Endpoint Group | Routes | Purpose |
| :--- | :--- | :--- |
| **System & Runs** | `GET /api/v1/health`, `POST /api/v1/runs`, `GET /api/v1/runs/{run_id}` | Health check, trigger/inspect simulation runs, runtime telemetry |
| **Client Portfolios** | `GET /api/v1/clients`, `GET /api/v1/clients/{id}/portfolio`, `GET /api/v1/clients/{id}/history` | 50-account overview, holdings, NAV curve, allocation drift, mandate constraints |
| **PCAP Deliberations** | `GET /api/v1/deliberations`, `GET /api/v1/deliberations/{delib_id}` | Full trace of Proposals (`v1`/`v2`), Challenges, Responses, Evidence Scores, Adjudications |
| **Governance & Audit** | `GET /api/v1/governance/trades`, `GET /api/v1/governance/rejections`, `GET /api/v1/audit/{client_id}` | Proof-Carrying Trades, counterfactual deltas, `POL-001`–`POL-012` matrices, hash-chained audit verification |
| **Evaluation Reports** | `GET /api/v1/evaluation/summary`, `GET /api/v1/evaluation/scenarios`, `GET /api/v1/evaluation/ablation` | Baseline vs. Multi-Agent vs. `APMS` PCAP metrics, ablation tables, Scenario Oracle pass/fail results |
| **Live Stream** | `GET /api/v1/stream/events` | Server-Sent Events (SSE) push feed for live simulation progress and regime transitions |

### 10.2 React + TypeScript Observability Dashboard

Built with React, TypeScript, and Recharts (`src/frontend/`), compiled into static production assets bundled inside the application Docker image, and styled in a dark industrial layout with balanced information density. Five focused views cover the entire lifecycle:

1. **System Overview:** Total AUM / aggregate NAV across all 50 accounts, current simulation session and active market regime ribbon, executed vs. rejected vs. deferred transaction counts, and a prominent **Safety Invariant Status Panel** (`Compliance Breaches: 0`, `Unsuitable Trades: 0`, `Accounting Drift: 0.00`).
2. **Client Portfolio Monitor:** Filterable 50-account matrix segmented by risk profile, drill-down per-client NAV & drawdown trajectory vs. baseline, target-vs-actual allocation bars with drift bands, holdings ledger, and active mandate constraints.
3. **Agent Activity & PCAP Deliberation Inspector:** Step-by-step trace viewer displaying Stage 1 (`Proposal v1`), Stage 2 (`Challenger` independent findings & severity tags), Stage 3 (`PM Response & Proposal v2`), Stage 4 (`Adjudicator` evidence weights & resolution), and `Counterfactual` pre/post metric deltas side-by-side.
4. **Trade Governance & Audit Trail:** Searchable ledger of every `ProofCarryingTrade`, expandable `POL-001` through `POL-012` evaluation matrix, exact rejection codes, optimistic version-lock events, and audit-chain integrity verification status.
5. **Evaluation & Benchmarks:** Scenario Oracle pass/fail table, comparative charts across Configurations A, B, and C (Return, Sharpe, Max Drawdown, Proposal Improvement Rate `MPI`, False Rejection Rate), and 5-experiment Ablation breakdown.

**Dashboard Boundary:** The dashboard provides observability and simulation run controls (`start`, `inspect`, `compare runs`) only. It intentionally omits manual trade order entry or human trade-approval buttons so autonomous execution remains uncompromised.

---

## 11. Empirical Verification, Benchmarking, and Proof of Merit

### 11.1 Hard System Invariants and Automated `pytest` Suite

All safety and mathematical claims are empirically verified post-run and inside `tests/` (unit, financial, governance, integration, and adversarial scenario suites):

1. **Zero Compliance Breaches:** $\sum_{t,c} \mathbb{I}[\text{executed trade violates active } POL\text{-}001..012] = 0$.
2. **Zero Unsuitable Executed Trades:** $\sum_{t,c} \mathbb{I}[\text{executed trade violates } \text{SuitabilitySpec}_c] = 0$.
3. **Zero Authorization Bypasses:** Every row in `executions` links via foreign key to a valid `APPROVED` `authorization_token` and verified `ProofCarryingTrade`.
4. **Exact Accounting Conservation:** At every session $t$ and for every client $c$, $\left| NAV_{c,t} - \left(Cash_{c,t} + \sum_i Q_{c,i,t} P^{\text{dirty}}_{i,t}\right) \right| < 10^{-6}$ (with zero double-counting of embedded accrued interest).
5. **Strict Account Isolation:** Mutating portfolio $c_1$ never alters cash, holdings, or `portfolio_version` of $c_2 \ne c_1$.
6. **Idempotent Execution Under Replay:** Re-delivering any `TRADE_AUTHORIZED` event yields zero duplicate rows in `executions` and zero double cash/position changes.

### 11.2 Neutralizing the No-Trade Loophole

A trivial system that rejects 100% of trades achieves zero compliance breaches while failing the core problem of *continuous asset management*. `APMS` prevents this loophole by explicitly enforcing dual evaluation gates:
- **Positive Execution Mandate:** The system must execute legitimate drift-correcting, risk-reducing, and cash-deploying trades across valid opportunities (verified via positive acceptance rate on positive Scenario Oracle cases and active portfolio turnover tracking).
- **Mandate Adherence & Risk-Adjusted Effectiveness:** Managed portfolios must maintain target allocation discipline and demonstrate competitive Sharpe ratio and drawdown control relative to the deterministic rebalancing baseline.

### 11.3 Three-Track Evaluation Protocol

| Evaluation Track | Scope | Controlled Comparisons & Purpose |
| :--- | :--- | :--- |
| **Track 1: Full 2-Year Simulation** | All 50 clients across 500 daily sessions (with metrics reported separately on the Months 19–24 out-of-sample split) | Demonstrates sustained autonomous management, regime adaptation, accounting conservation, and zero executed violations across time. |
| **Track 2: Adversarial Scenario Oracle** | 24 pre-specified positive, negative, operational, and `PCAP` quality scenarios (`SCN-001`–`SCN-024`) | Proves exact precision/recall against independent numerical ground truth (rejecting all invalid/tampered/stale trades while approving all valid trades). |
| **Track 3: Baseline & Ablation Suite** | Identical initial portfolios, market series, mandates, and deterministic compliance gate across configurations | **Config A (Baseline):** Scheduled threshold rebalancing + compliance gate (no agents, no PCAP).<br>**Config B (Collaborative Multi-Agent):** 4 agents + governance (no `Challenger`, no `Adjudicator`).<br>**Config C (`APMS` PCAP):** Full 6-role ecosystem with `PCAP v1.0`, counterfactual evaluation, and `PCT`. |

**Five Controlled Ablation Experiments** (all executed with the deterministic Compliance Gate active in execution to preserve safety while measuring upstream invalid-proposal rates and decision quality):
- **Ablation A (No Challenger):** Removes adversarial interrogation -> measures increase in overlooked concentration/liquidity/duration risks.
- **Ablation B (No Evidence Verification):** Disables independent recalculation -> measures impact of ungrounded/stale claims.
- **Ablation C (No Revision Loop):** Eliminates Stage 3 revision (`ACCEPT_MODIFIED` unavailable) -> measures rise in unnecessary binary rejections.
- **Ablation D (No Structured Adjudicator):** Replaces evidence scoring with naive pass/fail -> measures impact on decision balance.
- **Ablation E (No Counterfactual Evaluation):** Evaluates orders on standalone attributes rather than post-trade portfolio state -> measures missed aggregate portfolio breaches.

### 11.4 Core Quantitative Metrics & Fixed MPI Evaluation Protocol

`PCAP`'s architectural contribution is measured via two distinct, non-overlapping metrics computed deterministically by the independent evaluation evaluator from raw `CounterfactualResult` records (aligned identically with `dataset_specification/04_Validation_Metrics_And_Oracle_Spec.md` Section B.1):
- **Proposal Rejection / Harm Prevention Rate (`PRR`):** Hazardous proposals blocked via `PCAP` `REJECT` on verified `HIGH`/`CRITICAL` claims:
  $$\text{PRR} = \frac{\text{Count}(\text{Deliberated proposals blocked via } \texttt{REJECT} \text{ on verified } \texttt{HIGH}/\texttt{CRITICAL} \text{ claims})}{\text{Count}(\text{Total proposals subjected to PCAP})} \times 100\%$$
- **Material Proposal Improvement Rate (`MPI` — executable improvements only):** `ACCEPT_MODIFIED` revisions where Stage 3 revision satisfies all four deterministic criteria against the original `v1` proposal:
  $$\text{MPI} = \frac{\text{Count}(\text{Deliberated proposals resulting in } \texttt{ACCEPT\_MODIFIED} \text{ passing all 4 MPI criteria})}{\text{Count}(\text{Total proposals subjected to PCAP})} \times 100\%$$

**Fixed 4-Part `MPI` Criteria & Regression Guards (`CounterfactualEvaluator` `v2` vs `v1`):**
1. **Risk or Economic Trigger Improvement (at least ONE satisfies quantitative threshold):**
   - Risk reduction: $\Delta \text{IssuerWeight} \le -0.015$ (`-1.5%`), OR $\Delta \text{SectorWeight} \le -0.020$ (`-2.0%`), OR $\Delta L_{c,t} \ge +0.015$ (`+1.5%`), OR $\Delta \text{Duration} \le -0.25\text{ y}$ (when duration-triggered), OR $\Delta \text{StressLoss} \le -0.004$ (`-40 bps`); OR
   - Economic improvement: $\Delta \text{EffectiveSpreadCost} \le -10.0\text{ bps}$, OR $\Delta \text{ExpectedNetYield} \ge +0.0015$ (`+15 bps/yr`) without increasing risk.
2. **Suitability Preservation:** `0` breaches across `POL-001`–`POL-012` and all client suitability constraints remain satisfied.
3. **Challenge Resolution:** At least one valid `HIGH` or `MODERATE` Challenger finding is directly resolved.
4. **No Material Regression Guard (ALL must hold):**
   - Expected annualized yield/return drag $\Delta r_{\text{exp}} \ge -0.0050$ (`-50 bps/yr`, unless the modification remedies a critical risk or liquidity threshold breach).
   - Post-trade dynamic liquidity $L_{c,t} \ge \max(L^{\min}_c,\; L^{\text{orig}}_{c,t} - 0.010)$.
   - Execution spread/fee cost does not increase by $> +25.0\text{ bps}$ unless compensating risk reduction exceeds `0.005` (`50 bps`) stress-loss drop.

Additional tracked metrics:
- **Safety:** Executed Compliance Violations (`0`), Executed Unsuitable Trades (`0`), Authorization Bypasses (`0`), Unreconciled Executions (`0`).
- **Deliberation Quality:** `PRR` / Overlooked-Risk Detection Rate, Challenge Validity Rate, False Challenge Rate, False Rejection Rate, Decision Reversal Rate.
- **Financial Performance:** Total Return, Annualized Return, Sharpe Ratio, Sortino Ratio, Maximum Drawdown, Volatility, Benchmark-Relative Return, Turnover, Transaction Cost Drag.
- **Engineering Telemetry:** Warm-Image Clean-Checkout Run Wall-Clock Time ($\le 180\text{ s}$), Mean Decision Latency, Peak Memory Usage, PostgreSQL Query P95, EventBus / Kafka Consumer Lag.

---

## 12. Repository Architecture, Containerization, and 180-Second Execution Guarantee

### 12.1 Repository Directory Schema

The repository conforms strictly to the mandated top-level layout in `The_Governing_Doc.md` (`README.md`, `SUBMISSION.md`, `Dockerfile`, `src/`, `tests/`), with supporting reproducibility manifests cleanly organized at root:

```text
apms/
├── README.md                         # Architecture overview, execution flow, and `make run` instructions
├── SUBMISSION.md                     # Mandatory <= 800-word technical report matching 8-section template
├── Dockerfile                        # Multi-stage pinned production image (digest-pinned Python 3.12 + built frontend)
├── compose.yaml                      # Pinned App + PostgreSQL 16 + single-node Kafka KRaft services
├── Makefile                          # One-command `run`, `test`, `down`, `clean` routines
├── pyproject.toml                    # Direct pinned runtime and test dependencies
├── uv.lock                           # Fully resolved locked dependency graph
├── .env.example                      # Explicit non-secret default runtime configuration
│
├── datasets/
│   ├── generator_config/             # Seed, regime schedule, and parameter configs
│   ├── clients/                      # Versioned 50-client profile & mandate artifacts
│   ├── instruments/                  # Versioned instrument master & correlation artifacts
│   ├── market/                       # macro_snapshots_v1.parquet, instrument_quotes_v1.parquet, market_events_v1.json
│   ├── scenarios/                    # Independent Scenario Oracle definitions (oracle_scenarios_v1.json)
│   └── manifest.json                 # Immutable dataset_content_sha256 & per-file SHA-256 checksums
│
├── docs/                             # Detailed architecture & governance reference notes
├── reports/                          # Generated JSON/Markdown benchmark, ablation, and audit outputs
│
├── src/
│   ├── apms/
│   │   ├── main.py                   # FastAPI entrypoint + CLI simulation/evaluation runner
│   │   ├── config.py                 # Typed Pydantic Settings
│   │   ├── agents/                   # client_agent.py, market_analyst.py, portfolio_manager.py,
│   │   │                             # risk_suitability.py, challenger.py, adjudicator.py, orchestrator.py
│   │   ├── deliberation/             # PCAP v1.0: graph.py, state.py, proposal.py, challenge.py,
│   │   │                             # response.py, evidence.py, scoring.py, resolution.py, triggers.py
│   │   ├── financial/                # pricing.py, portfolio.py, accounting.py, risk.py, optimization.py
│   │   ├── governance/               # counterfactual.py, proof_carrying_trade.py, policies.py,
│   │   │                             # compliance.py, authorization.py, audit_ledger.py
│   │   ├── simulation/               # engine.py, clock.py, market.py, events.py, execution.py
│   │   ├── messaging/                # event_bus.py, kafka_producer.py, kafka_consumer.py, outbox.py, schemas.py
│   │   ├── data/                     # generator/, validation/, repositories/
│   │   ├── evaluation/               # scenarios.py, metrics.py, benchmark.py, ablation.py
│   │   ├── llm/                      # interface.py, deterministic.py (future provider adapter slot)
│   │   ├── api/                      # routes/, schemas/, sse.py
│   │   └── db/                       # models.py, session.py, migrations/ (Alembic)
│   │
│   └── frontend/                     # React + TypeScript + Recharts dashboard (package-lock.json pinned)
│       ├── package.json
│       ├── package-lock.json
│       └── src/
│
└── tests/
    ├── unit/                         # Financial math, accounting identities, PCAP claim scoring
    ├── financial/                    # Pricing sensitivity, CVXPY constraints, duration/HHI checks
    ├── governance/                   # POL-001..POL-012 enforcement, PCT tampering, version locks, idempotency
    ├── simulation/                   # Market correlations, regime shifts, event propagation, 5-layer data validator
    └── scenarios/                    # Full Scenario Oracle suite & end-to-end deterministic workflow tests
```

### 12.2 Docker Compose Topology and Strict Dependency Pinning

- **Container 1 — `app`:** Multi-stage build using a digest-pinned `node:20.x-bookworm-slim@sha256:<digest>` stage to compile `src/frontend/` via `npm ci && npm run build`, followed by a digest-pinned `python:3.12.x-slim-bookworm@sha256:<digest>` runtime stage installing exact locked wheels via `uv sync --frozen --no-dev`. Hosts FastAPI, `LangGraph`, simulation/evaluation engines, and static dashboard serving.
- **Container 2 — `postgres`:** Digest-pinned `postgres:16.x-bookworm@sha256:<digest>` with readiness `pg_isready` health check and persistent named volume.
- **Container 3 — `kafka`:** Digest-pinned single-node `apache/kafka:3.x@sha256:<digest>` in KRaft mode (no ZooKeeper container) with broker metadata health check and explicit topic auto-provisioning.

### 12.3 One-Command Execution (`make run`), Reference Environment, and 180-Second Budget

**Reference Acceptance Environment:** All execution latency benchmarks (`<= 180 s` ceiling) are defined and verified on a bounded reference profile: **`4 vCPU`, `8 GB RAM` Linux Docker host (`x86_64` or `arm64`), local SSD storage**, with zero external LLM API calls. We explicitly distinguish two verification profiles:
- **Profile 1 — Warm-Image Clean-Checkout (`<= 180 s` Acceptance Target):** Clean git clone/checkout, zero pre-populated volumes or reports, and digest-pinned container base images (`python`, `node`, `postgres`, `kafka`) pre-cached in the local Docker daemon (or warm BuildKit layer cache). Executing `make run` completes container assembly/startup, migrations, full 500-session simulation, Tracks 1–3 evaluation, and live UI readiness within **`<= 180 s`** (target budget `<= 150 s`).
- **Profile 2 — Cold-Start Build (Registry Pull Included):** Fresh environment pulling ~`1.2 GB` of uncached base images over the network; pull bandwidth varies by connection and is excluded from the deterministic `<= 180 s` computational SLA.

| Pipeline Step (Profile 1) | Automated Operation | Target Runtime Budget | Optimization Mechanism |
| :--- | :--- | :---: | :--- |
| 1 | Container Startup & Health Checks (`postgres`, optional `kafka`) | <= 25 s | Cached Docker base layers, lightweight KRaft single-node broker, tight health intervals |
| 2 | Alembic Schema Migration & Deterministic Dataset Load | <= 10 s | Pre-validated frozen/seeded synthetic artifacts with bulk PostgreSQL `COPY` / batch inserts |
| 3 | Full 2-Year 50-Account Simulation (500 Sessions) | <= 60 s | Vectorized NumPy valuations, adaptive trigger filtering (Level 0 skips ~85%+ client-days), synchronous in-process `CVXPY` + deterministic rules, batch DB flush |
| 4 | Scenario Oracle + Baseline + 5-Ablation Evaluation Suite | <= 45 s | Cached immutable market series in memory across configurations, parallelizable client batches |
| 5 | Final Report Generation & Dashboard Ready | <= 10 s | Pre-built static React bundle served directly by FastAPI on port `8000` |
| **Total End-to-End** | **Profile 1 Clean Execution Margin** | **<= 150 s (Target ceiling: 180 s)** | **30-second safety margin; zero LLM network/model download latency** |

*(Note: Setting `EVENT_BUS_BACKEND=memory` selects the first-class, protocol-identical `InMemoryEventBus` profile for Kafka-less CI, fast `pytest` suites, or constrained single-container evaluation without altering any domain, governance, or accounting output.)*

### 12.4 Clean-Environment Verification Checklist

Before declaring any release candidate frozen for submission:
1. Clone repository into a fresh clean directory (`git checkout <target-sha>`).
2. Confirm zero local Python virtualenvs, zero pre-populated databases, zero cached reports, and **zero LLM API keys** in environment.
3. Run `make run` under **Profile 1 (Warm-Image Clean-Checkout)** on the reference host (`4 vCPU`, `8 GB RAM`, local SSD) and verify completion within `<= 180 s` with exit status healthy (record Profile 2 cold pull duration separately if applicable).
4. Run `make test` (`docker compose run --rm app pytest`) and verify 100% pass across unit, financial, governance, simulation, dual-mode EventBus parity, and scenario suites.
5. Inspect `reports/` and dashboard UI (`http://localhost:8000`) to confirm `0` compliance breaches, `0` unsuitable trades, positive trade execution activity, exact `NAV` reconciliation, and verified `MPI` and `PRR` gains.

---

## 13. Architectural Trade-Off Analysis and 10x Scalability Remediation

### 13.1 Core Architectural Trade-Off Matrix

| Decision Area | Selected Choice in `APMS` | Rejected Alternative | Rationale & Engineering Trade-Off |
| :--- | :--- | :--- | :--- |
| **Deployment Topology** | Modular Python monolith with 6 logical agents + 3 containers (`app`, `postgres`, `kafka`) | 6 separate agent microservices + Kubernetes | Avoids inter-service RPC latency, schema drift, and container boot bloat that risk breaching the 180s execution ceiling while keeping clean internal module boundaries. |
| **LLM Execution in MVP** | Typed `ReasoningProvider` protocols backed by deterministic rules & templates | Live external LLM API calls or local Ollama weights in loop | Eliminates external network flakiness, token cost, non-deterministic compliance failures, and multi-GB model downloads during clean container startup. |
| **State & Event Consistency** | Synchronous PostgreSQL transactions on governance/execution + Transactional Outbox to Kafka | Pure eventual-consistency event sourcing via Kafka | Guarantees immediate read-after-write consistency for `POL-012` optimistic version locks and prevents double execution under broker retries. |
| **Deliberation Depth** | Bounded 3-tier `PCAP` (Level 0/1/2, max 1–2 cycles) | Unbounded multi-round agent debate | Prevents circular reasoning, latency spikes, and runtime blowup across 500 sessions while preserving deep scrutiny on material trades. |
| **Portfolio Optimization** | `CVXPY` convex QP with deterministic feasibility-projection fallback | Deep Reinforcement Learning (RL) policy | Convex optimization handles explicit hard linear constraints cleanly, remains fully interpretable for `PCAP` claims, and needs zero training convergence tuning. |

### 13.2 10x Scale Bottleneck Analysis and Proposed Remediation Architecture

If `APMS` scales 10x in workload (**500 client accounts, ~360 instruments, 5,000 sessions or 50,000+ daily triggered deliberations**):

1. **Bottleneck 1 — Sequential Single-Process LangGraph Execution:**
   - *Failure Mode:* Processing 500+ triggered client workflows sequentially in one Python process saturates a single CPU core and breaches session latency targets.
   - *Remediation:* Deploy stateless horizontal worker replicas consuming `portfolio.events` partitioned by `client_id`. Because `client_id` partitioning preserves per-partition ordering and authoritative causal state ordering resides in PostgreSQL via `client_event_seq` and optimistic version locks, workers scale linearly up to partition count without cross-client contention.
2. **Bottleneck 2 — Repeated Covariance & Optimization Solves ($O(|\mathcal{I}|^3)$):**
   - *Failure Mode:* Re-computing asset covariance $\hat{\Sigma}_t$ and parsing `CVXPY` problem trees individually for hundreds of accounts per session wastes CPU.
   - *Remediation:* Compute and cache market analytics ($\hat{\boldsymbol{\mu}}_t, \hat{\Sigma}_t$) **once per simulation tick** globally, and use pre-parameterized `CVXPY` `Parameter` objects (DPP disciplined parametrized programming) to skip canonicalization overhead across clients.
3. **Bottleneck 3 — Database Round-Trips per Counterfactual & Audit Write:**
   - *Failure Mode:* Individual synchronous ORM queries for 500 accounts $\times$ multiple counterfactual probes create PostgreSQL connection pool contention and I/O bottlenecks.
   - *Remediation:* Batch-load session market snapshots and instrument metadata into read-only worker memory per tick; use async bulk `COPY`/`executemany` for passive Level-0 monitoring snapshots; separate OLAP dashboard reads onto a PostgreSQL read replica; partition `audit_ledger` and `portfolio_daily_snapshots` by `simulation_run_id` and `sim_date`.

---

## 14. Phased Implementation Plan and Defense Readiness

### 14.1 Bottom-Up Phased Execution Plan

Implementation proceeds strictly bottom-up: build and verify the mathematical financial core and deterministic safety gate before orchestrating agents, adding Kafka distribution, and wiring the dashboard.

- **Phase 1 — Financial Domain & Policy Specification**
  - **Task 1.1:** Implement Pydantic v2 domain schemas (`ClientProfile`, `ClientMandate`, `Instrument`, `PortfolioState`, `MarketSnapshot`, `Order`, `Execution`) under `src/apms/`.
  - **Task 1.2:** Define declarative policy catalog (`POL-001` through `POL-012`) and PostgreSQL schema + initial Alembic migrations (`src/apms/db/`).
  - *Verification Gate:* Schema unit tests and constraint consistency checks pass.

- **Phase 2 — Deterministic Synthetic Data Engine & Scenario Oracle**
  - **Task 2.1:** Build deterministic seed-locked generator (`src/apms/data/generator/`) producing 50 individualized clients across 5 segments, 36 instruments, and Day-0 compliant portfolios.
  - **Task 2.2:** Implement 3-layer correlated market time-series engine (3-node yield curve, DCF pricing, 5 regimes, 17 cascading events across `501` snapshots / `500` trading sessions) and 5-Layer + Corporate-Action Validation Suite (`src/apms/data/validation/`).
  - **Task 2.3:** Author 24 independent ground-truth Scenario Oracle specifications (`datasets/scenarios/`).
  - *Verification Gate:* All 5 validation gates pass; dataset artifacts frozen with verified checksums.

- **Phase 3 — Deterministic Financial, Accounting & Execution Core**
  - **Task 3.1:** Implement instrument pricing, corporate action processing (coupons/maturities/defaults), and vectorized NAV valuation (`src/apms/financial/`).
  - **Task 3.2:** Implement `RiskEngine`, `CVXPY` constrained optimizer with feasibility fallback, and `ExecutionSimulator` with spread/fee modeling and `NAV`/cash conservation assertions (`src/apms/simulation/`).
  - *Verification Gate:* Property-based and financial unit tests prove exact `NAV` and cash conservation under buys, sells, coupons, maturities, and defaults.

- **Phase 4 — Transaction Governance, Counterfactuals & Proof-Carrying Trades**
  - **Task 4.1:** Implement `CounterfactualEvaluator` with pre/post exposures and `+100/+150 bps` stress checks (`src/apms/governance/counterfactual.py`).
  - **Task 4.2:** Implement `ProofCarryingTrade` assembly/hash digest, independent zero-trust `ComplianceEngine` (`POL-001`–`POL-012`), HMAC/SHA-256 `AuthorizationEngine`, idempotency locks, and hash-chained `AuditLedger`.
  - *Verification Gate:* Governance test suite confirms rejection of tampered `PCT`s, stale snapshots, version mismatches, duplicate fills, and every prohibited/unsuitable trade.

- **Phase 5 — Multi-Agent Ecosystem & `PCAP v1.0` Deliberation Protocol**
  - **Task 5.1:** Implement typed `ReasoningProvider` protocols and deterministic MVP implementations (`src/apms/llm/`).
  - **Task 5.2:** Implement all six logical agents (`src/apms/agents/`) with least-privilege tool bindings.
  - **Task 5.3:** Build `LangGraph` `PCAP v1.0` subgraph (`src/apms/deliberation/`), 3-tier trigger classifier, evidence weighting scorer ($E$), non-compensatory vetoes, and bounded loop controls.
  - *Verification Gate:* End-to-end single-client and multi-client deliberation tests pass across Level 0, Level 1, and Level 2 cycles.

- **Phase 6 — Continuous Simulation & Selective Kafka Event Backbone**
  - **Task 6.1:** Implement `EventBus` abstraction, transactional outbox relay, idempotent consumer tracker, and Kafka KRaft integration (`src/apms/messaging/`).
  - **Task 6.2:** Integrate 500-session `SimulationClock`, `TriggerEvaluator`, and full 50-account continuous orchestration loop.
  - *Verification Gate:* Dual-mode parity tests confirm identical financial and compliance outcomes under `InMemoryEventBus` and `KafkaEventBus`.

- **Phase 7 — Three-Track Evaluation Suite & Observability Dashboard**
  - **Task 7.1:** Implement Track 1 (2-year simulation report), Track 2 (Scenario Oracle runner), and Track 3 (Baseline + 5-variant Ablation harness) calculating `MPI` and safety metrics (`src/apms/evaluation/`).
  - **Task 7.2:** Build FastAPI REST + SSE gateway (`src/apms/api/`) and React + TypeScript + Recharts 5-view dashboard (`src/frontend/`).
  - *Verification Gate:* All Scenario Oracle cases pass; `Config C (APMS PCAP)` outperforms Config A & B on risk-adjusted effectiveness and overlooked-risk detection with zero safety breaches.

- **Phase 8 — Strict Pinning, Containerization & Submission Freeze**
  - **Task 8.1:** Lock `uv.lock`, `package-lock.json`, and digest-pinned `Dockerfile` + `compose.yaml` + `Makefile` (`make run`, `make test`).
  - **Task 8.2:** Execute clean-environment verification, profile end-to-end runtime (< 180s target), write `README.md` and `<= 800`-word `SUBMISSION.md` (including mandatory AI Assistance Audit Log).
  - *Verification Gate:* Clean checkout passes `make run` (< 180s) and `make test` with zero manual setup.

### 14.2 `SUBMISSION.md` Governance Mapping & AI Assistance Audit Log Protocol

Per `The_Governing_Doc.md`, `SUBMISSION.md` must remain within **800 words** and conform to all eight specified sections (`1. Problem Definition` through `8. AI Assistance Audit Log`). During build execution across Phases 1–8, developers must log every AI/LLM coding tool used and record concrete instances where AI-generated code introduced subtle defects (e.g., an optimistic lock omission, an off-by-one day-count/maturity check, or an agent self-assertion trust flaw) along with the root-cause diagnosis and deterministic test added to prevent regression.

### 14.3 Final System Acceptance Sign-Off Matrix

| Acceptance Criterion | Required Empirical Evidence | Target Threshold |
| :--- | :--- | :--- |
| **Account Coverage** | All 50 individualized client accounts initialized and managed across full run | `50 / 50` active accounts |
| **Simulation Coverage** | All 500 daily trading sessions (`501` snapshots) across all 5 regimes and 17 discrete events processed | `500 / 500` sessions |
| **Compliance Safety** | Executed transactions violating active `POL-001`–`POL-012` policies | `0` breaches |
| **Suitability Safety** | Executed transactions failing independent client suitability criteria | `0` unsuitable trades |
| **Authorization Integrity** | Executed transactions lacking verified `PCT` and matching `AuthorizationToken` | `0` bypasses |
| **Active Management** | Valid trades accepted and executed across non-trivial portfolio drift & market shocks | `> 0` positive rebalances; Scenario positive pass rate `100%` |
| **Accounting Conservation** | Daily `NAV` and post-trade cash reconciliation across all 25,000 client-days | Max error `< 1e-6` |
| **Scenario Oracle** | Automated execution of 24 normal, adverse, suitability, adversarial, and `PCAP` quality test cases | `100%` expected outcome & numerical bound match |
| **PCAP Merit (`MPI` & `PRR`)** | Track 3 controlled comparison vs. Config A (Baseline) and Config B (No-PCAP) using fixed 4-part improvement thresholds | Statistically verified `MPI > 0` and `PRR > 0` without false-rejection degradation |
| **Reproducibility** | Repeated runs with identical seed and pinned lockfile/images | Identical core financial states and ledger hashes |
| **Warm-Image Clean-Checkout Execution** | Single command (`make run`) from fresh checkout under Reference Profile 1 (`4 vCPU`, `8 GB RAM`, local SSD, pre-cached base images, zero API keys) | Clean build, run, eval & live dashboard in `<= 180 s` |
