"""Validation suite orchestrator and immutable manifest generator (Deliverable D1.5)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd  # type: ignore[import-untyped]

from apms.data.generator.config import (
    DEFAULT_CONFIG_PATH,
    compute_normalized_file_sha256,
    load_generator_config,
)
from apms.data.schemas import (
    ArtifactDigestEntry,
    ClientsFile,
    DatasetManifest,
    InitialPortfoliosFile,
    InstrumentCatalogFile,
    ScenarioOracleFile,
)
from apms.data.validation.accounting import run_accounting_checks
from apms.data.validation.cross_domain import run_cross_domain_checks
from apms.data.validation.financial import run_financial_checks
from apms.data.validation.statistical import run_statistical_checks
from apms.data.validation.structural import ValidationCheckResult, run_structural_checks
from apms.data.validation.temporal import run_temporal_checks
from apms.governance.schemas import canonical_json_dumps

DEFAULT_DATASET_DIR = Path("datasets")


class DatasetValidationError(RuntimeError):
    """Raised when one or more Track 1 validation gates fail."""


def _artifact_sha256(path: Path) -> str:
    if path.suffix == ".parquet":
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return compute_normalized_file_sha256(path)


def validate_dataset_directory(
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    config_path: Path = DEFAULT_CONFIG_PATH,
    *,
    write_manifest: bool = True,
    require_scenarios: bool = False,
) -> tuple[list[ValidationCheckResult], DatasetManifest]:
    """Run all 5 validation layers + corporate-action accounting checks and emit manifest.json."""
    spec, config_sha256 = load_generator_config(config_path)

    instruments_path = dataset_dir / "instruments" / "instruments_v1.json"
    clients_path = dataset_dir / "clients" / "clients_v1.json"
    portfolios_path = dataset_dir / "clients" / "initial_portfolios_v1.json"
    macro_path = dataset_dir / "market" / "macro_snapshots_v1.parquet"
    quotes_path = dataset_dir / "market" / "instrument_quotes_v1.parquet"
    events_path = dataset_dir / "market" / "market_events_v1.json"
    scenarios_path = dataset_dir / "scenarios" / "oracle_scenarios_v1.json"

    catalog = InstrumentCatalogFile.model_validate(json.loads(instruments_path.read_text(encoding="utf-8")))
    clients_file = ClientsFile.model_validate(json.loads(clients_path.read_text(encoding="utf-8")))
    portfolios_file = InitialPortfoliosFile.model_validate(json.loads(portfolios_path.read_text(encoding="utf-8")))
    macro_df = pd.read_parquet(macro_path)
    quotes_df = pd.read_parquet(quotes_path)
    events_raw: list[dict[str, Any]] = json.loads(events_path.read_text(encoding="utf-8"))["events"]

    scenarios_file: ScenarioOracleFile | None = None
    if scenarios_path.exists():
        scenarios_file = ScenarioOracleFile.model_validate(json.loads(scenarios_path.read_text(encoding="utf-8")))
    elif require_scenarios:
        raise DatasetValidationError(f"Missing required Scenario Oracle artifact: {scenarios_path}")

    results: list[ValidationCheckResult] = []
    struct_results = run_structural_checks(
        spec,
        catalog,
        clients_file,
        portfolios_file,
        macro_df,
        quotes_df,
        events_raw,
        scenarios_file,
    )
    results.extend(struct_results)
    if any(not r.passed for r in struct_results):
        failed_str = "; ".join(f"{r.metric_id}({r.detail})" for r in struct_results if not r.passed)
        raise DatasetValidationError(f"Dataset validation failed structural gate(s): {failed_str}")

    results.extend(run_financial_checks(catalog, macro_df, quotes_df))
    results.extend(run_statistical_checks(spec, clients_file, macro_df, quotes_df))
    results.extend(run_temporal_checks(spec, macro_df, quotes_df))
    results.extend(run_cross_domain_checks(catalog, clients_file, portfolios_file, quotes_df))
    results.extend(run_accounting_checks(spec, catalog, quotes_df))

    failed = [r for r in results if not r.passed]
    if failed:
        details = "; ".join(f"{r.metric_id}({r.detail})" for r in failed)
        raise DatasetValidationError(f"Dataset validation failed {len(failed)} gate(s): {details}")

    artifact_paths: list[tuple[str, Path]] = [
        ("instruments/instruments_v1.json", instruments_path),
        ("clients/clients_v1.json", clients_path),
        ("clients/initial_portfolios_v1.json", portfolios_path),
        ("market/macro_snapshots_v1.parquet", macro_path),
        ("market/instrument_quotes_v1.parquet", quotes_path),
        ("market/market_events_v1.json", events_path),
    ]
    if scenarios_path.exists():
        artifact_paths.append(("scenarios/oracle_scenarios_v1.json", scenarios_path))

    artifacts: dict[str, ArtifactDigestEntry] = {}
    for rel_key, abs_path in artifact_paths:
        artifacts[rel_key] = ArtifactDigestEntry(
            path=f"datasets/{rel_key}",
            sha256=_artifact_sha256(abs_path),
            bytes=abs_path.stat().st_size,
        )

    content_hash_input = {k: artifacts[k].sha256 for k in sorted(artifacts)}
    dataset_content_sha256 = hashlib.sha256(canonical_json_dumps(content_hash_input).encode("utf-8")).hexdigest()

    summary_by_layer: dict[str, str] = {}
    for r in results:
        summary_by_layer[r.layer] = "PASS"

    counts: dict[str, int] = {
        "clients": len(clients_file.clients),
        "mandates": len(clients_file.mandates),
        "issuers": len(catalog.issuers),
        "instruments": len(catalog.instruments),
        "macro_rows": len(macro_df),
        "quote_rows": len(quotes_df),
        "events": len(events_raw),
        "scenarios": len(scenarios_file.scenarios) if scenarios_file is not None else 0,
    }

    manifest = DatasetManifest(
        data_schema_version=spec.data_schema_version,
        generator_version="1.0.0",
        config_sha256=config_sha256,
        root_seed=spec.root_seed,
        derived_sub_seeds=spec.derived_sub_seeds,
        counts=counts,
        artifacts=artifacts,
        dataset_content_sha256=dataset_content_sha256,
        validation_summary=summary_by_layer,
        generated_utc=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    if write_manifest:
        manifest_path = dataset_dir / "manifest.json"
        serialized = json.dumps(manifest.model_dump(mode="json"), indent=2) + "\n"
        manifest_path.write_bytes(serialized.encode("utf-8"))

    return results, manifest
