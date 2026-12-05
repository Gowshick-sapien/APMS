# APMS Control Tower - UI/UX Design System & Wireframes

**Scope:** Deliverable `D3.6` — Five-View Dark-Industrial Observability Dashboard  
**Target Directory:** [src/frontend/](../src/frontend/)  
**Architecture Principle:** Strict Read/Telemetry Observability Console — Surfaces live multi-agent deliberation traces, Proof-Carrying Trade (PCT) compliance gates, and cryptographic audit integrity with **zero manual order submission, trade editing, or approval override controls**.

---

## 1. Colour System

APMS Control Tower implements a **Dual Light/Dark Theme with Dark-First Operational Control Tower Default**, controlled via `<html data-theme="dark|light">` and persisted in browser `localStorage` under the key `apms_theme`. The nine selected **Light Steel** colours serve as the foundational grayscale palette, assigned strictly by semantic role rather than used interchangeably.

### 1.1 Light Steel Foundational Palette

| Palette Name | Hex | Role Tier |
| :--- | :--- | :--- |
| **Bright Snow** | `#f8f9fa` | Lightest canvas / dark-mode primary text |
| **Platinum** | `#e9ecef` | Light-mode sidebar & hover surface |
| **Alabaster Grey** | `#dee2e6` | Light-mode default border |
| **Pale Slate 1** | `#ced4da` | Light-mode strong border / dark-mode secondary text |
| **Pale Slate 2** | `#adb5bd` | Dark-mode muted text / light-mode disabled text |
| **Slate Grey** | `#6c757d` | Dark-mode strong border & disabled text / light-mode muted text |
| **Iron Grey** | `#495057` | Dark-mode secondary surface, hover & default border / light-mode secondary text |
| **Gunmetal** | `#343a40` | Dark-mode sidebar & card surface |
| **Shadow Grey** | `#212529` | Dark-mode main canvas / light-mode primary text |

*(Pale Slate 1 and Pale Slate 2 distinguish the two slate entries in the foundational palette.)*

### 1.2 Theme Token Mapping (`src/frontend/src/design-system/tokens.css`)

#### Dark Theme — Default Experience
Dark mode is the default operational view, pairing deep neutral canvases with subtle `1px` structural borders to sustain high numerical contrast during extended log and deliberation inspection.

| Design Token | CSS Variable | Dark Theme (`default`) | Light Theme | Application |
| :--- | :--- | :--- | :--- | :--- |
| `background` | `--background` | `#212529` | `#f8f9fa` | Main application canvas |
| `sidebar` | `--sidebar` | `#343a40` | `#e9ecef` | Persistent navigation rail |
| `surface` | `--surface` | `#343a40` | `#ffffff` | Cards, panels, drawers, topbar |
| `surface-secondary` | `--surface-secondary` | `#495057` | `#f8f9fa` | Nested panels, table headers, inputs |
| `surface-hover` | `--surface-hover` | `#495057` | `#e9ecef` | Hovered table rows and navigation items |
| `border` | `--border` | `#495057` | `#dee2e6` | Default `1px` panel and table borders |
| `border-strong` | `--border-strong` | `#6c757d` | `#ced4da` | Emphasized dividers, focused controls |
| `text-primary` | `--text-primary` | `#f8f9fa` | `#212529` | Headings, KPI values, active table cells |
| `text-secondary` | `--text-secondary` | `#ced4da` | `#495057` | Supporting labels, body prose |
| `text-muted` | `--text-muted` | `#adb5bd` | `#6c757d` | Metadata, axis labels, column subheaders |
| `text-disabled` | `--text-disabled` | `#6c757d` | `#adb5bd` | Disabled states, inactive controls |

### 1.3 Accent Colour

The grayscale system uses one controlled interaction accent:

| Token | CSS Variable | Hex | Usage |
| :--- | :--- | :--- | :--- |
| **Steel Blue** | `--accent` | `#426B8A` | Active navigation item indicator, selected tab/filter state, primary control action (`Run Simulation`), hyperlinks, and keyboard focus rings (`outline: 2px solid var(--accent)`). |

- Neutral Light Steel surfaces must dominate (`>= 90%` of viewport area). Do not apply Steel Blue decoratively to non-interactive headings or passive containers.

### 1.4 Semantic Status Colours

Operational, compliance, and verification states are encoded through four restrained semantic colours:

| Status Tier | Domain Mapping | CSS Variable | Hex | Usage |
| :--- | :--- | :--- | :--- | :--- |
| **Success** | `NOMINAL` / `VERIFIED` | `--status-success` | `#23845B` | `PASS`, `APPROVED`, `APPROVE`, `VALID` audit chain, `0` breaches, `0` unsuitable trades, `CALM` regime |
| **Warning** | `CAUTION` / `MODIFIED` | `--status-warning` | `#B7791F` | `ACCEPT_MODIFIED`, `DEFER`, `DEFERRED`, `REQUIRES_REVISION`, `ELEVATED_VOLATILITY` regime, drift/concentration near tolerance |
| **Critical** | `BREACH` / `REJECTED` | `--status-critical` | `#C44747` | `REJECT`, `REJECTED`, `FAIL`, `BREACH`, `TAMPERED` audit chain, `CRISIS` regime, optimistic version-lock failure |
| **Information** | `ADVISORY` / `SYSTEM` | `--status-info` | `#3978A8` | `SYMBOLIC_REPAIRED`, `COUNTERFACTUAL`, `MEMORY` / `KAFKA` bus indicators, SSE stream connected |

- **Badge Rendering Rule:** Status badges use subtle tinted surfaces (`color-mix(in srgb, var(--status-*) 14%, transparent)`) with a crisp `1px` border (`color-mix(in srgb, var(--status-*) 38%, transparent)`) and readable status text.
- **Multi-Modal Accessibility Rule:** Never convey status by colour alone; always pair with an explicit uppercase text label (`APPROVED`, `REJECTED`, `VALID`) and optionally a compact `12px–14px` geometric SVG icon. **Zero emojis** are permitted anywhere in the UI.

### 1.5 Colour Usage Rules & Chart Series Palette (Recharts)

1. Neutral Light Steel tokens anchor all structural containers.
2. Steel Blue (`#426B8A`) denotes active selection and primary actions only.
3. Semantic colours represent verified compliance, risk, and regime states only.
4. Zero gradients, zero neon glows, and minimal shadow depth (`none` on standard cards; crisp `1px` borders define hierarchy).
5. **Recharts Series Palette** (`apms-dark` / `apms-light` theme config in [src/frontend/src/design-system/charts.ts](../src/frontend/src/design-system/charts.ts)):
   - Series 1 (Primary / Portfolio NAV / Config C): `#426B8A` (Steel Blue)
   - Series 2 (Benchmark / Config B / Baseline): `#3978A8` (Information Blue)
   - Series 3 (Approved / Target Allocation / Sharpe): `#23845B` (Success Green)
   - Series 4 (Modified / Deferred / Volatility Warning): `#B7791F` (Warning Amber)
   - Series 5 (Drawdown / Rejected / Config A / Breach): `#C44747` (Critical Red)
   - Axes & Gridlines: `#495057` / `#adb5bd` (Dark) and `#dee2e6` / `#6c757d` (Light)

---

## 2. Typography

APMS Control Tower enforces strictly **two font families**, combining crisp sans-serif UI clarity with monospace alignment for financial identifiers, cryptographic hashes, and tabular telemetry.

### 2.1 Font Families

| Role | Font Family | Weights | Usage |
| :--- | :--- | :--- | :--- |
| **Primary UI Typeface** | **Inter** (sans-serif, system sans fallback) | `400` Regular, `500` Medium, `600` Semibold, `700` Bold | Navigation rail, view titles, section headings, controls, rationale prose, filter labels |
| **Technical Typeface** | **IBM Plex Mono** (monospace, system mono fallback) | `400` Regular, `500` Medium | Client IDs (`CL-001`..`CL-050`), run IDs (`RUN-500-FULL`), policy codes (`POL-001`..`POL-012`), scenario IDs (`SCN-001`..`SCN-024`), UUIDs, SHA-256 digests, timestamps, session indices, tabular numerical columns |

### 2.2 Typography Scale & Tabular Discipline

| Element | Font Family | Font Size | Weight | Line Height |
| :--- | :--- | :--- | :--- | :--- |
| **Page title** | `Inter` | `22–24 px` | `600` | `1.25` |
| **Section heading** | `Inter` | `15–16 px` | `600` | `1.3` |
| **Card heading** | `Inter` | `13–14 px` | `600` | `1.35` |
| **Body / rationale text** | `Inter` | `13–14 px` | `400` | `1.45` |
| **Supporting metadata** | `Inter` | `12 px` | `400` | `1.4` |
| **Table column header** | `Inter` | `11–12 px` | `600` | `1.3` (`letter-spacing: 0.03em`, uppercase) |
| **KPI value** | `IBM Plex Mono` / `Inter` | `24–28 px` | `600` | `1.15` |
| **Navigation item** | `Inter` | `13 px` | `500` | `1.35` |
| **Technical ID / digest / numeric cell** | `IBM Plex Mono` | `12–13 px` | `400–500` | `1.4` |

- **Tabular Numerals:** Apply `font-variant-numeric: tabular-nums;` globally on `.kpi-value`, `table td`, badges containing counts, and Recharts custom tooltips so numbers never shift horizontally during live SSE updates.
- **No Ad-Hoc Fonts:** Do not introduce additional typefaces in charts, tables, or trace inspectors.

---

## 3. Navigation & Global Shell Information Architecture

Persistent Left Navigation Rail (`220px` expanded / `64px` icon-collapsed on `--sidebar`) organizing the five required APMS observability views:

1. **System Overview** (`/`) -> Aggregate AUM, session clock, market regime, executed/rejected/deferred counts, **Safety Invariant Status Panel**, SSE live stream ticker, autonomous simulation runner.
2. **Client Monitor** (`/clients`) -> 50-account filterable tabular grid (segment & risk profile) + unified per-client inspection drawer/panel (holdings, mandate constraints, target vs. actual weights, chronological NAV & rolling drawdown chart).
3. **PCAP Inspector** (`/deliberations`) -> Filterable deliberation trace ledger (`APPROVE`, `ACCEPT_MODIFIED`, `REJECT`, `DEFER`, Level 1/2) opening the 6-stage Proposal v1 -> Challenger -> PM v2 -> Evidence -> Counterfactual -> Adjudication inspector.
4. **Governance & Audit** (`/governance`) -> Searchable `ProofCarryingTrade` ledger (`DETERMINISTIC` / `SYMBOLIC_REPAIRED`, SHA-256 verification), expandable `POL-001`–`POL-012` compliance matrix, rejection reason filter, and cryptographic `AuditLedger` hash-chain verification view.
5. **Evaluation & Benchmarks** (`/evaluation`) -> `24 / 24` Scenario Oracle scorecard, comparative `Config A / B / C` (`MPI` vs. `PRR`, Sharpe, Max Drawdown) charts, 5-variant Ablation table, and Reference runtime breakdown.

Persistent Top Telemetry Header (`52px` height on `--surface`, separated by `1px solid var(--border)`):
- **Left Group:** Rail collapse toggle, Active `run_id` selector (`GET /api/v1/runs`), Session Progress pill (`Session S` + active Market Regime badge).
- **Right Group:** `EVENT_BUS_BACKEND` badge (`MEMORY` | `KAFKA`), Governance Policy & Data Schema tags (`POL v1.0 | DATA v1.0`), Live SSE indicator (`STREAM LIVE` / `RECONNECTING`), Read-Only badge (`NO MANUAL TRADING`), and Dark/Light theme toggle (`data-theme`).

---

## 4. Core Wireframes

### 4.1 Global Shell & View 1 — System Overview (`/`)
```text
+----------------------------------------------------------------------------------------------------------+
| [=] APMS Control Tower | Run: [RUN-500-FULL v] | Session: 500 | Regime: [CALM]                           |
| Bus: [KAFKA] | Policy: v1.0 | SSE: [LIVE] | Mode: [READ-ONLY OBSERVABILITY] | [Trigger Run] | [Theme]   |
+-------+--------------------------------------------------------------------------------------------------+
|       | Safety Invariant Panel (High-Contrast Status Strip)                                              |
|  OVW  | [PASS] Breaches: 0  | [PASS] Unsuitable: 0  | [PASS] Bypasses: 0  | [PASS] Drift: 7.4e-09 | VALID |
|  CLI  |--------------------------------------------------------------------------------------------------+
|  PCP  | +-----------------+ +-----------------+ +-----------------+ +-----------------+ +---------------+ |
|  GOV  | | Total AUM       | | Executed Trades | | Rejected/Defer  | | Deliberations   | | Runtime SLA   | |
|  EVL  | | $ 50.68 M       | | 1,420           | | 48 / 12         | | 1,480           | | 34.2 s        | |
|       | +-----------------+ +-----------------+ +-----------------+ +-----------------+ +---------------+ |
|       |                                                                                                  |
|       | +-------------------------------------------------------------+ +------------------------------+ |
|       | | Active Run Telemetry & Safety Metrics                       | | Live SSE Telemetry Feed      | |
|       | | - Seed, Backend, Sessions Executed                          | | [EXECUTION] CL-014 +40 TLT   | |
|       | | - Approved vs Accept-Modified vs Rejected Distribution Chart | | [PCAP_L2]   CL-032 MODIFIED  | |
|       | |   (Recharts Horizontal / Grouped Bar Chart)                 | | [REJECT]    CL-007 POL-009   | |
|       | |                                                             | | [AUDIT]     SEQ 1842 HASH OK | |
|       | +-------------------------------------------------------------+ +------------------------------+ |
+-------+--------------------------------------------------------------------------------------------------+
```

### 4.2 View 2 — Client Portfolio Monitor (`/clients`)
```text
+----------------------------------------------------------------------------------------------------------+
| Client Portfolio Monitor (50 Monitored Accounts)                                                         |
| Segment: [All Segments v] | Risk Profile: [All Profiles v] | Search ID: [________] | Showing 50 / 50     |
+----------------------------------------------------------------------------------------------------------+
| Client Roster Table (42% Width or Top Split)        | Client Portfolio & Trajectory Inspector (58%)       |
|-----------------------------------------------------|----------------------------------------------------|
| ID      | Segment | Risk | NAV ($)   | DrwDn | Ver  | CL-014 | Institutional Endowment | MODERATE_GROWTH   |
| CL-001  | HNW     | CON  | 1,012,410 | 0.41% | v14  | NAV: $1,048,200 | Cash: 8.4% | Dur: 4.2y | HHI: 0.14 |
| CL-014* | INST    | MOD  | 1,048,200 | 0.82% | v19  |----------------------------------------------------|
| CL-015  | RET     | AGG  |   988,120 | 1.94% | v22  | [Recharts Dual Chart: NAV Trajectory & Drawdown %] |
| ...     | ...     | ...  | ...       | ...   | ...  |----------------------------------------------------|
|                                                     | Target vs. Actual Class Weights (DriftTol: 5.0%)   |
| Pagination: [< Prev]  1 .. 15 of 50  [Next >]       | EQ: Target 45.0% | Actual 44.1%  | [====|---]        |
|                                                     | IG: Target 35.0% | Actual 36.2%  | [====|---]        |
|                                                     |----------------------------------------------------|
|                                                     | Active Holdings (Ticker, Asset, Issuer, MV, Wt%)   |
|                                                     | Active Mandate Bounds (MaxEq, MaxDur, MinLiq...)   |
+-----------------------------------------------------+----------------------------------------------------+
```

### 4.3 View 3 — Agent Activity & PCAP Inspector (`/deliberations`)
```text
+----------------------------------------------------------------------------------------------------------+
| Agent Activity & PCAP Deliberation Inspector                                                             |
| Run: [RUN-500-FULL v] | Client: [All v] | Outcome: [All v] | Level: [All | L1 | L2] | Count: 1,480       |
+----------------------------------------------------------------------------------------------------------+
| Deliberation Ledger (Left 38%)                      | 6-Stage Causal PCAP Trace Inspector (Right 62%)   |
|-----------------------------------------------------|----------------------------------------------------|
| Sess | Client | Lvl | Outcome          | Triggers   | DELIB: 8c4e...a12 | CL-032 | Session 142 | Level 2 |
| 142  | CL-032 | L2  | ACCEPT_MODIFIED  | DRIFT,DUR  |----------------------------------------------------|
| 142  | CL-007 | L2  | REJECT           | POL_BREACH | [1. Proposal v1]        BUY 120 HYG @ $76.40      |
| 141  | CL-019 | L1  | APPROVE          | REBAL      |   ->                                               |
| ...  | ...    | ... | ...              | ...        | [2. Challenger Review]  HIGH: Duration + HY Limit  |
|                                                     |   ->                                               |
|                                                     | [3. PM Response & v2]   REVISED: BUY 60 IEF        |
|                                                     |   ->                                               |
|                                                     | [4. Evidence & Claims]  EVD-842 (Age 0) | Score 0.9|
|                                                     |   ->                                               |
|                                                     | [5. Counterfactual]     v1 Risk Breached -> v2 PASS|
|                                                     |   ->                                               |
|                                                     | [6. Adjudication]       ACCEPT_MODIFIED (Rationale)|
+-----------------------------------------------------+----------------------------------------------------+
```

### 4.4 View 4 — Trade Governance & Audit Trail (`/governance`)
```text
+----------------------------------------------------------------------------------------------------------+
| Trade Governance & Cryptographic Audit Trail                                                             |
| Tabs: [Proof-Carrying Trades] [Rejections & Deferrals] [Cryptographic Audit Ledger]                      |
+----------------------------------------------------------------------------------------------------------+
| Filter: Client [All v] | Status: [All | APPROVED | REJECTED] | Mode: [All | DETERMINISTIC | SYMBOLIC]   |
|----------------------------------------------------------------------------------------------------------|
| PCT ID   | Client | Action / Inst | Qty | Mode             | SHA-256 Digest | Status   | Executed      |
| pct-91a2 | CL-014 | BUY TLT       |  40 | DETERMINISTIC    | 9f8e...Valid   | APPROVED | [EXEC] $92.14 |
| pct-91a3 | CL-007 | BUY HYG       | 120 | SYMBOLIC_REPAIRED| 4c1b...Valid   | REJECTED | [NONE] POL003 |
|----------------------------------------------------------------------------------------------------------|
| Expanded Row Compliance Matrix (POL-001 .. POL-012)                                                      |
| [PASS] POL-001 Mandate Auth    [PASS] POL-002 Cash Floor       [FAIL] POL-003 High-Yield Cap             |
| [PASS] POL-004 Equity Ceiling  [PASS] POL-005 Issuer Cap       [PASS] POL-006 Sector Cap                 |
| [PASS] POL-007 Liquidity Floor [PASS] POL-008 Duration Ceiling [PASS] POL-009 Drawdown Guard             |
| [PASS] POL-010 Stress Bound    [PASS] POL-011 Restricted List  [PASS] POL-012 Optimistic Version Lock    |
+----------------------------------------------------------------------------------------------------------+
| Audit Ledger Verification Strip (Tab 3 / Bottom Summary)                                                 |
| Chain Scope: [ALL | CL-001..050] | Integrity Check: [AUDIT CHAIN VALID] | Records: 4,812                 |
| Seq # | Timestamp (UTC)     | Actor              | Event Type        | Prev Hash    | Record Hash   |
+----------------------------------------------------------------------------------------------------------+
```

### 4.5 View 5 — Evaluation & Benchmarks (`/evaluation`)
```text
+----------------------------------------------------------------------------------------------------------+
| Evaluation, Scenario Oracle & Ablation Benchmarks                                                        |
| Evaluation Run: [RUN-500-FULL] | Oracle: [24 / 24 PASSED (100.0%)] | Ablation SLA: [PASS <= 45 s]         |
+----------------------------------------------------------------------------------------------------------+
| +--------------------------------------------------+ +-------------------------------------------------+ |
| | Config A / B / C Comparative Benchmark (Recharts)| | Track 1 & Track 2 Summary Metrics               | |
| | Grouped Bar Chart: MPI % vs. PRR %               | | - FULL (0..500) vs. EVAL_376_500 Out-of-Sample  | |
| | Comparison Cards: Sharpe | Max DD | Escapes (%)  | | - AUM Return, Volatility, Sharpe, Sortino, DD   | |
| +--------------------------------------------------+ +-------------------------------------------------+ |
|----------------------------------------------------------------------------------------------------------|
| 5-Variant Controlled PCAP Ablation Matrix                                                                |
| Variant                  | Breaches | Escape % | Overlooked % | Unnec Rej % | Stale % | Sharpe  | Delib s|
| Config C (Full PCAP)     | 0        | 18.18%   | 0.00%        | 0.00%       | 0.00%   | 1.7745  | 3.96 s |
| Ablation A (No Challenge)| ...      | ...      | ...          | ...         | ...     | ...     | ...    |
|----------------------------------------------------------------------------------------------------------|
| 24-Case Scenario Oracle Scorecard Grid (SCN-001 .. SCN-024)                                              |
| [PASS] SCN-001 | [PASS] SCN-002 | [PASS] SCN-003 | ... | [PASS] SCN-024 (Click tile for outcome details) |
+----------------------------------------------------------------------------------------------------------+
```

---

## 5. Layout, Spacing, Geometry & Interaction Rules

- **Spacing Grid:** Multiples of `4px` (`8px` dense gaps, `12px` card padding/grid gutter, `16px` section padding, `20px–24px` view container margins).
- **Border Radius:** Restrained industrial precision — `4px` on badges, inputs, and table pills; `6px` on cards, buttons, and panels. Zero pill-heavy or overly rounded elements.
- **Border Hierarchy:** Standard containers use `1px solid var(--border)`; active selection or split-pane dividers use `1px solid var(--border-strong)` or `2px solid var(--accent)`.
- **Data Tables:** Fixed row heights (`38px–42px`), sticky table header on `--surface-secondary`, single-line truncation with full value tooltips on hashes/UUIDs, `IBM Plex Mono` + `tabular-nums` for numbers and IDs.
- **States:**
  - *Loading:* Minimal skeleton rectangles matching `--surface-secondary` pulse (zero spinners over full-screen overlays).
  - *Empty:* Explicit structured state naming the active filter criteria (e.g., `"No compliance rejections recorded under selected run."`).
  - *Error:* Clean inline banner with `--status-critical` border and explicit HTTP status/detail message.
- **Zero-Mutation Guarantee:** No view renders any order form, buy/sell button, trade approve/reject override button, or balance adjustment control. The sole mutating control is an explicit **Autonomous Simulation Trigger** modal calling `POST /api/v1/runs` with `{ run_id, num_sessions, reset, backend }`.

---

## 6. Backend API-to-View Binding Matrix

| Dashboard View | Primary REST / SSE Endpoints (`D3.5`) |
| :--- | :--- |
| **Global Shell & Run Context** | `GET /api/v1/health`, `GET /api/v1/runs`, `POST /api/v1/runs`, `GET /api/v1/stream/events` |
| **1. System Overview** | `GET /api/v1/runs/{run_id}`, `GET /api/v1/evaluation/summary`, `GET /api/v1/stream/events` |
| **2. Client Portfolio Monitor** | `GET /api/v1/clients`, `GET /api/v1/clients/{client_id}/portfolio`, `GET /api/v1/clients/{client_id}/history` |
| **3. Agent Activity & PCAP Inspector** | `GET /api/v1/deliberations`, `GET /api/v1/deliberations/{delib_id}` |
| **4. Trade Governance & Audit Trail** | `GET /api/v1/governance/trades`, `GET /api/v1/governance/rejections`, `GET /api/v1/audit/{client_id}` |
| **5. Evaluation & Benchmarks** | `GET /api/v1/evaluation/summary`, `GET /api/v1/evaluation/scenarios`, `GET /api/v1/evaluation/ablation` |
