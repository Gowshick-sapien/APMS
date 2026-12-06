Submission Header: Problem 5 — Autonomous Portfolio Management System (APMS) \
Candidate Name: Gowshick S \
Institution & Roll Identifier: 23BCE1200 \
GitHub Repository Link: https://github.com/Gowshick-sapien/APMS \
Target Commit Hash: 8c23119468f6275735a2111587930c29c3714636

## 1. Problem Definition

Autonomous wealth management faces two failure modes. Rigid rebalancers preserve compliance yet miss credit deterioration, regime shifts, and liquidity shocks. Unconstrained LLM agents handle qualitative signals yet hallucinate prices, breach mandates, accept stale evidence, and reach sycophantic consensus. Solving this requires bounding reasoning with deterministic verification and cryptographic auditability.

## 2. Solution Approach with Use Case

APMS is an **Evidence-Grounded Adversarial Multi-Agent System with Proof-Carrying Trades** managing `50` client accounts across `500` sessions with zero breaches ([APMS Solution Specification](APMS_Solution_Specification.md)). Rather than spawning `50` runtimes or trusting agents to self-approve trades, APMS separates **Decision Formulation**, **Adversarial Scrutiny**, and **Deterministic Authorization**: six logical roles (`Client Intelligence`, `Market Analyst`, `Portfolio Manager`, `Risk & Suitability Analyst`, `Challenger`, `Decision Adjudicator`) collaborate via a bounded **Proposition–Challenge–Adjudication Protocol (`PCAP v1.0`)** over isolated client state, governed by a `50`-client, `36`-instrument, `5`-regime dataset ([dataset specification](dataset_specification/README.md)). Counterfactuals (`Portfolio_after = Portfolio_before + ProposedTrade`) quantify impact before an independent engine verifies `12` policies and mints a signed **Proof-Carrying Trade (`PCT`)**.

**User-Perspective Workflow:**
1. **Market & Client Sync:** Ingests mandates, holdings, zero-lookahead prices, curves, and corporate actions (coupons, maturities, defaults).
2. **Adaptive Triage:** Revalues `50` portfolios; compliant accounts `HOLD`, while drift, cashflows, or shocks trigger deliberation.
3. **Adversarial Review (`PCAP v1.0`):** `Portfolio Manager` proposes trades; `Challenger` audits evidence and counterfactuals; after at most one revision, `Adjudicator` outputs `ACCEPT`, `ACCEPT_MODIFIED`, `REJECT`, `DEFER`, or `HOLD`.
4. **Independent Gate & Settlement:** A zero-LLM engine checks `12` policies (mandate, liquidity, concentration, credit, drawdown, version locks) in Postgres, minting `PCT` + single-use HMAC tokens before settlement and hash-chained `AuditLedger` logging.
5. **Live Oversight:** Users audit NAV, transcripts, rejections, and hash chains live.

**Decision Trade-Offs & Rationale:**
- *Shared 6-role graph vs. 50 runtimes:* Avoids duplicating market context while isolating portfolios, requiring strict state partitioning.
- *Zero-LLM gate + 1-revision `PCAP` vs. unconstrained autonomy:* Prevents hallucination, infinite debates, and breaches, trading flexibility for typed contracts.

## 3. User Interface Design

The Control Tower (`React`, `TypeScript`, `Recharts`, `SSE`) exposes five read-only views (`Overview`, `Clients & Portfolios`, `Deliberations Inspector`, `Governance & Audit`, `Evaluation & Benchmarks`), blocking overrides with causal traceability.  
User Guide: [User Guide and System Capabilities](docs/03_User_Guide_And_System_Capabilities.md).

## 4. System Architecture & Technical Approach

APMS isolates financial math, deliberation, and enforcement ([System Architecture](docs/00_System_Architecture_Specification.md)):
- **Mathematical Formulation:** Bonds use `ACT/365F` discounted cash flow (`DCF`) and `brentq` yield-to-maturity (`YTM`); funds/cash compound daily with regime slippage. Accounting enforces `NAV = Cash + MTM`. Optimization pairs Ledoit-Wolf covariance with `CVXPY`/`CLARABEL` solvers constrained by duration, liquidity, concentration (`HHI`), and suitability.
- **Runtime Primitives:** `LangGraph` runs `PCAP v1.0`; an independent engine checks `12` policies and chains SHA-256 `PCT` payloads in `AuditLedger`. Postgres 16 (32 tables) persists state with a `SKIP LOCKED` outbox bridged to `EventBus` (Kafka KRaft or In-Memory), ensuring causal parity.

## 5. Invariants, Concurrency & Edge Conditions

Invariants: NAV conservation (`<= 1e-6`), zero shorting/overdraft, zero lookahead, `PCT` verification, zero breaches, and runtime `<= 180 s`. Concurrency uses outbox locks, `event_id` deduplication, and `HTTP 409` guards. Tests cover `24` adversarial cases (stale evidence, downgrades, liquidity freezes, drawdowns, traps).

## 6. Empirical Benchmarks & Performance Metrics

**Environment:** Docker (`Postgres 16`, `Kafka 3.7.0 KRaft`, Python `3.12`) on `50` clients x `500` sessions (`25,000` client-days); `30`-session benchmark (`Config A/B/C`) and `5` ablations.
- **Full `50 x 500` Parity:** `2,246` trades, `3,147` rejected/deferred, `1,254` corporate actions, `6,639` deliberations, `0` breaches, max drift `1.1176e-08`, `audit_chain_valid = true`.
- **Runtime & Tests:** Kafka Profile 1: `168.812 s` (`<= 180 s`; Memory `105.352 s`); `123 / 123` tests, `24 / 24` Oracle pass.
- **Governance Lift (`Config C` vs `A` / `B`):** Material Portfolio Improvement (`MPI`) `6.90%` (`46` qualified) vs `0.00%`/`0.00%`; Proposal Refinement Rate (`PRR`) `1.05%` vs `0.00%`/`0.47%`; traps `0.00%` vs `100.00%`/`81.82%`; stale `0.00%` vs `100.00%`/`100.00%`; Sharpe `1.7745` vs `1.7792`/`1.7794`.

## 7. Trade-Off Analysis & Scalability Limits

Deterministic gates and bounded `PCAP` trade negligible Sharpe (`1.7745` vs `1.7792`), eliminating traps and stale approvals. Single-process orchestration favors parity over throughput.
**10x Bottlenecks (`500` Clients):** `CVXPY` solves -> parallel pools; single outbox relay -> `account_id`-partitioned Kafka consumers; ledger growth -> monthly Postgres partitioning.

## 8. AI Assistance Audit Log

**Tools:** Antigravity (scaffolding, docs), GPT models, and Claude (ideation, planning); math, policies, and benchmarks verified by automated suites.

**AI Flaws Diagnosed & Fixed:**
1. *Build & Reload Assumptions:* AI placed `README.md` before `uv sync` in `Dockerfile` and ran `load-dataset --reset` before `simulate --reset`. Profiling showed doc edits busted the `469 s` wheel cache while `simulate` reloaded all `18,036` rows twice. Fixed via layer reordering, BuildKit cache mounts, unified `pipeline` CLI, and parallel evaluation (`124 s`).
2. *SQLite-Masked `VARCHAR(16)`:* AI sized `evaluation_reports.split_tag` as `VARCHAR(16)`; SQLite ignored lengths, but live Postgres 16 truncated `CONFIG_B_COLLABORATIVE`. Fixed via Alembic migration `0002` (`VARCHAR(64)`).
