"""Simulation tests for Deliverable D1.4 (501 macro rows, 18,036 quotes, 17 events, DCF & stats)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from apms.data.generator.config import DEFAULT_CONFIG_PATH, build_business_calendar, load_generator_config
from apms.data.generator.events import DEFAULT_EVENTS_PATH
from apms.data.generator.instruments import DEFAULT_INSTRUMENTS_PATH, build_bond_cashflow_schedule
from apms.data.generator.market import (
    DEFAULT_MACRO_PATH,
    DEFAULT_QUOTES_PATH,
    build_and_write_market,
    compute_bond_dcf_metrics,
    solve_bond_ytm_brentq,
)
from apms.data.schemas import InstrumentCatalogFile


def test_market_parquet_counts_and_discrete_events() -> None:
    macro_df = pd.read_parquet(DEFAULT_MACRO_PATH)
    quotes_df = pd.read_parquet(DEFAULT_QUOTES_PATH)
    events_json = json.loads(DEFAULT_EVENTS_PATH.read_text(encoding="utf-8"))

    assert len(macro_df) == 501
    assert len(quotes_df) == 18_036
    assert len(events_json["events"]) == 17

    # Schema-driven finiteness and conditional nullability (VAL-STR-01).
    conditional_num_cols = {"credit_tier", "default_recovery_ref_price"}
    for df in (macro_df, quotes_df):
        req_num_cols = [c for c in df.select_dtypes(include=[np.number]).columns if c not in conditional_num_cols]
        assert bool(np.isfinite(df[req_num_cols].to_numpy(dtype=np.float64)).all())

    is_eq = quotes_df["instrument_id"].str.startswith("INS-EETF-")
    assert quotes_df.loc[is_eq, "credit_tier"].isna().all()
    assert quotes_df.loc[~is_eq, "credit_tier"].notna().all()
    assert quotes_df.loc[quotes_df["defaulted"], "default_recovery_ref_price"].notna().all()
    assert quotes_df.loc[~quotes_df["defaulted"], "default_recovery_ref_price"].isna().all()
    assert bool(np.isfinite(quotes_df.loc[quotes_df["defaulted"], "default_recovery_ref_price"].to_numpy()).all())
    assert bool(np.isfinite(quotes_df.loc[~is_eq, "credit_tier"].to_numpy()).all())

    # Verify F-01 positivity on non-matured, non-defaulted ETFs & bonds.
    active = quotes_df[(~quotes_df["defaulted"]) & (quotes_df["dirty_price"] > 0.0)]
    etf_rows = quotes_df[quotes_df["instrument_id"].str.startswith(("INS-BETF-", "INS-EETF-"))]
    assert (etf_rows["dirty_price"] > 0.0).all()
    assert (etf_rows["clean_price"] > 0.0).all()
    assert len(active) > 17_000

    # Verify F-10 defaulted & matured instruments zero out metrics cleanly.
    corp14_post = quotes_df[(quotes_df["instrument_id"] == "INS-CORP-14") & (quotes_df["sim_session"] >= 365)]
    assert (corp14_post["defaulted"]).all()
    assert (corp14_post["credit_tier"] == 10).all()
    assert (corp14_post["credit_spread_bps"] == 0.0).all()
    assert (corp14_post["modified_duration"] == 0.0).all()
    assert (corp14_post["yield_to_maturity"] == 0.0).all()
    assert float(corp14_post[corp14_post["sim_session"] == 365]["principal_or_recovery_paid"].iloc[0]) == 450.0

    # Verify EVT-002 / EVT-016 stale quote freezing.
    q175 = quotes_df[(quotes_df["instrument_id"] == "INS-CORP-06") & (quotes_df["sim_session"] == 175)].iloc[0]
    assert bool(q175["is_stale"]) is True
    assert int(q175["quote_as_of_session"]) == 174
    assert int(q175["quote_age_sessions"]) == 1

    # Verify EVT-012 / EVT-013 suspension and lifting.
    susp = quotes_df[(quotes_df["instrument_id"] == "INS-CORP-10") & (quotes_df["sim_session"].isin([340, 341, 342]))]
    assert (~susp["is_tradable"]).all()
    assert (susp["liquidity_factor"] == 0.0).all()
    lifted = quotes_df[(quotes_df["instrument_id"] == "INS-CORP-10") & (quotes_df["sim_session"] == 343)].iloc[0]
    assert bool(lifted["is_tradable"]) is True and float(lifted["liquidity_factor"]) > 0.0


def test_controlled_rate_shock_brentq_and_empirical_correlations() -> None:
    # VAL-STA-02(b): Controlled +100 bps pure rate shock unit test on a 10Y bond.
    calendar = build_business_calendar("2025-01-01", 2600)
    sched = build_bond_cashflow_schedule(1000.0, 0.073, 2, 2500, calendar, issue_session=0)
    p0, d0, c0, ytm0 = compute_bond_dcf_metrics(sched, 0, calendar, 0.0625, 0.0660, 0.0715, 0.0)
    p1, _, _, _ = compute_bond_dcf_metrics(sched, 0, calendar, 0.0725, 0.0760, 0.0815, 0.0)
    exact_ret = (p1 - p0) / p0
    approx_ret = -d0 * 0.01 + 0.5 * c0 * (0.01**2)
    assert exact_ret < 0.0
    assert abs(exact_ret - approx_ret) < 1e-3

    # Verify brentq recovery of dirty price.
    d_zero = date.fromisoformat(calendar[0])
    taus = [((date.fromisoformat(calendar[s]) - d_zero).days / 365.0, cf) for s, cf in sched]
    assert abs(solve_bond_ytm_brentq(p0, taus) - ytm0) < 1e-9

    # Empirical checks on generated series.
    macro_df = pd.read_parquet(DEFAULT_MACRO_PATH)
    quotes_df = pd.read_parquet(DEFAULT_QUOTES_PATH)
    spec, _ = load_generator_config(DEFAULT_CONFIG_PATH)
    catalog = InstrumentCatalogFile.model_validate(json.loads(DEFAULT_INSTRUMENTS_PATH.read_text(encoding="utf-8")))
    tier_map = {r.instrument_id: r.liquidity_tier for r in catalog.instruments}
    quotes_df["liquidity_tier"] = quotes_df["instrument_id"].map(tier_map)

    # VAL-FIN-03: Tier spread ordering in NORMAL and CREDIT_LIQUIDITY_STRESS.
    merged = quotes_df.merge(macro_df[["sim_session", "regime"]], on="sim_session")
    for regime_name in ("NORMAL", "CREDIT_LIQUIDITY_STRESS"):
        sub = merged[(merged["regime"] == regime_name) & (merged["is_tradable"]) & (merged["effective_spread_bps"] > 0)]
        means = sub.groupby("liquidity_tier")["effective_spread_bps"].mean()
        assert means["TIER_1_HIGH"] < means["TIER_2_MODERATE"] < means["TIER_3_LOW"]

    # VAL-STA-02(a): corr(delta_y10y, r_GOV_LONG) < -0.50
    dy10 = macro_df["yield_10y_pct"].diff().iloc[1:].to_numpy()
    r_gov6 = (
        quotes_df[quotes_df["instrument_id"] == "INS-GOV-06"]
        .sort_values("sim_session")["daily_return"]
        .iloc[1:]
        .to_numpy()
    )
    assert float(np.corrcoef(dy10, r_gov6)[0, 1]) < -0.50

    # VAL-STA-03 & VAL-STA-04: Equity vs BBB spread correlation in STRESS < -0.25 and stress/normal eq vol > 1.50
    stress_sess = macro_df[macro_df["regime"] == "CREDIT_LIQUIDITY_STRESS"]["sim_session"]
    norm_sess = macro_df[macro_df["regime"] == "NORMAL"]["sim_session"]
    eq_df = quotes_df[quotes_df["instrument_id"] == "INS-EETF-01"].sort_values("sim_session")
    eq_stress = eq_df[eq_df["sim_session"].isin(stress_sess)]["daily_return"].to_numpy()
    eq_norm = eq_df[eq_df["sim_session"].isin(norm_sess)]["daily_return"].to_numpy()
    assert (float(np.std(eq_stress, ddof=1)) / float(np.std(eq_norm, ddof=1))) > 1.50

    ds_bbb = macro_df["credit_spread_bbb_bps"].diff()
    ds_stress = ds_bbb[macro_df["sim_session"].isin(stress_sess)].to_numpy()
    assert float(np.corrcoef(eq_stress, ds_stress)[0, 1]) < -0.25


def test_market_generation_reproducibility(tmp_path: Path) -> None:
    _, _, _, h1 = build_and_write_market(
        DEFAULT_CONFIG_PATH,
        DEFAULT_INSTRUMENTS_PATH,
        tmp_path / "m1.parquet",
        tmp_path / "q1.parquet",
        tmp_path / "e1.json",
    )
    _, _, _, h2 = build_and_write_market(
        DEFAULT_CONFIG_PATH,
        DEFAULT_INSTRUMENTS_PATH,
        tmp_path / "m2.parquet",
        tmp_path / "q2.parquet",
        tmp_path / "e2.json",
    )
    assert h1 == h2
