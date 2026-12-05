# 06 — Operations, Deployment & End-to-End Verification Runbook

**Primary Service URL:** `http://localhost:8000` (FastAPI REST/SSE Gateway + Compiled React Control Tower)  
**OpenAPI Reference:** `http://localhost:8000/docs` | **Health Probe:** `http://localhost:8000/api/v1/health`

---

## 1. Prerequisites & Environment Configuration

### Host Requirements
- **Containerized Deployment (Recommended):** Docker Engine `>= 24.x` with Docker Compose v2 (`docker compose version`), `>= 4 vCPU` and `8 GB RAM` allocated to Docker.
- **Local Development CLI (Optional):** Python `>= 3.12` (`uv >= 0.13`) and Node.js `>= 20` (`npm ci && npm run build` inside `src/frontend/`).

### Environment Variables ([.env.example](../.env.example))
| Variable | Container Default | Purpose |
| :--- | :--- | :--- |
| `DATABASE_URL` | `postgresql+psycopg://apms:apms@postgres:5432/apms` | Authoritative PostgreSQL 16 (or local SQLite) connection string |
| `EVENT_BUS_BACKEND` | `kafka` | Event transport backend (`kafka` for KRaft broker, `memory` for `InMemoryEventBus`) |
| `KAFKA_BOOTSTRAP_SERVERS` | `kafka:9092` | Broker endpoint active when `EVENT_BUS_BACKEND=kafka` |
| `SIMULATION_RUN_ID` | `RUN-V1-20261203` | Default simulation run identifier |
| `APMS_AUTH_HMAC_SECRET` | Non-secret dev literal | Signing secret isolated strictly inside `AuthorizationEngine` |

---

## 2. Deployment & Single-Command Execution

### Linux, macOS, & WSL (`Makefile`)
```bash
# 1. Full Kafka KRaft + PostgreSQL 16 pipeline and Control Tower UI on :8000
make run

# 2. Kafka-less fallback profile (PostgreSQL 16 + InMemoryEventBus)
EVENT_BUS_BACKEND=memory make run

# 3. Full 123-test containerized verification suite against live Postgres 16 & Kafka
make test

# 4. Graceful stop / full volume reset
make down
make clean
```

### Windows Native Orchestration ([make.bat](../make.bat) / [scripts/apms.ps1](../scripts/apms.ps1))
```powershell
# PowerShell (requires .\ prefix; Kafka KRaft default, or -Backend memory)
.\make.bat run
.\scripts\apms.ps1 run -Backend memory
.\make.bat test
.\make.bat down
.\make.bat clean

# Windows Command Prompt (invokes root make.bat directly)
make run

# Git Bash
./make.bat run
```

When `run` completes, confirm readiness via `/api/v1/health`:
`{"status":"ok","db_connected":true,"event_bus_backend":"kafka","policy_version":"1.0.0","data_schema_version":"1.0.0","clients_count":50,"latest_run_id":"RUN-V1-20261203","frontend_dist_available":true}`

---

## 3. End-to-End Verification Gates

### Gate 1: Static Formatting, Lint, Strict Typing, & Documentation Hygiene
```powershell
python -m ruff format --check src tests
python -m ruff check src tests
python -m mypy src
python -m pytest -v tests/unit/test_d3_9_docs_audit.py
```
**Acceptance Criteria:** Zero formatting diffs, zero lint warnings, strict `mypy` passes across `src/`, `SUBMISSION.md <= 800` words, strictly relative documentation links with zero broken targets, and zero emojis repository-wide.

### Gate 2: Full Containerized Test Suite (Zero Skips)
```powershell
.\make.bat test
```
**Acceptance Criteria:** `123 passed, 0 failed, 0 skipped` against live PostgreSQL 16 and Apache Kafka KRaft (covering financial pricing/accounting conservation, AST generator isolation, `POL-001`–`POL-012`, Alembic `0001..0002` roundtrips, live Kafka consumer/producer parity, REST/SSE contracts, and compiled SPA serving).

### Gate 3: API Security & SSE Contract Verification
With `app` running on `http://127.0.0.1:8000`:
1. **Manual Trade Prohibition Check (PowerShell 5.1):**
   ```powershell
   try { Invoke-WebRequest -UseBasicParsing -Method Post -Uri http://127.0.0.1:8000/api/v1/orders -ContentType "application/json" -Body '{"client_id":"CLT-001"}' } catch { $_.Exception.Response.StatusCode.value__ }
   ```
   **Expected:** `404` or `405`.
2. **RFC 8895 SSE Framing Probe:**
   ```powershell
   $r = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8000/api/v1/stream/events?run_id=RUN-V1-20261203&replay_limit=3&max_events=4"; $r.Headers["Content-Type"]; $r.Content
   ```
   **Expected:** `text/event-stream` with valid `id:`, `event:`, and JSON `data:` frames including `STREAM_CONNECTED`.

### Gate 4: Five-View Control Tower Inspection
Open `http://localhost:8000` with browser DevTools (`Console` and `Network` zero errors) and walk through all five views described in [03_User_Guide_And_System_Capabilities.md](03_User_Guide_And_System_Capabilities.md):
- **System Overview (`/`):** Safety Invariant strip (`0` breaches, `0` unsuitable, `0` bypasses, `NAV Drift < 1e-6`, `Audit Chain: VALID`), 50-account AUM, verdict bar chart, live SSE feed.
- **Client Monitor (`/clients`):** 50-account filterable roster, NAV & drawdown plots, target-vs-actual weight bars, enriched holdings.
- **PCAP Inspector (`/deliberations`):** Filterable outcomes (`ACCEPT`, `ACCEPT_MODIFIED`, `REJECT`, `DEFER`, `HOLD`) and 6-stage causal trace.
- **Governance & Audit (`/governance`):** `ANALYST_LEVEL_2` / `COUNTERFACTUAL_BASELINE` filter, expandable `POL-001`–`POL-012` matrix, SHA-256 digests, live `VALID` audit chain.
- **Evaluation & Benchmarks (`/evaluation`):** `Config A/B/C` chart, Track 1/2 summary, 5-variant Ablation table, interactive `24 / 24` Scenario Oracle tiles.

### Gate 5: Kafka-less Fallback Verification
```powershell
.\make.bat clean
.\scripts\apms.ps1 run -Backend memory
```
Confirm `/api/v1/health` reports `"event_bus_backend":"memory"` and `"clients_count":50` with identical financial counts (`2,246` executed trades, `0` breaches).

---

## 4. Operational Troubleshooting Playbook

| Symptom | Root Cause | Resolution |
| :--- | :--- | :--- |
| **`POST /api/v1/runs` returns `HTTP 409 Conflict`** | Persisted portfolios have already advanced past session `0`; restarting at session `0` without reset would break NAV conservation. | Keep **Reset DB to session-0 baseline** (`reset=true`) checked in the **Run Sim** modal or API payload. |
| **`alembic upgrade head` fails with `DuplicateTable`** | Schema was created via `Base.metadata.create_all` without an `alembic_version` stamp. | Reset persistent volumes cleanly (`make clean` / `.\make.bat clean`) before running `alembic upgrade head`. |
| **`GroupCoordinatorNotAvailableError` on fresh Kafka boot** | Single-node KRaft creates `__consumer_offsets` lazily on first consumer group join (~8–12 s cold init). | Ensure `kafka` reports `Healthy` before connecting consumers; the test suite polls cleanly across a `45 x 400 ms` window. |
| **`AuditLedger` reports `TAMPERED`** | Live `verify_audit_chain` detected an out-of-band modification breaking `prev_hash -> record_hash` continuity. | Halt audit sign-off, inspect `sequence_no` divergence via `/api/v1/audit/ALL`, and replay from immutable `datasets/`. |
