"""Standalone CLI entrypoint for deterministic dataset configuration and generation."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from apms.data.generator.clients import build_and_write_clients
from apms.data.generator.config import (
    DEFAULT_CONFIG_PATH,
    SeedOrchestrator,
    build_business_calendar,
    load_generator_config,
)
from apms.data.generator.instruments import build_and_write_instruments
from apms.data.generator.market import build_and_write_market
from apms.data.generator.portfolios import build_and_write_initial_portfolios
from apms.data.generator.scenarios import build_and_write_scenarios
from apms.data.validation.runner import validate_dataset_directory
from apms.governance.schemas import canonical_json_dumps


def inspect_generator_plan(config_path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Validate configuration, derive isolated domain seeds, and compute canonical plan digest."""
    spec, config_sha256 = load_generator_config(config_path)
    orchestrator = SeedOrchestrator(
        root_seed=spec.root_seed,
        derived_sub_seeds=spec.derived_sub_seeds,
    )
    calendar = build_business_calendar(spec.start_date, spec.num_sessions)

    # Consume zero draws on underlying RNG streams while verifying all 7 streams instantiate cleanly.
    stream_check = {domain: orchestrator.rng(domain) is not None for domain in spec.derived_sub_seeds}

    summary: dict[str, Any] = {
        "data_schema_version": spec.data_schema_version,
        "config_sha256": config_sha256,
        "root_seed": spec.root_seed,
        "derived_sub_seeds": spec.derived_sub_seeds,
        "stream_check": stream_check,
        "counts": {
            "clients": spec.num_clients,
            "instruments": spec.num_instruments,
            "sessions": spec.num_sessions,
            "snapshots": len(calendar),
            "regimes": len(spec.regimes),
            "discrete_events": len(spec.discrete_events),
        },
        "calendar_span": {
            "session_0": calendar[0],
            "session_1": calendar[1],
            "session_last": calendar[-1],
        },
    }
    plan_digest = hashlib.sha256(canonical_json_dumps(summary).encode("utf-8")).hexdigest()
    summary["plan_sha256"] = plan_digest
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="apms-data-generator",
        description="Deterministic APMS synthetic dataset configuration validator and generator CLI.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to YAML generator configuration.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("datasets"),
        help="Root directory where versioned dataset artifacts will be emitted.",
    )
    parser.add_argument(
        "--stage",
        choices=("plan", "instruments", "clients", "market", "scenarios", "validate", "all"),
        default="plan",
        help="Execution stage: plan (D1.1) .. scenarios (D1.6), validate (D1.5), or full all-stage pipeline.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.stage == "instruments":
        catalog, sha = build_and_write_instruments(
            args.config,
            args.output_dir / "instruments" / "instruments_v1.json",
        )
        out = {
            "stage": "instruments",
            "issuers": len(catalog.issuers),
            "instruments": len(catalog.instruments),
            "instruments_sha256": sha,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "scenarios":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        scen_path = args.output_dir / "scenarios" / "oracle_scenarios_v1.json"
        scen_file, s_sha = build_and_write_scenarios(args.config, inst_path, scen_path)
        out = {
            "stage": "scenarios",
            "scenarios": len(scen_file.scenarios),
            "scenarios_sha256": s_sha,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "validate":
        results, manifest = validate_dataset_directory(
            dataset_dir=args.output_dir,
            config_path=args.config,
            write_manifest=True,
        )
        out = {
            "stage": "validate",
            "checks_passed": len(results),
            "dataset_content_sha256": manifest.dataset_content_sha256,
            "validation_summary": manifest.validation_summary,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "all":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        clients_path = args.output_dir / "clients" / "clients_v1.json"
        port_path = args.output_dir / "clients" / "initial_portfolios_v1.json"
        macro_path = args.output_dir / "market" / "macro_snapshots_v1.parquet"
        quotes_path = args.output_dir / "market" / "instrument_quotes_v1.parquet"
        events_path = args.output_dir / "market" / "market_events_v1.json"
        scen_path = args.output_dir / "scenarios" / "oracle_scenarios_v1.json"

        build_and_write_instruments(args.config, inst_path)
        build_and_write_clients(args.config, inst_path, clients_path)
        build_and_write_initial_portfolios(args.config, inst_path, clients_path, port_path)
        build_and_write_market(args.config, inst_path, macro_path, quotes_path, events_path)
        build_and_write_scenarios(args.config, inst_path, scen_path)
        results, manifest = validate_dataset_directory(
            dataset_dir=args.output_dir,
            config_path=args.config,
            write_manifest=True,
            require_scenarios=True,
        )
        out = {
            "stage": "all",
            "checks_passed": len(results),
            "counts": manifest.counts,
            "dataset_content_sha256": manifest.dataset_content_sha256,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "market":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        macro_path = args.output_dir / "market" / "macro_snapshots_v1.parquet"
        quotes_path = args.output_dir / "market" / "instrument_quotes_v1.parquet"
        events_path = args.output_dir / "market" / "market_events_v1.json"
        macro_rows, quote_rows, events, hashes = build_and_write_market(
            args.config,
            inst_path,
            macro_path,
            quotes_path,
            events_path,
        )
        out = {
            "stage": "market",
            "macro_rows": len(macro_rows),
            "quote_rows": len(quote_rows),
            "events": len(events),
            **hashes,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "scenarios":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        scen_path = args.output_dir / "scenarios" / "oracle_scenarios_v1.json"
        scen_file, s_sha = build_and_write_scenarios(args.config, inst_path, scen_path)
        out = {
            "stage": "scenarios",
            "scenarios": len(scen_file.scenarios),
            "scenarios_sha256": s_sha,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "validate":
        results, manifest = validate_dataset_directory(
            dataset_dir=args.output_dir,
            config_path=args.config,
            write_manifest=True,
        )
        out = {
            "stage": "validate",
            "checks_passed": len(results),
            "dataset_content_sha256": manifest.dataset_content_sha256,
            "validation_summary": manifest.validation_summary,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "all":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        clients_path = args.output_dir / "clients" / "clients_v1.json"
        port_path = args.output_dir / "clients" / "initial_portfolios_v1.json"
        macro_path = args.output_dir / "market" / "macro_snapshots_v1.parquet"
        quotes_path = args.output_dir / "market" / "instrument_quotes_v1.parquet"
        events_path = args.output_dir / "market" / "market_events_v1.json"
        scen_path = args.output_dir / "scenarios" / "oracle_scenarios_v1.json"

        build_and_write_instruments(args.config, inst_path)
        build_and_write_clients(args.config, inst_path, clients_path)
        build_and_write_initial_portfolios(args.config, inst_path, clients_path, port_path)
        build_and_write_market(args.config, inst_path, macro_path, quotes_path, events_path)
        build_and_write_scenarios(args.config, inst_path, scen_path)
        results, manifest = validate_dataset_directory(
            dataset_dir=args.output_dir,
            config_path=args.config,
            write_manifest=True,
            require_scenarios=True,
        )
        out = {
            "stage": "all",
            "checks_passed": len(results),
            "counts": manifest.counts,
            "dataset_content_sha256": manifest.dataset_content_sha256,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "clients":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        clients_path = args.output_dir / "clients" / "clients_v1.json"
        port_path = args.output_dir / "clients" / "initial_portfolios_v1.json"
        clients_file, c_sha = build_and_write_clients(args.config, inst_path, clients_path)
        port_file, p_sha = build_and_write_initial_portfolios(args.config, inst_path, clients_path, port_path)
        out = {
            "stage": "clients",
            "clients": len(clients_file.clients),
            "mandates": len(clients_file.mandates),
            "portfolios": len(port_file.portfolios),
            "clients_sha256": c_sha,
            "initial_portfolios_sha256": p_sha,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "scenarios":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        scen_path = args.output_dir / "scenarios" / "oracle_scenarios_v1.json"
        scen_file, s_sha = build_and_write_scenarios(args.config, inst_path, scen_path)
        out = {
            "stage": "scenarios",
            "scenarios": len(scen_file.scenarios),
            "scenarios_sha256": s_sha,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "validate":
        results, manifest = validate_dataset_directory(
            dataset_dir=args.output_dir,
            config_path=args.config,
            write_manifest=True,
        )
        out = {
            "stage": "validate",
            "checks_passed": len(results),
            "dataset_content_sha256": manifest.dataset_content_sha256,
            "validation_summary": manifest.validation_summary,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "all":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        clients_path = args.output_dir / "clients" / "clients_v1.json"
        port_path = args.output_dir / "clients" / "initial_portfolios_v1.json"
        macro_path = args.output_dir / "market" / "macro_snapshots_v1.parquet"
        quotes_path = args.output_dir / "market" / "instrument_quotes_v1.parquet"
        events_path = args.output_dir / "market" / "market_events_v1.json"
        scen_path = args.output_dir / "scenarios" / "oracle_scenarios_v1.json"

        build_and_write_instruments(args.config, inst_path)
        build_and_write_clients(args.config, inst_path, clients_path)
        build_and_write_initial_portfolios(args.config, inst_path, clients_path, port_path)
        build_and_write_market(args.config, inst_path, macro_path, quotes_path, events_path)
        build_and_write_scenarios(args.config, inst_path, scen_path)
        results, manifest = validate_dataset_directory(
            dataset_dir=args.output_dir,
            config_path=args.config,
            write_manifest=True,
            require_scenarios=True,
        )
        out = {
            "stage": "all",
            "checks_passed": len(results),
            "counts": manifest.counts,
            "dataset_content_sha256": manifest.dataset_content_sha256,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "market":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        macro_path = args.output_dir / "market" / "macro_snapshots_v1.parquet"
        quotes_path = args.output_dir / "market" / "instrument_quotes_v1.parquet"
        events_path = args.output_dir / "market" / "market_events_v1.json"
        macro_rows, quote_rows, events, hashes = build_and_write_market(
            args.config,
            inst_path,
            macro_path,
            quotes_path,
            events_path,
        )
        out = {
            "stage": "market",
            "macro_rows": len(macro_rows),
            "quote_rows": len(quote_rows),
            "events": len(events),
            **hashes,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "scenarios":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        scen_path = args.output_dir / "scenarios" / "oracle_scenarios_v1.json"
        scen_file, s_sha = build_and_write_scenarios(args.config, inst_path, scen_path)
        out = {
            "stage": "scenarios",
            "scenarios": len(scen_file.scenarios),
            "scenarios_sha256": s_sha,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "validate":
        results, manifest = validate_dataset_directory(
            dataset_dir=args.output_dir,
            config_path=args.config,
            write_manifest=True,
        )
        out = {
            "stage": "validate",
            "checks_passed": len(results),
            "dataset_content_sha256": manifest.dataset_content_sha256,
            "validation_summary": manifest.validation_summary,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.stage == "all":
        inst_path = args.output_dir / "instruments" / "instruments_v1.json"
        clients_path = args.output_dir / "clients" / "clients_v1.json"
        port_path = args.output_dir / "clients" / "initial_portfolios_v1.json"
        macro_path = args.output_dir / "market" / "macro_snapshots_v1.parquet"
        quotes_path = args.output_dir / "market" / "instrument_quotes_v1.parquet"
        events_path = args.output_dir / "market" / "market_events_v1.json"
        scen_path = args.output_dir / "scenarios" / "oracle_scenarios_v1.json"

        build_and_write_instruments(args.config, inst_path)
        build_and_write_clients(args.config, inst_path, clients_path)
        build_and_write_initial_portfolios(args.config, inst_path, clients_path, port_path)
        build_and_write_market(args.config, inst_path, macro_path, quotes_path, events_path)
        build_and_write_scenarios(args.config, inst_path, scen_path)
        results, manifest = validate_dataset_directory(
            dataset_dir=args.output_dir,
            config_path=args.config,
            write_manifest=True,
            require_scenarios=True,
        )
        out = {
            "stage": "all",
            "checks_passed": len(results),
            "counts": manifest.counts,
            "dataset_content_sha256": manifest.dataset_content_sha256,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    summary = inspect_generator_plan(args.config)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
