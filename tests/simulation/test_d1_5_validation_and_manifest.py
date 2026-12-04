"""Simulation tests for Deliverable D1.5 validation gates, manifest determinism, and corruption failure."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

from apms.data.generator.config import DEFAULT_CONFIG_PATH
from apms.data.schemas import DatasetManifest
from apms.data.validation.runner import (
    DEFAULT_DATASET_DIR,
    DatasetValidationError,
    validate_dataset_directory,
)


def test_full_validation_suite_passes_and_manifest_matches() -> None:
    results, manifest = validate_dataset_directory(
        dataset_dir=DEFAULT_DATASET_DIR,
        config_path=DEFAULT_CONFIG_PATH,
        write_manifest=False,
    )
    assert len(results) == 27
    assert all(r.passed for r in results)
    assert manifest.validation_summary == {
        "structural": "PASS",
        "financial": "PASS",
        "statistical": "PASS",
        "temporal": "PASS",
        "cross_domain": "PASS",
        "accounting": "PASS",
    }

    disk_manifest = DatasetManifest.model_validate(
        json.loads((DEFAULT_DATASET_DIR / "manifest.json").read_text(encoding="utf-8"))
    )
    assert disk_manifest.dataset_content_sha256 == manifest.dataset_content_sha256
    assert "manifest.json" not in disk_manifest.artifacts


def test_negative_corruption_fails_validation(tmp_path: Path) -> None:
    # Copy dataset artifacts into an isolated temp folder and verify corruption aborts cleanly.
    work = tmp_path / "datasets"
    for sub in ("instruments", "clients", "market"):
        shutil.copytree(DEFAULT_DATASET_DIR / sub, work / sub)

    # Corrupt dirty_price identity on one quote row -> must trigger VAL-FIN-02 failure.
    q_path = work / "market" / "instrument_quotes_v1.parquet"
    df = pd.read_parquet(q_path)
    df.loc[df["sim_session"] == 1, "dirty_price"] = df.loc[df["sim_session"] == 1, "dirty_price"] + 5.0
    df.to_parquet(q_path, index=False)

    with pytest.raises(DatasetValidationError, match="VAL-FIN-02"):
        validate_dataset_directory(dataset_dir=work, config_path=DEFAULT_CONFIG_PATH, write_manifest=False)

    # Restore valid quotes and corrupt cardinality -> must trigger VAL-STR-03 failure.
    shutil.copy2(DEFAULT_DATASET_DIR / "market" / "instrument_quotes_v1.parquet", q_path)
    df_trim = pd.read_parquet(q_path).iloc[:-1]
    df_trim.to_parquet(q_path, index=False)

    with pytest.raises(DatasetValidationError, match="VAL-STR-03"):
        validate_dataset_directory(dataset_dir=work, config_path=DEFAULT_CONFIG_PATH, write_manifest=False)
