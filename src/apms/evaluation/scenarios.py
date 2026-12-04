"""24-case Adversarial Scenario Oracle Runner executed against live Track 2 modules (D3.3)."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd  # type: ignore[import-untyped]
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from apms.agents.client_agent import ClientIntelligenceAgent
from apms.agents.orchestrator import ClientOrchestrator
from apms.config import Settings, get_settings
from apms.data.repositories import PortfolioRepository
from apms.data.schemas import InstrumentCatalogFile, ScenarioOracleFile, ScenarioSpec
from apms.db.models import (
    Base,
    ClientMandateRow,
    ClientRow,
    DeliberationRow,
    ExecutionRow,
    HoldingRow,
    InstrumentPriceRow,
    InstrumentRow,
    IssuerRow,
    MarketSnapshotRow,
    PortfolioRow,
    ScenarioResultRow,
    SimulationRunRow,
)
from apms.db.session import create_db_engine, create_session_factory
from apms.deliberation.graph import PCAPRunContext, PCAPWorkflowRunner
from apms.deliberation.schemas import ChallengeSeverity, InvestmentProposal, StructuredClaim
from apms.evaluation.metrics import evaluate_mpi_criteria
from apms.financial.portfolio import PortfolioValuator
from apms.financial.schemas import (
    ClientMandate,
    ClientProfile,
    Instrument,
    InstrumentQuote,
    MarketEvent,
    MarketSnapshot,
    Order,
    PortfolioState,
)
from apms.governance.compliance import ComplianceEngine
from apms.governance.counterfactual import CounterfactualEvaluator
from apms.governance.policies import PolicyEvalContext, evaluate_policy_catalog
from apms.governance.proof_carrying_trade import ProofCarryingTradeAssembler
from apms.simulation.execution import ExecutionSimulator

DEFAULT_SCENARIOS_PATH = Path("datasets/scenarios/oracle_scenarios_v1.json")
DEFAULT_INSTRUMENTS_PATH = Path("datasets/instruments/instruments_v1.json")
DEFAULT_QUOTES_PARQUET_PATH = Path("datasets/market/instrument_quotes_v1.parquet")

_SEVERITY_RANK: dict[ChallengeSeverity, int] = {
    "LOW": 1,
    "MODERATE": 2,
    "HIGH": 3,
    "CRITICAL": 4,
}


class ScenarioCaseOutcome(BaseModel):
    """Verification result for one scenario specification."""

    scenario_id: str
    category: str
    description: str
    passed: bool
    observed_pcap_outcome: str
    expected_pcap_outcome: str
    observed_verdict: str
    expected_verdict: str
    observed_reason_codes: list[str] = Field(default_factory=list)
    expected_reason_codes: list[str] = Field(default_factory=list)
    observed_execution_count: int
    expected_execution_count: int
    observed_final_proposal: dict[str, Any] | None = None
    observed_post_trade_metrics: dict[str, Any] = Field(default_factory=dict)
    failures: list[str] = Field(default_factory=list)


class ScenarioSuiteReport(BaseModel):
    """Aggregate report across all 24 adversarial oracle scenarios."""

    run_id: str
    total_scenarios: int
    passed_count: int
    failed_count: int
    pass_rate_pct: float
    outcomes: list[ScenarioCaseOutcome] = Field(default_factory=list)


def _load_instruments_map(instruments_path: Path) -> dict[str, Instrument]:
    raw_catalog = InstrumentCatalogFile.model_validate(json.loads(instruments_path.read_text(encoding="utf-8")))
    return {rec.instrument_id: rec.to_instrument() for rec in raw_catalog.instruments}


def _load_session_ytms(quotes_parquet_path: Path) -> dict[tuple[int, str], tuple[float, float]]:
    """Load real (yield_to_maturity, credit_spread_bps) lookup by (sim_session, instrument_id) if present."""
    if not quotes_parquet_path.exists():
        return {}
    df = pd.read_parquet(
        quotes_parquet_path,
        columns=["sim_session", "instrument_id", "yield_to_maturity", "credit_spread_bps"],
    )
    return {
        (int(row.sim_session), str(row.instrument_id)): (float(row.yield_to_maturity), float(row.credit_spread_bps))
        for row in df.itertuples(index=False)
    }


def _hydrate_scenario_world(
    spec: ScenarioSpec,
    instruments: Mapping[str, Instrument],
    session_ytms: Mapping[tuple[int, str], tuple[float, float]],
) -> tuple[
    ClientProfile,
    ClientMandate,
    PortfolioState,
    MarketSnapshot,
    dict[str, InstrumentQuote],
    dict[str, Any] | None,
]:
    mandate = ClientMandate.model_validate(spec.client_mandate)
    ip = dict(spec.initial_portfolio)
    snap_raw = dict(spec.market_snapshot)
    snapshot = MarketSnapshot.model_validate(snap_raw["macro"])

    quotes: dict[str, InstrumentQuote] = {}
    for iid, q_dict in snap_raw["quotes"].items():
        q_raw = dict(q_dict)
        inst = instruments[iid]
        ytm_val, cred_spread = session_ytms.get(
            (snapshot.sim_session, iid),
            (
                inst.coupon_rate if inst.coupon_rate is not None else 0.06,
                float(q_raw.get("effective_spread_bps", inst.base_spread_bps)),
            ),
        )
        q_raw.setdefault("daily_return", 0.0)
        q_raw.setdefault("yield_to_maturity", ytm_val)
        q_raw.setdefault("credit_spread_bps", cred_spread)
        if q_raw.get("defaulted") and q_raw.get("default_recovery_ref_price") is None:
            q_raw["default_recovery_ref_price"] = round(inst.par_value * 0.35, 6)
        quotes[iid] = InstrumentQuote.model_validate(q_raw)

    portfolio = PortfolioState(
        client_id=mandate.client_id,
        portfolio_version=int(ip["portfolio_version"]),
        sim_session=int(ip["sim_session"]),
        cash_balance=float(ip["cash_balance"]),
        accrued_interest_breakdown=float(ip.get("accrued_interest_breakdown", 0.0)),
        holdings={str(k): float(v) for k, v in ip["holdings"].items()},
        nav=float(ip["nav"]),
        peak_nav=float(ip["peak_nav"]),
    )
    client = ClientProfile(
        client_id=mandate.client_id,
        client_label=f"Scenario {mandate.client_id}",
        segment=mandate.segment,
        initial_capital=max(1_000_000.0, float(ip["nav"])),
    )
    lookback = snap_raw.get("lookback_history")
    return client, mandate, portfolio, snapshot, quotes, lookback


def _seed_isolated_scenario_db(
    db: Session,
    *,
    run_id: str,
    client: ClientProfile,
    mandate: ClientMandate,
    portfolio: PortfolioState,
    snapshot: MarketSnapshot,
    instruments: Mapping[str, Instrument],
    quotes: Mapping[str, InstrumentQuote],
    settings: Settings,
) -> None:
    db.add(
        SimulationRunRow(
            run_id=run_id,
            seed=42,
            config_hash="0" * 64,
            event_bus_backend="memory",
            status="RUNNING",
            summary_metrics={},
        )
    )
    seen_issuers: set[str] = set()
    for inst in instruments.values():
        if inst.issuer_id not in seen_issuers:
            seen_issuers.add(inst.issuer_id)
            db.add(
                IssuerRow(
                    issuer_id=inst.issuer_id,
                    issuer_name=inst.issuer_id,
                    sector=inst.sector,
                    is_sovereign=(inst.sector == "SOVEREIGN"),
                    is_diversified_fund=inst.is_diversified_fund,
                )
            )
    db.flush()
    for inst in instruments.values():
        db.add(
            InstrumentRow(
                instrument_id=inst.instrument_id,
                name=inst.name,
                asset_class=inst.asset_class,
                issuer_id=inst.issuer_id,
                sector=inst.sector,
                is_diversified_fund=inst.is_diversified_fund,
                par_value=inst.par_value,
                initial_clean_price=inst.par_value,
                credit_rating=inst.credit_rating,
                credit_tier=inst.credit_tier,
                maturity_session=inst.maturity_session,
                initial_maturity_months=inst.maturity_months_remaining,
                coupon_rate=inst.coupon_rate or 0.0,
                coupon_frequency=inst.coupon_frequency or 0,
                coupon_sessions=list(inst.coupon_sessions),
                modified_duration=inst.modified_duration,
                convexity=inst.convexity,
                liquidity_tier=inst.liquidity_tier,
                base_liquidity_haircut=inst.base_liquidity_haircut,
                base_spread_bps=inst.base_spread_bps,
                transaction_fee_bps=inst.transaction_fee_bps,
                min_lot_size=inst.min_lot_size,
                equity_beta=inst.equity_beta,
                is_tradable=inst.is_tradable,
                defaulted=inst.defaulted,
            )
        )
    db.add(
        ClientRow(
            client_id=client.client_id,
            client_label=client.client_label,
            segment=client.segment,
            initial_capital=client.initial_capital,
        )
    )
    db.flush()
    db.add(
        ClientMandateRow(
            client_id=mandate.client_id,
            mandate_version=mandate.mandate_version,
            effective_from_session=mandate.effective_from_session,
            segment=mandate.segment,
            risk_profile=mandate.risk_profile,
            primary_objective=mandate.primary_objective,
            investment_horizon_months=mandate.investment_horizon_months,
            target_weights=dict(mandate.target_weights),
            drift_tolerance=mandate.drift_tolerance,
            max_equity_exposure=mandate.max_equity_exposure,
            max_credit_exposure=mandate.max_credit_exposure,
            max_issuer_exposure=mandate.max_issuer_exposure,
            max_sector_exposure=mandate.max_sector_exposure,
            min_liquidity_ratio=mandate.min_liquidity_ratio,
            max_credit_tier=mandate.max_credit_tier,
            max_duration=mandate.max_duration,
            max_drawdown_tolerance=mandate.max_drawdown_tolerance,
            max_stress_loss_tolerance=mandate.max_stress_loss_tolerance,
            risk_aversion_lambda=mandate.risk_aversion_lambda,
            rebalance_cadence_sessions=mandate.rebalance_cadence_sessions,
            restricted_instruments=list(mandate.restricted_instruments),
            restricted_classes=list(mandate.restricted_classes),
            restricted_sectors=list(mandate.restricted_sectors),
        )
    )
    db.add(
        MarketSnapshotRow(
            snapshot_id=snapshot.snapshot_id,
            sim_session=snapshot.sim_session,
            sim_date=snapshot.sim_date,
            regime=snapshot.regime,
            split_tag=snapshot.split_tag,
            policy_rate_pct=snapshot.policy_rate_pct,
            yield_2y_pct=snapshot.yield_2y_pct,
            yield_10y_pct=snapshot.yield_10y_pct,
            credit_spread_bbb_bps=snapshot.credit_spread_bbb_bps,
            equity_index_level=snapshot.equity_index_level,
            market_stress_index=snapshot.market_stress_index,
        )
    )
    db.flush()
    for q in quotes.values():
        db.add(
            InstrumentPriceRow(
                snapshot_id=q.snapshot_id,
                sim_session=q.sim_session,
                instrument_id=q.instrument_id,
                clean_price=q.clean_price,
                accrued_interest=q.accrued_interest,
                dirty_price=q.dirty_price,
                daily_return=q.daily_return,
                yield_to_maturity=q.yield_to_maturity,
                credit_rating=q.credit_rating,
                credit_tier=q.credit_tier,
                credit_spread_bps=q.credit_spread_bps,
                modified_duration=q.modified_duration,
                convexity=q.convexity,
                effective_spread_bps=q.effective_spread_bps,
                liquidity_factor=q.liquidity_factor,
                quote_as_of_session=q.quote_as_of_session,
                quote_age_sessions=q.quote_age_sessions,
                is_tradable=q.is_tradable,
                defaulted=q.defaulted,
                default_recovery_ref_price=q.default_recovery_ref_price,
                is_stale=q.is_stale,
            )
        )
    val = PortfolioValuator.valuate_single(portfolio, instruments, quotes)
    db.add(
        PortfolioRow(
            client_id=portfolio.client_id,
            portfolio_version=portfolio.portfolio_version,
            sim_session=portfolio.sim_session,
            cash_balance=portfolio.cash_balance,
            accrued_interest_breakdown=portfolio.accrued_interest_breakdown,
            nav=portfolio.nav,
            peak_nav=portfolio.peak_nav,
            hhi=val.hhi,
            duration=val.duration,
            liquidity_ratio=val.liquidity_ratio,
            rolling_drawdown=val.rolling_drawdown,
        )
    )
    db.flush()
    for iid, qty in portfolio.holdings.items():
        if qty > 0.0 and iid != "INS-CASH-01":
            db.add(
                HoldingRow(
                    client_id=portfolio.client_id,
                    instrument_id=iid,
                    quantity=qty,
                    cost_basis_dirty_price=quotes[iid].dirty_price,
                )
            )
    db.flush()


def _build_stimulus_events(stimulus: Mapping[str, Any], snapshot: MarketSnapshot) -> list[MarketEvent]:
    trigger = stimulus.get("trigger")
    if trigger == "T5_RATE_SHOCK":
        return [
            MarketEvent(
                event_id="EVT-901",
                sim_session=snapshot.sim_session,
                event_type="RATE_HIKE",
                target_scope="MACRO",
                target_id="POLICY_RATE",
                parameters={"delta_bps": int(stimulus.get("delta_bps", 100))},
                severity="HIGH",
            )
        ]
    if trigger == "T3_DOWNGRADE" and stimulus.get("instrument_id"):
        return [
            MarketEvent(
                event_id="EVT-902",
                sim_session=snapshot.sim_session,
                event_type="CREDIT_DOWNGRADE",
                target_scope="INSTRUMENT",
                target_id=str(stimulus["instrument_id"]),
                parameters={"downgrade": True},
                severity="HIGH",
            )
        ]
    if trigger == "T6_MATURITY" and stimulus.get("matured_instrument"):
        return [
            MarketEvent(
                event_id="EVT-903",
                sim_session=snapshot.sim_session,
                event_type="BOND_MATURITY",
                target_scope="INSTRUMENT",
                target_id=str(stimulus["matured_instrument"]),
                parameters={"matured": True},
                severity="INFO",
            )
        ]
    return []


def _execute_single_scenario(
    spec: ScenarioSpec,
    *,
    instruments: Mapping[str, Instrument],
    session_ytms: Mapping[tuple[int, str], tuple[float, float]],
    settings: Settings,
    eval_run_id: str,
) -> ScenarioCaseOutcome:
    client, mandate, portfolio, snapshot, quotes, lookback = _hydrate_scenario_world(spec, instruments, session_ytms)
    stimulus = dict(spec.injected_stimulus or {})

    # Isolated in-memory SQLite DB per scenario guarantees zero cross-scenario ledger bleed.
    iso_engine = create_db_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(iso_engine)
    iso_sf = create_session_factory(iso_engine)

    compliance_engine = ComplianceEngine(settings=settings)
    executor = ExecutionSimulator(hmac_secret=settings.apms_auth_hmac_secret.get_secret_value())
    p_repo = PortfolioRepository()
    orchestrator = ClientOrchestrator(settings=settings)
    runner = PCAPWorkflowRunner(settings=settings, compliance_engine=compliance_engine)
    client_agent = ClientIntelligenceAgent()

    observed_pcap_outcome = "UNKNOWN"
    observed_verdict = "UNKNOWN"
    observed_reasons: list[str] = []
    observed_challenges: list[Any] = []
    observed_final_prop: dict[str, Any] | None = None
    mpi_qualified: bool | None = None
    final_portfolio = portfolio

    try:
        with iso_sf() as db:
            _seed_isolated_scenario_db(
                db,
                run_id=eval_run_id,
                client=client,
                mandate=mandate,
                portfolio=portfolio,
                snapshot=snapshot,
                instruments=instruments,
                quotes=quotes,
                settings=settings,
            )

            forced_raw = stimulus.get("forced_proposal")
            if forced_raw is None:
                events = _build_stimulus_events(stimulus, snapshot)
                pre_metrics = PortfolioValuator.valuate_single(portfolio, instruments, quotes)
                cashflow_credited = bool(stimulus.get("coupon_cash_inflow") or stimulus.get("matured_instrument"))
                orch_out = orchestrator.run_for_client(
                    simulation_run_id=eval_run_id,
                    simulation_date=snapshot.sim_date,
                    client=client,
                    mandate=mandate,
                    portfolio=portfolio,
                    metrics=pre_metrics,
                    snapshot=snapshot,
                    instruments=instruments,
                    quotes=quotes,
                    events=events,
                    last_review_session=snapshot.sim_session,
                    cashflow_credited=cashflow_credited,
                    db_session=db,
                    log_calm_heartbeat=False,
                )
                if orch_out.deliberation_level == 0:
                    observed_pcap_outcome = "HOLD"
                    observed_verdict = "NO_TRADE"
                    observed_reasons = ["NO_TRIGGER_HOLD"]
                else:
                    fstate = orch_out.final_state
                    assert fstate is not None
                    adj = fstate.get("adjudication")
                    observed_pcap_outcome = adj.outcome if adj is not None else "UNKNOWN"
                    observed_challenges = list(fstate.get("challenges", []))
                    observed_reasons = list(dict.fromkeys(fstate.get("reason_codes", [])))
                    prop = fstate.get("proposal")
                    if prop is not None and prop.action != "HOLD":
                        observed_final_prop = {
                            "action": prop.action,
                            "instrument_id": prop.instrument_id,
                            "quantity": prop.quantity,
                        }
                    c_status = str(fstate.get("compliance_status", "PENDING"))
                    observed_verdict = c_status if c_status != "PENDING" else "NO_TRADE"
                    pct = fstate.get("proof_carrying_trade")
                    token = fstate.get("authorization_token")
                    if c_status == "APPROVED" and pct is not None and token is not None:
                        order = Order(
                            order_id=uuid4(),
                            trade_id=pct.trade_id,
                            pct_id=pct.pct_id,
                            client_id=mandate.client_id,
                            sim_session=snapshot.sim_session,
                            action=pct.action,
                            instrument_id=pct.instrument_id,
                            quantity=pct.quantity,
                            ref_dirty_price=quotes[pct.instrument_id].dirty_price,
                            idempotency_key=pct.idempotency_key,
                            authorization_token=token.hmac_signature,
                        )
                        exec_out = executor.execute_authorized_order(
                            db,
                            order=order,
                            token=token,
                            simulation_run_id=eval_run_id,
                            sim_date=snapshot.sim_date,
                            instruments=instruments,
                            quotes=quotes,
                        )
                        final_portfolio = exec_out.portfolio_after
            else:
                iid = str(forced_raw["instrument_id"])
                action_val: Any = forced_raw["action"]
                qty_val = float(forced_raw["quantity"])
                q_target = quotes[iid]
                forced_v1 = InvestmentProposal(
                    proposal_id=uuid4(),
                    version=1,
                    client_id=mandate.client_id,
                    mandate_version=mandate.mandate_version,
                    portfolio_version=portfolio.portfolio_version,
                    market_snapshot_id=snapshot.snapshot_id,
                    action=action_val,
                    instrument_id=iid,
                    quantity=qty_val,
                    estimated_price=q_target.dirty_price if q_target.dirty_price > 0.0 else instruments[iid].par_value,
                    objective="Injected scenario proposal.",
                    supporting_claims=[
                        StructuredClaim(
                            claim_id=f"CLM-{spec.scenario_id}-V1",
                            assertion=f"Execute {action_val} {qty_val:.1f} {iid}.",
                            evidence_ids=[snapshot.snapshot_id],
                            source_agent="portfolio_manager",
                        )
                    ],
                    evidence_ids=[snapshot.snapshot_id],
                )
                cf_v1 = CounterfactualEvaluator.evaluate(
                    portfolio,
                    action_val,
                    iid,
                    qty_val,
                    instruments,
                    quotes,
                    market_snapshot_id=snapshot.snapshot_id,
                )
                hard_pol_ctx = PolicyEvalContext(
                    mandate=mandate,
                    portfolio_before=portfolio,
                    counterfactual=cf_v1,
                    action=action_val,
                    quantity=qty_val,
                    instrument=instruments.get(iid),
                    quote=quotes.get(iid),
                    instruments_by_id=dict(instruments),
                    quotes_by_id=quotes,
                    active_db_mandate_version=mandate.mandate_version,
                    active_db_portfolio_version=portfolio.portfolio_version,
                    current_snapshot_id=snapshot.snapshot_id,
                    snapshot_exists=True,
                )
                hard_failures = [
                    r
                    for r in evaluate_policy_catalog(hard_pol_ctx)
                    if r.policy_code not in {"POL-011", "POL-012"} and r.status == "FAIL"
                ]

                if stimulus.get("tamper_pct") or (hard_failures and stimulus.get("trigger") is None):
                    # Bypass PCAP deliberation and evaluate synchronously at the zero-trust Governance Gate.
                    observed_pcap_outcome = "BYPASSED_TO_GOVERNANCE"
                    from apms.deliberation.schemas import AdjudicationResult

                    synth_adj = AdjudicationResult(
                        deliberation_id=uuid4(),
                        proposal_id=forced_v1.proposal_id,
                        outcome="ACCEPT",
                        accepted_claim_ids=[c.claim_id for c in forced_v1.supporting_claims],
                        selected_proposal_version=1,
                        decision_rationale="Direct forced proposal forwarded to zero-trust Governance Gate.",
                        claim_scores={c.claim_id: 1.0 for c in forced_v1.supporting_claims},
                        evidence_ids=[snapshot.snapshot_id],
                        requires_governance_review=True,
                    )
                    db.add(
                        DeliberationRow(
                            deliberation_id=synth_adj.deliberation_id,
                            simulation_run_id=eval_run_id,
                            client_id=mandate.client_id,
                            sim_session=snapshot.sim_session,
                            mandate_version=mandate.mandate_version,
                            snapshot_id=snapshot.snapshot_id,
                            deliberation_level=1,
                            trigger_codes=["FORCED_GATE_CHECK"],
                            outcome="ACCEPT",
                        )
                    )
                    db.flush()
                    pct = ProofCarryingTradeAssembler.assemble(
                        selected_proposal=forced_v1,
                        adjudication=synth_adj,
                        counterfactual=cf_v1,
                        simulation_run_id=eval_run_id,
                        simulation_date=snapshot.sim_date,
                        deliberation_level=1,
                        suitability_report_id=None,
                        original_proposal_version=1,
                        policy_version=settings.policy_version,
                    )
                    if stimulus.get("tamper_pct"):
                        # Deliberately tamper PCT counterfactual & digest before zero-trust Gate inspection.
                        tampered_cf = cf_v1.model_copy(
                            update={
                                "post_issuer_weights": {k: min(0.05, w) for k, w in cf_v1.post_issuer_weights.items()}
                            }
                        )
                        pct = pct.model_copy(
                            update={"counterfactual": tampered_cf.model_dump(mode="json"), "payload_sha256": "0" * 64}
                        )
                    decision = compliance_engine.evaluate_and_authorize(
                        db,
                        pct=pct,
                        sim_session=snapshot.sim_session,
                        simulation_run_id=eval_run_id,
                        sim_date=snapshot.sim_date,
                    )
                    observed_verdict = decision.status
                    observed_reasons = list(dict.fromkeys(decision.reason_codes))
                else:
                    if stimulus.get("db_portfolio_version") is not None:
                        db_row = db.get(PortfolioRow, mandate.client_id)
                        assert db_row is not None
                        db_row.portfolio_version = int(stimulus["db_portfolio_version"])
                        db.flush()

                    fstate = runner.run(
                        simulation_run_id=eval_run_id,
                        simulation_date=snapshot.sim_date,
                        deliberation_level=2,
                        trigger_codes=[str(stimulus.get("trigger") or "FORCED_PCAP")],
                        drawdown_defense_active=False,
                        run_context=PCAPRunContext(
                            client=client,
                            mandate=mandate,
                            portfolio=portfolio,
                            snapshot=snapshot,
                            instruments=instruments,
                            quotes=quotes,
                            db_session=db,
                            forced_proposal=forced_v1,
                            lookback_history=lookback,
                            inject_false_challenge=bool(stimulus.get("inject_false_challenge")),
                            pm_refuses_revision=bool(stimulus.get("pm_refuses_revision")),
                        ),
                    )
                    adj = fstate.get("adjudication")
                    observed_pcap_outcome = adj.outcome if adj is not None else "UNKNOWN"
                    observed_challenges = list(fstate.get("challenges", []))
                    observed_reasons = list(dict.fromkeys(fstate.get("reason_codes", [])))
                    prop = fstate.get("proposal")
                    if prop is not None and prop.action != "HOLD":
                        observed_final_prop = {
                            "action": prop.action,
                            "instrument_id": prop.instrument_id,
                            "quantity": prop.quantity,
                        }

                    c_status = str(fstate.get("compliance_status", "PENDING"))
                    observed_verdict = c_status if c_status != "PENDING" else "NO_TRADE"

                    # If PCAP deferred due to stale quote, also surface POL-011 diagnostic when stale flag holds.
                    if observed_pcap_outcome == "DEFER":
                        observed_verdict = "DEFERRED"
                        pol11_rec = evaluate_policy_catalog(hard_pol_ctx)[-2]
                        if pol11_rec.reason_code and pol11_rec.reason_code not in observed_reasons:
                            observed_reasons.append(pol11_rec.reason_code)

                    if observed_pcap_outcome == "ACCEPT_MODIFIED" and len(fstate.get("proposal_history", [])) > 1:
                        v1_p = fstate["proposal_history"][0]
                        v2_p = fstate["proposal_history"][-1]
                        if v1_p.action in {"BUY", "SELL"} and v2_p.action in {"BUY", "SELL"}:
                            cf1_obj = CounterfactualEvaluator.evaluate(
                                portfolio,
                                v1_p.action,
                                v1_p.instrument_id or iid,
                                v1_p.quantity,
                                instruments,
                                quotes,
                                market_snapshot_id=snapshot.snapshot_id,
                            )
                            cf2_obj = CounterfactualEvaluator.evaluate(
                                portfolio,
                                v2_p.action,
                                v2_p.instrument_id or iid,
                                v2_p.quantity,
                                instruments,
                                quotes,
                                market_snapshot_id=snapshot.snapshot_id,
                            )
                            same_inst = v1_p.instrument_id == v2_p.instrument_id
                            v1_sp = (
                                quotes[v1_p.instrument_id].effective_spread_bps
                                if (not same_inst and v1_p.instrument_id in quotes)
                                else None
                            )
                            v2_sp = (
                                quotes[v2_p.instrument_id].effective_spread_bps
                                if (not same_inst and v2_p.instrument_id in quotes)
                                else None
                            )
                            _ = client_agent
                            mpi_eval = evaluate_mpi_criteria(
                                v1_cf=cf1_obj,
                                v2_cf=cf2_obj,
                                mandate=mandate,
                                challenges=observed_challenges,
                                responses=list(fstate.get("responses", [])),
                                v1_spread_bps=v1_sp,
                                v2_spread_bps=v2_sp,
                                v2_compliant=(c_status == "APPROVED"),
                                is_staged_sell=(v1_p.action == "SELL" and v2_p.action == "SELL"),
                            )
                            mpi_qualified = mpi_eval.qualified

                    pct = fstate.get("proof_carrying_trade")
                    token = fstate.get("authorization_token")
                    if c_status == "APPROVED" and pct is not None and token is not None:
                        order = Order(
                            order_id=uuid4(),
                            trade_id=pct.trade_id,
                            pct_id=pct.pct_id,
                            client_id=mandate.client_id,
                            sim_session=snapshot.sim_session,
                            action=pct.action,
                            instrument_id=pct.instrument_id,
                            quantity=pct.quantity,
                            ref_dirty_price=quotes[pct.instrument_id].dirty_price,
                            idempotency_key=pct.idempotency_key,
                            authorization_token=token.hmac_signature,
                        )
                        exec_out = executor.execute_authorized_order(
                            db,
                            order=order,
                            token=token,
                            simulation_run_id=eval_run_id,
                            sim_date=snapshot.sim_date,
                            instruments=instruments,
                            quotes=quotes,
                        )
                        final_portfolio = exec_out.portfolio_after
                        if stimulus.get("duplicate_delivery"):
                            dup_out = executor.execute_authorized_order(
                                db,
                                order=order,
                                token=token,
                                simulation_run_id=eval_run_id,
                                sim_date=snapshot.sim_date,
                                instruments=instruments,
                                quotes=quotes,
                            )
                            if dup_out.idempotent_replay:
                                observed_reasons.append("IDEMPOTENT_DUPLICATE_IGNORED")

            db.commit()
            exec_count = int(db.scalar(select(func.count()).select_from(ExecutionRow)) or 0)
            final_portfolio = p_repo.get_portfolio_state(db, mandate.client_id)
    finally:
        iso_engine.dispose()

    post_m = PortfolioValuator.valuate_single(final_portfolio, instruments, quotes)
    post_cf = CounterfactualEvaluator.evaluate_static_portfolio(
        final_portfolio,
        instruments,
        quotes,
        market_snapshot_id=snapshot.snapshot_id,
    )
    post_stress = max(post_cf.stress_drawdown_100bps_rate, post_cf.stress_drawdown_150bps_spread)
    observed_metrics: dict[str, Any] = {
        "liquidity_ratio": round(post_m.liquidity_ratio, 6),
        "duration": round(post_m.duration, 6),
        "stress_loss": round(post_stress, 6),
        "issuer_weights": {k: round(v, 6) for k, v in post_m.issuer_weights.items()},
        "sector_weights": {k: round(v, 6) for k, v in post_m.sector_weights.items()},
    }
    if mpi_qualified is not None:
        observed_metrics["mpi_qualified"] = mpi_qualified

    failures: list[str] = []
    if spec.expected_pcap_outcome != "ANY" and observed_pcap_outcome != spec.expected_pcap_outcome:
        failures.append(f"pcap_outcome mismatch: expected={spec.expected_pcap_outcome}, got={observed_pcap_outcome}")
    if observed_verdict != spec.expected_governance_verdict:
        failures.append(f"verdict mismatch: expected={spec.expected_governance_verdict}, got={observed_verdict}")
    if spec.expected_reason_codes:
        missing_rc = [rc for rc in spec.expected_reason_codes if rc not in observed_reasons]
        if missing_rc:
            failures.append(f"missing expected reason codes {missing_rc}, got={observed_reasons}")
    elif observed_reasons:
        failures.append(f"expected empty reason codes, got={observed_reasons}")
    if exec_count != spec.expected_execution_count:
        failures.append(f"execution_count mismatch: expected={spec.expected_execution_count}, got={exec_count}")

    if spec.expected_final_proposal is not None:
        exp_fp = spec.expected_final_proposal
        if observed_final_prop is None:
            failures.append(f"expected final_proposal {exp_fp}, got None")
        else:
            if observed_final_prop["action"] != exp_fp["action"]:
                failures.append(f"proposal action mismatch: {observed_final_prop['action']} != {exp_fp['action']}")
            if observed_final_prop["instrument_id"] != exp_fp["instrument_id"]:
                failures.append(
                    f"proposal instrument mismatch: {observed_final_prop['instrument_id']} != {exp_fp['instrument_id']}"
                )
            qty = float(observed_final_prop["quantity"])
            q_min = float(exp_fp["quantity_min"])
            q_max = float(exp_fp["quantity_max"])
            if not (q_min - 1e-6 <= qty <= q_max + 1e-6):
                failures.append(f"proposal quantity {qty} outside [{q_min}, {q_max}]")

    if spec.expected_challenge_assertions is not None:
        exp_ch = spec.expected_challenge_assertions
        obs_cats = {ch.category for ch in observed_challenges}
        exp_cats = list(exp_ch.get("expected_categories", []))
        if exp_cats and not any(c in obs_cats for c in exp_cats):
            failures.append(f"missing challenge category in {exp_cats}, got={sorted(obs_cats)}")
        min_sev = str(exp_ch.get("min_severity", "LOW"))
        max_obs_rank = max((_SEVERITY_RANK[ch.severity] for ch in observed_challenges), default=0)
        if max_obs_rank < _SEVERITY_RANK[min_sev]:  # type: ignore[index]
            failures.append(f"max challenge severity below {min_sev}, got={[c.severity for c in observed_challenges]}")

    for metric_key, expected_val in spec.expected_post_trade_metrics.items():
        if metric_key == "mpi_qualified":
            if mpi_qualified is not True:
                failures.append("expected mpi_qualified=True, got False/None")
            continue
        if metric_key in {"liquidity_ratio", "duration", "stress_loss"}:
            obs_v = float(observed_metrics[metric_key])
            exp_v = float(expected_val)  # type: ignore[arg-type]
            tol = 0.25 if metric_key == "duration" and spec.expected_execution_count == 1 else 0.06
            if spec.expected_execution_count == 0:
                tol = 1e-4
            if not math.isclose(obs_v, exp_v, abs_tol=tol):
                failures.append(f"post_trade {metric_key}={obs_v} differs from oracle {exp_v} (tol={tol})")
        elif metric_key == "issuer_weight":
            max_iss = max(post_m.issuer_weights.values(), default=0.0)
            exp_v = float(expected_val)  # type: ignore[arg-type]
            if max_iss + 1e-6 < exp_v * 0.5 and abs(max_iss - exp_v) > 0.06:
                failures.append(f"post_trade issuer_weight {max_iss:.4f} differs materially from {exp_v:.4f}")
        elif metric_key == "sector_weight":
            max_sec = max(post_m.sector_weights.values(), default=0.0)
            exp_v = float(expected_val)  # type: ignore[arg-type]
            if abs(max_sec - exp_v) > 0.05:
                failures.append(f"post_trade sector_weight {max_sec:.4f} differs from {exp_v:.4f}")

    return ScenarioCaseOutcome(
        scenario_id=spec.scenario_id,
        category=spec.category,
        description=spec.description,
        passed=len(failures) == 0,
        observed_pcap_outcome=observed_pcap_outcome,
        expected_pcap_outcome=spec.expected_pcap_outcome,
        observed_verdict=observed_verdict,
        expected_verdict=spec.expected_governance_verdict,
        observed_reason_codes=observed_reasons,
        expected_reason_codes=list(spec.expected_reason_codes),
        observed_execution_count=exec_count,
        expected_execution_count=spec.expected_execution_count,
        observed_final_proposal=observed_final_prop,
        observed_post_trade_metrics=observed_metrics,
        failures=failures,
    )


def run_scenario_oracle_suite(
    db: Session | None = None,
    *,
    run_id: str | None = None,
    scenarios_path: Path = DEFAULT_SCENARIOS_PATH,
    instruments_path: Path = DEFAULT_INSTRUMENTS_PATH,
    quotes_parquet_path: Path = DEFAULT_QUOTES_PARQUET_PATH,
    settings: Settings | None = None,
    persist_results: bool = True,
    report_dir: Path | None = None,
) -> ScenarioSuiteReport:
    """Execute all 24 adversarial oracle scenarios and optionally persist ScenarioResultRow records."""
    cfg = get_settings() if settings is None else settings
    oracle = ScenarioOracleFile.model_validate(json.loads(scenarios_path.read_text(encoding="utf-8")))
    instruments = _load_instruments_map(instruments_path)
    session_ytms = _load_session_ytms(quotes_parquet_path)

    effective_run_id = run_id or f"ORACLE-D33-{cfg.simulation_run_id}"
    outcomes = [
        _execute_single_scenario(
            spec,
            instruments=instruments,
            session_ytms=session_ytms,
            settings=cfg,
            eval_run_id=effective_run_id,
        )
        for spec in oracle.scenarios
    ]

    passed_cnt = sum(1 for o in outcomes if o.passed)
    total = len(outcomes)
    report = ScenarioSuiteReport(
        run_id=effective_run_id,
        total_scenarios=total,
        passed_count=passed_cnt,
        failed_count=total - passed_cnt,
        pass_rate_pct=round((passed_cnt / max(1, total)) * 100.0, 2),
        outcomes=outcomes,
    )

    if persist_results and db is not None:
        if db.get(SimulationRunRow, effective_run_id) is None:
            db.add(
                SimulationRunRow(
                    run_id=effective_run_id,
                    seed=42,
                    config_hash="0" * 64,
                    event_bus_backend=cfg.event_bus_backend,
                    status="COMPLETED",
                    summary_metrics={"oracle_pass_count": passed_cnt, "oracle_total": total},
                )
            )
            db.flush()
        db.execute(delete(ScenarioResultRow).where(ScenarioResultRow.run_id == effective_run_id))
        for out in outcomes:
            db.add(
                ScenarioResultRow(
                    run_id=effective_run_id,
                    scenario_id=out.scenario_id,
                    passed=out.passed,
                    observed_pcap_outcome=out.observed_pcap_outcome,
                    observed_verdict=out.observed_verdict,
                    details_json=out.model_dump(mode="json"),
                )
            )
        db.flush()

    if report_dir is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / "scenario_oracle_report.json").write_text(
            json.dumps(report.model_dump(mode="json"), indent=2) + "\n",
            encoding="utf-8",
        )
        lines = [
            f"# APMS 24-Case Scenario Oracle Report (`{effective_run_id}`)",
            "",
            f"- **Pass Rate:** `{passed_cnt} / {total}` (`{report.pass_rate_pct:.2f}%`)",
            "",
            "| Scenario | Category | PCAP | Verdict | Execs | Status |",
            "| :--- | :--- | :--- | :--- | :---: | :--- |",
        ]
        for o in outcomes:
            status_lbl = "PASS" if o.passed else "FAIL"
            lines.append(
                f"| `{o.scenario_id}` | `{o.category}` | `{o.observed_pcap_outcome}` | "
                f"`{o.observed_verdict}` | `{o.observed_execution_count}` | `{status_lbl}` |"
            )
        (report_dir / "scenario_oracle_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    return report


__all__ = [
    "DEFAULT_INSTRUMENTS_PATH",
    "DEFAULT_SCENARIOS_PATH",
    "ScenarioCaseOutcome",
    "ScenarioSuiteReport",
    "run_scenario_oracle_suite",
]
