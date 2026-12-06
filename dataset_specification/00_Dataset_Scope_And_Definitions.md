# 00 — Dataset Scope, Inclusions, Exclusions, and Domain Definitions

**Parent Index:** `README.md`  
**Related System Spec:** `../APMS_Solution_Specification.md`  

---

## 1. Purpose and Epistemic Framing: Financial Coherence vs. Market Realism

The `APMS` synthetic financial environment is a **controlled, deterministic synthetic financial environment with financially coherent relationships and deliberately injected stress scenarios**, engineered to test autonomous multi-agent portfolio management across 50 individually constrained client accounts over two simulated years.

To prevent overengineering while maintaining rigorous evaluation integrity, `APMS` explicitly distinguishes three engineering properties:
1. **Financial Coherence (Mandatory in MVP):** Exact conservation of `NAV`, cash, coupons, maturities, default recoveries, clean/dirty bond pricing, yield/spread discounting, and exposure math.
2. **Statistical Plausibility (Mandatory in MVP):** Generated market data exhibits negative bond-yield correlation, equity-credit spread divergence during stress, strict positive-definite covariance structure, and materially distinct regime volatilities.
3. **Empirical Historical Calibration (Explicitly Out of MVP Scope):** Parameters are structural assumptions chosen for financial coherence and stress coverage rather than fitted to historical market vendor feeds.

---

## 2. Explicit Scope Boundaries: What Is Included vs. Not Included

| Domain Dimension | Explicitly INCLUDED in Dataset | Explicitly EXCLUDED (Not in Dataset) | Rationale for Boundary |
| :--- | :--- | :--- | :--- |
| **Asset Classes** | 6 classes: Cash Equivalents (`2`), Money Market (`4`), Government Bonds (`8`), Corporate Bonds (`14`), Bond ETFs (`4`), Equity ETFs (`4`) = `36` instruments | Derivatives (options, futures, swaps), crypto, private equity, real estate, FX pairs, structured ABS/MBS | 6 classes deliver full duration, credit, liquidity, and equity-cap testing without exotic payoff modeling. |
| **Currency** | Single functional currency (`INR`) across all instruments, portfolios, and mandates | Multi-currency portfolios, FX spot/forward rates, currency hedging | Isolates suitability, concentration, and compliance verification from FX noise. |
| **Time Granularity** | Business-day closing sessions (`sim_session = 0..500`; `0` = Day-0 baseline, `1..500` = 2 simulated trading years, Mon–Fri starting `2025-01-01`) | Intraday ticks, minute bars, limit order book (L2/L3) depth, continuous auction matching | Daily snapshots + regime-scaled bid-ask spreads model execution friction cleanly within the target execution budget. |
| **Bond Valuation & Conventions** | Deterministic DCF cash-flow discounting (`GOV_BOND`, `CORP_BOND`), Brent YTM solver, discount MM pricing, positivity-preserving `BOND_ETF` carry/duration model, `ACT/365F` calendar-day accruals & period coupon cash | Floating-rate resets, callable/puttable options, amortizing schedules, `30/360` or `ACT/ACT` calendars | Cash-flow DCF discounting keeps clean/dirty prices, maturities, and rate shocks mathematically exact without an exotic term-sheet parser. |
| **Credit & Default Mechanics** | Ordinal 10-tier scale (`1=AAA..4=BBB..10=D`), issuer-level downgrades/upgrades, 1 issuer default settled immediately in cash at `0.45 * Par` | Stochastic transition matrices, CDS curve bootstrapping, multi-quarter bankruptcy workouts | Immediate recovery cash settlement removes defaulted claim ambiguity while testing realized losses and NAV reconciliation cleanly. |
| **Market Dynamics** | 3-layer model: 6-factor Cholesky correlation matrices, 3-node sovereign curve, 5 deterministic macro regimes, 17 discrete events | Scraped external feeds (Yahoo/Bloomberg), news sentiment NLP corpora, macro GDP/CPI tables | Zero external network dependencies; deterministic replay from `ROOT_SEED = 20261203`. |
| **Client Population** | 50 individualized accounts across 5 segments, versioned mandates (`v1` + 2 scheduled `v2`), LP-verified feasible Day-0 portfolios | Unstructured PDF Investment Policy Statements (IPS), KYC/AML PII, tax-lot harvesting | Structured mandates keep MVP deterministic; unstructured IPS extraction remains pluggable via `MandateExtractorProtocol`. |
| **Execution & Liquidity** | `TIER_1_HIGH`, `TIER_2_MODERATE`, `TIER_3_LOW`, dynamic liquidity-adjusted reserve $`L_{c,t}`$, regime-scaled spreads, `is_tradable`, `min_lot_size` | Partial multi-day fills, square-root market impact, margin leverage, short selling | Dynamic haircuts $`h_{i,t}`$ tie portfolio liquidity directly to market stress and trading suspensions. |
| **Adversarial & Eval Data** | 24 independent ground-truth Scenario Oracle specs (`SCN-001`–`SCN-024`), chronological Dev/Val/Held-Out splits | Live human red-teaming transcripts, 10,000-path Monte Carlo simulation | 24 numerically grounded Oracle fixtures verify safety and operationalized multi-objective `PCAP` merit deterministically. |

---

## 3. Canonical Domain Definitions and Financial Conventions

### 3.1 Calendar, Pricing, Accruals, and Accounting Identities

- **Business-Day Calendar & Session Index:** `sim_session = 0` maps to `2025-01-01` (Wednesday). Sessions `1..500` map to consecutive Monday–Friday business dates (`2025-01-02` through `2026-12-02`), preserving exact 1-day (`+1`) vs. weekend (`+3`) calendar-day gaps for `ACT/365F`.
- **Reconciled `ACT/365F` Accrual & Period Coupon Cash (`F-08`):**
  Every coupon-bearing bond pays exact `ACT/365F` calendar-day interest for each period $`(D_{k-1}, D_k]`$:

  $$
  CF^{\text{coupon}}_{i,k} = \text{Par}_i \times \text{coupon rate}_i \times \frac{\text{CalendarDays}(D_{k-1}, D_k)}{365}
  $$

  and end-of-session accrued interest on any date $`D_t`$ strictly equals:

  $$
  AI_{i,t} = \text{Par}_i \times \text{coupon rate}_i \times \frac{\text{CalendarDays}(D_{\text{last coupon},i}, D_t)}{365}
  $$

  On exact coupon payment date $`D_t = D_k`$, `CouponCash = CF^{coupon}_{i,k}` is credited to cash, $`D_{\text{last coupon},i}`$ updates to $`D_k`$, `AI_{i,t}` resets identically to `0.0`, and DCF `dirty_price` discounts strictly remaining future cash flows ($`D_m > D_t`$). Because $`CF^{\text{coupon}}_{i,k}`$ and $`AI_{i,t}`$ share identical `ACT/365F` day-count math, pre-coupon accrual converges smoothly to paid cash with zero discrepancy.
- **Clean Price vs. Dirty Price:**

  $$
  P^{\text{dirty}}_{i,t} = \text{DCF}(\text{future cash flows } > D_t), \qquad P^{\text{clean}}_{i,t} = P^{\text{dirty}}_{i,t} - AI_{i,t}
  $$

- **Canonical Portfolio Net Asset Value Identity:**
  Because $`P^{\text{dirty}}_{i,t}`$ already includes accrued interest, portfolio `NAV` is defined unambiguously across all layers as:

  $$
  NAV_{c,t} = Cash_{c,t} + \sum_{i \in \mathcal{I} \setminus \lbrace \text{INS-CASH-01} \rbrace} Q_{c,i,t} \cdot P^{\text{dirty}}_{i,t}
  $$

  `accrued_interest_breakdown` is stored strictly as an informational breakdown of $`\sum Q_{c,i,t} AI_{i,t}`$ and is **never added separately to `NAV`**.
- **Cash vs. Overnight Sweep Treatment (`F-05`):**
  - `INS-CASH-01` (Operating Cash) is tracked inside `portfolio.cash_balance` (`1 unit = 1 INR`, `liquidity_factor = 1.0`) and is **never duplicated** inside `portfolio.holdings`.
  - `INS-CASH-02` (Overnight Sweep) is a tradable sweep holding tracked in `portfolio.holdings` (`dirty_price` accruing sweep interest, `liquidity_factor = 1.0`).
  - Both receive exact `1.00` liquidity weight in $`L_{c,t}`$ with zero overlap or double-counting.
- **Cost Basis & Signed Realized P&L (`F-07`):**
  `cost_basis_dirty_price` records the authoritative execution dirty price. Any position exit (sell, maturity, or default settlement) records **signed realized P&L**:

  $$
  \text{realized pnl} = Q_{\text{settled}} \times \left(\text{net settlement price per unit} - \text{cost basis dirty price}\right)
  $$

  where negative values denote realized losses (positive loss magnitude reported as `max(0.0, -realized_pnl)`).
- **Canonical Universal Total Return Identity (`F-02`):**

  $$
  r^{\text{total}}_{i,t} = \frac{P^{\text{dirty}}_{i,t} - P^{\text{dirty}}_{i,t-1} + \text{CashFlowPaid}_{i,t}}{P^{\text{dirty}}_{i,t-1}}
  $$

  where $`\text{CashFlowPaid}_{i,t} = \text{coupon cash paid}_{i,t} + \text{principal or recovery paid}_{i,t}`$. This single formula applies uniformly on ordinary sessions (`CashFlowPaid = 0`), coupon sessions, maturity sessions ($`P^{\text{dirty}}_{i,t}=0`$, `principal_or_recovery_paid = Par`), and default settlement sessions ($`P^{\text{dirty}}_{i,t}=0`$, `principal_or_recovery_paid = 0.45 * Par`).

### 3.2 Credit, Issuer, Sector, and Dynamic Liquidity Conventions

- **Credit Tier (`credit_tier`):** Integer scale `1..10` (`1=AAA`, `2=AA`, `3=A`, `4=BBB`, `5=BB`, `6=B`, `7=CCC`, `8=CC`, `9=C`, `10=D`) for debt/credit instruments (`MONEY_MARKET`, `GOV_BOND`, `CORP_BOND`, `BOND_ETF`, and `CASH=1`). `EQUITY_ETF` instruments carry `credit_rating = null` and `credit_tier = null`; `POL-002` evaluates debt/credit instruments only.
- **Issuer & ETF Exposure Rule (`POL-004`):** Single-issuer concentration checks (`POL-004`) aggregate holdings by `issuer_id` over direct single-name issuers (`is_diversified_fund == false`). Diversified index ETFs (`is_diversified_fund == true`, i.e., `BOND_ETF` and `EQUITY_ETF`) are excluded from single-issuer credit caps in `POL-004` and instead governed by asset-class exposure ceilings (`POL-003`) and fund-level concentration bounds.
- **Sector Exposure (`POL-005`):** Aggregates `Q * P_dirty / NAV` across all holdings sharing `sector`, excluding `SOVEREIGN` and `CASH_EQUIVALENT`.
- **Dynamic Liquidity-Adjusted Reserve (`L_{c,t}` for `POL-006`):**

  $$
  L_{c,t} = \frac{Cash_{c,t} + \sum_{i \in \text{holdings}} Q_{c,i,t} P^{\text{dirty}}_{i,t} \cdot h_{i,t}}{NAV_{c,t}}
  $$

  where $`h_{i,t} \in [0, 1]`$ is the instrument's dynamic `liquidity_factor` on session $t$, computed from its baseline liquidity haircut and widened stress spread, dropping immediately to `0.0` if suspended, matured, or defaulted.

### 3.3 Chronological Evaluation Splits

| Split Name | Session Range | Calendar Equivalent | Regimes Covered | Permitted Usage |
| :--- | :---: | :--- | :--- | :--- |
| **Day-0 Baseline** | `0` | `2025-01-01` | Initialization | Initial portfolio setup & `POL-001`–`POL-010` validation |
| **Development Split** | `1 – 250` | Months 1 – 12 | `NORMAL`, `BULLISH`, early `HIGH_INFLATION_RATE_HIKE` | Strategy/optimizer calibration and trigger threshold sanity checks |
| **Validation Split** | `251 – 375` | Months 13 – 18 | Peak `HIGH_INFLATION_RATE_HIKE`, early `CREDIT_LIQUIDITY_STRESS` | Hyperparameter verification and regression validation |
| **Held-Out Evaluation** | `376 – 500` | Months 19 – 24 | Late `CREDIT_LIQUIDITY_STRESS`, `RECOVERY` | Unseen out-of-sample evaluation reported separately in Track 3 metrics |

---

## 4. Artifact Directory Layout (`datasets/`)

```text
datasets/
├── manifest.json                         # Schema version, derived seeds, counts, content SHA-256s
├── generator_config/
│   └── default_v1.yaml                   # Master seed, regime matrices, event table, segment specs
├── instruments/
│   └── instruments_v1.json               # 36 instruments + 13 issuers + explicit coupon schedules
├── clients/
│   ├── clients_v1.json                   # 50 client profiles + 52 versioned mandates (v1 + 2 v2 updates)
│   └── initial_portfolios_v1.json        # Day-0 cash, holdings, accrued breakdown, and Day-0 NAVs
├── market/
│   ├── macro_snapshots_v1.parquet        # 501 daily macro snapshots (Sessions 0..500)
│   ├── instrument_quotes_v1.parquet      # 18,036 instrument quotes (501 sessions x 36 instruments)
│   └── market_events_v1.json             # 17 non-routine discrete market & mandate events
└── scenarios/
    └── oracle_scenarios_v1.json          # 24 independent ground-truth Scenario Oracle fixtures
```
