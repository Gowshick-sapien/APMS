"""Layer 1 Structural validation checks (VAL-STR-01..VAL-STR-04)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from apms.data.schemas import (
    ClientsFile,
    GeneratorConfigSpec,
    InitialPortfoliosFile,
    InstrumentCatalogFile,
    ScenarioOracleFile,
)


@dataclass(frozen=True)
class ValidationCheckResult:
    """Result record for a single VAL-* gate check."""

    metric_id: str
    layer: str
    passed: bool
    detail: str


def run_structural_checks(
    spec: GeneratorConfigSpec,
    catalog: InstrumentCatalogFile,
    clients_file: ClientsFile,
    portfolios_file: InitialPortfoliosFile,
    macro_df: pd.DataFrame,
    quotes_df: pd.DataFrame,
    events: list[dict[str, Any]],
    scenarios_file: ScenarioOracleFile | None = None,
) -> list[ValidationCheckResult]:
    """Execute VAL-STR-01 through VAL-STR-04."""
    results: list[ValidationCheckResult] = []

    # VAL-STR-01: Schema-driven nullability and numeric finiteness.
    cond_quote_cols = {"credit_rating", "credit_tier", "default_recovery_ref_price"}
    req_macro_cols = list(macro_df.columns)
    req_quote_cols = [c for c in quotes_df.columns if c not in cond_quote_cols]

    macro_nulls = int(macro_df[req_macro_cols].isna().sum().sum())
    quote_req_nulls = int(quotes_df[req_quote_cols].isna().sum().sum())

    num_macro = macro_df.select_dtypes(include=[np.number]).columns
    num_quote = [c for c in quotes_df.select_dtypes(include=[np.number]).columns if c not in cond_quote_cols]
    macro_inf = not bool(np.isfinite(macro_df[num_macro].to_numpy(dtype=np.float64)).all())
    quote_inf = not bool(np.isfinite(quotes_df[num_quote].to_numpy(dtype=np.float64)).all())

    is_eq = quotes_df["instrument_id"].str.startswith("INS-EETF-")
    eq_null_ok = bool(
        quotes_df.loc[is_eq, "credit_tier"].isna().all() and quotes_df.loc[is_eq, "credit_rating"].isna().all()
    )
    non_eq_ok = bool(
        quotes_df.loc[~is_eq, "credit_tier"].notna().all() and quotes_df.loc[~is_eq, "credit_rating"].notna().all()
    )
    is_def = quotes_df["defaulted"].astype(bool)
    def_ok = bool(
        quotes_df.loc[is_def, "default_recovery_ref_price"].notna().all()
        and quotes_df.loc[~is_def, "default_recovery_ref_price"].isna().all()
    )
    str01_ok = (
        (macro_nulls == 0)
        and (quote_req_nulls == 0)
        and (not macro_inf)
        and (not quote_inf)
        and eq_null_ok
        and non_eq_ok
        and def_ok
    )
    results.append(
        ValidationCheckResult(
            "VAL-STR-01",
            "structural",
            str01_ok,
            f"macro_nulls={macro_nulls}, quote_req_nulls={quote_req_nulls}, eq_null_ok={eq_null_ok}, def_ok={def_ok}",
        )
    )

    # VAL-STR-02: Zero orphan foreign-key references.
    issuer_ids = {i.issuer_id for i in catalog.issuers}
    inst_ids = {i.instrument_id for i in catalog.instruments}
    client_ids = {c.client_id for c in clients_file.clients}
    snap_ids = set(macro_df["snapshot_id"].astype(str))

    orphan_inst_iss = sum(1 for i in catalog.instruments if i.issuer_id not in issuer_ids)
    orphan_mandate_clt = sum(1 for m in clients_file.mandates if m.client_id not in client_ids)
    orphan_port_clt = sum(1 for p in portfolios_file.portfolios if p.client_id not in client_ids)
    orphan_hold_inst = sum(1 for p in portfolios_file.portfolios for h in p.holdings if h.instrument_id not in inst_ids)
    orphan_q_inst = int((~quotes_df["instrument_id"].isin(inst_ids)).sum())
    orphan_q_snap = int((~quotes_df["snapshot_id"].isin(snap_ids)).sum())
    total_orphans = (
        orphan_inst_iss + orphan_mandate_clt + orphan_port_clt + orphan_hold_inst + orphan_q_inst + orphan_q_snap
    )
    results.append(ValidationCheckResult("VAL-STR-02", "structural", total_orphans == 0, f"orphans={total_orphans}"))

    # VAL-STR-03: Exact cardinalities.
    counts_ok = (
        len(clients_file.clients) == spec.num_clients
        and len(clients_file.mandates) == spec.num_clients + 2
        and len(catalog.issuers) == 13
        and len(catalog.instruments) == spec.num_instruments
        and len(macro_df) == spec.num_sessions + 1
        and len(quotes_df) == (spec.num_sessions + 1) * spec.num_instruments
        and len(events) == 17
    )
    if scenarios_file is not None:
        counts_ok = counts_ok and (len(scenarios_file.scenarios) == 24)
    results.append(
        ValidationCheckResult(
            "VAL-STR-03",
            "structural",
            counts_ok,
            f"clients={len(clients_file.clients)}, mandates={len(clients_file.mandates)}, "
            f"macro={len(macro_df)}, quotes={len(quotes_df)}, events={len(events)}",
        )
    )

    # VAL-STR-04: Primary-key uniqueness.
    dup_mandates = len(clients_file.mandates) - len({(m.client_id, m.mandate_version) for m in clients_file.mandates})
    dup_inst = len(catalog.instruments) - len(inst_ids)
    dup_snap = len(macro_df) - len(snap_ids)
    dup_quotes = int(quotes_df.duplicated(subset=["sim_session", "instrument_id"]).sum())
    total_dups = dup_mandates + dup_inst + dup_snap + dup_quotes
    results.append(ValidationCheckResult("VAL-STR-04", "structural", total_dups == 0, f"duplicates={total_dups}"))

    return results
