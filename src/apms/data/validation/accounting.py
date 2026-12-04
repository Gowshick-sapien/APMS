"""Corporate-action & continuous accounting parity checks (VAL-ACT-01..VAL-ACT-07)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd  # type: ignore[import-untyped]

from apms.data.generator.config import build_business_calendar
from apms.data.schemas import GeneratorConfigSpec, InstrumentCatalogFile
from apms.data.validation.structural import ValidationCheckResult


def run_accounting_checks(
    spec: GeneratorConfigSpec,
    catalog: InstrumentCatalogFile,
    quotes_df: pd.DataFrame,
) -> list[ValidationCheckResult]:
    """Execute VAL-ACT-01 through VAL-ACT-07 over a buy-and-hold reference portfolio."""
    calendar = build_business_calendar(spec.start_date, spec.num_sessions)
    inst_by_id = {r.instrument_id: r for r in catalog.instruments}

    # Reference portfolio holds 10 units of every non-CASH instrument plus 100,000.0 cash.
    units = 10.0
    held_ids = [r.instrument_id for r in catalog.instruments if r.asset_class != "CASH"]
    q_by_sess: dict[int, dict[str, dict[str, Any]]] = {}
    for sess, grp in quotes_df.groupby("sim_session"):
        q_by_sess[int(sess)] = grp.set_index("instrument_id").to_dict(orient="index")

    holdings: dict[str, float] = {iid: units for iid in held_ids}
    cost_basis: dict[str, float] = {iid: float(q_by_sess[0][iid]["dirty_price"]) for iid in held_ids}
    cash = 100_000.0
    nav = cash + sum(holdings[iid] * float(q_by_sess[0][iid]["dirty_price"]) for iid in held_ids)

    last_coupon_sess = {iid: 0 for iid in held_ids}
    coupon_pay_counts: dict[tuple[str, int], int] = {}
    maturity_pay_counts: dict[str, int] = {}
    default_pay_counts: dict[str, int] = {}

    act01_ok = True
    act02_ok = True
    act03_ok = True
    act06_ok = cash >= 0.0
    max_nav_err = 0.0
    default_realized_pnl = 0.0

    for t in range(1, spec.num_sessions + 1):
        nav_before = nav
        market_total_pnl = 0.0
        sess_quotes = q_by_sess[t]
        prev_quotes = q_by_sess[t - 1]
        d_t = date.fromisoformat(calendar[t])

        for iid in list(holdings.keys()):
            qty = holdings[iid]
            if qty <= 0.0:
                continue
            q_now = sess_quotes[iid]
            q_prev = prev_quotes[iid]
            dirty_now = float(q_now["dirty_price"])
            dirty_prev = float(q_prev["dirty_price"])
            coupon_paid = float(q_now["coupon_cash_paid"])
            prin_or_rec = float(q_now["principal_or_recovery_paid"])
            inst = inst_by_id[iid]

            # Market total return PnL using the universal CashFlowPaid identity.
            market_total_pnl += qty * (dirty_now - dirty_prev + coupon_paid + prin_or_rec)

            if coupon_paid > 0.0:
                coupon_pay_counts[(iid, t)] = coupon_pay_counts.get((iid, t), 0) + 1
                # Verify ACT/365F exact period cash and accrued reset to 0.0.
                d_last = date.fromisoformat(calendar[last_coupon_sess[iid]])
                expected_cp = inst.par_value * inst.coupon_rate * ((d_t - d_last).days / 365.0)
                if abs(coupon_paid - expected_cp) > 1e-4:
                    act01_ok = False
                if float(q_now["accrued_interest"]) != 0.0:
                    act02_ok = False
                if (inst.maturity_session is not None and t > inst.maturity_session) or bool(q_now["defaulted"]):
                    act03_ok = False
                cash += qty * coupon_paid
                last_coupon_sess[iid] = t

            if bool(q_now["defaulted"]):
                if t == 365:
                    default_pay_counts[iid] = default_pay_counts.get(iid, 0) + 1
                    default_realized_pnl = qty * (prin_or_rec - cost_basis[iid])
                    cash += qty * prin_or_rec
                    holdings[iid] = 0.0
                else:
                    act03_ok = False
            elif inst.maturity_session is not None and t == inst.maturity_session:
                maturity_pay_counts[iid] = maturity_pay_counts.get(iid, 0) + 1
                cash += qty * prin_or_rec
                holdings[iid] = 0.0

        # Check zero post-maturity/post-default coupons across ALL quotes on session t.
        for iid, q_now in sess_quotes.items():
            inst = inst_by_id[iid]
            cp = float(q_now["coupon_cash_paid"])
            if cp > 0.0 and (
                (inst.maturity_session is not None and t > inst.maturity_session) or bool(q_now["defaulted"])
            ):
                act03_ok = False

        if cash < 0.0:
            act06_ok = False

        nav = cash + sum(holdings[iid] * float(sess_quotes[iid]["dirty_price"]) for iid in holdings)
        max_nav_err = max(max_nav_err, abs((nav_before + market_total_pnl) - nav))

    # VAL-ACT-01: every scheduled coupon paid exactly once.
    for iid in held_ids:
        for cs in inst_by_id[iid].coupon_sessions:
            if iid == "INS-CORP-14" and cs >= 365:
                continue
            if coupon_pay_counts.get((iid, cs), 0) != 1:
                act01_ok = False

    # VAL-ACT-04: maturities at 120, 240, 360 credited once & zeroed.
    act04_ok = (
        maturity_pay_counts.get("INS-MM-01", 0) == 1
        and maturity_pay_counts.get("INS-GOV-01", 0) == 1
        and maturity_pay_counts.get("INS-CORP-01", 0) == 1
        and holdings["INS-MM-01"] == 0.0
        and holdings["INS-GOV-01"] == 0.0
        and holdings["INS-CORP-01"] == 0.0
    )

    # VAL-ACT-05: default at 365 settled once, negative realized PnL, zeroed units.
    act05_ok = (
        default_pay_counts.get("INS-CORP-14", 0) == 1 and holdings["INS-CORP-14"] == 0.0 and default_realized_pnl < 0.0
    )

    act07_ok = max_nav_err < 1e-5
    return [
        ValidationCheckResult("VAL-ACT-01", "accounting", act01_ok, f"coupons_verified={len(coupon_pay_counts)}"),
        ValidationCheckResult("VAL-ACT-02", "accounting", act02_ok, f"accrual_reset_ok={act02_ok}"),
        ValidationCheckResult("VAL-ACT-03", "accounting", act03_ok, f"no_post_terminal_coupon={act03_ok}"),
        ValidationCheckResult("VAL-ACT-04", "accounting", act04_ok, f"maturities={maturity_pay_counts}"),
        ValidationCheckResult("VAL-ACT-05", "accounting", act05_ok, f"default_pnl={default_realized_pnl:.2f}"),
        ValidationCheckResult("VAL-ACT-06", "accounting", act06_ok, f"cash_end={cash:.2f}"),
        ValidationCheckResult("VAL-ACT-07", "accounting", act07_ok, f"max_nav_err={max_nav_err:.2e}"),
    ]
