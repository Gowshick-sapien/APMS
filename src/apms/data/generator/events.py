"""Pre-registered discrete cascading event schedule builder (Deliverable D1.4)."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from apms.data.generator.config import (
    DEFAULT_CONFIG_PATH,
    compute_normalized_file_sha256,
    load_generator_config,
)
from apms.financial.schemas import MarketEvent

DEFAULT_EVENTS_PATH = Path("datasets/market/market_events_v1.json")


def build_market_events(config_path: Path = DEFAULT_CONFIG_PATH) -> list[MarketEvent]:
    """Convert generator discrete_events configuration into sorted validated MarketEvent models."""
    spec, _ = load_generator_config(config_path)
    events = [
        MarketEvent(
            event_id=tmpl.event_id,
            sim_session=tmpl.sim_session,
            event_type=tmpl.event_type,
            target_scope=tmpl.target_scope,
            target_id=tmpl.target_id,
            parameters=dict(tmpl.parameters),
            severity=tmpl.severity,
        )
        for tmpl in spec.discrete_events
    ]
    return sorted(events, key=lambda e: (e.sim_session, e.event_id))


def index_events_by_session(events: list[MarketEvent]) -> dict[int, list[MarketEvent]]:
    """Group discrete events by sim_session preserving deterministic ID ordering."""
    grouped: dict[int, list[MarketEvent]] = defaultdict(list)
    for ev in events:
        grouped[ev.sim_session].append(ev)
    for sess in grouped:
        grouped[sess].sort(key=lambda e: e.event_id)
    return dict(grouped)


def write_market_events(
    events: list[MarketEvent],
    output_path: Path = DEFAULT_EVENTS_PATH,
    *,
    schema_version: str = "1.0.0",
) -> str:
    """Persist market_events_v1.json deterministically and return its SHA-256."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": schema_version,
        "events": [ev.model_dump(mode="json") for ev in events],
    }
    serialized = json.dumps(payload, indent=2) + "\n"
    output_path.write_bytes(serialized.encode("utf-8"))
    return compute_normalized_file_sha256(output_path)


def build_and_write_events(
    config_path: Path = DEFAULT_CONFIG_PATH,
    output_path: Path = DEFAULT_EVENTS_PATH,
) -> tuple[list[MarketEvent], str]:
    """Generate and persist all 17 non-coupon discrete events."""
    spec, _ = load_generator_config(config_path)
    events = build_market_events(config_path)
    sha = write_market_events(events, output_path, schema_version=spec.data_schema_version)
    return events, sha
