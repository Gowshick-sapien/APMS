# APMS Dataset Specification — Index & Pre-Track 0 Governance

**Folder Purpose:** Pre-Implementation Specification for the `APMS - Autonomous Portfolio Management System` Synthetic Financial Environment and Scenario Oracle  
**Parent Specifications:** `../APMS_Solution_Specification.md` (Section 8) and `../docs/delivery/APMS_Deliverables_Plan.md` (Track 0 & Track 1)  
**Document Status:** `Signed Off v1.0 (2026-12-04) — Approved for Track 0 Execution` *(Implementation in progress; Track 0–1 runtime code verification tracked separately in code tests)*  

---

## Relationship to Track 0 and Track 1

This folder serves as the authoritative index and specification record defining **what** the dataset contains, **how** the synthetic market simulator behaves mathematically, **what** exact schemas and constraints govern every file, and **which** quantitative metrics validate data quality and system behavior prior to implementation:

- **Pre-Track 0 (This Specification):** Establishes domain conventions, file contracts, exact numerical matrices, DCF bond pricing, corporate-action accounting, validation thresholds, and explicit inclusions/exclusions.
- **Track 0 (`D0.1`–`D0.3` in `../docs/delivery/APMS_Deliverables_Plan.md`):** Translates finalized schemas and enum definitions into frozen Python Pydantic v2 models, `POL-001`–`POL-012` signatures, and PostgreSQL/Alembic tables.
- **Track 1 (`D1.1`–`D1.7` in `../docs/delivery/APMS_Deliverables_Plan.md`):** Implements the deterministic Python generator, validation suite, and PostgreSQL bulk loader producing artifacts under `datasets/`.

---

## Specification Contents

| File | Responsibility |
| :--- | :--- |
| [00_Dataset_Scope_And_Definitions.md](00_Dataset_Scope_And_Definitions.md) | Scope boundaries (included vs. excluded), financial coherence vs. empirical calibration framing, canonical accounting, cash/sweep handling, universal total return, dynamic liquidity conventions, and chronological splits |
| [01_Data_Schemas_And_Dictionaries.md](01_Data_Schemas_And_Dictionaries.md) | Field-level data dictionaries, types, constraints, conditional nullability, derived sub-seeds, manifest determinism, and JSON/Parquet schemas across all 8 artifact domains |
| [02_Universe_And_Client_Population_Spec.md](02_Universe_And_Client_Population_Spec.md) | Exact 36-instrument catalog (`28` direct cash/MM/bonds + `4` bond ETFs + `4` equity ETFs), explicit 13-issuer mapping, 50 heterogeneous clients, LP feasibility check, and 8-step Day-0 initialization |
| [03_Market_Simulator_And_Events_Spec.md](03_Market_Simulator_And_Events_Spec.md) | Exact DCF cash-flow bond pricing, Brent YTM solver, positivity-preserving Bond ETF model, `ACT/365F` calendar-day accruals/coupons, 3-node curve interpolation, verified PD $6 \times 6$ correlation matrices & bps-to-decimal parameters, corporate-action accounting, 17 discrete events, and 14-step session chronology |
| [04_Validation_Metrics_And_Oracle_Spec.md](04_Validation_Metrics_And_Oracle_Spec.md) | Independent Dataset Validation Suite (5 layers + corporate-action accounting checks) and System/Oracle Evaluation Suite (24-case Scenario Oracle `SCN-001`–`SCN-024` with independent numerical ground truth & operationalized multi-objective `MPI`) |

---

## Audit Resolution Tracking Checklist (Signed Off `2026-12-04`)

Specification audit items `F-01` through `F-16` were resolved across the specification documents and approved for Track 0 (`D0.1`–`D0.3`) execution on `2026-12-04` (implementation test sign-off remains governed by `../docs/delivery/APMS_Deliverables_Plan.md` verification gates):

| Audit ID | Resolution Target | Verification Status |
| :--- | :--- | :--- |
| `F-01` | Positivity-preserving exponential compounding for `BOND_ETF` (removing `0.50` clamp) | Specified in `03_Market_Simulator_And_Events_Spec.md` Section 2.4 |
| `F-02` | Universal total-return identity including `CouponCash + PrincipalRedemption + RecoveryCash` | Specified in `00_Dataset_Scope_And_Definitions.md` & `03_Market_Simulator_And_Events_Spec.md` |
| `F-03` | Frozen `scipy.optimize.brentq` YTM solver, bracket `[0.0001, 1.0000]`, tolerance, and fallback | Specified in `03_Market_Simulator_And_Events_Spec.md` Section 2.4 |
| `F-04` | `SCN-024` redesigned as hard-policy-compliant trade rejected purely by `PCAP` via unresolved `CRITICAL` decision-quality challenge | Specified in `04_Validation_Metrics_And_Oracle_Spec.md` Section B.2 |
| `F-05` | `INS-CASH-01` (operating `cash_balance`) vs `INS-CASH-02` (sweep holding) disambiguated in $`L_{c,t}`$ | Specified in `00_Dataset_Scope_And_Definitions.md` & `02_Universe_And_Client_Population_Spec.md` |
| `F-06` | Explicit `1e-4` bps-to-decimal spread drift/vol conversion & `TIER_3` stress multiplier | Specified in `03_Market_Simulator_And_Events_Spec.md` Section 2.3 & 2.5 |
| `F-07` | Explicit signed `realized_pnl` (`settlement_net - cost_basis_dirty_price`) convention | Specified in `03_Market_Simulator_And_Events_Spec.md` Section 4.3 |
| `F-08` | Reconciled `ACT/365F` exact calendar-day coupon cash payment & accrual reset | Specified in `00_Dataset_Scope_And_Definitions.md` & `03_Market_Simulator_And_Events_Spec.md` |
| `F-09` | Schedule-driven coupons (`coupon_cash_paid`) separated cleanly from `17` discrete `market_events_v1.json` entries | Specified in `01_Data_Schemas_And_Dictionaries.md` & `03_Market_Simulator_And_Events_Spec.md` |
| `F-10` | Defaulted (`credit_tier == 10`) & matured instruments explicitly bypass ordinary spread/DCF loops | Specified in `03_Market_Simulator_And_Events_Spec.md` Section 2.3 & 4.3 |
| `F-11` | `ProofCarryingTrade.suitability_report_id` made `UUID \| None` with `suitability_verification_mode` | Specified in `../APMS_Solution_Specification.md` & `../docs/delivery/APMS_Deliverables_Plan.md` |
| `F-12` | `max_drawdown_tolerance` explicitly enforced via `DRAWDOWN_DEFENSE` mode in `POL-010` & `T8` trigger | Specified in `../APMS_Solution_Specification.md` Section 6.3 & 7.1 |
| `F-13` | Single-partition Kafka ordering clarified, cross-topic `client_event_seq` + `causation_id` contract added, outbox fixed to committed unpublished rows | Specified in `../APMS_Solution_Specification.md` Section 7.4 & `../docs/delivery/APMS_Deliverables_Plan.md` |
| `F-14` | Self-certifying finalization claim removed; neutral status + verification log adopted | Applied in this document |
| `F-15` | Multi-objective `MPI` numerical thresholds, regression guards, and `PRR` separation operationalized | Specified in `04_Validation_Metrics_And_Oracle_Spec.md` & `../APMS_Solution_Specification.md` |
| `F-16` | Reference benchmark environment + separate Warm-Image vs Cold-Start profiles defined | Specified in `../APMS_Solution_Specification.md` Section 12.3 & `../docs/delivery/APMS_Deliverables_Plan.md` |
