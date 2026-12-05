SHELL := /usr/bin/env bash
.ONESHELL:

EVENT_BUS_BACKEND ?= kafka
SESSIONS ?= 500
BENCHMARK_SESSIONS ?= 30
SIMULATION_RUN_ID ?= RUN-V1-20261203

ifeq ($(EVENT_BUS_BACKEND),kafka)
COMPOSE_PROFILE_FLAGS := --profile kafka
INFRA_SERVICES := postgres kafka
else
COMPOSE_PROFILE_FLAGS :=
INFRA_SERVICES := postgres
endif

.PHONY: help build run test down clean

help:
	@echo "APMS Orchestration Targets:"
	@echo "  make build  - Build multi-stage production and test Docker images"
	@echo "  make run    - Start infra, migrate, load dataset, run 500-session sim + eval, launch UI on :8000"
	@echo "  make test   - Execute full pytest suite inside clean tester container against live infra"
	@echo "  make down   - Stop and remove running containers"
	@echo "  make clean  - Stop containers and remove persistent Postgres/Kafka volumes"

build:
	docker compose $(COMPOSE_PROFILE_FLAGS) --profile test build

run:
	@set -euo pipefail; \
	mkdir -p reports; \
	export EVENT_BUS_BACKEND="$(EVENT_BUS_BACKEND)"; \
	export SIMULATION_RUN_ID="$(SIMULATION_RUN_ID)"; \
	T_START=$$(date +%s); \
	docker compose $(COMPOSE_PROFILE_FLAGS) build app; \
	docker compose $(COMPOSE_PROFILE_FLAGS) up -d --wait $(INFRA_SERVICES); \
	T_INFRA=$$(date +%s); \
	docker compose $(COMPOSE_PROFILE_FLAGS) run --rm --no-deps app sh -c "alembic upgrade head && python -m apms.main load-dataset --reset"; \
	T_LOAD=$$(date +%s); \
	docker compose $(COMPOSE_PROFILE_FLAGS) run --rm --no-deps app python -m apms.main simulate --sessions $(SESSIONS) --reset --run-id $(SIMULATION_RUN_ID) --backend $(EVENT_BUS_BACKEND); \
	T_SIM=$$(date +%s); \
	docker compose $(COMPOSE_PROFILE_FLAGS) run --rm --no-deps app python -m apms.main evaluate --run-id $(SIMULATION_RUN_ID) --include-scenarios --include-benchmarks --benchmark-sessions $(BENCHMARK_SESSIONS) --report-dir /app/reports; \
	T_EVAL=$$(date +%s); \
	docker compose $(COMPOSE_PROFILE_FLAGS) up -d --wait app; \
	T_UI=$$(date +%s); \
	INFRA_SEC=$$((T_INFRA - T_START)); \
	LOAD_SEC=$$((T_LOAD - T_INFRA)); \
	SIM_SEC=$$((T_SIM - T_LOAD)); \
	EVAL_SEC=$$((T_EVAL - T_SIM)); \
	UI_SEC=$$((T_UI - T_EVAL)); \
	TOTAL_SEC=$$((T_UI - T_START)); \
	docker compose $(COMPOSE_PROFILE_FLAGS) exec -T app python -c "import json, pathlib; p = pathlib.Path('/app/reports/benchmark_runtime.json'); d = {'event_bus_backend': '$(EVENT_BUS_BACKEND)', 'simulation_run_id': '$(SIMULATION_RUN_ID)', 'sessions': $(SESSIONS), 'benchmark_sessions': $(BENCHMARK_SESSIONS), 'containers_health_sec': $$INFRA_SEC, 'migrate_load_sec': $$LOAD_SEC, 'simulation_500_sec': $$SIM_SEC, 'evaluation_suite_sec': $$EVAL_SEC, 'reports_ui_ready_sec': $$UI_SEC, 'total_duration_sec': $$TOTAL_SEC, 'within_sla_180s': $$TOTAL_SEC <= 180}; p.write_text(json.dumps(d, indent=2) + '\n', encoding='utf-8'); print(json.dumps(d, indent=2))"

test:
	@set -euo pipefail; \
	export EVENT_BUS_BACKEND=kafka; \
	docker compose --profile kafka --profile test build tester; \
	docker compose --profile kafka up -d --wait postgres kafka; \
	docker compose --profile kafka --profile test run --rm tester pytest -v

down:
	docker compose --profile kafka --profile test down

clean:
	docker compose --profile kafka --profile test down -v --remove-orphans
