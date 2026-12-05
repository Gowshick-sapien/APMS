# APMS Engineering Documentation Suite

This directory contains the complete as-built architecture, engineering decision records, external API and compliance contracts, user capability guide, UI/UX design system, empirical evaluation dossier, and operational runbook for the **Autonomous Portfolio Management System (`APMS`)**.

`APMS` is an **Evidence-Grounded Adversarial Multi-Agent System with Proof-Carrying Trades** engineered under strict separation of powers (**Decision Formulation**, **Adversarial Scrutiny**, and **Deterministic Authorization**), driven and verified by a deterministic two-year financial environment:

1. **Evidence-Grounded Adversarial Multi-Agent Runtime (`docs/`):** The primary solution — six specialized logical agent roles operating over `50` isolated client states within a six-layer runtime that ingests verified market and client data (with static zero-import isolation from the data generator), executes `PCAP v1.0` adversarial deliberation, enforces deterministic `POL-001`–`POL-012` compliance over SHA-256 `Proof-Carrying Trades`, persists a tamper-evident hash-chained `AuditLedger`, and exposes a five-view read-only observability console.
2. **Governing Financial Dataset & Adversarial Proving Ground ([dataset_specification/README.md](../dataset_specification/README.md)):** The deterministic domain environment that drives, constrains, and validates the MAS — modeling `50` clients with `52` versioned mandates, `36` fixed-income and multi-asset instruments across `13` issuers, `501` daily sessions with `17` discrete market/credit events, and `24` ground-truth adversarial oracle test cases.

---

## Documentation Index

| Document | Responsibility & Contents |
| :--- | :--- |
| [00_System_Architecture_Specification.md](00_System_Architecture_Specification.md) | End-to-end six-layer runtime topology, Dataset-to-MAS boundary, Mermaid architecture & sequence diagrams, financial kernel math, bounded `PCAP v1.0` state machine, 32-table PostgreSQL schema, causal messaging, and 10x scaling design |
| [01_Architecture_Decision_Records.md](01_Architecture_Decision_Records.md) | Twelve formal Architecture Decision Records (`ADR-001` through `ADR-012`) documenting design rationale, rejected alternatives, and operational trade-offs across the dataset, financial engine, agents, governance, messaging, UI, and containers |
| [02_API_And_Governance_Specification.md](02_API_And_Governance_Specification.md) | Complete REST and RFC 8895 SSE endpoint contracts, read-only security guarantees, canonical `POL-001`–`POL-012` policy catalog, `ProofCarryingTrade` digest verification, HMAC authorization, and `AuditLedger` integrity proofs |
| [03_User_Guide_And_System_Capabilities.md](03_User_Guide_And_System_Capabilities.md) | Functional walkthrough of what the system produces and what users observe across the 50 client accounts, all five Control Tower views, live SSE streaming, and the autonomous **Run Sim** workflow |
| [04_UI_UX_Design_System.md](04_UI_UX_Design_System.md) | Light Steel + Steel Blue dual-theme token specification, `Inter` + `IBM Plex Mono` typography scale, tabular alignment rules, and five-view wireframes |
| [05_Empirical_Evaluation_Dossier.md](05_Empirical_Evaluation_Dossier.md) | Anti-loophole evaluation methodology (`PRR` & 4-part `MPI`), `50 x 500` dual-mode Kafka/Memory parity, `Config A/B/C` comparative benchmarks, 5-variant controlled ablations, `24 / 24` Scenario Oracle results, and clean-checkout runtime telemetry |
| [06_Operations_And_Verification_Runbook.md](06_Operations_And_Verification_Runbook.md) | Deployment prerequisites, environment configuration, single-command orchestration (`make run`, `.\make.bat run`, Docker Compose), five verification gates, and operational troubleshooting playbook |

---

## Companion Project Specifications

- **Master Solution Blueprint:** [APMS_Solution_Specification.md](../APMS_Solution_Specification.md)
- **Dataset Specification Suite:** [dataset_specification/README.md](../dataset_specification/README.md) (`00_Dataset_Scope_And_Definitions.md` through `04_Validation_Metrics_And_Oracle_Spec.md`)
- **Engineering Delivery & SDLC Plans:** [docs/delivery/APMS_Deliverables_Plan.md](delivery/APMS_Deliverables_Plan.md), [docs/delivery/MAS_SDLC_Plan.md](delivery/MAS_SDLC_Plan.md), [docs/delivery/Track3_SDLC_Plan.md](delivery/Track3_SDLC_Plan.md)
- **Executive Technical Report:** [SUBMISSION.md](../SUBMISSION.md)
