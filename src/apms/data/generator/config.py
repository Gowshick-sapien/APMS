"""Deterministic configuration loader, matrix verifier, calendar builder, and seed orchestrator."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import yaml  # type: ignore[import-untyped]

from apms.data.schemas import GeneratorConfigSpec

DEFAULT_CONFIG_PATH = Path("datasets/generator_config/default_v1.yaml")

SEED_DOMAINS: tuple[str, ...] = (
    "INSTRUMENT",
    "CLIENT",
    "PORTFOLIO",
    "MARKET_FACTOR",
    "IDIOSYNCRATIC",
    "EVENT",
    "SCENARIO",
)


@dataclass(frozen=True)
class SeedOrchestrator:
    """Provides domain-isolated deterministic numpy RNG streams keyed by SHA-256 sub-seeds."""

    root_seed: int
    derived_sub_seeds: dict[str, int]
    _generators: dict[str, np.random.Generator] = field(default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        expected = GeneratorConfigSpec.derive_sub_seeds(self.root_seed)
        if self.derived_sub_seeds != expected:
            raise ValueError("derived_sub_seeds mismatch against deterministic SHA-256 derivation.")

    def rng(self, domain: str) -> np.random.Generator:
        """Return isolated numpy Generator for domain, creating it once on first access."""
        if domain not in self.derived_sub_seeds:
            raise KeyError(f"Unknown RNG seed domain: {domain}")
        if domain not in self._generators:
            self._generators[domain] = np.random.default_rng(self.derived_sub_seeds[domain])
        return self._generators[domain]

    def fresh_rng(self, domain: str) -> np.random.Generator:
        """Return a fresh numpy Generator reset to the domain's deterministic initial state."""
        if domain not in self.derived_sub_seeds:
            raise KeyError(f"Unknown RNG seed domain: {domain}")
        return np.random.default_rng(self.derived_sub_seeds[domain])


def _validate_correlation_matrix(regime_name: str, matrix_raw: list[list[float]]) -> None:
    """Enforce symmetry, unit diagonal, and strict positive definiteness (min_eig >= 1e-4)."""
    mat = np.asarray(matrix_raw, dtype=np.float64)
    if mat.shape != (6, 6):
        raise ValueError(f"{regime_name} correlation matrix shape {mat.shape} != (6, 6).")
    if not np.allclose(mat, mat.T, atol=1e-12):
        raise ValueError(f"{regime_name} correlation matrix is not symmetric.")
    if not np.allclose(np.diag(mat), np.ones(6), atol=1e-12):
        raise ValueError(f"{regime_name} correlation matrix must have unit diagonal.")
    min_eig = float(np.linalg.eigvalsh(mat).min())
    if min_eig < 1e-4:
        raise ValueError(f"{regime_name} correlation matrix fails strict PD check: min_eig={min_eig:.6f}")


def _validate_config_invariants(spec: GeneratorConfigSpec) -> None:
    expected_seeds = GeneratorConfigSpec.derive_sub_seeds(spec.root_seed)
    if spec.derived_sub_seeds != expected_seeds:
        raise ValueError("Config derived_sub_seeds do not match SHA-256(f'{root_seed}:{domain}').")

    # Verify contiguous, non-overlapping regime blocks covering 1..num_sessions.
    sorted_regimes = sorted(spec.regimes, key=lambda r: r.start_session)
    cursor = 1
    for reg in sorted_regimes:
        if reg.start_session != cursor or reg.end_session < reg.start_session:
            raise ValueError(
                f"Regime {reg.regime} ({reg.start_session}..{reg.end_session}) breaks contiguity at {cursor}."
            )
        _validate_correlation_matrix(reg.regime, reg.correlation_matrix)
        cursor = reg.end_session + 1
    if cursor != spec.num_sessions + 1:
        raise ValueError(f"Regime schedule covers up to {cursor - 1}, expected {spec.num_sessions}.")

    # Verify non-overlapping chronological evaluation splits covering 1..num_sessions.
    for split_name in ("dev", "val", "eval"):
        if split_name not in spec.splits:
            raise ValueError(f"Missing required chronological split: {split_name}")
    dev_s, dev_e = spec.splits["dev"]
    val_s, val_e = spec.splits["val"]
    eval_s, eval_e = spec.splits["eval"]
    if not (dev_s == 1 and dev_e + 1 == val_s and val_e + 1 == eval_s and eval_e == spec.num_sessions):
        raise ValueError(f"Splits {spec.splits} must contiguously cover 1..{spec.num_sessions}.")

    # Verify 17 unique discrete events inside 1..num_sessions.
    event_ids = [ev.event_id for ev in spec.discrete_events]
    if len(event_ids) != 17 or len(set(event_ids)) != 17:
        raise ValueError(f"Expected exactly 17 unique discrete_events, got {len(event_ids)}.")
    if any(not (1 <= ev.sim_session <= spec.num_sessions) for ev in spec.discrete_events):
        raise ValueError("Discrete event sim_session falls outside 1..num_sessions.")


def compute_normalized_file_sha256(path: Path) -> str:
    """Compute cross-OS deterministic SHA-256 hash normalizing CRLF to LF."""
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest()


def load_generator_config(config_path: Path = DEFAULT_CONFIG_PATH) -> tuple[GeneratorConfigSpec, str]:
    """Load, strictly validate, and checksum the synthetic dataset generator config YAML."""
    raw_bytes = config_path.read_bytes().replace(b"\r\n", b"\n")
    config_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    parsed = yaml.safe_load(raw_bytes.decode("utf-8"))
    spec = GeneratorConfigSpec.model_validate(parsed)
    _validate_config_invariants(spec)
    return spec, config_sha256


def build_business_calendar(start_date_str: str, num_sessions: int) -> list[str]:
    """Map sim_session=0 to start_date and sessions 1..num_sessions to Mon-Fri ISO dates."""
    current = date.fromisoformat(start_date_str)
    dates = [current.isoformat()]
    while len(dates) <= num_sessions:
        current += timedelta(days=1)
        if current.weekday() < 5:
            dates.append(current.isoformat())
    return dates
