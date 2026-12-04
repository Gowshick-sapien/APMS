"""Simulation unit tests for Deliverable D1.1 generator configuration and seed orchestrator."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from apms.data.generator.cli import inspect_generator_plan
from apms.data.generator.config import (
    DEFAULT_CONFIG_PATH,
    SEED_DOMAINS,
    SeedOrchestrator,
    build_business_calendar,
    load_generator_config,
)


def test_load_default_generator_config_and_matrix_pd() -> None:
    spec, config_sha256 = load_generator_config(DEFAULT_CONFIG_PATH)
    assert spec.data_schema_version == "1.0.0"
    assert spec.root_seed == 20261203
    assert spec.base_currency == "INR"
    assert spec.start_date == "2025-01-01"
    assert spec.num_clients == 50
    assert spec.num_instruments == 36
    assert spec.num_sessions == 500
    assert len(config_sha256) == 64
    assert len(spec.regimes) == 5
    assert len(spec.discrete_events) == 17

    expected_min_eigs = {
        "NORMAL": 0.2210,
        "BULLISH": 0.2585,
        "HIGH_INFLATION_RATE_HIKE": 0.1919,
        "CREDIT_LIQUIDITY_STRESS": 0.1195,
        "RECOVERY": 0.2461,
    }
    for reg in spec.regimes:
        mat = np.asarray(reg.correlation_matrix, dtype=np.float64)
        min_eig = float(np.linalg.eigvalsh(mat).min())
        assert min_eig >= 0.11
        assert abs(min_eig - expected_min_eigs[reg.regime]) < 1e-3


def test_seed_orchestrator_domain_isolation_and_determinism() -> None:
    spec, _ = load_generator_config(DEFAULT_CONFIG_PATH)
    orch_a = SeedOrchestrator(root_seed=spec.root_seed, derived_sub_seeds=spec.derived_sub_seeds)
    orch_b = SeedOrchestrator(root_seed=spec.root_seed, derived_sub_seeds=spec.derived_sub_seeds)

    assert len(spec.derived_sub_seeds) == 7
    assert set(spec.derived_sub_seeds.keys()) == set(SEED_DOMAINS)
    assert len(set(spec.derived_sub_seeds.values())) == 7

    # Perturbing CLIENT RNG draws must never alter MARKET_FACTOR draws.
    _ = orch_a.rng("CLIENT").normal(size=5000)
    market_a = orch_a.rng("MARKET_FACTOR").normal(size=12)
    market_b = orch_b.rng("MARKET_FACTOR").normal(size=12)
    assert np.array_equal(market_a, market_b)

    with pytest.raises(KeyError):
        orch_a.rng("UNKNOWN_DOMAIN")


def test_business_calendar_501_mon_fri_dates() -> None:
    dates = build_business_calendar("2025-01-01", 500)
    assert len(dates) == 501
    assert dates[0] == "2025-01-01"
    assert dates[1] == "2025-01-02"
    assert dates[-1] == "2026-12-02"
    for d_str in dates[1:]:
        assert date.fromisoformat(d_str).weekday() < 5


def test_cli_repeated_invocations_produce_identical_digests() -> None:
    p1 = subprocess.run(
        [sys.executable, "-m", "apms.data.generator.cli", "--config", str(DEFAULT_CONFIG_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    p2 = subprocess.run(
        [sys.executable, "-m", "apms.data.generator.cli", "--config", str(DEFAULT_CONFIG_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p1.returncode == 0, p1.stderr
    assert p2.returncode == 0, p2.stderr
    assert p1.stdout == p2.stdout

    payload = json.loads(p1.stdout)
    direct = inspect_generator_plan(Path(DEFAULT_CONFIG_PATH))
    assert payload["config_sha256"] == direct["config_sha256"]
    assert payload["plan_sha256"] == direct["plan_sha256"]
    assert payload["counts"]["snapshots"] == 501
