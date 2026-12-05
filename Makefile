EVENT_BUS_BACKEND ?= kafka
SESSIONS ?= 500
BENCHMARK_SESSIONS ?= 30
SIMULATION_RUN_ID ?= RUN-V1-20261203

.PHONY: help build run test down clean

ifneq (,$(findstring mingw32-make,$(MAKE)))
help:
	@powershell -NoProfile -ExecutionPolicy Bypass -File scripts/apms.ps1 help

build:
	@powershell -NoProfile -ExecutionPolicy Bypass -File scripts/apms.ps1 build -Backend $(EVENT_BUS_BACKEND)

run:
	@powershell -NoProfile -ExecutionPolicy Bypass -File scripts/apms.ps1 run -Backend $(EVENT_BUS_BACKEND) -Sessions $(SESSIONS) -BenchmarkSessions $(BENCHMARK_SESSIONS) -RunId $(SIMULATION_RUN_ID)

test:
	@powershell -NoProfile -ExecutionPolicy Bypass -File scripts/apms.ps1 test

down:
	@powershell -NoProfile -ExecutionPolicy Bypass -File scripts/apms.ps1 down

clean:
	@powershell -NoProfile -ExecutionPolicy Bypass -File scripts/apms.ps1 clean

else
SHELL := /bin/sh
.ONESHELL:

ifeq ($(EVENT_BUS_BACKEND),kafka)
COMPOSE_PROFILE_FLAGS := --profile kafka
INFRA_SERVICES := postgres kafka
else
COMPOSE_PROFILE_FLAGS :=
INFRA_SERVICES := postgres
endif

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
	@set -eu; \
	mkdir -p reports; \
	export EVENT_BUS_BACKEND="$(EVENT_BUS_BACKEND)"; \
	export SIMULATION_RUN_ID="$(SIMULATION_RUN_ID)"; \
	T_START=$$(date +%s); \
	docker compose $(COMPOSE_PROFILE_FLAGS) build app; \
	T_BUILD=$$(date +%s); \
	docker compose $(COMPOSE_PROFILE_FLAGS) up -d --wait $(INFRA_SERVICES); \
	T_INFRA=$$(date +%s); \
	docker compose $(COMPOSE_PROFILE_FLAGS) run --rm --no-deps app sh -c "alembic upgrade head && python -m apms.main pipeline --sessions $(SESSIONS) --reset --run-id $(SIMULATION_RUN_ID) --backend $(EVENT_BUS_BACKEND) --benchmark-sessions $(BENCHMARK_SESSIONS) --report-dir /app/reports"; \
	T_PIPE=$$(date +%s); \
	docker compose $(COMPOSE_PROFILE_FLAGS) up -d --wait app; \
	T_UI=$$(date +%s); \
	BUILD_SEC=$$((T_BUILD - T_START)); \
	INFRA_SEC=$$((T_INFRA - T_BUILD)); \
	PIPE_SEC=$$((T_PIPE - T_INFRA)); \
	UI_SEC=$$((T_UI - T_PIPE)); \
	TOTAL_SEC=$$((T_UI - T_START)); \
	RUNTIME_ONLY_SEC=$$((T_UI - T_BUILD)); \
	docker compose $(COMPOSE_PROFILE_FLAGS) exec -T app python -c "import json, pathlib; p = pathlib.Path('/app/reports/last_run_runtime.json'); d = {'event_bus_backend': '$(EVENT_BUS_BACKEND)', 'simulation_run_id': '$(SIMULATION_RUN_ID)', 'sessions': $(SESSIONS), 'benchmark_sessions': $(BENCHMARK_SESSIONS), 'build_sec': $$BUILD_SEC, 'containers_health_sec': $$INFRA_SEC, 'pipeline_sim_eval_sec': $$PIPE_SEC, 'reports_ui_ready_sec': $$UI_SEC, 'runtime_without_cold_build_sec': $$RUNTIME_ONLY_SEC, 'total_duration_sec': $$TOTAL_SEC, 'within_sla_180s': $$TOTAL_SEC <= 180}; p.write_text(json.dumps(d, indent=2) + '\n', encoding='utf-8'); print(json.dumps(d, indent=2))"

test:
	@set -eu; \
	export EVENT_BUS_BACKEND=kafka; \
	docker compose --profile kafka --profile test build tester; \
	docker compose --profile kafka up -d --wait postgres kafka; \
	docker compose --profile kafka --profile test run --rm tester pytest -v

down:
	docker compose --profile kafka --profile test down

clean:
	docker compose --profile kafka --profile test down -v --remove-orphans
endif
