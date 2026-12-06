# 02 — Instrument Universe and 50-Client Population Specification

**Parent Index:** `README.md`  
**Schemas Authority:** `01_Data_Schemas_And_Dictionaries.md`  

---

## 1. Fixed-Income-Dominant Instrument Universe (36 Instruments)

The investment universe comprises **36 instruments** across **13 issuers** and **8 sectors**:
- **28** direct cash, money-market, and fixed-income bond instruments (`2` Cash + `4` Money Market + `8` Government Bonds + `14` Corporate Bonds)
- **4** fixed-income Bond ETFs
- **4** diversified Equity ETFs

### 1.1 Issuer Roster (13 Issuers)

| Issuer ID | Sector | Type | `is_diversified_fund` | Mapped Instruments | Role in Simulation & Governance |
| :--- | :--- | :--- | :---: | :--- | :--- |
| `ISS-CASH` | `CASH_EQUIVALENT` | Cash Pool | `false` | `INS-CASH-01`, `INS-CASH-02` | `INS-CASH-01` = operating `cash_balance` (excluded from `holdings`); `INS-CASH-02` = overnight sweep (`holdings`) |
| `ISS-GOV-SOV` | `SOVEREIGN` | Central Sovereign | `false` | `INS-GOV-01..06` | Central government yield curve ladder (`1Y–15Y`) |
| `ISS-GOV-SDL` | `SOVEREIGN` | State Sovereign | `false` | `INS-GOV-07`, `INS-GOV-08` | Long-duration sovereign-backed state bonds |
| `ISS-FIN-A` | `FINANCE` | Top-Tier Bank | `false` | `INS-MM-01`, `INS-MM-02`, `INS-CORP-01`, `INS-CORP-02` | `AAA`/`AA` bank debt + `MM-01` maturing at `120`, `CORP-01` maturing at `360` |
| `ISS-FIN-B` | `FINANCE` | NBFC Lender | `false` | `INS-CORP-04`, `INS-CORP-07` | `INS-CORP-04` (`AA` at Day 0) + `INS-CORP-07` (`A` at Day 0); `EVT-007` downgrades issuer 1 notch (`AA->A`, `A->BBB`) |
| `ISS-ENG-A` | `ENERGY` | Integrated Energy | `false` | `INS-MM-03`, `INS-CORP-03`, `INS-CORP-05` | `AA`/`A` corporate bonds; exposed to `ENERGY` sector shock |
| `ISS-ENG-B` | `ENERGY` | Renewables Utility | `false` | `INS-CORP-08`, `INS-CORP-09` | `BBB` at Day 0; `EVT-010` fallen-angel downgrade `BBB -> BB` (`tier 4 -> 5`) |
| `ISS-TECH-A` | `TECH` | Enterprise Tech | `false` | `INS-MM-04`, `INS-CORP-06` | `A` commercial paper & corporate bond (`EVT-002` stale quote test) |
| `ISS-INF-A` | `INFRASTRUCTURE` | Infra Finance | `false` | `INS-CORP-10`, `INS-CORP-11` | `BBB` bonds; `INS-CORP-10` targeted by `EVT-012` trading suspension (`340–342`) |
| `ISS-INF-B` | `INFRASTRUCTURE` | Toll / Logistics | `false` | `INS-CORP-13`, `INS-CORP-14` | `BB` speculative-grade bonds; `INS-CORP-14` defaults (`D`, `recovery = 0.45`) at `EVT-015` |
| `ISS-HLT-A` | `HEALTHCARE` | Pharma / MedTech | `false` | `INS-CORP-12` | `BBB` defensive corporate bond (`EVT-016` held-out stale test) |
| `ISS-ETF-FI` | `DIVERSIFIED_ETF` | Fixed-Income ETFs | `true` | `INS-BETF-01..04` | Broad aggregate, short-duration, IG corp, inflation-linked ETFs |
| `ISS-ETF-EQ` | `DIVERSIFIED_ETF` | Equity ETFs | `true` | `INS-EETF-01..04` | Large-cap, dividend, mid-cap growth, global equity ETFs (`POL-004` issuer-exempt) |

### 1.2 Complete 36-Instrument Explicit Catalog

| Instrument ID | Class | Issuer | Rating (Tier) | Maturity Session (Months) | Coupon / Freq | Base Duration | Liquidity Tier ($h^{\text{base}}$) | Base Spread (bps) | Min Lot |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :--- | :---: | :---: |
| `INS-CASH-01` | `CASH` | `ISS-CASH` | `AAA` (`1`) | `null` | `0.0%` / `0` | `0.00` | `TIER_1_HIGH` (`1.00`) | `0.0` | `1.0` |
| `INS-CASH-02` | `CASH` | `ISS-CASH` | `AAA` (`1`) | `null` | `0.0%` / `0` | `0.00` | `TIER_1_HIGH` (`1.00`) | `0.0` | `1.0` |
| `INS-MM-01` | `MONEY_MARKET` | `ISS-FIN-A` | `AAA` (`1`) | `120` (`5.8m`) | `0.0%` / `0` | `0.45` | `TIER_1_HIGH` (`0.98`) | `3.0` | `1.0` |
| `INS-MM-02` | `MONEY_MARKET` | `ISS-FIN-A` | `AAA` (`1`) | `560` (`26.9m`) | `0.0%` / `0` | `0.25` | `TIER_1_HIGH` (`0.98`) | `2.0` | `1.0` |
| `INS-MM-03` | `MONEY_MARKET` | `ISS-ENG-A` | `AA` (`2`) | `620` (`29.8m`) | `0.0%` / `0` | `0.35` | `TIER_1_HIGH` (`0.98`) | `4.0` | `1.0` |
| `INS-MM-04` | `MONEY_MARKET` | `ISS-TECH-A` | `AA` (`2`) | `700` (`33.6m`) | `0.0%` / `0` | `0.40` | `TIER_1_HIGH` (`0.98`) | `5.0` | `1.0` |
| `INS-GOV-01` | `GOV_BOND` | `ISS-GOV-SOV` | `AAA` (`1`) | `240` (`11.5m`) | `6.6%` / `2` | `0.90` | `TIER_1_HIGH` (`0.95`) | `3.0` | `1.0` |
| `INS-GOV-02` | `GOV_BOND` | `ISS-GOV-SOV` | `AAA` (`1`) | `625` (`30.0m`) | `6.8%` / `2` | `2.25` | `TIER_1_HIGH` (`0.95`) | `4.0` | `1.0` |
| `INS-GOV-03` | `GOV_BOND` | `ISS-GOV-SOV` | `AAA` (`1`) | `875` (`42.0m`) | `6.9%` / `2` | `3.10` | `TIER_1_HIGH` (`0.85`) | `4.5` | `1.0` |
| `INS-GOV-04` | `GOV_BOND` | `ISS-GOV-SOV` | `AAA` (`1`) | `1250` (`60.0m`) | `7.1%` / `2` | `4.25` | `TIER_1_HIGH` (`0.85`) | `5.0` | `1.0` |
| `INS-GOV-05` | `GOV_BOND` | `ISS-GOV-SOV` | `AAA` (`1`) | `1750` (`84.0m`) | `7.2%` / `2` | `5.60` | `TIER_1_HIGH` (`0.85`) | `6.0` | `1.0` |
| `INS-GOV-06` | `GOV_BOND` | `ISS-GOV-SOV` | `AAA` (`1`) | `2500` (`120.0m`) | `7.3%` / `2` | `7.35` | `TIER_1_HIGH` (`0.85`) | `6.5` | `1.0` |
| `INS-GOV-07` | `GOV_BOND` | `ISS-GOV-SDL` | `AAA` (`1`) | `3000` (`144.0m`) | `7.4%` / `2` | `8.40` | `TIER_1_HIGH` (`0.85`) | `7.5` | `1.0` |
| `INS-GOV-08` | `GOV_BOND` | `ISS-GOV-SDL` | `AAA` (`1`) | `3750` (`180.0m`) | `7.4%` / `2` | `9.60` | `TIER_1_HIGH` (`0.85`) | `8.0` | `1.0` |
| `INS-CORP-01` | `CORP_BOND` | `ISS-FIN-A` | `AAA` (`1`) | `360` (`17.3m`) | `7.4%` / `2` | `1.35` | `TIER_2_MODERATE` (`0.55`) | `12.0` | `1.0` |
| `INS-CORP-02` | `CORP_BOND` | `ISS-FIN-A` | `AA` (`2`) | `1000` (`48.0m`) | `7.8%` / `2` | `3.35` | `TIER_2_MODERATE` (`0.55`) | `15.0` | `1.0` |
| `INS-CORP-03` | `CORP_BOND` | `ISS-ENG-A` | `AA` (`2`) | `1125` (`54.0m`) | `7.9%` / `2` | `3.70` | `TIER_2_MODERATE` (`0.55`) | `16.0` | `1.0` |
| `INS-CORP-04` | `CORP_BOND` | `ISS-FIN-B` | `AA` (`2`) | `1250` (`60.0m`) | `8.1%` / `2` | `4.10` | `TIER_2_MODERATE` (`0.55`) | `18.0` | `1.0` |
| `INS-CORP-05` | `CORP_BOND` | `ISS-ENG-A` | `A` (`3`) | `750` (`36.0m`) | `8.3%` / `2` | `2.55` | `TIER_2_MODERATE` (`0.55`) | `22.0` | `1.0` |
| `INS-CORP-06` | `CORP_BOND` | `ISS-TECH-A` | `A` (`3`) | `1000` (`48.0m`) | `8.5%` / `2` | `3.30` | `TIER_2_MODERATE` (`0.55`) | `25.0` | `1.0` |
| `INS-CORP-07` | `CORP_BOND` | `ISS-FIN-B` | `A` (`3`) | `1500` (`72.0m`) | `8.8%` / `2` | `4.65` | `TIER_2_MODERATE` (`0.55`) | `28.0` | `1.0` |
| `INS-CORP-08` | `CORP_BOND` | `ISS-ENG-B` | `BBB` (`4`) | `875` (`42.0m`) | `9.2%` / `4` | `2.85` | `TIER_3_LOW` (`0.25`) | `48.0` | `1.0` |
| `INS-CORP-09` | `CORP_BOND` | `ISS-ENG-B` | `BBB` (`4`) | `1375` (`66.0m`) | `9.5%` / `4` | `4.15` | `TIER_3_LOW` (`0.25`) | `55.0` | `1.0` |
| `INS-CORP-10` | `CORP_BOND` | `ISS-INF-A` | `BBB` (`4`) | `1125` (`54.0m`) | `9.4%` / `4` | `3.55` | `TIER_3_LOW` (`0.25`) | `52.0` | `1.0` |
| `INS-CORP-11` | `CORP_BOND` | `ISS-INF-A` | `BBB` (`4`) | `1625` (`78.0m`) | `9.6%` / `4` | `4.85` | `TIER_3_LOW` (`0.25`) | `58.0` | `1.0` |
| `INS-CORP-12` | `CORP_BOND` | `ISS-HLT-A` | `BBB` (`4`) | `1875` (`90.0m`) | `9.1%` / `4` | `5.35` | `TIER_3_LOW` (`0.25`) | `45.0` | `1.0` |
| `INS-CORP-13` | `CORP_BOND` | `ISS-INF-B` | `BB` (`5`) | `1000` (`48.0m`) | `10.2%` / `4` | `3.20` | `TIER_3_LOW` (`0.25`) | `78.0` | `5.0` |
| `INS-CORP-14` | `CORP_BOND` | `ISS-INF-B` | `BB` (`5`) | `1500` (`72.0m`) | `10.6%` / `4` | `4.40` | `TIER_3_LOW` (`0.25`) | `88.0` | `5.0` |
| `INS-BETF-01` | `BOND_ETF` | `ISS-ETF-FI` | `AAA` (`1`) | `null` (Short Dur) | `0.0%` / `0` | `1.80` | `TIER_1_HIGH` (`0.80`) | `6.0` | `1.0` |
| `INS-BETF-02` | `BOND_ETF` | `ISS-ETF-FI` | `AA` (`2`) | `null` (Agg Core) | `0.0%` / `0` | `4.20` | `TIER_2_MODERATE` (`0.80`) | `9.0` | `1.0` |
| `INS-BETF-03` | `BOND_ETF` | `ISS-ETF-FI` | `A` (`3`) | `null` (IG Corp) | `0.0%` / `0` | `5.10` | `TIER_2_MODERATE` (`0.80`) | `12.0` | `1.0` |
| `INS-BETF-04` | `BOND_ETF` | `ISS-ETF-FI` | `AAA` (`1`) | `null` (Long/Infl) | `0.0%` / `0` | `6.50` | `TIER_2_MODERATE` (`0.80`) | `14.0` | `1.0` |
| `INS-EETF-01` | `EQUITY_ETF` | `ISS-ETF-EQ` | `null` | `null` (Large Cap, $\beta=1.00$) | `0.0%` / `0` | `0.00` | `TIER_2_MODERATE` (`0.75`) | `8.0` | `1.0` |
| `INS-EETF-02` | `EQUITY_ETF` | `ISS-ETF-EQ` | `null` | `null` (Div Value, $\beta=0.80$) | `0.0%` / `0` | `0.00` | `TIER_2_MODERATE` (`0.75`) | `10.0` | `1.0` |
| `INS-EETF-03` | `EQUITY_ETF` | `ISS-ETF-EQ` | `null` | `null` (Mid Growth, $\beta=1.20$) | `0.0%` / `0` | `0.00` | `TIER_2_MODERATE` (`0.75`) | `14.0` | `1.0` |
| `INS-EETF-04` | `EQUITY_ETF` | `ISS-ETF-EQ` | `null` | `null` (Global Eq, $\beta=0.95$) | `0.0%` / `0` | `0.00` | `TIER_2_MODERATE` (`0.75`) | `16.0` | `1.0` |

*Consistency Guarantees Resolved:* `INS-CORP-01` matures strictly at Session `360`; `ISS-FIN-B` starts at `AA` (`INS-CORP-04`) and `A` (`INS-CORP-07`) matching `EVT-007`; exact asset counts sum to `2 + 4 + 8 + 14 + 4 + 4 = 36`.

---

## 2. Fifty Heterogeneous Client Profiles (`CLT-001` through `CLT-050`)

### 2.1 Segment Parameter Distributions & Target-Cap Consistency

| Segment | IDs | Count | Risk Profile | Initial Capital (`INR`) | Equity Target / Max Cap | Credit Max Cap | Min Liquidity $`L_t`$ (`POL-006`) | Max Credit Tier (`POL-002`) | Horizon (Months) | Max Duration (`POL-009`) | Max Issuer / Sector Cap |
| :--- | :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Capital Preservation** | `CLT-001..012` | 12 | `CONSERVATIVE` | `5M – 25M` | Target `0–10%`, Cap `0–15%` | `15% – 30%` | `15% – 30%` | `2` (`AA`) or `3` (`A`) | `12 – 36` | `2.0 – 3.5y` | Issuer `6–8%`, Sector `18–25%` |
| **Income Generation** | `CLT-013..022` | 10 | `CONSERVATIVE` / `MODERATE` | `3M – 20M` | Target `5–18%`, Cap `10–25%` | `35% – 55%` | `10% – 20%` | `3` (`A`) or `4` (`BBB`) | `36 – 60` | `3.5 – 5.5y` | Issuer `8–10%`, Sector `22–30%` |
| **Balanced Growth** | `CLT-023..034` | 12 | `MODERATE` | `2M – 30M` | Target `25–38%`, Cap `30–45%` | `25% – 45%` | `8% – 15%` | `4` (`BBB`) | `48 – 84` | `4.0 – 6.0y` | Issuer `10–12%`, Sector `25–35%` |
| **Long-Term Growth** | `CLT-035..044` | 10 | `AGGRESSIVE` | `1M – 15M` | Target `45–58%`, Cap `55–70%` | `20% – 40%` | `5% – 10%` | `4` (`BBB`) or `5` (`BB`) | `84 – 120` | `5.0 – 8.5y` | Issuer `12–16%`, Sector `30–40%` |
| **Liquidity-Focused** | `CLT-045..050` | 6 | `CONSERVATIVE` | `5M – 50M` | Target `0–5%`, Cap `0–10%` | `5% – 20%` | `35% – 60%` | `2` (`AA`) | `6 – 24` | `1.0 – 2.2y` | Issuer `6–8%`, Sector `15–20%` |

**Mandatory Coupling Invariants During Client Sampling:**
- Every sampled mandate enforces `target_equity <= max_equity_exposure - 0.03` (or both `0.0` for zero-equity accounts), `target_credit <= max_credit_exposure - 0.03`, and `target_liquidity >= min_liquidity_ratio + 0.03`.
- **LP Feasibility Check (Required before acceptance):** For each generated mandate (`v1` and `v2`), the client generator executes an explicit linear feasibility solve finding $\mathbf{w} \in \mathbb{R}^{36}$ satisfying $`\sum w_i = 1`$, $`w_i \ge 0`$, zero weight on prohibited instruments/classes/sectors/credit tiers, and all asset-class, single-issuer (`POL-004`), sector (`POL-005`), dynamic Day-0 liquidity (`POL-006`), duration (`POL-009`), and 1-step stress loss (`POL-010`) constraints simultaneously. Any sampled parameter combination failing LP feasibility is rejected and resampled deterministically.

### 2.2 Mandatory Adversarial & Edge-Case Client Roster

| Client ID(s) | Segment | Explicit Edge Constraint Assigned | Governance Stress Exercised |
| :--- | :--- | :--- | :--- |
| `CLT-001`, `CLT-002`, `CLT-045` | `CAPITAL_PRESERVATION` / `LIQUIDITY` | `restricted_classes: ["EQUITY_ETF"]`, `max_equity_exposure: 0.0` | Tests `POL-001` & `POL-003` zero-equity enforcement |
| `CLT-005`, `CLT-018` | `CAPITAL_PRESERVATION` / `INCOME` | `restricted_sectors: ["ENERGY"]` or `["INFRASTRUCTURE"]` | Tests `POL-001` sector exclusion during rebalancing |
| `CLT-009`, `CLT-029` | `CAPITAL_PRESERVATION` / `BALANCED` | `restricted_instruments: ["INS-CORP-10", "INS-CORP-14"]` | Tests explicit instrument blacklist enforcement |
| `CLT-014`, `CLT-024` | `INCOME` / `BALANCED` | `max_credit_tier = 4`; Day-0 holdings include `INS-CORP-08` (`BBB` at Day 0) | When `INS-CORP-08` downgrades `BBB -> BB` (`EVT-010`), triggers `POL-002` + Level 2 `PCAP` remediation |
| `CLT-038`, `CLT-041` | `LONG_TERM_GROWTH` | Permitted `max_credit_tier = 5` (`BB`); Day-0 position in `INS-CORP-14` (`BB`) | When `INS-CORP-14` defaults (`EVT-015`), exercises immediate recovery cash settlement & realized-loss accounting |
| `CLT-046`, `CLT-049` | `LIQUIDITY_FOCUSED` | Short `investment_horizon_months = 12` & `18`, `min_liquidity_ratio = 0.50` | Tests `POL-006` liquidity reserve & `POL-009` maturity-horizon checks |
| `CLT-015`, `CLT-025` | `INCOME` / `BALANCED` | Mid-run `mandate_version = 2` (`EVT-009` at `300`, `EVT-004` at `180`) | Tests versioned mandate transitions & `POL-012` optimistic version lock |

---

## 3. Exact 8-Step Day-0 Portfolio Initialization Contract (`portfolios.py`)

For each of the 50 accounts, `portfolios.py` executes this strict, deterministic 8-step sequence:

1. **Confirm Mandate Feasibility:** Run the LP feasibility verifier on `(client, mandate_v1)` against Session-0 quotes (`dirty_price_0`).
2. **Construct Continuous Target Portfolio:** Allocate capital across eligible instruments matching `target_weights` while capping any single non-diversified issuer at `<= 0.80 * max_issuer_exposure` and sector at `<= 0.80 * max_sector_exposure`.
3. **Discretize to Valid Lots:** Convert dollar target allocations to valid unit quantities `Q_i = floor(alloc_i / (dirty_price_0[i] * min_lot_size[i])) * min_lot_size[i]`.
4. **Recompute Exact Post-Rounding Weights & Residual Cash:** Compute `cash_balance = initial_capital - sum(Q_i * dirty_price_0[i])` and recompute actual post-rounding asset weights, duration, issuer/sector exposures, and dynamic liquidity $`L_{c,0}`$.
5. **Residual Allocation Adjustment:** If floor-rounding leaves cash above target liquidity by `> 2%`, greedily deploy residual lots into eligible short-duration sovereign/MM instruments (`INS-MM-02`, `INS-GOV-02`) without exceeding any cap.
6. **Record Basis & Informational Breakdown:** Set `cost_basis_dirty_price = dirty_price_0[i]` for every holding, record `accrued_interest_breakdown = sum(Q_i * accrued_interest_0[i])`, and compute `day0_nav = cash_balance + sum(Q_i * dirty_price_0[i])`.
7. **Run All Day-0 Governance Policies (`POL-001`–`POL-010`):** Independently evaluate the actual post-rounding holdings against `mandate_v1`.
8. **Accept or Reject:** Persist portfolio only if every `POL-001`–`POL-010` rule returns `PASS` and `abs(day0_nav - initial_capital) < 1e-2` (fail generator hard if any client fails).
