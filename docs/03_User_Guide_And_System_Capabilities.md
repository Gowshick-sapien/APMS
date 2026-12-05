# 03 — User Guide & System Capabilities

This guide explains what `APMS` delivers from an operator and compliance-officer perspective: what the 50-account client population represents, what information each view of the Control Tower (`http://localhost:8000`) surfaces, and how to interact with the autonomous simulation engine.

---

## 1. What the System Manages: The 50-Client Population

`APMS` continuously manages **50 distinct client portfolios (`CLT-001` through `CLT-050`)** representing five realistic investor archetypes with individualized capital allocations, risk ceilings, asset-class targets, duration bounds, liquidity floors, credit rating limits, and restricted-asset lists:

| Client Segment | Typical Fiduciary Mandate Characteristics |
| :--- | :--- |
| **Capital Preservation** | Conservative low-volatility posture; strict equity caps, high sovereign/AAA-AA credit quality floors, short duration bounds, elevated liquidity reserves |
| **Income Generation** | Fixed-income coupon focus; balanced sovereign and investment-grade corporate bond allocations with tight single-issuer and sector concentration caps |
| **Balanced Growth** | Moderate multi-asset allocation across equity ETFs and fixed income; wider drift tolerance paired with drawdown-defense triggers |
| **Aggressive Growth** | Higher equity and credit exposure ceilings paired with strict stress-loss and drawdown guards (`POL-010`) |
| **Liquidity Focused** | Cash, money-market, and high-liquidity-tier sovereign sleeves enforcing high `min_liquidity_ratio` floors |

Across the two-year (`500`-session) simulated horizon, two clients also experience mid-horizon **mandate version upgrades** (`52` total versioned mandates across `50` accounts), exercising `POL-012` optimistic state locking in real time.

---

## 2. Global Control Tower Shell

Opening `http://localhost:8000` loads the **APMS Control Tower**:

- **Left Navigation Rail (`220px` expanded / `64px` collapsed):** Switches seamlessly across all five observability views without full-page reloads.
- **Top Telemetry Header:**
  - **Run Selector (`Run` dropdown):** Selects any persisted simulation run (automatically prioritizing primary simulation runs such as `RUN-V1-20261203` over auxiliary evaluation sub-runs).
  - **Session Clock & Market Regime Badge:** Displays the active session count (`Session 500`) and macro regime (`CALM`, `ELEVATED_VOLATILITY`, or `CRISIS`).
  - **Transport & Stream Badges:** Shows active `EVENT_BUS_BACKEND` (`KAFKA` or `MEMORY`) and real-time Server-Sent Events connection status (`LIVE` or `RECONNECTING`).
  - **`READ-ONLY` Governance Lock Badge:** Confirms that manual trading, order submission, and compliance overrides are architecturally disabled across the entire console.
  - **`Run Sim` Button:** Opens the autonomous simulation trigger modal (detailed in Section 4).

---

## 3. Five-View Functional Walkthrough

### View 1: System Overview (`/`)
Provides an executive health and safety snapshot for the selected simulation run:
- **Safety Invariant Status Panel:** High-contrast top banner surfacing live verification of all five non-negotiable invariants:
  - `Compliance Breaches: 0` (`PASS`)
  - `Unsuitable Trades: 0` (`PASS`)
  - `Auth Bypasses: 0` (`PASS`)
  - `NAV Drift` (`1.12e-08`, `PASS` under `< 1e-6`)
  - `Audit Chain: VALID` (live cryptographic hash-chain verification)
- **Aggregate KPI Strip:** Total Assets Under Management (AUM) across all 50 accounts, current Session Clock & Market Regime, Executed vs. Rejected/Deferred trade counts, PCAP Deliberations count (with `MPI` and `PRR` summary), and simulation wall-clock duration.
- **Deliberation Verdict & Execution Breakdown:** Interactive bar chart and telemetry table comparing Executed, Rejected/Deferred, and Hold/No-Op outcomes alongside evaluated Sharpe Ratio and Max Drawdown.
- **Live SSE Event Stream:** Real-time scrolling feed of persisted `OutboxEventRow` telemetry and live `EventBus` frames (`SIMULATION_RUN_STARTED`, `TRADE_EXECUTED`, `DELIBERATION_COMPLETED`, `STREAM_CONNECTED`) with UTC timestamps.

### View 2: Client Portfolio Monitor (`/clients`)
Enables portfolio-level inspection across all 50 accounts:
- **Filterable Account Roster (Left Pane):** Displays all 50 clients (`CLT-001`–`CLT-050`) with Segment, Risk Profile, current NAV, Rolling Drawdown, and Portfolio Version (`tabular-nums` alignment). Filter immediately by **Search ID/Label**, **Segment**, or **Risk Profile**.
- **Client Portfolio & Trajectory Inspector (Right Pane):** Selecting any client loads:
  - **Account Header & Key Metrics:** Mandate version, portfolio version, NAV, cash balance, portfolio duration, liquidity ratio, HHI concentration, and rolling drawdown.
  - **NAV Trajectory & Rolling Drawdown Charts:** Dual Recharts time-series plots tracking daily NAV and rolling drawdown percentage across all simulated sessions against the client's drawdown tolerance.
  - **Target vs. Actual Asset Weights:** Horizontal allocation bars with vertical target markers comparing current sleeve weights against target mandate weights and `drift_tolerance`.
  - **Enriched Portfolio Holdings Table:** Instrument-by-instrument breakdown listing ticker, asset class, sector, live credit rating, quantity held, latest dirty price, market value, and portfolio weight.

### View 3: Agent Activity & PCAP Inspector (`/deliberations`)
Opens the black box of multi-agent reasoning for every triggered portfolio decision:
- **Filterable Deliberation Ledger (Left Pane):** Filter deliberations by **Client ID**, **Outcome** (`ACCEPT`, `ACCEPT_MODIFIED`, `REJECT`, `DEFER`, `HOLD`), and **Deliberation Level** (`Level 1` fast counterfactual vs. `Level 2` full adversarial challenge).
- **Six-Stage Causal PCAP Trace (Right Pane):** Clicking any deliberation renders its complete chronological provenance:
  1. **Portfolio Manager Proposal Versions:** Displays `Proposal v1` (and revised `Proposal v2` when modified) with action, instrument, quantity, and estimated execution price.
  2. **Challenger Findings & Severity:** Lists every independent risk challenge raised (`CRITICAL`, `HIGH`, `MEDIUM`), its category, and recommended corrective action.
  3. **PM Rebuttal / Modification Responses:** Shows how the Portfolio Manager addressed or resolved each challenge.
  4. **Grounded Evidence & Claim Scores:** Displays evidence record freshness and individual claim verification scores.
  5. **Counterfactual Pre/Post Risk Verification:** Inspects simulated post-trade `v1` vs. `v2` metrics and suitability report details.
  6. **Final Adjudication Verdict:** Shows the binding decision (`ACCEPT`, `ACCEPT_MODIFIED`, `REJECT`, `DEFER`) and structured rationale.

### View 4: Trade Governance & Cryptographic Audit Trail (`/governance`)
Provides regulatory-grade compliance inspection across three tabs:
- **Tab 1 — Proof-Carrying Trades:** Searchable ledger of assembled `ProofCarryingTrade` envelopes filterable by **Client ID**, **Compliance Status** (`APPROVED`, `REJECTED`, `DEFERRED`), and **Verification Mode** (`ANALYST_LEVEL_2` for Level-2 analyst-verified trades vs. `COUNTERFACTUAL_BASELINE` for Level-1 counterfactual trades). Clicking any row expands the full **POL-001 to POL-012 Policy Gate Matrix** alongside the canonical 64-character SHA-256 payload digest and execution fill price.
- **Tab 2 — Rejections & Deferrals:** Isolates any post-deliberation `ProofCarryingTrade` records blocked by deterministic compliance or version-lock checks (`REJECTED`, `DEFERRED`, `REQUIRES_REVISION`) with explicit reason codes. *(Note: On healthy runs where `PCAP` catches and repairs risks upstream during deliberation, zero trades fail downstream governance and this tab cleanly reports no rejections.)*
- **Tab 3 — Cryptographic Audit Chain:** Displays sequential `AuditLedger` records (`ALL` or filtered to a single `client_id`), showing `sequence_no`, session, actor, event type, `prev_hash`, and `record_hash`, topped by a live cryptographic **`VALID` / `TAMPERED`** verification banner recomputed directly from the database.

### View 5: Evaluation, Scenario Oracle & Benchmarks (`/evaluation`)
Surfaces empirical proof of system merit directly from persisted evaluation tables and `reports/` artifacts:
- **Config A / B / C Comparative Chart:** Grouped bar chart comparing **Material Portfolio Improvement (`MPI %`)**, **Proposal Refinement Rate (`PRR %`)**, and **Upstream Invalid Escape Rate (`%`)** across the Scheduled Baseline (`Config A`), Collaborative Multi-Agent (`Config B`), and Full `APMS PCAP v1.0` (`Config C`).
- **Track 1/2 Evaluation & Benchmark Summary Table:** Compares Sharpe Ratio, Max Drawdown, `MPI`, and Compliance Breaches across full-horizon (`FULL`), held-out out-of-sample (`EVAL_376_500`), and benchmark configurations.
- **Controlled PCAP Ablation Matrix:** Five-variant ablation table (`Ablation A`–`E`) demonstrating the measurable degradation in `MPI`, overlooked risk traps, stale escapes, and unnecessary rejections when any `PCAP` safeguard is disabled.
- **Interactive 24-Case Scenario Oracle Scorecard (`SCN-001`–`SCN-024`):** Grid of 24 pass/fail tiles; clicking any tile opens its full scenario description, category, expected vs. observed `PCAP` outcome, and governance verdict.

---

## 4. Autonomous Simulation Trigger (`Run Sim`)

Clicking **Run Sim** in the top bar opens the **Trigger Autonomous Simulation Run** dialog (`POST /api/v1/runs`). It is the sole mutating action in the interface and contains **zero manual order fields**:

- **Parameters:** Optional custom `Run Identifier` (auto-generated if blank), `Sessions (1–500)`, `Event Bus Backend` (`memory` or `kafka`), and **Reset DB to session-0 baseline** (checked by default).
- **What Happens When Executed:**
  1. When **Reset DB to session-0 baseline** is checked, the backend restores the clean session-0 baseline from `datasets/` (verified against `manifest.json`), executes the requested number of autonomous trading sessions across all 50 accounts, computes Track 1/2 evaluation metrics, and broadcasts `SIMULATION_RUN_STARTED` / `SIMULATION_RUN_COMPLETED` events over SSE.
  2. When unchecked on a database whose portfolios have already advanced past session `0`, the API enforces accounting safety by returning **`HTTP 409 Conflict`** cleanly in the modal banner rather than mixing session-0 prices with advanced holdings.
  3. Upon completion (`HTTP 201`), the Control Tower automatically selects the newly created run in the top bar and refreshes all views.
