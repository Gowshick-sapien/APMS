# 05 — Empirical Evaluation Dossier & Benchmark Proof

**Verified Data Sources:** [reports/benchmark_report.json](../reports/benchmark_report.json) | [reports/ablation_report.json](../reports/ablation_report.json) | [reports/scenario_oracle_report.json](../reports/scenario_oracle_report.json) | [reports/benchmark_runtime.json](../reports/benchmark_runtime.json)

---

## 1. Anti-Loophole Evaluation Methodology

Evaluating autonomous portfolio systems rigorously requires closing two well-known loopholes:

1. **Neutralizing the No-Trade Loophole:** A trivial policy that executes zero trades achieves `0` compliance breaches while failing fiduciary rebalancing mandates. `APMS` tracks both **Proposal Refinement Rate (`PRR`)** and a strict four-part **Material Portfolio Improvement (`MPI`)** protocol requiring `ACCEPT_MODIFIED` revisions to reduce breach risk (`>= 20%`), hold drawdown ceilings, preserve target tracking error, and avoid excessive transaction cost drag (`<= +15 bps`).
2. **Preventing Data Leakage and Hardcoding:** Automated AST boundary tests prohibit runtime modules from importing [src/apms/data/generator/](../src/apms/data/generator/), while quantitative metrics evaluate both the full 500-session horizon (`FULL`) and a chronological held-out split (`EVAL_376_500`, Months 19–24).

---

## 2. Full `50 x 500` Dual-Mode Invariant Proof

Executed cleanly inside isolated Docker containers on empty PostgreSQL 16 volumes (`seed = 42`, zero pre-cached reports, zero LLM API keys):

| Metric / Invariant | `EVENT_BUS_BACKEND=kafka` | `EVENT_BUS_BACKEND=memory` | Target Threshold |
| :--- | ---: | ---: | :--- |
| **Clients / Sessions** | `50` / `500` | `50` / `500` | `50` / `500` |
| **Client-Day Snapshots** | `25,000` | `25,000` | `25,000` |
| **Executed Trades** | `2,246` | `2,246` | Exact cross-mode parity |
| **Rejected / Deferred** | `3,147` | `3,147` | Exact cross-mode parity |
| **Corporate Actions Settled** | `1,254` | `1,254` | Exact cross-mode parity |
| **Deliberations Persisted** | `6,639` | `6,639` | Exact cross-mode parity |
| **Compliance Breaches** | `0` | `0` | `0` |
| **Unsuitable Trades** | `0` | `0` | `0` |
| **Authorization Bypasses** | `0` | `0` | `0` |
| **Max NAV Conservation Drift** | `1.1176e-08` | `1.1176e-08` | `< 1e-6` |
| **Cryptographic Audit Chain** | `VALID` (`true`) | `VALID` (`true`) | `true` |

---

## 3. Comparative Benchmark (`Config A` vs. `Config B` vs. `Config C PCAP`)

Evaluated deterministically over the `30`-session reference window across all `50` accounts (`12.01 s` total wall-clock time, SLA `<= 45 s`):

| Configuration | AUM Return | Sharpe | Max DD | Drift MAE | MPI (%) | PRR (%) | Overlooked Risk Traps | Stale Evidence Escapes | Upstream Invalid Escapes | Executed Breaches |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Config A: Scheduled Rebalance Baseline` | `1.2025%` | `1.7792` | `0.4320%` | `0.0757` | `0.00%` | `0.00%` | `100.00%` | `100.00%` | `100.00%` | `0` |
| `Config B: Collaborative Multi-Agent (No PCAP)` | `1.2014%` | `1.7794` | `0.4319%` | `0.0761` | `0.00%` | `0.47%` | `81.82%` | `100.00%` | `72.73%` | `0` |
| `Config C: APMS PCAP v1.0 Full Pipeline` | `1.1984%` | `1.7745` | `0.4308%` | `0.0770` | `6.90%` | `1.05%` | `0.00%` | `0.00%` | `18.18%` | `0` |

**Key Engineering Finding:** Although the deterministic compliance gate blocks executed breaches across all three configurations (`0` executed breaches), `Config A` and `Config B` allow `72.73%`–`100.00%` of flawed, stale, or risk-trapped proposals to escape upstream deliberation. `Config C (PCAP v1.0)` eliminates overlooked risk traps (`0.00%`) and stale evidence escapes (`0.00%`), cuts upstream invalid escapes by `81.8%` relative to baseline (`100.00% -> 18.18%`), generates `46` `MPI`-qualified improvements (`6.90%`), and achieves the lowest maximum drawdown (`0.4308%`).

---

## 4. Controlled Five-Variant PCAP Ablation Study

Executed against the identical 30-session market world (`21.02 s` total wall-clock time, SLA `<= 45 s`) to isolate the causal contribution of every `PCAP v1.0` safeguard relative to `Config C`:

| Ablation Variant | MPI (%) | Delta MPI | PRR (%) | Delta PRR | Overlooked Risk Traps | Stale Evd Escapes | Unnecessary Rejects | Upstream Escapes |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Ablation A: No Challenger` | `0.00%` | `-6.90%` | `0.47%` | `-0.58%` | `63.64%` | `0.00%` | `0.00%` | `54.55%` |
| `Ablation B: No Evidence Verification` | `6.90%` | `+0.00%` | `0.90%` | `-0.15%` | `18.18%` | `100.00%` | `0.00%` | `45.45%` |
| `Ablation C: No Revision Loop` | `0.00%` | `-6.90%` | `1.18%` | `+0.13%` | `9.09%` | `0.00%` | `75.00%` | `0.00%` |
| `Ablation D: No Structured Adjudicator` | `6.90%` | `+0.00%` | `0.15%` | `-0.90%` | `36.36%` | `100.00%` | `0.00%` | `90.91%` |
| `Ablation E: No Counterfactual Evaluation` | `0.00%` | `-6.90%` | `0.63%` | `-0.42%` | `72.73%` | `0.00%` | `25.00%` | `54.55%` |

Every ablated mechanism causes a distinct, measurable regression: removing `Challenger` (`A`) or `Counterfactual Evaluation` (`E`) collapses `MPI` to `0.00%` and spikes overlooked risk traps to `63.64%` / `72.73%`; removing `Evidence Verification` (`B`) or `Structured Adjudication` (`D`) leaks `100.00%` stale evidence; removing the `Revision Loop` (`C`) spikes unnecessary rejections to `75.00%`.

---

## 5. Scenario Oracle & Clean-Checkout Runtime Telemetry

- **Adversarial Scenario Oracle (`SCN-001`–`SCN-024`):** **`24 / 24` (`100.0%`) exact match** across normal rebalances, credit downgrades, liquidity crunches, sovereign yield shocks, restricted-asset blocks, defaulted debt recoveries, stale quote rejections, drawdown defense (`ALLOW_DERISKING`), `POL-012` optimistic version-lock conflicts, and pure `PCAP` decision-quality overrides (`SCN-024`).
- **Warm-Image Clean-Checkout (`Profile 1`, `EVENT_BUS_BACKEND=kafka`, [reports/benchmark_runtime.json](../reports/benchmark_runtime.json)):**
  - Warm container image build (`apms-app`): `10.063 s`
  - Infrastructure startup & health (`postgres` + `kafka`): `7.819 s`
  - Alembic migrations (`0001 -> 0002`) + dataset verification & load: `8.208 s`
  - `500`-session Kafka simulation: `94.235 s`
  - Scenario Oracle (`24/24`) + `Config A/B/C` (`12.008 s`) + 5 Ablations (`21.018 s`): `44.718 s`
  - Reports + FastAPI/React UI live on `:8000` (`HTTP 200`): `3.722 s`
  - **Total end-to-end duration:** **`168.812 s`** (`<= 180 s` hard ceiling: **`true`**).
- **Kafka-less Fallback (`EVENT_BUS_BACKEND=memory`):** **`105.352 s`** total (`<= 180 s`).
- **Full Containerized Verification Suite (`apms-tester` against live PostgreSQL 16 + Kafka KRaft):** **`123 passed, 0 failed, 0 skipped`** (`204.46 s`).
