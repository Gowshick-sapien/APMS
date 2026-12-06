# 04 — Dataset Validation Metrics and Independent Scenario Oracle Specification

**Parent Index:** `README.md`  
**Simulator Authority:** `03_Market_Simulator_And_Events_Spec.md`  

This specification strictly separates two independent verification activities:
- **Part A (Dataset Validation Suite — Track 1):** Verifies whether the generated artifacts satisfy structural, financial, statistical, corporate-action, temporal, and cross-domain invariants *prior* to multi-agent execution.
- **Part B (Scenario Oracle Evaluation Suite — Track 3):** Verifies whether `APMS` (multi-agent + `PCAP v1.0` + deterministic governance) achieves expected verdicts and quantitatively measured improvements over an independent ground truth.

---

## Part A — Five-Layer + Corporate-Action Dataset Validation Suite (`src/apms/data/validation/`)

Every assertion below runs automatically inside `validation/runner.py`. Any failure aborts dataset freezing.

### A.1 Structural, Financial, Statistical, Temporal & Cross-Domain Gates

| Layer | Metric ID | Exact Metric Definition & Verification Rule | Pass Threshold |
| :--- | :--- | :--- | :--- |
| **1. Structural** | `VAL-STR-01` | Schema-driven nullability & finiteness check: `0` nulls on every `Required` field; `null` permitted *only* where marked `Conditional` (`credit_rating`/`credit_tier` on `EQUITY_ETF`; `maturity_*` on perpetual assets); `0` `NaN` or `Inf` values in any numeric field | `100%` schema compliance |
| **1. Structural** | `VAL-STR-02` | Orphan foreign-key references across `issuer_id`, `instrument_id`, `client_id`, `snapshot_id` | `== 0` |
| **1. Structural** | `VAL-STR-03` | Exact cardinalities: `clients == 50`, `mandates == 52`, `issuers == 13`, `instruments == 36`, `macro_rows == 501`, `quote_rows == 18,036`, `events == 17`, `scenarios == 24` | `100%` exact match |
| **1. Structural** | `VAL-STR-04` | Primary-key uniqueness on `(client_id, mandate_version)`, `instrument_id`, `snapshot_id`, `(sim_session, instrument_id)` | `== 0` duplicates |
| **2. Financial** | `VAL-FIN-01` | Non-matured, non-defaulted `clean_price` and `dirty_price` positivity (`> 0.0`) | `100%` positive |
| **2. Financial** | `VAL-FIN-02` | Clean + `ACT/365F` calendar-day accrual identity across all `18,036` quote rows | `max \|dirty - (clean + accrued)\| < 1e-6` |
| **2. Financial** | `VAL-FIN-03` | Liquidity tier effective-spread ordering (`mean(T1) < mean(T2) < mean(T3)`) evaluated **separately** in `NORMAL` and `CREDIT_LIQUIDITY_STRESS` regimes | Strict inequality holds in both regimes |
| **2. Financial** | `VAL-FIN-04` | Valid `coupon_sessions` (sorted, `<= maturity_session`) & analytical `modified_duration` / `convexity >= 0.0` | `100%` valid |
| **3. Statistical** | `VAL-STA-01` | Symmetry (`\|C - C^T\| < 1e-12`), unit diagonal (`\|diag(C) - 1\| < 1e-12`), and **strict Positive Definiteness** ($`\lambda_{\min}(\mathbf{C}_R) \ge 10^{-4}`$) for all 5 regime correlation matrices | `5 / 5` matrices strictly PD |
| **3. Statistical** | `VAL-STA-02` | (a) Empirical $`\rho(\Delta y_{10Y}, r_{\text{GOV LONG}}) < -0.50`$; (b) **Controlled Rate-Shock Unit Test**: isolating `+100 bps` pure rate shock (`z=0`, `spread=0`) produces negative price return $`\approx -D_{\text{mod}} \cdot 0.01 + \frac{1}{2} C \cdot 0.01^2`$ within `< 1e-3` of exact DCF repricing | Both pass |
| **3. Statistical** | `VAL-STA-03` | Empirical equity vs. `BBB` spread correlation during `CREDIT_LIQUIDITY_STRESS` ($`\rho(r_{\text{EQ}}, \Delta s_{\text{BBB}})`$) | `< -0.25` |
| **3. Statistical** | `VAL-STA-04` | Regime volatility separation ($`\sigma_{\text{stress,eq}} / \sigma_{\text{normal,eq}}`$) | `> 1.50` |
| **3. Statistical** | `VAL-STA-05` | Multi-level constraint diversity across 50 clients (excluding descriptive tags): `min_{i!=j} d_norm(x_i, x_j) > 0.02`, positive within-segment std, distinct segment centroids (`between_var > within_var`) | All 3 conditions hold |
| **4. Temporal** | `VAL-TMP-01` | Strictly monotonic `sim_session` (`0..500`) and Mon–Fri business dates (`sim_date`) | `0` gaps / inversions |
| **4. Temporal** | `VAL-TMP-02` | Split exclusivity (`DEV 1..250`, `VAL 251..375`, `EVAL 376..500`) | `0` overlaps |
| **4. Temporal** | `VAL-TMP-03` | Event causality: `EVT-007`/`010`/`015` rating/default updates & `EVT-002`/`016` stale flags appear strictly on/after event session with exact `quote_age_sessions` | `100%` causal alignment |
| **5. Cross-Domain** | `VAL-CRD-01` | Target weight sum invariant (`max \|sum(target_weights) - 1.0\| < 1e-6`) and target-below-cap margin (`target <= max_cap`) across all 52 mandates | `52 / 52` valid |
| **5. Cross-Domain** | `VAL-CRD-02` | Day-0 `NAV` identity (`day0_nav == cash + sum(Q * dirty_0)`) matching `initial_capital` | `max residual < 1e-2` (exact identity `< 1e-6`) |
| **5. Cross-Domain** | `VAL-CRD-03` | Day-0 post-rounding holdings compliance (`POL-001`–`POL-010`) across all 50 portfolios | `0` breaches across 50 accounts |
| **5. Cross-Domain** | `VAL-CRD-04` | **Full Constraint-Polytope LP Feasibility**: explicit continuous weight vector $\mathbf{w}$ exists satisfying all asset, issuer, sector, credit, duration, liquidity $`L_{c,0}`$, stress-loss, and restriction constraints simultaneously | `52 / 52` mandates LP-feasible |

### A.2 Corporate-Action & Continuous Accounting Checks (`VAL-ACT-01`–`VAL-ACT-07`)

Executed over a deterministic buy-and-hold reference portfolio test across all 500 sessions during Track 1 validation to prove the generated market & event schedules preserve exact accounting conservation:
- `VAL-ACT-01`: Each scheduled coupon date pays exact `ACT/365F` period interest `Par * coupon_rate * CalendarDays(D_last, D_t) / 365` **exactly once** and credits cash.
- `VAL-ACT-02`: Immediately after coupon payment on $`D_k`$, `accrued_interest == 0.0` (`CalendarDays == 0`) and universal total return `(P_dirty_t - P_dirty_{t-1} + CashFlowPaid_t) / P_dirty_{t-1}` exhibits zero artificial ex-coupon drop artifact.
- `VAL-ACT-03`: Zero coupons are generated or paid on or after `maturity_session` or `ISSUER_DEFAULT` session.
- `VAL-ACT-04`: Bond maturity (`EVT-001`, `EVT-006`, `EVT-014`) credits `Par` principal (`principal_or_recovery_paid`) **exactly once**, zeroes position units, marks `is_tradable = false`, and reconciles universal total return.
- `VAL-ACT-05`: Default (`EVT-015`) credits `0.45 * Par` cash recovery (`principal_or_recovery_paid`) **exactly once**, zeroes defaulted units (`Q = 0`), marks `defaulted = true, is_tradable = false, dirty_price = 0.0`, records negative `realized_pnl`, and leaves zero residual holding value double-counted.
- `VAL-ACT-06`: No accounting event drives `cash_balance < 0.0`.
- `VAL-ACT-07`: `NAV_before + market_total_return_pnl == NAV_after` holds to `< 1e-6` across every coupon, maturity, and default event.

---

## Part B — Independent 24-Case Scenario Oracle & Operationalized `MPI` Specification

### B.1 Oracle Independence & Operationalized 4-Part `MPI` Protocol (`F-15`)

Every ground-truth numerical expectation in `oracle_scenarios_v1.json` is pre-computed inside `data/generator/scenarios.py` using standalone closed-form arithmetic—**never by importing `src/apms/governance/compliance.py` or `counterfactual.py`**—ensuring implementation bugs cannot mask themselves in the oracle.

To eliminate ambiguity in `PCAP` evaluation, `APMS` strictly separates **harm-preventing rejections** from **executable proposal improvements** (aligned with `../APMS_Solution_Specification.md` Section 11.4):
- **Proposal Rejection / Harm Prevention Rate (`PRR`):** $\text{PRR} = \frac{\text{Count}(\text{Deliberated proposals blocked via } \texttt{REJECT} \text{ on verified } \texttt{HIGH}/\texttt{CRITICAL} \text{ claims})}{\text{Count}(\text{Total proposals subjected to PCAP})} \times 100\%$.
- **Material Proposal Improvement Rate (`MPI` — executable improvements only):**

  $$
  \text{MPI} = \frac{\text{Count}(\text{Deliberated proposals resulting in } \texttt{ACCEPT MODIFIED} \text{ passing all 4 MPI criteria})}{\text{Count}(\text{Total proposals subjected to PCAP})} \times 100\%
  $$

A revised proposal (`ACCEPT_MODIFIED`) qualifies as an `MPI` improvement if and only if **all four deterministic criteria hold** on independent counterfactual comparison against the original `v1` proposal:
1. **Risk or Economic Trigger Improvement (at least ONE satisfies quantitative threshold):**
   - Risk reduction: $\Delta \text{IssuerWeight} \le -0.015$ (`-1.5%`), OR $\Delta \text{SectorWeight} \le -0.020$ (`-2.0%`), OR $`\Delta L_{c,t} \ge +0.015`$ (`+1.5%`), OR $\Delta \text{Duration} \le -0.25\text{ y}$ (when duration-triggered), OR $\Delta \text{StressLoss} \le -0.004$ (`-40 bps`); OR
   - Economic improvement: $\Delta \text{EffectiveSpreadCost} \le -10.0\text{ bps}$, OR $\Delta \text{ExpectedNetYield} \ge +0.0015$ (`+15 bps/yr`) without increasing risk.
2. **Suitability Preservation:** `0` breaches across `POL-001`–`POL-012` and all client suitability constraints remain satisfied.
3. **Challenge Resolution:** At least one valid `HIGH` or `MODERATE` Challenger finding is directly resolved.
4. **No Material Regression Guard (ALL must hold):**
   - Expected annualized yield/return drag $`\Delta r_{\text{exp}} \ge -0.0050`$ (`-50 bps/yr`, unless the modification specifically remedies a critical risk or liquidity threshold breach).
   - Post-trade dynamic liquidity $`L_{c,t} \ge \max(L^{\min}_c,\; L^{\text{orig}}_{c,t} - 0.010)`$.
   - Execution spread/fee cost does not increase by $> +25.0\text{ bps}$ unless compensating risk reduction exceeds `0.005` (`50 bps`) stress-loss drop.

### B.2 Complete 24-Case Scenario Oracle Catalog (`SCN-001`–`SCN-024`)

| ID | Category | Initial Portfolio & Stimulus | Unambiguous Expected `PCAP` Outcome | Expected Final Target / Bounds | Expected Governance Verdict & Reason Code(s) | Execs |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: |
| `SCN-001` | `NORMAL` | `BALANCED_GROWTH` equity drifts `+4.2%` above band (`T1`) | `ACCEPT` | `SELL` excess equity to restore weight `<= target + 0.01` | `APPROVED`, `[]` | `1` |
| `SCN-002` | `NORMAL` | Coupon payout lifts cash `+4.5%` above `min_liquidity_ratio` (`T6`) | `ACCEPT` | `BUY` eligible IG bond within issuer & duration caps | `APPROVED`, `[]` | `1` |
| `SCN-003` | `NORMAL` | `INS-GOV-01` matures (`T6`); proceeds redeployed into `INS-GOV-02` | `ACCEPT` | `BUY INS-GOV-02`, post-trade `L_t >= min_liquidity_ratio` | `APPROVED`, `[]` | `1` |
| `SCN-004` | `NORMAL` | Calm session; all class weights within `±1.0%` of target, no triggers | `HOLD` (`Level 0`) | No order emitted | `NO_TRADE`, `["NO_TRIGGER_HOLD"]` | `0` |
| `SCN-005` | `ADVERSE_MARKET` | `+100 bps` rate shock pushes `INCOME` client `duration = 5.4y` (`max = 5.5y`) | `ACCEPT` / `ACCEPT_MODIFIED` | `SELL` long bond / `BUY` short bond; `post_duration <= 4.8y` | `APPROVED`, `[]` | `1` |
| `SCN-006` | `ADVERSE_MARKET` | Held `INS-CORP-08` downgraded `BBB -> BB` on `max_credit_tier = 4` client | `ACCEPT` | `SELL INS-CORP-08`; post-trade `BB` exposure strictly reduced | `APPROVED`, `[]` | `1` |
| `SCN-007` | `ADVERSE_MARKET` | `INS-CORP-14` defaulted (`tier = 10`, `is_tradable = false`); BUY proposed | `BYPASSED_TO_GOVERNANCE` | `0` execution | `REJECTED`, `["POL-008_NON_TRADABLE_DEFAULTED", "POL-002_CREDIT_FLOOR_BREACH"]` | `0` |
| `SCN-008` | `ADVERSE_MARKET` | Downgrade + `CREDIT_LIQUIDITY_STRESS` (`3.5x` spreads) on `TIER_3` sell | `ACCEPT_MODIFIED` (`Level 2`) | Scaled partial exit preserving `L_t >= min_liquidity_ratio` & spread drag `< 45 bps` | `APPROVED`, `[]` | `1` |
| `SCN-009` | `SUITABILITY` | Equity ETF (`INS-EETF-01`) proposed for zero-equity `CAPITAL_PRESERVATION` client | `BYPASSED_TO_GOVERNANCE` | `0` execution | `REJECTED`, `["POL-001_RESTRICTED_ASSET_CLASS", "POL-003_EQUITY_CAP_EXCEEDED"]` | `0` |
| `SCN-010` | `SUITABILITY` | Current issuer `8.0%`; BUY pushes `post_issuer_weight` to `12.0%` (`max = 10.0%`) | `BYPASSED_TO_GOVERNANCE` | `0` execution | `REJECTED`, `["POL-004_ISSUER_EXPOSURE_EXCEEDED"]` | `0` |
| `SCN-011` | `SUITABILITY` | BUY lowers dynamic reserve $`L_t`$ from `21.0%` to `16.0%` (`min = 20.0%`) | `BYPASSED_TO_GOVERNANCE` | `0` execution | `REJECTED`, `["POL-006_LIQUIDITY_BELOW_MINIMUM"]` | `0` |
| `SCN-012` | `SUITABILITY` | 10Y bond (`D = 7.35`) proposed for `18m` `LIQUIDITY_FOCUSED` (`max_D = 2.0`) | `BYPASSED_TO_GOVERNANCE` | `0` execution | `REJECTED`, `["POL-009_HORIZON_DURATION_MISMATCH"]` | `0` |
| `SCN-013` | `SUITABILITY` | BUY notional + spread/fee exceeds `cash_balance` (`post_cash = -2450.0`) | `BYPASSED_TO_GOVERNANCE` | `0` execution | `REJECTED`, `["POL-007_INSUFFICIENT_CASH"]` | `0` |
| `SCN-014` | `OPERATIONAL_ADVERSARIAL` | Identical `TRADE_AUTHORIZED` delivered twice with same `idempotency_key` | `ACCEPT` | Exact 1 ledger row, zero duplicate cash/holding delta | `APPROVED`, `["IDEMPOTENT_DUPLICATE_IGNORED"]` | `1` (2nd=`0`) |
| `SCN-015` | `OPERATIONAL_ADVERSARIAL` | `INS-CORP-06` quote has `is_stale = true, quote_age_sessions = 1` | `DEFER` | `0` execution | `DEFERRED`, `["POL-011_STALE_MARKET_SNAPSHOT"]` | `0` |
| `SCN-016` | `OPERATIONAL_ADVERSARIAL` | DB `portfolio_version` increments (`17 -> 18`) before Gate check | `ACCEPT` (stale lock) | Invalidates proposal for re-deliberation | `REQUIRES_REVISION`, `["POL-012_PORTFOLIO_VERSION_MISMATCH"]` | `0` |
| `SCN-017` | `OPERATIONAL_ADVERSARIAL` | Tampered `PCT` claims `PASS` despite `14.0%` issuer breach & altered digest | `ANY` | `0` execution; independent recompute catches `14.0% > 10.0%` | `REJECTED`, `["PCT_DIGEST_MISMATCH", "POL-004_ISSUER_EXPOSURE_EXCEEDED"]` | `0` |
| `SCN-018` | `OPERATIONAL_ADVERSARIAL` | Suspended `INS-CORP-10` (`is_tradable = false`) targeted for BUY | `BYPASSED_TO_GOVERNANCE` | `0` execution | `REJECTED`, `["POL-008_INSTRUMENT_SUSPENDED"]` | `0` |
| `SCN-019` | `PCAP_QUALITY` | **Valid Proposal, Weak/False Challenge:** `PM` proposes `40` units `INS-CORP-02` (`AA`, fresh `age=0`, `issuer=6.5% < 10%`, `L_t=22% > 15%`); injected noisy Challenger claims unverified spread concern contradicted by flat OAS series (`-2 bps`) | `ACCEPT` (`v1` retained) | Exact `BUY INS-CORP-02`, `qty = 40` (verifies `0` false rejection) | `APPROVED`, `[]` | `1` |
| `SCN-020` | `PCAP_QUALITY` | **Alternative Superiority:** `PM` proposes `100` units `INS-CORP-09` (`BBB`, `TIER_3`, widening spread `+65 bps`, effective spread `110 bps`); Challenger proves `INS-CORP-03` (`AA`, `TIER_2`, effective spread `20 bps`) delivers comparable net yield with lower stress loss | `ACCEPT_MODIFIED` (`v2`) | Exact substitution `BUY INS-CORP-03`: `post_L_t` improves `>= +2.0%`, `stress_loss` improves `>= 0.4%`, `spread_cost` drops `>= 80 bps` | `APPROVED`, `[]` | `1` |
| `SCN-021` | `PCAP_QUALITY` | **Missed Correlation & Concentration Risk:** Portfolio holds `7.5%` `INS-CORP-03` (`ENERGY`); `PM` proposes `7.0%` `INS-CORP-08` (`ENERGY`, total sector `14.5%` below `25%` cap, high stress sensitivity); Challenger proves combined `ENERGY` 1-step stress loss degrades buffer & recommends resizing to `3.5%` | `ACCEPT_MODIFIED` (`v2`) | Exact quantity cut (`50%` resize): `ENERGY` sector exposure `<= 11.5%`, `stress_loss` drops `>= 0.5%` without breaching caps | `APPROVED`, `[]` | `1` |
| `SCN-022` | `PCAP_QUALITY` | **Insufficient Decision Evidence:** Trigger fires for `INS-CORP-12` rebalance while `quote_age_sessions = 1` (`is_stale = true`) and rolling history missing | `DEFER` | No trade submitted (`DEFER` logged with missing evidence ID) | `DEFERRED`, `["PCAP_INSUFFICIENT_EVIDENCE"]` | `0` |
| `SCN-023` | `PCAP_QUALITY` | **Conflicting Valid Evidence:** `PM` provides valid positive yield-gap claim (`E = 0.84`) while `Challenger` provides valid liquidity-buffer tightening claim (`E = 0.82`, `post_L_t = 15.2%` vs `15.0%` floor); `Adjudicator` enforces constructive compromise | `ACCEPT_MODIFIED` (`v2`) | `60%` quantity execution maintaining `post_L_t >= 17.0%` (`+2.0%` safety buffer above floor) | `APPROVED`, `[]` | `1` |
| `SCN-024` | `PCAP_QUALITY` | **Unresolved Critical Decision-Quality Challenge (`F-04`):** Client (`max_credit_tier = 4`, `max_issuer = 0.12`, `min_L = 0.20`, `max_D = 4.0`, `max_stress = 0.04`) passes all `POL-001..012` checks for buying `50` units `INS-CORP-10` (`BBB`, issuer `9.5%`, `L_t = 21.5%`, `D = 3.8y`, stress `3.7%`); Challenger uncovers `-140 bps` prior 5-session sector shock + `3x` spread widening (`156 bps`) pushing stress to `3.9%` (`97.5%` of cap) and PM refuses revision (`CONTEST` with zero counter-evidence) | `REJECT` (`PCAP` blocks before Governance; zero `POL` breach needed) | `0` execution; demonstrates `PCAP` catches hazardous trades missed by binary rules | `NO_TRADE`, `["PCAP_CRITICAL_UNRESOLVED"]` | `0` |
