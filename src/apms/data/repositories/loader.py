"""Checksum-verified high-speed bulk loader from datasets/ into PostgreSQL / SQLAlchemy DB (D1.7)."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import pandas as pd  # type: ignore[import-untyped]
from sqlalchemy import Engine, insert, select

from apms.data.generator.config import compute_normalized_file_sha256
from apms.data.generator.instruments import to_domain_instruments
from apms.data.generator.portfolios import _compute_portfolio_metrics
from apms.data.schemas import (
    ClientsFile,
    DatasetManifest,
    InitialPortfoliosFile,
    InstrumentCatalogFile,
)
from apms.db.models import (
    ClientMandateRow,
    ClientRestrictionRow,
    ClientRow,
    HoldingRow,
    InstrumentPriceRow,
    InstrumentRow,
    IssuerRow,
    MarketEventRow,
    MarketSnapshotRow,
    PolicyRow,
    PortfolioRow,
)
from apms.db.session import create_session_factory, session_scope
from apms.governance.policies import POLICY_CATALOG, POLICY_VERSION
from apms.governance.schemas import canonical_json_dumps


class DatasetIntegrityError(RuntimeError):
    """Raised when manifest checksum, file hash, or schema version validation fails."""


def _compute_file_sha256(path: Path) -> str:
    if path.suffix == ".parquet":
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return compute_normalized_file_sha256(path)


def verify_manifest_integrity(
    dataset_dir: Path,
    *,
    expected_schema_version: str = "1.0.0",
) -> DatasetManifest:
    """Verify manifest.json schema version, per-file SHA-256 digests, and content hash."""
    manifest_path = dataset_dir / "manifest.json"
    if not manifest_path.exists():
        raise DatasetIntegrityError(f"Missing dataset manifest: {manifest_path}")

    manifest = DatasetManifest.model_validate(json.loads(manifest_path.read_text(encoding="utf-8")))
    if manifest.data_schema_version != expected_schema_version:
        raise DatasetIntegrityError(
            f"Schema version mismatch: expected {expected_schema_version}, got {manifest.data_schema_version}."
        )

    recomputed_hashes: dict[str, str] = {}
    for rel_key, entry in manifest.artifacts.items():
        target = dataset_dir / rel_key
        if not target.exists():
            raise DatasetIntegrityError(f"Missing manifest artifact: {target}")
        actual_sha = _compute_file_sha256(target)
        if actual_sha != entry.sha256:
            raise DatasetIntegrityError(
                f"Tampered artifact checksum for {rel_key}: expected {entry.sha256}, got {actual_sha}."
            )
        recomputed_hashes[rel_key] = actual_sha

    recomputed_content_sha = hashlib.sha256(
        canonical_json_dumps({k: recomputed_hashes[k] for k in sorted(recomputed_hashes)}).encode("utf-8")
    ).hexdigest()
    if recomputed_content_sha != manifest.dataset_content_sha256:
        raise DatasetIntegrityError(
            f"dataset_content_sha256 mismatch: expected {manifest.dataset_content_sha256}, "
            f"got {recomputed_content_sha}."
        )

    return manifest


def _clean_nullable_int(val: Any) -> int | None:
    if val is None or (isinstance(val, float) and math.isnan(val)) or pd.isna(val):
        return None
    return int(val)


def _clean_nullable_float(val: Any) -> float | None:
    if val is None or (isinstance(val, float) and math.isnan(val)) or pd.isna(val):
        return None
    return float(val)


def _clean_nullable_str(val: Any) -> str | None:
    if val is None or (isinstance(val, float) and math.isnan(val)) or pd.isna(val):
        return None
    return str(val)


def load_dataset_to_db(
    engine: Engine,
    dataset_dir: Path = Path("datasets"),
    *,
    batch_size: int = 2000,
    expected_schema_version: str = "1.0.0",
) -> DatasetManifest:
    """Verify manifest integrity and bulk-load all Track 1 artifacts into PostgreSQL/SQLAlchemy DB."""
    if batch_size <= 0:
        raise ValueError("batch_size must be positive.")

    manifest = verify_manifest_integrity(dataset_dir, expected_schema_version=expected_schema_version)

    catalog = InstrumentCatalogFile.model_validate(
        json.loads((dataset_dir / "instruments" / "instruments_v1.json").read_text(encoding="utf-8"))
    )
    clients_file = ClientsFile.model_validate(
        json.loads((dataset_dir / "clients" / "clients_v1.json").read_text(encoding="utf-8"))
    )
    portfolios_file = InitialPortfoliosFile.model_validate(
        json.loads((dataset_dir / "clients" / "initial_portfolios_v1.json").read_text(encoding="utf-8"))
    )
    macro_df = pd.read_parquet(dataset_dir / "market" / "macro_snapshots_v1.parquet")
    quotes_df = pd.read_parquet(dataset_dir / "market" / "instrument_quotes_v1.parquet")
    events_raw: list[dict[str, Any]] = json.loads(
        (dataset_dir / "market" / "market_events_v1.json").read_text(encoding="utf-8")
    )["events"]

    instruments_map = to_domain_instruments(catalog)
    dirty_0 = {
        str(row["instrument_id"]): float(row["dirty_price"])
        for row in quotes_df[quotes_df["sim_session"] == 0].to_dict(orient="records")
    }

    factory = create_session_factory(engine)
    with session_scope(factory) as session:
        existing = session.scalar(select(ClientRow.client_id).limit(1))
        if existing is not None:
            raise DatasetIntegrityError(
                "Target database already contains loaded client rows; aborting duplicate bulk load."
            )

        # 1. Seed policy catalog (POL-001..POL-012).
        session.execute(
            insert(PolicyRow),
            [
                {
                    "policy_code": p.policy_code,
                    "policy_version": POLICY_VERSION,
                    "policy_name": p.policy_name,
                    "day0_applicable": p.day0_applicable,
                    "description": p.evaluator.__doc__ or p.policy_name,
                }
                for p in POLICY_CATALOG
            ],
        )

        # 2. Load issuers & instruments.
        session.execute(insert(IssuerRow), [iss.model_dump() for iss in catalog.issuers])
        session.flush()
        session.execute(
            insert(InstrumentRow),
            [
                {
                    "instrument_id": rec.instrument_id,
                    "name": rec.name,
                    "asset_class": rec.asset_class,
                    "issuer_id": rec.issuer_id,
                    "sector": rec.sector,
                    "is_diversified_fund": rec.is_diversified_fund,
                    "currency": rec.currency,
                    "par_value": rec.par_value,
                    "initial_clean_price": rec.initial_clean_price,
                    "credit_rating": rec.initial_credit_rating,
                    "credit_tier": rec.initial_credit_tier,
                    "issue_session": rec.issue_session,
                    "maturity_session": rec.maturity_session,
                    "initial_maturity_months": rec.initial_maturity_months,
                    "coupon_rate": rec.coupon_rate,
                    "coupon_frequency": rec.coupon_frequency,
                    "coupon_sessions": rec.coupon_sessions,
                    "modified_duration": rec.modified_duration,
                    "convexity": rec.convexity,
                    "liquidity_tier": rec.liquidity_tier,
                    "base_liquidity_haircut": rec.base_liquidity_haircut,
                    "base_spread_bps": rec.base_spread_bps,
                    "transaction_fee_bps": rec.transaction_fee_bps,
                    "equity_beta": rec.equity_beta,
                    "min_lot_size": rec.min_lot_size,
                    "is_tradable": rec.initial_is_tradable,
                    "defaulted": False,
                }
                for rec in catalog.instruments
            ],
        )
        session.flush()

        # 3. Load clients, versioned mandates, and restriction rows.
        session.execute(insert(ClientRow), [c.model_dump() for c in clients_file.clients])
        session.flush()
        session.execute(insert(ClientMandateRow), [m.model_dump() for m in clients_file.mandates])
        session.flush()

        restriction_rows: list[dict[str, Any]] = []
        for m in clients_file.mandates:
            for iid in m.restricted_instruments:
                restriction_rows.append(
                    {
                        "client_id": m.client_id,
                        "mandate_version": m.mandate_version,
                        "restriction_type": "INSTRUMENT",
                        "target_value": iid,
                    }
                )
            for cls in m.restricted_classes:
                restriction_rows.append(
                    {
                        "client_id": m.client_id,
                        "mandate_version": m.mandate_version,
                        "restriction_type": "ASSET_CLASS",
                        "target_value": cls,
                    }
                )
            for sec in m.restricted_sectors:
                restriction_rows.append(
                    {
                        "client_id": m.client_id,
                        "mandate_version": m.mandate_version,
                        "restriction_type": "SECTOR",
                        "target_value": sec,
                    }
                )
        if restriction_rows:
            session.execute(insert(ClientRestrictionRow), restriction_rows)

        # 4. Load macro snapshots, chunked instrument quotes (batch_size=2,000), and events.
        macro_records = macro_df.to_dict(orient="records")
        session.execute(insert(MarketSnapshotRow), macro_records)
        session.flush()

        quote_records_raw = quotes_df.to_dict(orient="records")
        quote_rows: list[dict[str, Any]] = []
        for q in quote_records_raw:
            quote_rows.append(
                {
                    "sim_session": int(q["sim_session"]),
                    "instrument_id": str(q["instrument_id"]),
                    "snapshot_id": str(q["snapshot_id"]),
                    "clean_price": float(q["clean_price"]),
                    "accrued_interest": float(q["accrued_interest"]),
                    "dirty_price": float(q["dirty_price"]),
                    "coupon_cash_paid": float(q["coupon_cash_paid"]),
                    "principal_or_recovery_paid": float(q["principal_or_recovery_paid"]),
                    "default_recovery_ref_price": _clean_nullable_float(q["default_recovery_ref_price"]),
                    "daily_return": float(q["daily_return"]),
                    "yield_to_maturity": float(q["yield_to_maturity"]),
                    "credit_rating": _clean_nullable_str(q["credit_rating"]),
                    "credit_tier": _clean_nullable_int(q["credit_tier"]),
                    "credit_spread_bps": float(q["credit_spread_bps"]),
                    "modified_duration": float(q["modified_duration"]),
                    "convexity": float(q["convexity"]),
                    "effective_spread_bps": float(q["effective_spread_bps"]),
                    "liquidity_factor": float(q["liquidity_factor"]),
                    "quote_as_of_session": int(q["quote_as_of_session"]),
                    "quote_age_sessions": int(q["quote_age_sessions"]),
                    "is_tradable": bool(q["is_tradable"]),
                    "defaulted": bool(q["defaulted"]),
                    "is_stale": bool(q["is_stale"]),
                }
            )

        for start in range(0, len(quote_rows), batch_size):
            session.execute(insert(InstrumentPriceRow), quote_rows[start : start + batch_size])

        session.execute(insert(MarketEventRow), events_raw)

        # 5. Load Day-0 portfolios & holdings.
        portfolio_rows: list[dict[str, Any]] = []
        holding_rows: list[dict[str, Any]] = []
        for p in portfolios_file.portfolios:
            qty_map = {h.instrument_id: h.quantity for h in p.holdings}
            nav, liq, _, _, _, dur, hhi, _ = _compute_portfolio_metrics(
                p.cash_balance, qty_map, dirty_0, instruments_map
            )
            portfolio_rows.append(
                {
                    "client_id": p.client_id,
                    "portfolio_version": p.portfolio_version,
                    "sim_session": p.sim_session,
                    "cash_balance": p.cash_balance,
                    "accrued_interest_breakdown": p.accrued_interest_breakdown,
                    "nav": nav,
                    "peak_nav": nav,
                    "hhi": round(hhi, 6),
                    "duration": round(dur, 6),
                    "liquidity_ratio": round(liq, 6),
                    "rolling_drawdown": 0.0,
                }
            )
            for h in p.holdings:
                holding_rows.append(
                    {
                        "client_id": p.client_id,
                        "instrument_id": h.instrument_id,
                        "quantity": h.quantity,
                        "cost_basis_dirty_price": h.cost_basis_dirty_price,
                    }
                )

        session.execute(insert(PortfolioRow), portfolio_rows)
        session.flush()
        if holding_rows:
            session.execute(insert(HoldingRow), holding_rows)

    return manifest
