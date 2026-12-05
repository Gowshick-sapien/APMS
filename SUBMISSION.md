Submission Header: Problem 5 — Autonomous Portfolio Management System (APMS) \
Candidate Name: Gowshick S \
Institution & Roll Identifier: 23BCE1200 \
GitHub Repository Link: https://github.com/Gowshick-sapien/APMS \
Target Commit Hash: [Pending Final Freeze]

## 1. Problem Definition

Autonomous wealth management faces two opposing failure modes. Rigid rebalancers preserve compliance yet miss credit deterioration, regime shifts, and liquidity shocks. Unconstrained LLM agents handle qualitative signals yet hallucinate prices, breach mandates, accept stale evidence, and fall into sycophantic consensus. Solving this requires bounding multi-agent reasoning with deterministic verification and cryptographic auditability over a zero-lookahead benchmark.

## 2. Solution Approach with Use Case

APMS is an **Evidence-Grounded Adversarial Multi-Agent System with Proof-Carrying Trades** separating **Decision Formulation** (six roles over `50` client states), **Adversarial Scrutiny** (`PCAP v1.0` + counterfactuals), and **Deterministic Authorization** (`POL-001`–`POL-012` + `PCT`). It runs over a 2-year (`500`-session) dataset (`50` clients, `52` mandates, `36` instruments, `13` issuers, `5` regimes, `1,254` corporate actions; [dataset specification](dataset_specification/README.md)) that governs and tests agent behavior.

**User Workflow:**
1. **Intake:** Operators launch or observe sessions as zero-lookahead prices, yield curves, and cash flows arrive.
2. **Valuation & Counterfactual:** The kernel prices positions, computes drift/risk, and builds an optimal rebalance baseline.
3. **Deliberation (`PCAP v1.0`):** A Proposer drafts trades; a Challenger audits them against fresh evidence and the counterfactual; the Proposer revises at most once; an Adjudicator outputs `ACCEPT`, `ACCEPT_MODIFIED`, `REJECT`, `DEFER`, or `HOLD`.
4. **Fiduciary Gate & Settlement:** `POL-001`–`POL-012` verify orders, minting an HMAC-signed SHA-256 `PCT` before settlement and hash-chained auditing.
5. **Audit:** Operators inspect NAV, transcripts, rejections, and hash chains live.

**Trade-Offs:** Separating arithmetic from agent reasoning prevents valuation hallucination at the cost of stricter schemas. One-revision deliberation bounds latency while preserving scrutiny.

## 3. User Interface Design

The Control Tower (`React`, `TypeScript`, `Recharts`, live `SSE`) exposes five read-only views: `Overview`, `Clients & Portfolios`, `Deliberations Inspector`, `Governance & Audit`, and `Evaluation & Benchmarks`, preventing manual override backdoors while providing causal traceability from market signals to cryptographic proofs.

## 4. System Architecture & Technical Approach

APMS separates domain computation, deliberation, and enforcement ([System Architecture Specification](docs/00_System_Architecture_Specification.md)).

- **Mathematical Formulation:** Bonds use `ACT/365F` DCF pricing and Brent (`brentq`) YTM; funds and cash compound daily with regime slippage. Accounting enforces double-entry conservation (`NAV = Cash + MTM`). Optimization pairs Ledoit-Wolf covariance with `CVXPY`/`CLARABEL` convex solvers constrained by duration, liquidity, `HHI` concentration, and suitability.
- **Data Structures & Primitives:** `LangGraph` runs bounded `PCAP v1.0` graphs. An independent rule engine checks `POL-001`–`POL-012`, binding orders to SHA-256 `PCT` payloads chained in `AuditLedger`. PostgreSQL 16 (32 tables) persists state with a `FOR UPDATE SKIP LOCKED` outbox bridged to `EventBus` (Kafka 3.7.0 KRaft or In-Memory), guaranteeing causal replay and parity.

## 5. Invariants, Concurrency & Edge Conditions

Invariants: NAV conservation (`<= 1e-6`), zero shorting/overdraft, zero lookahead bias, mandatory `PCT` verification, zero `POL-001`–`POL-012` breaches, and clean-checkout runtime `<= 180 s`. Concurrency uses outbox locks, `event_id` deduplication, and `HTTP 409 Conflict` guards. Testing covers `24` adversarial scenarios: stale evidence, credit downgrades, liquidity freezes, drawdown shocks, and traps.

## 6. Empirical Benchmarks & Performance Metrics

**Environment & Assumptions:** Docker Compose (`Postgres 16`, `Kafka 3.7.0 KRaft`, Python `3.12`) on the `50`-client x `500`-session (`25,000` client-days) dataset; `30`-session benchmark (`Config A/B/C`) and `5`-variant ablations.

- **Full `50 x 500` Parity (Kafka & Memory):** `2,246` trades, `3,147` rejected/deferred, `1,254` corporate actions, `6,639` deliberations, `0` breaches, max NAV error `1.1176e-08`, `audit_chain_valid = true`.
- **Runtime & Tests:** Kafka Profile 1 completes in `168.812 s` (`<= 180 s`; Memory `105.352 s`); `123 / 123` containerized tests and `24 / 24` Scenario Oracle pass.
- **Governance Lift (`Config C` vs `A` / `B`):** `MPI 6.90%` (`46` qualified) vs `0.00%`/`0.00%`; `PRR 1.05%` vs `0.00%`/`0.47%`; traps `0.00%` vs `100.00%`/`81.82%`; stale approval `0.00%` vs `100.00%`/`100.00%`; Sharpe `1.7745` vs `1.7792`/`1.7794`.

## 7. Trade-Off Analysis & Scalability Limits

**Trade-Offs:** Deterministic gates and bounded PCAP trade a negligible Sharpe delta (`1.7745` vs `1.7792`) to eliminate `100%` of traps and stale approvals. Single-process tick orchestration favors parity over horizontal throughput.

**10x Bottlenecks (`500` Clients) & Remediations:** `CVXPY` solves -> warm-started parallel solver pools; single-relay outbox -> `account_id`-partitioned Kafka consumers; ledger growth -> monthly PostgreSQL range partitioning.

## 8. AI Assistance Audit Log

**Tools:** Antigravity assisted with scaffolding, testing, refactoring, and documentation; math, policies, and benchmarks were verified via automated suites.

**AI-Introduced Defects Fixed:**
1. *Governance Filter Mismatch:* UI queried `DETERMINISTIC` instead of `ANALYST_LEVEL_2`, leaving tables empty; fixed across frontend filters after live UI testing.
2. *Postgres Column Truncation:* `evaluation_reports.split_tag` (`VARCHAR(16)`) truncated `CONFIG_B_COLLABORATIVE` under Postgres; caught in container tests and widened to `VARCHAR(64)` via Alembic.
3. *Serial Outbox Latency:* Sequential `OutboxRelay` publishing exceeded Kafka budget; fixed via bounded `asyncio.gather` batching while preserving fault-injection semantics.
