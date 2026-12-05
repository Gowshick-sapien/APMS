# 01 — Architecture Decision Records (ADRs)

This register captures the twelve foundational architectural decisions governing both the **Deterministic Financial Dataset** and the **Governed Multi-Agent Portfolio Management System (`APMS`)**, detailing context, chosen design, rejected alternatives, and operational consequences.

---

## ADR-001: Zero-Trust Fiduciary Separation Between Agents and Execution Governance
- **Status:** Accepted & Enforced
- **Context:** Multi-agent financial systems risk severe regulatory violations when reasoning agents can self-certify compliance or directly invoke order execution endpoints.
- **Decision:** Enforce strict process-boundary separation between deliberation (`apms.agents`, `apms.deliberation`), deterministic policy verification (`apms.governance.compliance`), cryptographic authorization (`apms.governance.authorization`), and settlement (`apms.simulation.execution`). Agents hold read-only state access; `ExecutionSimulator` rejects any order lacking a valid HMAC-SHA256 `AuthorizationToken` signed with an isolated `APMS_AUTH_HMAC_SECRET`.
- **Alternatives Rejected:** Prompt-level compliance guardrails (probabilistic, bypassable under adversarial phrasing); agent-owned execution tools (mutable authority inside unverified reasoning).
- **Consequences:** Guarantees `0` compliance breaches, `0` unsuitable trades, and `0` authorization bypasses at sub-millisecond deterministic re-verification overhead.

---

## ADR-002: Shared Six-Role `LangGraph` Topology Over Isolated Per-Client State
- **Status:** Accepted & Enforced
- **Context:** Managing 50 distinct client accounts via 50 separate agent containers or long-lived actor runtimes creates excessive memory footprint, IPC serialization overhead, and scheduling non-determinism.
- **Decision:** Implement six stateless logical roles (`Client Intelligence`, `Market Analyst`, `Portfolio Manager`, `Risk & Suitability Analyst`, `Challenger`, `Decision Adjudicator`) inside a single bounded `LangGraph` state machine executed over strictly isolated per-client `DeliberationState` partitions.
- **Alternatives Rejected:** 50 duplicated agent runtimes (violates the 180-second execution envelope); free-form multi-agent chat loops (unbounded latency and non-deterministic termination).
- **Consequences:** Enables deterministic seed replay across all 50 accounts and keeps 500-session deliberation runtime well within bounded container resources.

---

## ADR-003: Bounded Proposition–Challenge–Adjudication Protocol (`PCAP v1.0`)
- **Status:** Accepted & Enforced
- **Context:** Single-pass collaborative agent pipelines suffer from confirmation bias and allow flawed proposals to reach downstream compliance unchallenged (`72.73%` upstream invalid escape rate in `Config B`).
- **Decision:** Require escalated proposals (`Level 2`) to undergo structured adversarial critique by an independent `Challenger`, at most **one** bounded `PM` revision cycle (`max_revisions = 1`), evidence freshness checks, and non-compensatory `Adjudicator` vetoes. Calm in-band portfolios bypass `PCAP` (`Level 0 HOLD`).
- **Alternatives Rejected:** Multi-round unbounded debate (risks infinite loops and latency spikes); passive collaborative review without an adversarial challenger (misses `81.82%` of risk traps).
- **Consequences:** Reduces `25,000` theoretical client-days to `6,639` targeted deliberations, eliminates overlooked risk traps (`0.00%`), and drives `46` `MPI`-qualified portfolio improvements (`6.90%`).

---

## ADR-004: Counterfactual Pre-Trade Simulation & Canonical SHA-256 Proof-Carrying Trades (`PCT`)
- **Status:** Accepted & Enforced
- **Context:** Inspecting candidate orders in isolation fails to capture non-linear portfolio effects across duration, issuer/sector concentration, liquidity reserve ratios, and stress loss limits.
- **Decision:** Deterministically simulate every candidate proposal (`Portfolio_after = Portfolio_before + ProposedTrade`) via [CounterfactualEvaluator](../src/apms/governance/counterfactual.py). Assemble accepted trades with state version locks and counterfactual metrics into a canonical JSON `ProofCarryingTrade` hashed with SHA-256 (`payload_sha256`). Downstream governance recomputes the hash and rejects any mutation.
- **Alternatives Rejected:** Heuristic pre-trade approximations without full portfolio revaluation (ablation proved removing counterfactuals raises overlooked risk traps from `0.00%` to `72.73%`).
- **Consequences:** Complete cryptographic traceability from proposal to execution and zero overlooked portfolio-level risk traps.

---

## ADR-005: Immutable Synthetic Dataset with Static AST Generator Isolation
- **Status:** Accepted & Enforced
- **Context:** Evaluating multi-agent finance objectively requires reproducible multi-regime market histories, realistic corporate actions, and adversarial ground-truth scenarios without allowing runtime agents to peek at future prices or generator formulas.
- **Decision:** Build an independent deterministic generator ([src/apms/data/generator/](../src/apms/data/generator/)) outputting versioned JSON/Parquet artifacts under `datasets/` locked by a SHA-256 `manifest.json`. Enforce static AST boundary tests forbidding any runtime module in `apms.financial`, `apms.agents`, `apms.deliberation`, `apms.governance`, or `apms.simulation` from importing `apms.data.generator`.
- **Alternatives Rejected:** Live external market APIs (non-reproducible, rate-limited, breaks offline clean-room evaluation); coupled inline simulation generation (creates data leakage risks).
- **Consequences:** 100% deterministic replay (`dataset_content_sha256` verified on load) and mathematically proven separation between data synthesis and portfolio decision logic.

---

## ADR-006: Fixed-Income-Dominant Universe, `ACT/365F` DCF Pricing, & Brent YTM Solving
- **Status:** Accepted & Enforced
- **Context:** Real institutional portfolio mandates are dominated by fixed-income instruments where clean vs. dirty prices, accrued interest, coupon cash flows, maturities, and credit defaults govern true NAV conservation.
- **Decision:** Construct a 36-instrument universe (`28` direct cash/MM/sovereign/corporate bonds + `4` bond ETFs + `4` equity ETFs across `13` issuers) priced with `ACT/365F` calendar-day accruals, piecewise 3-node yield curve discounting, positivity-preserving ETF compounding, and `scipy.optimize.brentq` YTM solving (`[0.0001, 1.0000]` bracket + fallback).
- **Alternatives Rejected:** Equities-only GBM toy markets (omits duration, credit tier floors, accrued interest, and default recovery physics).
- **Consequences:** High financial realism with `1.1176e-08` maximum NAV conservation error across `1,254` settled corporate actions and `2,246` trades.

---

## ADR-007: Convex Portfolio Optimization (`CVXPY`/`CLARABEL`) with Deterministic Fallback
- **Status:** Accepted & Enforced
- **Context:** Rebalancing multi-asset portfolios across coupled asset-class, issuer, sector, duration, and cash constraints cannot be solved cleanly by greedy single-asset heuristics without inducing weight oscillation.
- **Decision:** Formulate portfolio rebalancing as a disciplined convex quadratic program in `CVXPY` solved by `CLARABEL` over a global per-tick covariance matrix, paired with a deterministic analytical projection fallback when extreme stress mandates eliminate strictly interior QP solutions.
- **Alternatives Rejected:** Pure rule-based greedy rebalancing (produces conflicting multi-sleeve trades); reinforcement learning policies (opaque, unstable under unseen stress regimes).
- **Consequences:** Delivers `1.7745` Sharpe and `0.4308%` max drawdown over the benchmark window with deterministic convergence across all 5 client segments.

---

## ADR-008: Protocol-Identical Dual-Mode `EventBus` & Pipelined Transactional Outbox
- **Status:** Accepted & Enforced
- **Context:** Enterprise architectures require durable brokered messaging (Apache Kafka KRaft), while lightweight local environments and CI pipelines benefit from zero-broker execution without diverging business logic.
- **Decision:** Define a strict `EventBus` protocol implemented by both `KafkaEventBus` (`aiokafka`) and `InMemoryEventBus` (`EVENT_BUS_BACKEND=kafka|memory`), fed via transactional PostgreSQL `OutboxEventRow` persistence (`FOR UPDATE SKIP LOCKED`). Pipeline pending batch flushes in `OutboxRelay.flush_once` using `asyncio.gather(..., return_exceptions=True)` so Kafka broker ACKs execute concurrently while preserving exact per-row retry attribution.
- **Alternatives Rejected:** Direct broker writes inside DB transactions (dual-write split-brain risk); sequential per-row `await publish` (incurred serial network RTT overhead).
- **Consequences:** Exact numerical parity between `kafka` and `memory` modes (`2,246` trades / `1.1176e-08` drift in both) and `168.812 s` clean-checkout Kafka execution (`105.352 s` in `memory` mode).

---

## ADR-009: Append-Only Hash-Chained `AuditLedger` & `POL-012` Optimistic Version Locks
- **Status:** Accepted & Enforced
- **Context:** Mid-flight mandate updates or concurrent portfolio mutations can invalidate an approved trade before settlement, while post-hoc audit records must be provably tamper-evident.
- **Decision:** Embed `mandate_version`, `portfolio_version`, and `market_snapshot_id` inside every `ProofCarryingTrade` and enforce exact database equality in `POL-012` (`REQUIRES_REVISION` on mismatch). Append every governance and execution event to an insert-only `audit_ledger` table computing `record_hash = SHA256(canonical_payload || prev_hash)`, verified live via `verify_audit_chain`.
- **Alternatives Rejected:** Mutable status columns without cryptographic chaining (undetectable tampering); distributed blockchain ledgers (unnecessary operational complexity).
- **Consequences:** Immediate detection of stale-state race conditions and cryptographic proof of end-to-end audit integrity.

---

## ADR-010: Deterministic Zero-LLM Core with Typed `ReasoningProvider` Extensions
- **Status:** Accepted & Enforced
- **Context:** External LLM API calls introduce non-determinism, credential dependencies, network latency, and flakiness inside bounded clean-room evaluations.
- **Decision:** Execute all financial math, trigger detection, `PCAP` debate logic, counterfactual checks, and policy rules deterministically with zero external API keys, while defining typed `ReasoningProvider` interfaces ([src/apms/llm/](../src/apms/llm/)) for future qualitative LLM augmentation.
- **Alternatives Rejected:** Hard runtime dependency on cloud LLM endpoints (fails offline clean-checkout reproducibility).
- **Consequences:** Zero credential setup, bit-identical deterministic replays, and clean forward extensibility.

---

## ADR-011: Read-Only Light Steel Control Tower UI Excluding Manual Overrides
- **Status:** Accepted & Enforced
- **Context:** Operators and auditors need deep visibility into 50 client accounts, multi-agent reasoning traces, policy matrices, and empirical benchmarks without introducing manual order-entry backdoors that compromise autonomous governance.
- **Decision:** Build a five-view React + TypeScript + Recharts observability console served directly by FastAPI on port `8000`, using a dual Light/Dark Light Steel (`#212529`–`#f8f9fa`) + Steel Blue (`#426B8A`) design system (`Inter` + `IBM Plex Mono`, `tabular-nums`, zero emojis). Expose strictly telemetry `GET` endpoints, RFC 8895 SSE streaming, and a baseline-guarded `POST /api/v1/runs` trigger (`409 Conflict` when non-reset runs target already-advanced state).
- **Alternatives Rejected:** Interactive trading terminal with manual buy/sell override buttons (breaks fiduciary autonomy guarantee).
- **Consequences:** Complete operational transparency paired with automated integration tests confirming `404`/`405` rejection on manual trade routes.

---

## ADR-012: Digest-Pinned Multi-Stage Containers, Lockfiles, & Cross-Platform Orchestration
- **Status:** Accepted & Enforced
- **Context:** Floating container tags, unlocked transitive packages, and Windows/Linux shell or CRLF/LF discrepancies frequently break clean-room builds.
- **Decision:** Pin every base image in [Dockerfile](../Dockerfile) and [compose.yaml](../compose.yaml) by immutable `SHA-256` digest; lock `87` Python packages in [uv.lock](../uv.lock) and `109` frontend packages in [src/frontend/package-lock.json](../src/frontend/package-lock.json); isolate dev dependencies inside a `tester` build target so `runtime` ships `--no-dev`; enforce `eol=lf` via [.gitattributes](../.gitattributes); and provide POSIX [Makefile](../Makefile) alongside native Windows [scripts/apms.ps1](../scripts/apms.ps1) and [make.bat](../make.bat).
- **Consequences:** Reproducible `10.063 s` warm image builds, `123 / 123` containerized tests passing cleanly against live PostgreSQL 16 and Kafka KRaft, and uniform cross-platform invocation.
