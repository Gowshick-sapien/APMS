"""Layer 4 Temporal & causal validation checks (VAL-TMP-01..VAL-TMP-03)."""

from __future__ import annotations

from datetime import date

import pandas as pd  # type: ignore[import-untyped]

from apms.data.schemas import GeneratorConfigSpec
from apms.data.validation.structural import ValidationCheckResult


def run_temporal_checks(
    spec: GeneratorConfigSpec,
    macro_df: pd.DataFrame,
    quotes_df: pd.DataFrame,
) -> list[ValidationCheckResult]:
    """Execute VAL-TMP-01 through VAL-TMP-03."""
    results: list[ValidationCheckResult] = []
    macro_s = macro_df.sort_values("sim_session")

    # VAL-TMP-01: Strictly monotonic sim_session (0..500) & Mon-Fri dates.
    sessions = macro_s["sim_session"].tolist()
    dates = [date.fromisoformat(d) for d in macro_s["sim_date"].tolist()]
    sess_ok = sessions == list(range(spec.num_sessions + 1))
    dates_ok = all(dates[i] < dates[i + 1] for i in range(len(dates) - 1)) and all(d.weekday() < 5 for d in dates[1:])
    results.append(
        ValidationCheckResult("VAL-TMP-01", "temporal", sess_ok and dates_ok, f"sess_ok={sess_ok}, dates_ok={dates_ok}")
    )

    # VAL-TMP-02: Split exclusivity.
    split_ok = bool(
        (macro_s.loc[macro_s["sim_session"] == 0, "split_tag"] == "BASELINE").all()
        and (macro_s.loc[(macro_s["sim_session"] >= 1) & (macro_s["sim_session"] <= 250), "split_tag"] == "DEV").all()
        and (macro_s.loc[(macro_s["sim_session"] >= 251) & (macro_s["sim_session"] <= 375), "split_tag"] == "VAL").all()
        and (macro_s.loc[macro_s["sim_session"] >= 376, "split_tag"] == "EVAL").all()
    )
    results.append(ValidationCheckResult("VAL-TMP-02", "temporal", split_ok, f"split_ok={split_ok}"))

    # VAL-TMP-03: Event causality for EVT-007, EVT-010, EVT-015, EVT-002/003, EVT-016/017.
    q_idx = quotes_df.set_index(["sim_session", "instrument_id"])
    ev007_ok = (q_idx.loc[(244, "INS-CORP-04"), "credit_tier"] == 2) and (
        q_idx.loc[(245, "INS-CORP-04"), "credit_tier"] == 3
    )
    ev010_ok = (q_idx.loc[(319, "INS-CORP-08"), "credit_tier"] == 4) and (
        q_idx.loc[(320, "INS-CORP-08"), "credit_tier"] == 5
    )
    ev015_ok = (not bool(q_idx.loc[(364, "INS-CORP-14"), "defaulted"])) and bool(
        q_idx.loc[(365, "INS-CORP-14"), "defaulted"]
    )
    ev002_ok = (
        bool(q_idx.loc[(175, "INS-CORP-06"), "is_stale"])
        and int(q_idx.loc[(175, "INS-CORP-06"), "quote_age_sessions"]) == 1
    )
    ev003_ok = (not bool(q_idx.loc[(176, "INS-CORP-06"), "is_stale"])) and int(
        q_idx.loc[(176, "INS-CORP-06"), "quote_age_sessions"]
    ) == 0
    ev016_ok = (
        bool(q_idx.loc[(385, "INS-CORP-12"), "is_stale"])
        and int(q_idx.loc[(385, "INS-CORP-12"), "quote_age_sessions"]) == 1
    )
    ev017_ok = (not bool(q_idx.loc[(386, "INS-CORP-12"), "is_stale"])) and int(
        q_idx.loc[(386, "INS-CORP-12"), "quote_age_sessions"]
    ) == 0
    tmp03_ok = bool(ev007_ok and ev010_ok and ev015_ok and ev002_ok and ev003_ok and ev016_ok and ev017_ok)
    results.append(ValidationCheckResult("VAL-TMP-03", "temporal", tmp03_ok, f"causal_ok={tmp03_ok}"))

    return results
