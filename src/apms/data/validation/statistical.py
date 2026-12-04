"""Layer 3 Statistical validation checks (VAL-STA-01..VAL-STA-05)."""

from __future__ import annotations

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from apms.data.generator.config import build_business_calendar
from apms.data.generator.instruments import build_bond_cashflow_schedule
from apms.data.generator.market import compute_bond_dcf_metrics
from apms.data.schemas import ClientsFile, GeneratorConfigSpec
from apms.data.validation.structural import ValidationCheckResult


def run_statistical_checks(
    spec: GeneratorConfigSpec,
    clients_file: ClientsFile,
    macro_df: pd.DataFrame,
    quotes_df: pd.DataFrame,
) -> list[ValidationCheckResult]:
    """Execute VAL-STA-01 through VAL-STA-05."""
    results: list[ValidationCheckResult] = []

    # VAL-STA-01: Symmetry, unit diagonal, and strict PD (min_eig >= 1e-4) across 5 regimes.
    pd_ok = True
    min_eigs: list[float] = []
    for reg in spec.regimes:
        mat = np.asarray(reg.correlation_matrix, dtype=np.float64)
        eig = float(np.linalg.eigvalsh(mat).min())
        min_eigs.append(round(eig, 4))
        if not (np.allclose(mat, mat.T, atol=1e-12) and np.allclose(np.diag(mat), 1.0, atol=1e-12) and eig >= 1e-4):
            pd_ok = False
    results.append(ValidationCheckResult("VAL-STA-01", "statistical", pd_ok, f"min_eigs={min_eigs}"))

    # VAL-STA-02: Rate-to-bond empirical correlation & controlled +100 bps shock check.
    macro_sorted = macro_df.sort_values("sim_session")
    dy10 = macro_sorted["yield_10y_pct"].diff().iloc[1:].to_numpy(dtype=np.float64)
    gov_long = quotes_df[quotes_df["instrument_id"] == "INS-GOV-06"].sort_values("sim_session")
    r_gov = gov_long["daily_return"].iloc[1:].to_numpy(dtype=np.float64)
    rate_corr = float(np.corrcoef(dy10, r_gov)[0, 1])

    cal = build_business_calendar(spec.start_date, 2600)
    sched = build_bond_cashflow_schedule(1000.0, 0.073, 2, 2500, cal, issue_session=0)
    p0, d0, c0, _ = compute_bond_dcf_metrics(sched, 0, cal, 0.0625, 0.0660, 0.0715, 0.0)
    p1, _, _, _ = compute_bond_dcf_metrics(sched, 0, cal, 0.0725, 0.0760, 0.0815, 0.0)
    shock_err = abs(((p1 - p0) / p0) - (-d0 * 0.01 + 0.5 * c0 * (0.01**2)))
    sta02_ok = (rate_corr < -0.50) and (shock_err < 1e-3)
    results.append(
        ValidationCheckResult("VAL-STA-02", "statistical", sta02_ok, f"corr={rate_corr:.4f}, shock_err={shock_err:.2e}")
    )

    # VAL-STA-03 & VAL-STA-04: Stress equity-spread correlation and volatility separation.
    stress_sess = set(macro_sorted[macro_sorted["regime"] == "CREDIT_LIQUIDITY_STRESS"]["sim_session"])
    norm_sess = set(macro_sorted[macro_sorted["regime"] == "NORMAL"]["sim_session"])
    eq_df = quotes_df[quotes_df["instrument_id"] == "INS-EETF-01"].sort_values("sim_session")
    eq_stress = eq_df[eq_df["sim_session"].isin(stress_sess)]["daily_return"].to_numpy(dtype=np.float64)
    eq_norm = eq_df[eq_df["sim_session"].isin(norm_sess)]["daily_return"].to_numpy(dtype=np.float64)
    ds_bbb = (
        macro_sorted["credit_spread_bbb_bps"]
        .diff()[macro_sorted["sim_session"].isin(stress_sess)]
        .to_numpy(dtype=np.float64)
    )

    eq_spr_corr = float(np.corrcoef(eq_stress, ds_bbb)[0, 1])
    vol_ratio = float(np.std(eq_stress, ddof=1)) / float(np.std(eq_norm, ddof=1))
    results.append(ValidationCheckResult("VAL-STA-03", "statistical", eq_spr_corr < -0.25, f"corr={eq_spr_corr:.4f}"))
    results.append(ValidationCheckResult("VAL-STA-04", "statistical", vol_ratio > 1.50, f"vol_ratio={vol_ratio:.4f}"))

    # VAL-STA-05: Multi-level client constraint diversity.
    v1 = [m for m in clients_file.mandates if m.mandate_version == 1]
    vecs = np.array(
        [
            [
                m.max_equity_exposure,
                m.max_credit_exposure,
                m.max_issuer_exposure,
                m.max_sector_exposure,
                m.min_liquidity_ratio,
                m.max_duration / 10.0,
                m.max_drawdown_tolerance,
                m.max_stress_loss_tolerance,
                float(m.investment_horizon_months) / 120.0,
            ]
            for m in v1
        ],
        dtype=np.float64,
    )
    dists = np.linalg.norm(vecs[:, None, :] - vecs[None, :, :], axis=-1)
    np.fill_diagonal(dists, np.inf)
    min_dist = float(dists.min())

    global_mean = vecs.mean(axis=0)
    between_var = 0.0
    within_var = 0.0
    within_std_ok = True
    segments = [m.segment for m in v1]
    for seg in set(segments):
        mask = np.array([s == seg for s in segments])
        seg_vecs = vecs[mask]
        seg_mean = seg_vecs.mean(axis=0)
        between_var += float(mask.sum()) * float(np.sum((seg_mean - global_mean) ** 2))
        within_var += float(np.sum((seg_vecs - seg_mean) ** 2))
        if float(seg_vecs.std(axis=0).max()) <= 0.0:
            within_std_ok = False
    sta05_ok = (min_dist > 0.02) and within_std_ok and (between_var > within_var)
    results.append(
        ValidationCheckResult(
            "VAL-STA-05",
            "statistical",
            sta05_ok,
            f"min_dist={min_dist:.4f}, between={between_var:.4f}, within={within_var:.4f}",
        )
    )

    return results
