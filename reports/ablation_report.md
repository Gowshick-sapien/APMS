# APMS Controlled Five-Variant Ablation Study (`RUN-V1-20261203-ABL`)

- **Reference Baseline:** `Config C: APMS PCAP v1.0 Full Pipeline` (`MPI=6.90%`, `PRR=1.05%`, `Breaches=0`)
- **Ablation Suite Runtime:** `21.02 s` (SLA `<= 45 s`: `True`)

| Variant | MPI (%) | Delta MPI | PRR (%) | Delta PRR | Traps (%) | Escape (%) | Unnec Reject (%) | Breaches |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Ablation A: No Challenger` | `0.00%` | `-6.90%` | `0.47%` | `-0.58%` | `63.64%` | `54.55%` | `0.00%` | `0` |
| `Ablation B: No Evidence Verification` | `6.90%` | `+0.00%` | `0.90%` | `-0.15%` | `18.18%` | `45.45%` | `0.00%` | `0` |
| `Ablation C: No Revision Loop` | `0.00%` | `-6.90%` | `1.18%` | `+0.13%` | `9.09%` | `0.00%` | `75.00%` | `0` |
| `Ablation D: No Structured Adjudicator` | `6.90%` | `+0.00%` | `0.15%` | `-0.90%` | `36.36%` | `90.91%` | `0.00%` | `0` |
| `Ablation E: No Counterfactual Evaluation` | `0.00%` | `-6.90%` | `0.63%` | `-0.42%` | `72.73%` | `54.55%` | `25.00%` | `0` |
