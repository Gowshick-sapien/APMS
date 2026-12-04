"""Layer 5 Cross-domain mandate & Day-0 consistency checks (VAL-CRD-01..VAL-CRD-04)."""

from __future__ import annotations

import pandas as pd  # type: ignore[import-untyped]

from apms.data.generator.clients import solve_mandate_lp_feasibility
from apms.data.generator.instruments import to_domain_instruments
from apms.data.generator.portfolios import _compute_portfolio_metrics
from apms.data.schemas import ClientsFile, InitialPortfoliosFile, InstrumentCatalogFile
from apms.data.validation.structural import ValidationCheckResult
from apms.governance.policies import PolicyEvalContext, evaluate_day0_policies
from apms.governance.schemas import CounterfactualResult


def run_cross_domain_checks(
    catalog: InstrumentCatalogFile,
    clients_file: ClientsFile,
    portfolios_file: InitialPortfoliosFile,
    quotes_df: pd.DataFrame,
) -> list[ValidationCheckResult]:
    """Execute VAL-CRD-01 through VAL-CRD-04."""
    results: list[ValidationCheckResult] = []
    instruments_map = to_domain_instruments(catalog)
    instruments_list = list(instruments_map.values())

    # VAL-CRD-01: Target weight sum invariant & cap compliance.
    w_ok = all(
        abs(sum(m.target_weights.values()) - 1.0) < 1e-6
        and m.target_weights.get("EQUITY_ETF", 0.0) <= m.max_equity_exposure + 1e-6
        and m.target_weights.get("CORP_BOND", 0.0) <= m.max_credit_exposure + 1e-6
        for m in clients_file.mandates
    )
    results.append(ValidationCheckResult("VAL-CRD-01", "cross_domain", w_ok, f"mandates={len(clients_file.mandates)}"))

    # VAL-CRD-02 & VAL-CRD-03: Day-0 NAV identity and POL-001..POL-010 compliance across 50 portfolios.
    q0 = quotes_df[quotes_df["sim_session"] == 0].set_index("instrument_id")["dirty_price"].to_dict()
    dirty_0 = {str(k): float(v) for k, v in q0.items()}
    cap_by_id = {c.client_id: c.initial_capital for c in clients_file.clients}
    v1_mandate = {m.client_id: m for m in clients_file.mandates if m.mandate_version == 1}

    max_nav_id_err = 0.0
    max_cap_err = 0.0
    compliance_breaches = 0

    for port in portfolios_file.portfolios:
        qty_map = {h.instrument_id: h.quantity for h in port.holdings}
        calc_nav = port.cash_balance + sum(qty * dirty_0[iid] for iid, qty in qty_map.items())
        max_nav_id_err = max(max_nav_id_err, abs(port.day0_nav - calc_nav))
        max_cap_err = max(max_cap_err, abs(port.day0_nav - cap_by_id[port.client_id]))

        nav, liq, cls_w, iss_w, sec_w, dur, hhi, worst_stress = _compute_portfolio_metrics(
            port.cash_balance, qty_map, dirty_0, instruments_map
        )
        cf = CounterfactualResult(
            client_id=port.client_id,
            portfolio_version=1,
            market_snapshot_id="MKT-000",
            pre_nav=nav,
            post_nav=nav,
            pre_cash=port.cash_balance,
            post_cash=port.cash_balance,
            estimated_fee_and_slippage=0.0,
            pre_liquidity_ratio=liq,
            post_liquidity_ratio=liq,
            pre_duration=dur,
            post_duration=dur,
            pre_hhi=hhi,
            post_hhi=hhi,
            pre_drawdown=0.0,
            post_stressed_drawdown=worst_stress,
            pre_issuer_weights=iss_w,
            pre_sector_weights=sec_w,
            post_asset_class_weights=cls_w,
            post_issuer_weights=iss_w,
            post_sector_weights=sec_w,
            stress_drawdown_100bps_rate=worst_stress,
            stress_drawdown_150bps_spread=worst_stress,
        )
        ctx = PolicyEvalContext(
            mandate=v1_mandate[port.client_id],
            portfolio_before=port.to_portfolio_state(),
            counterfactual=cf,
            action="STATIC_PORTFOLIO",
            instruments_by_id=instruments_map,
        )
        res = evaluate_day0_policies(ctx)
        if any(r.status != "PASS" for r in res):
            compliance_breaches += 1

    crd02_ok = (max_nav_id_err < 1e-5) and (max_cap_err < 1e-2)
    results.append(
        ValidationCheckResult(
            "VAL-CRD-02", "cross_domain", crd02_ok, f"nav_err={max_nav_id_err:.2e}, cap_err={max_cap_err:.2e}"
        )
    )
    results.append(
        ValidationCheckResult("VAL-CRD-03", "cross_domain", compliance_breaches == 0, f"breaches={compliance_breaches}")
    )

    # VAL-CRD-04: All 52 mandates strictly LP-feasible.
    lp_passed = sum(1 for m in clients_file.mandates if solve_mandate_lp_feasibility(m, instruments_list) is not None)
    results.append(
        ValidationCheckResult(
            "VAL-CRD-04",
            "cross_domain",
            lp_passed == len(clients_file.mandates),
            f"feasible={lp_passed}/{len(clients_file.mandates)}",
        )
    )

    return results
