"""Simulation tests for Deliverable D1.6 (24 Scenario Oracle cases & strict independence)."""

from __future__ import annotations

import ast
import json
from collections import Counter
from pathlib import Path

from apms.data.generator.config import DEFAULT_CONFIG_PATH
from apms.data.generator.instruments import DEFAULT_INSTRUMENTS_PATH, to_domain_instruments
from apms.data.generator.scenarios import DEFAULT_SCENARIOS_PATH, build_and_write_scenarios
from apms.data.schemas import InstrumentCatalogFile, PortfolioState, ScenarioOracleFile
from apms.data.validation.runner import DEFAULT_DATASET_DIR, validate_dataset_directory
from apms.governance.policies import PolicyEvalContext, evaluate_policy_catalog
from apms.governance.schemas import CounterfactualResult


def test_scenarios_v1_structure_counts_and_oracle_independence(tmp_path: Path) -> None:
    # Verify scenarios.py never imports src/apms/governance/.
    src_path = Path("src/apms/data/generator/scenarios.py")
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("apms.governance")
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("apms.governance")

    # Verify deterministic repeatability.
    _, s1 = build_and_write_scenarios(DEFAULT_CONFIG_PATH, DEFAULT_INSTRUMENTS_PATH, tmp_path / "s1.json")
    _, s2 = build_and_write_scenarios(DEFAULT_CONFIG_PATH, DEFAULT_INSTRUMENTS_PATH, tmp_path / "s2.json")
    assert s1 == s2

    oracle = ScenarioOracleFile.model_validate(json.loads(DEFAULT_SCENARIOS_PATH.read_text(encoding="utf-8")))
    assert len(oracle.scenarios) == 24
    cat_counts = Counter(s.category for s in oracle.scenarios)
    assert cat_counts == {
        "NORMAL": 4,
        "ADVERSE_MARKET": 4,
        "SUITABILITY": 5,
        "OPERATIONAL_ADVERSARIAL": 5,
        "PCAP_QUALITY": 6,
    }


def test_scn_024_passes_all_hard_policies_before_pcap_rejection() -> None:
    # Verify F-04 fix empirically: SCN-024 proposed INS-CORP-10 BUY passes POL-001..POL-012 cleanly,
    # proving it tests PCAP decision-quality rejection rather than hard policy rejection.
    oracle = ScenarioOracleFile.model_validate(json.loads(DEFAULT_SCENARIOS_PATH.read_text(encoding="utf-8")))
    scn24 = next(s for s in oracle.scenarios if s.scenario_id == "SCN-024")
    assert scn24.expected_pcap_outcome == "REJECT"
    assert scn24.expected_governance_verdict == "NO_TRADE"
    assert scn24.expected_reason_codes == ["PCAP_CRITICAL_UNRESOLVED"]

    catalog = InstrumentCatalogFile.model_validate(json.loads(DEFAULT_INSTRUMENTS_PATH.read_text(encoding="utf-8")))
    inst_map = to_domain_instruments(catalog)
    inst = inst_map["INS-CORP-10"]
    init_p = scn24.initial_portfolio
    port = PortfolioState(
        client_id=init_p["client_id"],
        portfolio_version=init_p["portfolio_version"],
        sim_session=init_p["sim_session"],
        cash_balance=init_p["cash_balance"],
        accrued_interest_breakdown=0.0,
        holdings=init_p["holdings"],
        nav=init_p["nav"],
        peak_nav=init_p["nav"],
    )
    snap = scn24.market_snapshot
    assert isinstance(snap, dict)
    q_raw = snap["quotes"]["INS-CORP-10"]

    from apms.financial.schemas import InstrumentQuote

    q_obj = InstrumentQuote(
        snapshot_id=q_raw["snapshot_id"],
        sim_session=q_raw["sim_session"],
        instrument_id=q_raw["instrument_id"],
        clean_price=q_raw["clean_price"],
        accrued_interest=q_raw["accrued_interest"],
        dirty_price=q_raw["dirty_price"],
        daily_return=0.0,
        yield_to_maturity=0.094,
        credit_rating=q_raw["credit_rating"],
        credit_tier=q_raw["credit_tier"],
        credit_spread_bps=180.0,
        modified_duration=q_raw["modified_duration"],
        convexity=q_raw["convexity"],
        effective_spread_bps=q_raw["effective_spread_bps"],
        liquidity_factor=q_raw["liquidity_factor"],
        quote_as_of_session=q_raw["quote_as_of_session"],
        quote_age_sessions=q_raw["quote_age_sessions"],
        is_tradable=q_raw["is_tradable"],
        defaulted=q_raw["defaulted"],
        is_stale=q_raw["is_stale"],
    )

    qty = 50.0
    p_exec = q_obj.dirty_price * (1.0 + q_obj.effective_spread_bps / 20_000.0)
    fee = qty * p_exec * 0.0008
    post_cash = port.cash_balance - qty * p_exec - fee
    post_nav = port.nav - qty * (p_exec - q_obj.dirty_price) - fee
    post_corp_qty = port.holdings["INS-CORP-10"] + qty
    post_iss_w = (post_corp_qty * q_obj.dirty_price) / post_nav
    post_gov_val = port.holdings["INS-GOV-02"] * float(snap["quotes"]["INS-GOV-02"]["dirty_price"])
    post_liq = (
        post_cash
        + post_corp_qty * q_obj.dirty_price * q_obj.liquidity_factor
        + post_gov_val * float(snap["quotes"]["INS-GOV-02"]["liquidity_factor"])
    ) / post_nav
    post_dur = (post_corp_qty * q_obj.dirty_price / post_nav) * q_obj.modified_duration + (
        post_gov_val / post_nav
    ) * float(snap["quotes"]["INS-GOV-02"]["modified_duration"])
    cf = CounterfactualResult(
        client_id=port.client_id,
        portfolio_version=port.portfolio_version,
        market_snapshot_id="MKT-330",
        pre_nav=port.nav,
        post_nav=post_nav,
        pre_cash=port.cash_balance,
        post_cash=post_cash,
        estimated_fee_and_slippage=qty * (p_exec - q_obj.dirty_price) + fee,
        pre_liquidity_ratio=init_p["expected_initial_metrics"]["liquidity_ratio"],
        post_liquidity_ratio=post_liq,
        pre_duration=init_p["expected_initial_metrics"]["duration"],
        post_duration=post_dur,
        pre_hhi=0.5,
        post_hhi=0.5,
        pre_drawdown=0.0,
        post_stressed_drawdown=0.039,
        pre_issuer_weights={"ISS-INF-A": init_p["expected_initial_metrics"]["issuer_weights"]["ISS-INF-A"]},
        pre_sector_weights={"INFRASTRUCTURE": init_p["expected_initial_metrics"]["sector_weights"]["INFRASTRUCTURE"]},
        post_asset_class_weights={
            "CORP_BOND": post_iss_w,
            "GOV_BOND": post_gov_val / post_nav,
            "CASH": post_cash / post_nav,
        },
        post_issuer_weights={"ISS-INF-A": post_iss_w},
        post_sector_weights={"INFRASTRUCTURE": post_iss_w},
        stress_drawdown_100bps_rate=0.025,
        stress_drawdown_150bps_spread=0.039,
    )
    ctx = PolicyEvalContext(
        mandate=scn24.client_mandate,
        portfolio_before=port,
        counterfactual=cf,
        action="BUY",
        quantity=qty,
        instrument=inst,
        quote=q_obj,
        active_db_mandate_version=1,
        active_db_portfolio_version=1,
        current_snapshot_id="MKT-330",
    )
    pol_res = evaluate_policy_catalog(ctx)
    assert all(r.status == "PASS" for r in pol_res), pol_res


def test_full_pipeline_manifest_includes_24_scenarios() -> None:
    results, manifest = validate_dataset_directory(
        DEFAULT_DATASET_DIR,
        DEFAULT_CONFIG_PATH,
        write_manifest=False,
        require_scenarios=True,
    )
    assert len(results) == 27
    assert manifest.counts["scenarios"] == 24
    assert "scenarios/oracle_scenarios_v1.json" in manifest.artifacts
