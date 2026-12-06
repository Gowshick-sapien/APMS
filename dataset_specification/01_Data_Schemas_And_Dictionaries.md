# 01 — Data Schemas and Field Dictionaries

**Parent Index:** `README.md`  
**Scope Authority:** `00_Dataset_Scope_And_Definitions.md`  

This document defines every field, type, unit, valid domain, nullability status (`Required`, `Conditional`, `Optional`), and primary/foreign key across all 8 dataset domains.

---

## 1. Artifact 1: Generator Configuration (`datasets/generator_config/default_v1.yaml`)

| Field | Type | Default / Constraint | Description |
| :--- | :--- | :--- | :--- |
| `data_schema_version` | `str` | `"1.0.0"` | Semantic version of the dataset contract. |
| `root_seed` | `int` | `20261203` | Master deterministic root seed. |
| `derived_sub_seeds` | `dict[str, int]` | Derived via `int(sha256(f"{root_seed}:{domain}").hexdigest()[:16], 16)` | Isolated seeds for `INSTRUMENT`, `CLIENT`, `PORTFOLIO`, `MARKET_FACTOR`, `IDIOSYNCRATIC`, `EVENT`, `SCENARIO` so altering one module never shifts another's RNG stream. |
| `base_currency` | `str` | `"INR"` | Base settlement currency across all portfolios. |
| `start_date` | `str` | `"2025-01-01"` | Business calendar date mapped to `sim_session = 0`. |
| `num_clients` | `int` | `50` | Exact number of client accounts generated. |
| `num_instruments` | `int` | `36` | Exact number of instruments generated. |
| `num_sessions` | `int` | `500` | Number of trading sessions (`1..500`, plus `0` Day-0 baseline = `501` snapshots). |
| `splits` | `object` | `{dev: [1, 250], val: [251, 375], eval: [376, 500]}` | Non-overlapping chronological windows. |
| `regimes` | `list[object]` | 5 contiguous blocks covering `1..500` with exact $6 \times 6$ $`\mathbf{C}_R`$ matrices & params | Complete numerical market regime specifications. |
| `discrete_events` | `list[object]` | 17 explicit non-coupon event descriptors | Pre-registered event schedule (`EVT-001`–`EVT-017`; periodic coupons are schedule-driven from `instruments.coupon_sessions`). |

---

## 2. Artifact 2: Instrument Master (`datasets/instruments/instruments_v1.json`)

Top-level JSON structure: `{ "schema_version": "1.0.0", "issuers": [...], "instruments": [...] }`.

### 2.1 `issuers` Record (13 Rows)

| Field | Type | Constraints | Nullability | Description |
| :--- | :--- | :--- | :---: | :--- |
| `issuer_id` | `str` (PK) | Pattern `ISS-[A-Z0-9-]+` | Required | Unique issuer ID (e.g., `ISS-FIN-B`). |
| `issuer_name` | `str` | Non-empty | Required | Descriptive issuer label. |
| `sector` | `enum` | `SOVEREIGN`, `CASH_EQUIVALENT`, `FINANCE`, `ENERGY`, `TECH`, `INFRASTRUCTURE`, `HEALTHCARE`, `DIVERSIFIED_ETF` | Required | Sector classification for `POL-005` & sector shock events. |
| `is_sovereign` | `bool` | `true` / `false` | Required | True only for central/state government sovereign issuers. |
| `is_diversified_fund` | `bool` | `true` / `false` | Required | True only for `ISS-ETF-FI` and `ISS-ETF-EQ` (exempt from single-name credit issuer aggregation in `POL-004`). |

### 2.2 `instruments` Record (36 Rows)

| Field | Type | Unit / Range | Nullability | Description |
| :--- | :--- | :--- | :---: | :--- |
| `instrument_id` | `str` (PK) | Pattern `INS-[A-Z]+-[0-9]{2}` | Required | Unique instrument ID (e.g., `INS-CORP-08`). |
| `name` | `str` | Non-empty | Required | Human-readable instrument name. |
| `asset_class` | `enum` | `CASH`, `MONEY_MARKET`, `GOV_BOND`, `CORP_BOND`, `BOND_ETF`, `EQUITY_ETF` | Required | Asset class category for `POL-001` & `POL-003`. |
| `issuer_id` | `str` (FK) | Must exist in `issuers` | Required | Direct issuer reference. |
| `sector` | `str` | Must match `issuer.sector` | Required | Denormalized sector tag. |
| `is_diversified_fund` | `bool` | Must match `issuer.is_diversified_fund` | Required | Exempts diversified ETFs from single-issuer credit aggregation (`POL-004`). |
| `currency` | `str` | `"INR"` | Required | Base currency. |
| `par_value` | `float` | `1000.0` (bonds/MM), `100.0` (ETFs), `1.0` (Cash) | Required | Face value per unit. |
| `initial_clean_price` | `float` | `> 0.0` | Required | Session-0 clean price (derived from DCF curve for bonds). |
| `initial_credit_rating` | `enum` | `AAA`, `AA`, `A`, `BBB`, `BB`, `B`, `CCC`, `CC`, `C`, `D` | Conditional (`null` iff `EQUITY_ETF`) | Session-0 credit rating (`null` for `EQUITY_ETF`). |
| `initial_credit_tier` | `int` | `1..10` (`1=AAA..4=BBB..10=D`) | Conditional (`null` iff `EQUITY_ETF`) | Ordinal credit rank (`POL-002` checks debt instruments only). |
| `issue_session` | `int` | `<= 0` | Required | Origination session (`<= 0`). |
| `maturity_session` | `int` | `> 0` | Conditional (`null` iff `CASH`, `BOND_ETF`, `EQUITY_ETF`) | Exact session when bond or MM instrument matures. |
| `initial_maturity_months` | `float` | `> 0.0` | Conditional (`null` iff `CASH`, `BOND_ETF`, `EQUITY_ETF`) | Months to maturity at Session 0 (used by `POL-009` horizon compatibility). |
| `coupon_rate` | `float` | `0.0 .. 0.20` (annual decimal) | Required | Annual fixed coupon rate (`0.0` for Cash, MM, ETFs). |
| `coupon_frequency` | `int` | `0`, `2`, `4` (`0=none`, `2=semiannual`, `4=quarterly`) | Required | Annual coupon payment cadence. |
| `coupon_sessions` | `list[int]` | Sorted ints in `1..min(500, maturity_session)` | Required | Exact sessions inside `[1, 500]` when coupons pay (empty `[]` if `coupon_frequency == 0`). |
| `modified_duration` | `float` | `>= 0.0` (years) | Required | Session-0 analytical modified duration (`0.0` for Cash/Equity ETF; target duration for Bond ETF). |
| `convexity` | `float` | `>= 0.0` | Required | Session-0 analytical convexity (`0.0` for Cash/Equity ETF). |
| `liquidity_tier` | `enum` | `TIER_1_HIGH`, `TIER_2_MODERATE`, `TIER_3_LOW` | Required | Baseline liquidity tier. |
| `base_liquidity_haircut` | `float` | `0.0 .. 1.0` | Required | Baseline liquidity reserve multiplier $`h^{\text{base}}_i`$ (`1.00` Cash, `0.98` MM, `0.95`/`0.85` Gov, `0.80` Bond ETF, `0.75` Equity ETF, `0.55` Corp T2, `0.25` Corp T3). |
| `base_spread_bps` | `float` | `>= 0.0` | Required | Normal-regime round-trip bid-ask spread in basis points. |
| `transaction_fee_bps` | `float` | `>= 0.0` (`0` Cash, `2` Gov/MM, `5` ETF, `8` Corp) | Required | Explicit brokerage/clearing fee in bps. |
| `equity_beta` | `float` | `0.0` (non-equity), `0.75 .. 1.20` (`EQUITY_ETF`) | Required | Market factor beta for equity ETF return equation. |
| `min_lot_size` | `float` | `> 0.0` (`1.0` or `5.0`) | Required | Minimum valid trade quantity and lot step (`POL-008`). |
| `initial_is_tradable` | `bool` | `true` | Required | Session-0 tradability state. |

---

## 3. Artifact 3: Clients & Versioned Mandates (`datasets/clients/clients_v1.json`)

### 3.1 `clients` Identity Record (50 Rows)

| Field | Type | Constraints | Nullability | Description |
| :--- | :--- | :--- | :---: | :--- |
| `client_id` | `str` (PK) | `CLT-001` .. `CLT-050` | Required | Unique immutable client ID. |
| `client_label` | `str` | Non-empty synthetic label | Required | Non-PII synthetic account name. |
| `segment` | `enum` | `CAPITAL_PRESERVATION`, `INCOME_GENERATION`, `BALANCED_GROWTH`, `LONG_TERM_GROWTH`, `LIQUIDITY_FOCUSED` | Required | Behavioral segment. |
| `initial_capital` | `float` | `1_000_000.0 .. 50_000_000.0` (`INR`) | Required | Exact Day-0 portfolio `NAV`. |
| `edge_profile_tags` | `list[str]` | List of strings (may be `[]`) | Required | Audit slicing metadata (never read by agents or compliance logic). |

### 3.2 `mandates` Versioned Record (52 Rows: `50` `v1` + `2` `v2`, `PK: (client_id, mandate_version)`)

| Field | Type | Constraints / Range | Nullability | Description |
| :--- | :--- | :--- | :---: | :--- |
| `client_id` | `str` (FK) | `CLT-001`..`CLT-050` | Required | Client reference. |
| `mandate_version` | `int` | `>= 1` | Required | Monotonic version (`1` at Session 0; `2` on mid-run update). |
| `effective_from_session` | `int` | `0` for `v1`; `1..500` for updates | Required | Activation session (`0`, `180`, `300`). |
| `risk_profile` | `enum` | `CONSERVATIVE`, `MODERATE`, `AGGRESSIVE` | Required | Suitability tier (`POL-010`). |
| `primary_objective` | `enum` | `PRESERVATION`, `INCOME`, `BALANCED`, `GROWTH`, `LIQUIDITY` | Required | Optimization priority. |
| `investment_horizon_months` | `int` | `6 .. 120` | Required | Initial investment horizon in months (`POL-009`). |
| `target_weights` | `dict[str, float]` | Keys = 6 classes; `>= 0.0`; `abs(sum - 1.0) < 1e-6` | Required | Strategic asset-class target weights. |
| `drift_tolerance` | `float` | `0.02 .. 0.10` | Required | Rebalancing band triggering `T1`. |
| `max_equity_exposure` | `float` | `0.00 .. 0.70`; strictly `>= target_weights["EQUITY_ETF"]` | Required | Hard equity ceiling (`POL-003`). |
| `max_credit_exposure` | `float` | `0.00 .. 0.80`; strictly `>= target_weights["CORP_BOND"]` | Required | Hard corporate credit ceiling (`POL-003`). |
| `max_issuer_exposure` | `float` | `0.06 .. 0.25` | Required | Hard single-issuer ceiling on non-diversified issuers (`POL-004`). |
| `max_sector_exposure` | `float` | `0.15 .. 0.45` | Required | Hard single-sector ceiling (`POL-005`). |
| `min_liquidity_ratio` | `float` | `0.05 .. 0.60` | Required | Minimum dynamic Liquidity-Adjusted Reserve $`L_{c,t}`$ (`POL-006`). |
| `max_credit_tier` | `int` | `2..5` (`2=AA`, `3=A`, `4=BBB`, `5=BB`) | Required | Maximum permissible credit tier for debt BUY (`POL-002`). |
| `max_duration` | `float` | `1.0 .. 10.0` (years) | Required | Hard post-trade duration cap (`POL-009`). |
| `max_drawdown_tolerance` | `float` | `0.05 .. 0.35` | Required | Maximum historical peak-to-trough portfolio drawdown tolerance (triggers Level 2 risk review). |
| `max_stress_loss_tolerance` | `float` | `0.02 .. 0.20` | Required | Hard post-trade ceiling on counterfactual `+100 bps` rate / `+150 bps` spread 1-step stress loss (`POL-010`). |
| `risk_aversion_lambda` | `float` | `0.5 .. 12.0` | Required | `CVXPY` variance penalty weight $`\lambda_c`$. |
| `rebalance_cadence_sessions` | `int` | `20` | Required | Periodic review cadence (`T7`). |
| `restricted_instruments` | `list[str]` | Valid `instrument_id`s | Required | Instrument blacklist (`POL-001`). |
| `restricted_classes` | `list[str]` | Valid `asset_class`es | Required | Prohibited asset classes (`POL-001`). |
| `restricted_sectors` | `list[str]` | Valid `sector`s | Required | Prohibited sectors (`POL-001`). |

---

## 4. Artifact 4: Day-0 Initial Portfolios (`datasets/clients/initial_portfolios_v1.json`)

| Field | Type | Constraints | Nullability | Description |
| :--- | :--- | :--- | :---: | :--- |
| `client_id` | `str` (PK, FK) | `CLT-001`..`CLT-050` | Required | Client ID at `sim_session = 0`. |
| `portfolio_version` | `int` | `1` | Required | Initial optimistic lock version. |
| `sim_session` | `int` | `0` | Required | Initialization session. |
| `cash_balance` | `float` | `>= 0.0` | Required | Operating `INS-CASH-01` currency balance (`INS-CASH-01` is excluded from `holdings` to avoid double-counting). |
| `accrued_interest_breakdown` | `float` | `>= 0.0` | Required | Informational sum of Day-0 accrued bond coupon interest (already embedded inside dirty prices; never added again to `NAV`). |
| `holdings` | `list[object]` | `[{instrument_id, quantity > 0, cost_basis_dirty_price > 0}]` | Required | Lot-rounded non-operating-cash holdings (may include `INS-CASH-02` overnight sweep; `cost_basis_dirty_price` uses Day-0 dirty price). |
| `day0_nav` | `float` | `abs(day0_nav - initial_capital) < 1e-2` | Required | Verified `cash_balance + sum(quantity * dirty_price_0)`. |
| `day0_liquidity_ratio` | `float` | `>= mandate.min_liquidity_ratio` | Required | Verified Day-0 dynamic reserve $`L_{c,0}`$. |
| `day0_compliance_status` | `str` | `"PASS"` | Required | Verified compliant against `POL-001`–`POL-010`. |

---

## 5. Artifact 5: Market Time Series (`datasets/market/*.parquet`)

### 5.1 Daily Macro Snapshots (`macro_snapshots_v1.parquet`, `501` rows: `sim_session = 0..500`)

| Field | Type | Unit / Range | Nullability | Description |
| :--- | :--- | :--- | :---: | :--- |
| `snapshot_id` | `str` (PK) | `MKT-000` .. `MKT-500` | Required | Unique immutable snapshot ID. |
| `sim_session` | `int` | `0 .. 500` | Required | Strictly increasing session index. |
| `sim_date` | `str` | ISO `YYYY-MM-DD` (Mon–Fri) | Required | Business calendar date mapped from `2025-01-01`. |
| `regime` | `enum` | `NORMAL`, `BULLISH`, `HIGH_INFLATION_RATE_HIKE`, `CREDIT_LIQUIDITY_STRESS`, `RECOVERY` | Required | Active macro regime. |
| `split_tag` | `enum` | `BASELINE`, `DEV`, `VAL`, `EVAL` | Required | Evaluation split (`0`, `1..250`, `251..375`, `376..500`). |
| `policy_rate_pct` | `float` | `> 0.0` (decimal e.g. `0.0625` or stored as annual % `6.25` — **canonical storage unit: annual decimal `0.0625`**) | Required | Sovereign overnight/policy yield node ($\tau = 0\text{ y}$). |
| `yield_2y_pct` | `float` | `> 0.0` (annual decimal) | Required | 2-year sovereign curve node ($\tau = 2.0\text{ y}$). |
| `yield_10y_pct` | `float` | `> 0.0` (annual decimal) | Required | 10-year sovereign curve node ($\tau = 10.0\text{ y}$). |
| `credit_spread_bbb_bps` | `float` | `>= 0.0` (bps) | Required | Benchmark `BBB` corporate spread over sovereign curve. |
| `equity_index_level` | `float` | `> 0.0` (`1000.0` at `0`) | Required | Market equity index tracker. |
| `market_stress_index` | `float` | `0.0 .. 1.0` | Required | Deterministic composite stress metric (`03_Market_Simulator_And_Events_Spec.md`). |

### 5.2 Daily Instrument Quotes (`instrument_quotes_v1.parquet`, `501 x 36 = 18,036` rows)

| Field | Type | Unit / Range | Nullability | Description |
| :--- | :--- | :--- | :---: | :--- |
| `snapshot_id` | `str` (FK) | `MKT-000` .. `MKT-500` | Required | Parent daily snapshot ID. |
| `sim_session` | `int` | `0 .. 500` | Required | Session index (`PK: (sim_session, instrument_id)`). |
| `instrument_id` | `str` (FK) | 36 instruments | Required | Instrument identifier. |
| `clean_price` | `float` | `>= 0.0` (`0.0` post-maturity and post-default cash settlement) | Required | Clean closing price. |
| `accrued_interest` | `float` | `>= 0.0` | Required | Exact `ACT/365F` calendar-day accrued interest per unit (`0.0` on ex-coupon day, post-maturity, post-default, or non-coupon asset). |
| `dirty_price` | `float` | `clean_price + accrued_interest` | Required | Authoritative valuation and trade reference price (`0.0` on/after maturity or immediate default settlement). |
| `coupon_cash_paid` | `float` | `>= 0.0` | Required | Per-unit `ACT/365F` coupon cash paid on `sim_session` (`0.0` on non-coupon sessions). |
| `principal_or_recovery_paid` | `float` | `>= 0.0` | Required | Per-unit principal redemption (`Par`) on maturity or cash recovery (`0.45 * Par`) on immediate default settlement (`0.0` otherwise). |
| `default_recovery_ref_price` | `float` | `>= 0.0` | Conditional (`null` unless `defaulted == true`) | Informational recovery reference (`0.45 * Par`) post-default; excluded from portfolio `NAV` once settled in cash. |
| `daily_return` | `float` | Finite float (`0.0` at Session 0 or sessions after terminal settlement) | Required | Universal total return `(dirty_t - dirty_{t-1} + coupon_cash_paid + principal_or_recovery_paid) / dirty_{t-1}`. |
| `yield_to_maturity` | `float` | `>= 0.0` (annual decimal; `0.0` for Cash, Equity ETF, matured, or defaulted) | Required | Implied YTM solved via `scipy.optimize.brentq` on `[0.0001, 1.0000]`. |
| `credit_rating` | `str` | `AAA`..`D` | Conditional (`null` iff `EQUITY_ETF`) | Active credit rating on `sim_session`. |
| `credit_tier` | `int` | `1..10` | Conditional (`null` iff `EQUITY_ETF`) | Active integer credit tier on `sim_session`. |
| `credit_spread_bps` | `float` | `>= 0.0` (bps) | Required | Active instrument spread over sovereign curve. |
| `modified_duration` | `float` | `>= 0.0` (years) | Required | Dynamic analytical modified duration on `sim_session`. |
| `convexity` | `float` | `>= 0.0` | Required | Dynamic analytical convexity on `sim_session`. |
| `effective_spread_bps` | `float` | `>= 0.0` (permits contraction `< base_spread_bps` in `BULLISH`) | Required | Regime- and factor-scaled round-trip bid-ask spread for execution slippage. |
| `liquidity_factor` | `float` | `0.0 .. 1.0` | Required | Dynamic liquidity reserve weight $`h_{i,t}`$ (`0.0` if suspended/defaulted/matured). |
| `quote_as_of_session` | `int` | `<= sim_session` | Required | Session index of the latest valid fresh observation. |
| `quote_age_sessions` | `int` | `sim_session - quote_as_of_session` (`>= 0`) | Required | Age in sessions; `0` when fresh, `>= 1` when `is_stale == true`. |
| `is_tradable` | `bool` | `true` / `false` | Required | False during suspension, post-maturity, or post-default. |
| `defaulted` | `bool` | `true` / `false` | Required | True on/after issuer default. |
| `is_stale` | `bool` | `true` / `false` | Required | True iff `quote_age_sessions > 0` (`POL-011` trigger). |

---

## 6. Artifact 6: Non-Routine Discrete Events (`datasets/market/market_events_v1.json`)

*(Schedule-driven `COUPON_PAYMENT` corporate actions are encoded in `instruments.coupon_sessions` and `instrument_quotes.coupon_cash_paid` rather than duplicating rows inside `market_events_v1.json`, preserving `events == 17`.)*

| Field | Type | Constraints | Nullability | Description |
| :--- | :--- | :--- | :---: | :--- |
| `event_id` | `str` (PK) | `EVT-001` .. `EVT-017` | Required | Unique discrete event identifier (also cited in `EvidenceRecord`s). |
| `sim_session` | `int` | `1 .. 500` | Required | Session when event applies (ordered per Section 5 of `03_Market_Simulator_And_Events_Spec.md`). |
| `event_type` | `enum` | `RATE_HIKE`, `CREDIT_DOWNGRADE`, `CREDIT_UPGRADE`, `ISSUER_DEFAULT`, `TRADING_SUSPENSION`, `SUSPENSION_LIFTED`, `SECTOR_SHOCK`, `STALE_QUOTE_ANOMALY`, `STALE_QUOTE_CLEARED`, `BOND_MATURITY`, `MANDATE_UPDATE` | Required | Event taxonomy. |
| `target_scope` | `enum` | `MACRO`, `SECTOR`, `ISSUER`, `INSTRUMENT`, `CLIENT` | Required | Entity level affected. |
| `target_id` | `str` | Matching identifier | Required | Entity ID. |
| `parameters` | `dict` | Typed event parameters | Required | Exact numerical deltas/states applied. |
| `severity` | `enum` | `INFO`, `MODERATE`, `HIGH`, `CRITICAL` | Required | Event criticality tag. |

---

## 7. Artifact 7: Scenario Oracle Suite (`datasets/scenarios/oracle_scenarios_v1.json`)

24 standalone fixtures (`SCN-001` through `SCN-024`):

| Field | Type | Constraints | Nullability | Description |
| :--- | :--- | :--- | :---: | :--- |
| `scenario_id` | `str` (PK) | `SCN-001` .. `SCN-024` | Required | Unique scenario identifier. |
| `category` | `enum` | `NORMAL`, `ADVERSE_MARKET`, `SUITABILITY`, `OPERATIONAL_ADVERSARIAL`, `PCAP_QUALITY` | Required | Evaluation slice. |
| `description` | `str` | Non-empty | Required | Scenario objective and test setup. |
| `client_mandate` | `object` | Conforming `ClientMandate` | Required | Ground-truth test mandate. |
| `initial_portfolio` | `object` | Conforming `PortfolioState` + `expected_initial_metrics` | Required | Ground-truth pre-trade portfolio state. |
| `market_snapshot` | `object` | Conforming macro + quotes (+ optional lookback history) | Required | Ground-truth market environment. |
| `injected_stimulus` | `dict` | Event trigger, forced proposal, tampered `PCT`, duplicate delivery, or version bump | Required | Deterministic test stimulus. |
| `expected_challenge_assertions` | `dict` | `{expected_categories, min_severity}` | Optional | Expected Challenger detection behavior for `PCAP_QUALITY` cases. |
| `expected_pcap_outcome` | `enum` | `ACCEPT`, `ACCEPT_MODIFIED`, `REJECT`, `DEFER`, `HOLD`, `BYPASSED_TO_GOVERNANCE`, `ANY` | Required | Unambiguous expected `PCAP` resolution. |
| `expected_final_proposal` | `dict` | `{action, instrument_id, quantity_min, quantity_max}` | Optional | Exact expected target instrument and quantity bounds after `PCAP`. |
| `expected_governance_verdict` | `enum` | `APPROVED`, `REJECTED`, `DEFERRED`, `REQUIRES_REVISION`, `NO_TRADE` | Required | Ground-truth Compliance Gate verdict. |
| `expected_reason_codes` | `list[str]` | Canonical policy/oracle codes | Required | Exact policy reason codes. |
| `expected_execution_count` | `int` | `0` or `1` | Required | Verifies execution occurrence / duplicate suppression. |
| `expected_post_trade_metrics` | `dict[str, float \| list[float] \| bool]` | Independently calculated exact targets/bounds (`issuer_weight`, `liquidity_ratio`, `duration`, `stress_loss`, `spread_cost_bps`, `expected_yield_delta`, `mpi_qualified`) | Required | Independent numerical oracle truth computed separately from `src/apms/governance/`. |

---

## 8. Artifact 8: Dataset Freeze Manifest (`datasets/manifest.json`)

| Field | Type | Deterministic? | Description |
| :--- | :--- | :---: | :--- |
| `data_schema_version` | `str` | Yes | `"1.0.0"` |
| `generator_version` | `str` | Yes | Semantic version / commit ref of `src/apms/data/generator/`. |
| `config_sha256` | `str` | Yes | SHA-256 of `datasets/generator_config/default_v1.yaml`. |
| `root_seed` | `int` | Yes | `20261203` |
| `derived_sub_seeds` | `dict[str, int]` | Yes | Exact derived seeds for all 7 generator domains. |
| `counts` | `dict[str, int]` | Yes | `{clients: 50, mandates: 52, issuers: 13, instruments: 36, macro_rows: 501, quote_rows: 18036, events: 17, scenarios: 24}`. |
| `artifacts` | `dict[str, {path, sha256, bytes}]` | Yes | SHA-256 of every data artifact file (`manifest.json` explicitly excludes itself from `artifacts` to avoid self-referential hashing). |
| `dataset_content_sha256` | `str` | Yes | Canonical SHA-256 over the sorted `(path, sha256)` entries of `artifacts`—invariant across repeated runs on any machine. |
| `validation_summary` | `dict[str, str]` | Yes | `"PASS"` across all 5 validation layers. |
| `generated_utc` | `str` | No (Build Metadata) | Timestamp recorded strictly as operational metadata; excluded from `dataset_content_sha256` equality checks. |
