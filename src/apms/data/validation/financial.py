"""Layer 2 Financial validation checks (VAL-FIN-01..VAL-FIN-04)."""

from __future__ import annotations

import pandas as pd  # type: ignore[import-untyped]

from apms.data.schemas import InstrumentCatalogFile
from apms.data.validation.structural import ValidationCheckResult


def run_financial_checks(
    catalog: InstrumentCatalogFile,
    macro_df: pd.DataFrame,
    quotes_df: pd.DataFrame,
) -> list[ValidationCheckResult]:
    """Execute VAL-FIN-01 through VAL-FIN-04."""
    results: list[ValidationCheckResult] = []
    mat_map = {r.instrument_id: r.maturity_session for r in catalog.instruments}
    tier_map = {r.instrument_id: r.liquidity_tier for r in catalog.instruments}

    # VAL-FIN-01: Non-matured, non-defaulted prices strictly > 0.
    mat_series = quotes_df["instrument_id"].map(mat_map)
    not_matured = mat_series.isna() | (quotes_df["sim_session"] < mat_series)
    active_mask = not_matured & (~quotes_df["defaulted"].astype(bool))
    fin01_ok = bool(
        (quotes_df.loc[active_mask, "clean_price"] > 0.0).all()
        and (quotes_df.loc[active_mask, "dirty_price"] > 0.0).all()
    )
    results.append(ValidationCheckResult("VAL-FIN-01", "financial", fin01_ok, f"active_rows={int(active_mask.sum())}"))

    # VAL-FIN-02: clean + accrued == dirty identity across all quote rows.
    max_diff = float(
        (quotes_df["dirty_price"] - (quotes_df["clean_price"] + quotes_df["accrued_interest"])).abs().max()
    )
    results.append(ValidationCheckResult("VAL-FIN-02", "financial", max_diff < 1e-5, f"max_diff={max_diff:.2e}"))

    # VAL-FIN-03: Tier effective spread ordering in NORMAL and CREDIT_LIQUIDITY_STRESS.
    q_with_reg = quotes_df.merge(macro_df[["sim_session", "regime"]], on="sim_session")
    q_with_reg["liquidity_tier"] = q_with_reg["instrument_id"].map(tier_map)
    fin03_ok = True
    details: list[str] = []
    for regime_name in ("NORMAL", "CREDIT_LIQUIDITY_STRESS"):
        sub = q_with_reg[
            (q_with_reg["regime"] == regime_name)
            & (q_with_reg["is_tradable"].astype(bool))
            & (q_with_reg["effective_spread_bps"] > 0.0)
        ]
        means = sub.groupby("liquidity_tier")["effective_spread_bps"].mean()
        order_ok = bool(
            {"TIER_1_HIGH", "TIER_2_MODERATE", "TIER_3_LOW"}.issubset(set(means.index))
            and means["TIER_1_HIGH"] < means["TIER_2_MODERATE"] < means["TIER_3_LOW"]
        )
        fin03_ok = fin03_ok and order_ok
        details.append(f"{regime_name}:{order_ok}")
    results.append(ValidationCheckResult("VAL-FIN-03", "financial", fin03_ok, ", ".join(details)))

    # VAL-FIN-04: Valid coupon_sessions & non-negative duration/convexity.
    sched_ok = all(
        inst.coupon_sessions == sorted(inst.coupon_sessions)
        and (inst.maturity_session is None or all(1 <= s <= inst.maturity_session for s in inst.coupon_sessions))
        for inst in catalog.instruments
    )
    dur_conv_ok = bool((quotes_df["modified_duration"] >= 0.0).all() and (quotes_df["convexity"] >= 0.0).all())
    results.append(
        ValidationCheckResult(
            "VAL-FIN-04", "financial", sched_ok and dur_conv_ok, f"sched={sched_ok}, dur_conv={dur_conv_ok}"
        )
    )

    return results
