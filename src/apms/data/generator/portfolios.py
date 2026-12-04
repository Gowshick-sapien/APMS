"""Deterministic 8-step Day-0 portfolio initializer (Deliverable D1.3)."""

from __future__ import annotations

import json
import math
from pathlib import Path

from apms.data.generator.clients import (
    DEFAULT_CLIENTS_PATH,
    build_and_write_clients,
    solve_mandate_lp_feasibility,
)
from apms.data.generator.config import (
    DEFAULT_CONFIG_PATH,
    compute_normalized_file_sha256,
    load_generator_config,
)
from apms.data.generator.instruments import (
    DEFAULT_INSTRUMENTS_PATH,
    build_and_write_instruments,
    to_domain_instruments,
)
from apms.data.schemas import (
    ClientsFile,
    Day0PortfolioHolding,
    Day0PortfolioRecord,
    InitialPortfoliosFile,
    InstrumentCatalogFile,
)
from apms.financial.schemas import (
    OPERATING_CASH_INSTRUMENT_ID,
    ClientMandate,
    ClientProfile,
    Instrument,
    PortfolioState,
)
from apms.governance.policies import (
    PolicyEvalContext,
    evaluate_day0_policies,
    is_issuer_cap_applicable,
    is_sector_cap_applicable,
)
from apms.governance.schemas import CounterfactualResult

DEFAULT_PORTFOLIOS_PATH = Path("datasets/clients/initial_portfolios_v1.json")


def _compute_portfolio_metrics(
    cash_balance: float,
    holdings_qty: dict[str, float],
    dirty_prices: dict[str, float],
    instruments: dict[str, Instrument],
) -> tuple[float, float, dict[str, float], dict[str, float], dict[str, float], float, float, float]:
    """Compute NAV, liquidity ratio, class/issuer/sector weights, duration, HHI, and stress."""
    holdings_val = sum(qty * dirty_prices[iid] for iid, qty in holdings_qty.items() if qty > 0.0)
    nav = cash_balance + holdings_val

    class_weights: dict[str, float] = {"CASH": cash_balance / nav}
    issuer_weights: dict[str, float] = {}
    sector_weights: dict[str, float] = {}
    liq_num = cash_balance
    duration = 0.0
    hhi = 0.0
    stress_rate = 0.0
    stress_spread = 0.0

    for iid, qty in holdings_qty.items():
        if qty <= 0.0:
            continue
        inst = instruments[iid]
        val = qty * dirty_prices[iid]
        w = val / nav
        class_weights[inst.asset_class] = class_weights.get(inst.asset_class, 0.0) + w
        if is_issuer_cap_applicable(inst):
            issuer_weights[inst.issuer_id] = issuer_weights.get(inst.issuer_id, 0.0) + w
        if is_sector_cap_applicable(inst):
            sector_weights[inst.sector] = sector_weights.get(inst.sector, 0.0) + w
        liq_num += val * inst.base_liquidity_haircut
        duration += w * inst.modified_duration
        if inst.asset_class != "CASH":
            hhi += w * w
        stress_rate += w * inst.modified_duration * 0.01
        if inst.asset_class == "CORP_BOND":
            stress_spread += w * inst.modified_duration * 0.015

    liquidity_ratio = liq_num / nav
    return (
        nav,
        liquidity_ratio,
        class_weights,
        issuer_weights,
        sector_weights,
        duration,
        hhi,
        max(stress_rate, stress_spread),
    )


def _initialize_single_portfolio(
    client: ClientProfile,
    mandate: ClientMandate,
    instruments_list: list[Instrument],
    dirty_prices: dict[str, float],
) -> Day0PortfolioRecord:
    """Execute the 8-step Day-0 initialization contract for one client."""
    instruments = {i.instrument_id: i for i in instruments_list}

    # Step 1: Confirm mandate LP feasibility.
    lp_weights = solve_mandate_lp_feasibility(mandate, instruments_list)
    if lp_weights is None:
        raise ValueError(f"{client.client_id} mandate_v1 is LP-infeasible.")

    # Step 2: Construct continuous target allocation preserving 0.80 safety margin on issuer/sector caps.
    alloc_weights: dict[str, float] = {}
    for inst, w in zip(instruments_list, lp_weights, strict=True):
        if w > 1e-4 and inst.instrument_id != OPERATING_CASH_INSTRUMENT_ID:
            alloc_weights[inst.instrument_id] = float(w)

    # Ensure mandatory Day-0 edge holdings for fallen-angel & default scenarios.
    mandatory_iid: str | None = None
    if client.client_id in {"CLT-014", "CLT-024"}:
        mandatory_iid = "INS-CORP-08"
    elif client.client_id in {"CLT-038", "CLT-041"}:
        mandatory_iid = "INS-CORP-14"

    if mandatory_iid is not None and alloc_weights.get(mandatory_iid, 0.0) < 0.03:
        alloc_weights[mandatory_iid] = 0.04

    # Step 3: Discretize into valid integer lot multiples.
    holdings_qty: dict[str, float] = {}
    total_allocated = 0.0
    for iid, w in alloc_weights.items():
        inst = instruments[iid]
        p = dirty_prices[iid]
        lot = inst.min_lot_size
        qty = math.floor((w * client.initial_capital) / (p * lot)) * lot
        if qty > 0.0:
            holdings_qty[iid] = qty
            total_allocated += qty * p

    # Ensure mandatory holding has at least 1 lot.
    if mandatory_iid is not None and holdings_qty.get(mandatory_iid, 0.0) <= 0.0:
        inst = instruments[mandatory_iid]
        lot = inst.min_lot_size
        holdings_qty[mandatory_iid] = lot
        total_allocated += lot * dirty_prices[mandatory_iid]

    # Step 4: Recompute post-rounding cash & portfolio metrics.
    cash_balance = round(client.initial_capital - total_allocated, 6)
    if cash_balance < 0.0:
        # Trim largest non-mandatory position to keep cash strictly non-negative.
        for iid in sorted(holdings_qty, key=lambda k: holdings_qty[k] * dirty_prices[k], reverse=True):
            if iid == mandatory_iid:
                continue
            p = dirty_prices[iid]
            lot = instruments[iid].min_lot_size
            while cash_balance < 0.0 and holdings_qty[iid] >= lot:
                holdings_qty[iid] -= lot
                cash_balance = round(cash_balance + lot * p, 6)
            if holdings_qty[iid] <= 0.0:
                del holdings_qty[iid]
            if cash_balance >= 0.0:
                break

    # Step 5: Residual allocation adjustment if excess cash > target liquidity + 2%.
    nav, liq_ratio, class_w, iss_w, sec_w, dur, hhi, worst_stress = _compute_portfolio_metrics(
        cash_balance, holdings_qty, dirty_prices, instruments
    )
    if (cash_balance / nav) > mandate.min_liquidity_ratio + 0.02:
        for candidate in ("INS-MM-02", "INS-GOV-02"):
            inst = instruments[candidate]
            if inst.asset_class in mandate.restricted_classes or inst.instrument_id in mandate.restricted_instruments:
                continue
            p = dirty_prices[candidate]
            lot = inst.min_lot_size
            max_spend = cash_balance - (mandate.min_liquidity_ratio * nav)
            if max_spend > p * lot:
                add_lots = min(int(max_spend // (p * lot)), 50)
                if add_lots > 0:
                    candidate_qty = holdings_qty.get(candidate, 0.0) + add_lots * lot
                    test_qty = dict(holdings_qty)
                    test_qty[candidate] = candidate_qty
                    test_cash = round(cash_balance - add_lots * lot * p, 6)
                    _, test_liq, _, _, _, test_dur, _, _ = _compute_portfolio_metrics(
                        test_cash, test_qty, dirty_prices, instruments
                    )
                    if test_liq >= mandate.min_liquidity_ratio + 0.01 and test_dur <= mandate.max_duration - 0.1:
                        holdings_qty = test_qty
                        cash_balance = test_cash
                        break

    # Step 6: Compute final Day-0 metrics & build holdings list.
    nav, liq_ratio, class_w, iss_w, sec_w, dur, hhi, worst_stress = _compute_portfolio_metrics(
        cash_balance, holdings_qty, dirty_prices, instruments
    )
    holding_lines = [
        Day0PortfolioHolding(
            instrument_id=iid,
            quantity=qty,
            cost_basis_dirty_price=dirty_prices[iid],
        )
        for iid, qty in sorted(holdings_qty.items())
        if qty > 0.0
    ]

    # Step 7: Evaluate POL-001..POL-010 via shared Governance Policy Catalog.
    state = PortfolioState(
        client_id=client.client_id,
        portfolio_version=1,
        sim_session=0,
        cash_balance=cash_balance,
        accrued_interest_breakdown=0.0,
        holdings=holdings_qty,
        cost_basis={h.instrument_id: h.cost_basis_dirty_price for h in holding_lines},
        nav=nav,
        peak_nav=nav,
    )
    cf = CounterfactualResult(
        client_id=client.client_id,
        portfolio_version=1,
        market_snapshot_id="MKT-000",
        pre_nav=nav,
        post_nav=nav,
        pre_cash=cash_balance,
        post_cash=cash_balance,
        estimated_fee_and_slippage=0.0,
        estimated_spread_cost_bps=0.0,
        estimated_net_yield=0.0,
        pre_liquidity_ratio=liq_ratio,
        post_liquidity_ratio=liq_ratio,
        pre_duration=dur,
        post_duration=dur,
        pre_hhi=hhi,
        post_hhi=hhi,
        pre_drawdown=0.0,
        post_stressed_drawdown=worst_stress,
        pre_issuer_weights=iss_w,
        pre_sector_weights=sec_w,
        post_asset_class_weights=class_w,
        post_issuer_weights=iss_w,
        post_sector_weights=sec_w,
        stress_drawdown_100bps_rate=worst_stress,
        stress_drawdown_150bps_spread=worst_stress,
    )
    ctx = PolicyEvalContext(
        mandate=mandate,
        portfolio_before=state,
        counterfactual=cf,
        action="STATIC_PORTFOLIO",
        instruments_by_id=instruments,
    )
    results = evaluate_day0_policies(ctx)
    failed = [r for r in results if r.status != "PASS"]

    # Step 8: Hard fail if any policy or NAV conservation check fails.
    if failed:
        raise ValueError(f"Day-0 portfolio failed compliance for {client.client_id}: {failed}")
    if abs(nav - client.initial_capital) >= 1e-2:
        raise ValueError(f"Day-0 NAV residual {abs(nav - client.initial_capital)} >= 1e-2 for {client.client_id}.")

    return Day0PortfolioRecord(
        client_id=client.client_id,
        portfolio_version=1,
        sim_session=0,
        cash_balance=cash_balance,
        accrued_interest_breakdown=0.0,
        holdings=holding_lines,
        day0_nav=round(nav, 6),
        day0_liquidity_ratio=round(liq_ratio, 6),
        day0_compliance_status="PASS",
    )


def generate_initial_portfolios(
    clients_file: ClientsFile,
    catalog: InstrumentCatalogFile,
    *,
    schema_version: str = "1.0.0",
) -> InitialPortfoliosFile:
    """Generate and verify Day-0 compliant initial portfolios for all 50 accounts."""
    instruments_map = to_domain_instruments(catalog)
    instruments_list = list(instruments_map.values())
    dirty_prices = {rec.instrument_id: rec.initial_clean_price for rec in catalog.instruments}
    v1_mandates = {m.client_id: m for m in clients_file.mandates if m.mandate_version == 1}

    records = [
        _initialize_single_portfolio(client, v1_mandates[client.client_id], instruments_list, dirty_prices)
        for client in clients_file.clients
    ]
    return InitialPortfoliosFile(schema_version=schema_version, portfolios=records)


def build_and_write_initial_portfolios(
    config_path: Path = DEFAULT_CONFIG_PATH,
    instruments_path: Path = DEFAULT_INSTRUMENTS_PATH,
    clients_path: Path = DEFAULT_CLIENTS_PATH,
    output_path: Path = DEFAULT_PORTFOLIOS_PATH,
) -> tuple[InitialPortfoliosFile, str]:
    """Generate and persist initial_portfolios_v1.json deterministically."""
    spec, _ = load_generator_config(config_path)
    if not instruments_path.exists():
        catalog, _ = build_and_write_instruments(config_path, instruments_path)
    else:
        catalog = InstrumentCatalogFile.model_validate(json.loads(instruments_path.read_text(encoding="utf-8")))

    if not clients_path.exists():
        clients_file, _ = build_and_write_clients(config_path, instruments_path, clients_path)
    else:
        clients_file = ClientsFile.model_validate(json.loads(clients_path.read_text(encoding="utf-8")))

    portfolios_file = generate_initial_portfolios(
        clients_file,
        catalog,
        schema_version=spec.data_schema_version,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(portfolios_file.model_dump(mode="json"), indent=2) + "\n"
    output_path.write_bytes(serialized.encode("utf-8"))
    return portfolios_file, compute_normalized_file_sha256(output_path)
