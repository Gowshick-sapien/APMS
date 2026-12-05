# APMS Track 3 Comparative Benchmark (`RUN-V1-20261203-BENCH`)

- **Sessions Evaluated:** `30` (`50` accounts)
- **Total Wall-Clock Time:** `12.01 s` (SLA `<= 45 s`: `True`)

| Configuration | Return | Sharpe | Max DD | Drift MAE | MPI (%) | PRR (%) | Escape (%) | Breaches |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Config A: Scheduled Rebalance Baseline` | `1.2025%` | `1.78` | `0.4320%` | `0.0757` | `0.00%` | `0.00%` | `100.00%` | `0` |
| `Config B: Collaborative Multi-Agent (No Challenger/PCAP)` | `1.2014%` | `1.78` | `0.4319%` | `0.0761` | `0.00%` | `0.47%` | `72.73%` | `0` |
| `Config C: APMS PCAP v1.0 Full Pipeline` | `1.1984%` | `1.77` | `0.4308%` | `0.0770` | `6.90%` | `1.05%` | `18.18%` | `0` |
