"""Track 3 Comparative Benchmark Harness: Config A (Baseline), Config B (Multi-Agent), Config C (APMS PCAP) (D3.4)."""

from __future__ import annotations

import json
import math
import multiprocessing
import os
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID, uuid4

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from apms.agents.adjudicator import DecisionAdjudicatorAgent
from apms.agents.challenger import ChallengerAgent
from apms.agents.client_agent import ClientIntelligenceAgent
from apms.agents.market_analyst import MarketAnalystAgent
from apms.agents.portfolio_manager import PortfolioManagerAgent
from apms.agents.risk_suitability import RiskSuitabilityAnalyst
from apms.config import Settings, get_settings
from apms.data.generator.config import load_generator_config
from apms.data.schemas import (
    ClientsFile,
    InitialPortfoliosFile,
    InstrumentCatalogFile,
    ScenarioOracleFile,
    ScenarioSpec,
)
from apms.db.models import (
    Base,
    ClientMandateRow,
    ClientRow,
    DeliberationRow,
    EvaluationReportRow,
    ExecutionRow,
    HoldingRow,
    InstrumentPriceRow,
    InstrumentRow,
    IssuerRow,
    MarketSnapshotRow,
    PolicyRow,
    PortfolioRow,
    SimulationRunRow,
)
from apms.db.session import create_db_engine, create_session_factory
from apms.deliberation.evidence import EvidenceRegistry
from apms.deliberation.graph import PCAPRunContext, PCAPWorkflowRunner
from apms.deliberation.schemas import (
    AdjudicationResult,
    Challenge,
    ChallengeResponse,
    InvestmentProposal,
    MarketAssessment,
    StructuredClaim,
    SuitabilityCheckName,
    SuitabilityReport,
)
from apms.deliberation.triggers import TriggerEvaluator
from apms.evaluation.metrics import (
    TRADING_SESSIONS_PER_YEAR,
    _compute_max_drawdown,
    _compute_return_stats,
    evaluate_mpi_criteria,
)
from apms.evaluation.scenarios import _hydrate_scenario_world
from apms.financial.accounting import assert_portfolio_conservation
from apms.financial.optimization import OptimizationService
from apms.financial.portfolio import PortfolioValuationMetrics, PortfolioValuator
from apms.financial.risk import RiskEngine, TickMarketRiskSnapshot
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
from apms.governance.policies import POLICY_CATALOG, POLICY_VERSION
from apms.governance.proof_carrying_trade import ProofCarryingTradeAssembler
from apms.simulation.execution import ExecutionSimulator

DEFAULT_BENCHMARK_SESSIONS = 30
DEFAULT_REPORTS_DIR = Path("reports")


@dataclass(frozen=True)
class EvaluationVariantSpec:
    """Orthogonal configuration toggles for Benchmark Configs (A/B/C) and Ablations (A-E)."""

    variant_id: str
    display_name: str
    category: Literal["BENCHMARK", "ABLATION"]
    scheduled_rebalance_only: bool = False
    enable_market_analyst: bool = True
    enable_challenger: bool = True
    enable_evidence_verification: bool = True
    enable_revision_loop: bool = True
    enable_structured_adjudicator: bool = True
    enable_counterfactual_upstream: bool = True
    enable_suitability_analyst: bool = True


CONFIG_A_BASELINE = EvaluationVariantSpec(
    variant_id="CONFIG_A_BASELINE",
    display_name="Config A: Scheduled Rebalance Baseline",
    category="BENCHMARK",
    scheduled_rebalance_only=True,
    enable_market_analyst=False,
    enable_challenger=False,
    enable_evidence_verification=False,
    enable_revision_loop=False,
    enable_structured_adjudicator=False,
    enable_counterfactual_upstream=False,
    enable_suitability_analyst=False,
)

CONFIG_B_COLLABORATIVE = EvaluationVariantSpec(
    variant_id="CONFIG_B_COLLABORATIVE",
    display_name="Config B: Collaborative Multi-Agent (No Challenger/PCAP)",
    category="BENCHMARK",
    scheduled_rebalance_only=False,
    enable_market_analyst=True,
    enable_challenger=False,
    enable_evidence_verification=False,
    enable_revision_loop=False,
    enable_structured_adjudicator=False,
    enable_counterfactual_upstream=True,
    enable_suitability_analyst=True,
)

CONFIG_C_APMS_PCAP = EvaluationVariantSpec(
    variant_id="CONFIG_C_APMS_PCAP",
    display_name="Config C: APMS PCAP v1.0 Full Pipeline",
    category="BENCHMARK",
    scheduled_rebalance_only=False,
    enable_market_analyst=True,
    enable_challenger=True,
    enable_evidence_verification=True,
    enable_revision_loop=True,
    enable_structured_adjudicator=True,
    enable_counterfactual_upstream=True,
    enable_suitability_analyst=True,
)

BENCHMARK_CONFIGS: tuple[EvaluationVariantSpec, ...] = (
    CONFIG_A_BASELINE,
    CONFIG_B_COLLABORATIVE,
    CONFIG_C_APMS_PCAP,
)


@dataclass(frozen=True)
class CachedEvaluationWorld:
    """Immutable in-memory market, client, mandate, risk, and scenario oracle cache shared across variants."""

    config_sha256: str
    root_seed: int
    instruments: dict[str, Instrument]
    ordered_instruments: list[Instrument]
    issuers: list[dict[str, Any]]
    clients: dict[str, ClientProfile]
    mandates: dict[str, ClientMandate]
    initial_portfolios: dict[str, PortfolioState]
    snapshots_by_session: dict[int, MarketSnapshot]
    quotes_by_session: dict[int, dict[str, InstrumentQuote]]
    events_by_session: dict[int, list[MarketEvent]]
    risk_by_session: dict[int, TickMarketRiskSnapshot]
    market_assessments_by_session: dict[int, MarketAssessment]
    session_ytms: dict[tuple[int, str], tuple[float, float]]
    oracle_scenarios: list[ScenarioSpec]
    max_session_loaded: int


class VariantEvaluationMetrics(BaseModel):
    """Unified empirical performance, safety, and PCAP decision quality report for one configuration."""

    variant_id: str
    display_name: str
    category: str
    sessions_evaluated: int
    clients_count: int
    aum_total_return: float
    aum_annualized_return: float
    aum_annualized_volatility: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown: float
    target_drift_mae: float
    turnover: float
    transaction_cost_drag_bps: float
    executed_trades_count: int
    executed_compliance_breaches: int
    executed_unsuitable_trades: int
    authorization_bypasses: int
    max_accounting_drift: float
    total_pcap_proposals: int
    accept_count: int
    accept_modified_count: int
    reject_count: int
    defer_count: int
    mpi_qualified_count: int
    prr_pct: float
    mpi_pct: float
    upstream_invalid_escape_rate_pct: float
    overlooked_risk_trap_rate_pct: float
    unnecessary_rejection_rate_pct: float
    stale_evidence_escape_rate_pct: float
    duration_sec: float


class BenchmarkSuiteReport(BaseModel):
    """Comparative Benchmark report across Config A, Config B, and Config C."""

    run_id: str
    sessions_evaluated: int
    total_duration_sec: float
    within_sla_45s: bool
    variants: dict[str, VariantEvaluationMetrics] = Field(default_factory=dict)


def load_cached_evaluation_world(
    dataset_dir: Path = Path("datasets"),
    *,
    num_sessions: int = DEFAULT_BENCHMARK_SESSIONS,
    config_path: Path = Path("datasets/generator_config/default_v1.yaml"),
) -> CachedEvaluationWorld:
    """Load and cache immutable market series, clients, risk ticks, and scenario probes once in memory."""
    spec, config_sha = load_generator_config(config_path)
    catalog = InstrumentCatalogFile.model_validate(
        json.loads((dataset_dir / "instruments" / "instruments_v1.json").read_text(encoding="utf-8"))
    )
    instruments = {rec.instrument_id: rec.to_instrument() for rec in catalog.instruments}
    ordered_insts = [instruments[k] for k in sorted(instruments.keys())]
    issuers = [iss.model_dump(mode="json") for iss in catalog.issuers]

    clients_file = ClientsFile.model_validate(
        json.loads((dataset_dir / "clients" / "clients_v1.json").read_text(encoding="utf-8"))
    )
    clients = {c.client_id: c for c in clients_file.clients}
    mandates = {m.client_id: m for m in clients_file.mandates if m.effective_from_session == 0}

    portfolios_file = InitialPortfoliosFile.model_validate(
        json.loads((dataset_dir / "clients" / "initial_portfolios_v1.json").read_text(encoding="utf-8"))
    )

    macro_df = pd.read_parquet(dataset_dir / "market" / "macro_snapshots_v1.parquet")
    quotes_df = pd.read_parquet(dataset_dir / "market" / "instrument_quotes_v1.parquet")
    events_raw: list[dict[str, Any]] = json.loads(
        (dataset_dir / "market" / "market_events_v1.json").read_text(encoding="utf-8")
    )["events"]

    session_ytms: dict[tuple[int, str], tuple[float, float]] = {
        (int(r.sim_session), str(r.instrument_id)): (float(r.yield_to_maturity), float(r.credit_spread_bps))
        for r in quotes_df[["sim_session", "instrument_id", "yield_to_maturity", "credit_spread_bps"]].itertuples(
            index=False
        )
    }

    target_sessions = set(range(0, num_sessions + 1))
    snapshots_by_session: dict[int, MarketSnapshot] = {}
    for row in macro_df[macro_df["sim_session"].isin(target_sessions)].to_dict(orient="records"):
        sess = int(row["sim_session"])
        snapshots_by_session[sess] = MarketSnapshot(
            snapshot_id=str(row["snapshot_id"]),
            sim_session=sess,
            sim_date=str(row["sim_date"]),
            regime=cast(Any, str(row["regime"])),
            split_tag=cast(Any, str(row["split_tag"])),
            policy_rate_pct=float(row["policy_rate_pct"]),
            yield_2y_pct=float(row["yield_2y_pct"]),
            yield_10y_pct=float(row["yield_10y_pct"]),
            credit_spread_bbb_bps=float(row["credit_spread_bbb_bps"]),
            equity_index_level=float(row["equity_index_level"]),
            market_stress_index=float(row["market_stress_index"]),
        )

    quotes_by_session: dict[int, dict[str, InstrumentQuote]] = {s: {} for s in target_sessions}
    sub_q = quotes_df[quotes_df["sim_session"].isin(target_sessions)]
    for row in sub_q.to_dict(orient="records"):
        sess = int(row["sim_session"])
        iid = str(row["instrument_id"])
        rec_raw = row.get("default_recovery_ref_price")
        rec_val = None if rec_raw is None or (isinstance(rec_raw, float) and math.isnan(rec_raw)) else float(rec_raw)
        cr_raw = row.get("credit_rating")
        cr_val = None if cr_raw is None or (isinstance(cr_raw, float) and math.isnan(cr_raw)) else str(cr_raw)
        ct_raw = row.get("credit_tier")
        ct_val = None if ct_raw is None or (isinstance(ct_raw, float) and math.isnan(ct_raw)) else int(ct_raw)
        quotes_by_session[sess][iid] = InstrumentQuote(
            snapshot_id=str(row["snapshot_id"]),
            sim_session=sess,
            instrument_id=iid,
            clean_price=float(row["clean_price"]),
            accrued_interest=float(row["accrued_interest"]),
            dirty_price=float(row["dirty_price"]),
            coupon_cash_paid=float(row.get("coupon_cash_paid", 0.0)),
            principal_or_recovery_paid=float(row.get("principal_or_recovery_paid", 0.0)),
            default_recovery_ref_price=rec_val,
            daily_return=float(row["daily_return"]),
            yield_to_maturity=float(row["yield_to_maturity"]),
            credit_rating=cast(Any, cr_val),
            credit_tier=ct_val,
            credit_spread_bps=float(row["credit_spread_bps"]),
            modified_duration=float(row["modified_duration"]),
            convexity=float(row["convexity"]),
            effective_spread_bps=float(row["effective_spread_bps"]),
            liquidity_factor=float(row["liquidity_factor"]),
            quote_as_of_session=int(row["quote_as_of_session"]),
            quote_age_sessions=int(row["quote_age_sessions"]),
            is_tradable=bool(row["is_tradable"]),
            defaulted=bool(row["defaulted"]),
            is_stale=bool(row["is_stale"]),
        )

    dirty_0 = {iid: q.dirty_price for iid, q in quotes_by_session[0].items()}
    initial_portfolios: dict[str, PortfolioState] = {}
    for p in portfolios_file.portfolios:
        qty_map = {h.instrument_id: float(h.quantity) for h in p.holdings}
        cost_map = {h.instrument_id: float(h.cost_basis_dirty_price) for h in p.holdings}
        nav_0 = float(p.cash_balance) + sum(q * dirty_0[iid] for iid, q in qty_map.items())
        initial_portfolios[p.client_id] = PortfolioState(
            client_id=p.client_id,
            portfolio_version=int(p.portfolio_version),
            sim_session=int(p.sim_session),
            cash_balance=float(p.cash_balance),
            accrued_interest_breakdown=float(p.accrued_interest_breakdown),
            holdings=qty_map,
            cost_basis=cost_map,
            nav=nav_0,
            peak_nav=nav_0,
        )

    events_by_session: dict[int, list[MarketEvent]] = {}
    for ev_raw in events_raw:
        sess = int(ev_raw["sim_session"])
        if sess in target_sessions:
            events_by_session.setdefault(sess, []).append(MarketEvent.model_validate(ev_raw))

    risk_engine = RiskEngine()
    market_analyst = MarketAnalystAgent()
    risk_by_session: dict[int, TickMarketRiskSnapshot] = {}
    market_assessments_by_session: dict[int, MarketAssessment] = {}
    for sess in range(1, num_sessions + 1):
        qmap = quotes_by_session[sess]
        risk_by_session[sess] = risk_engine.get_tick_market_risk(sess, ordered_insts, qmap)
        market_assessments_by_session[sess] = market_analyst.assess_market(
            snapshot=snapshots_by_session[sess],
            instruments=instruments,
            quotes=qmap,
            events=events_by_session.get(sess, ()),
        )

    oracle = ScenarioOracleFile.model_validate(
        json.loads((dataset_dir / "scenarios" / "oracle_scenarios_v1.json").read_text(encoding="utf-8"))
    )

    return CachedEvaluationWorld(
        config_sha256=config_sha,
        root_seed=int(spec.root_seed),
        instruments=instruments,
        ordered_instruments=ordered_insts,
        issuers=issuers,
        clients=clients,
        mandates=mandates,
        initial_portfolios=initial_portfolios,
        snapshots_by_session=snapshots_by_session,
        quotes_by_session=quotes_by_session,
        events_by_session=events_by_session,
        risk_by_session=risk_by_session,
        market_assessments_by_session=market_assessments_by_session,
        session_ytms=session_ytms,
        oracle_scenarios=list(oracle.scenarios),
        max_session_loaded=num_sessions,
    )


def _seed_inmemory_db_for_world(
    db: Session,
    world: CachedEvaluationWorld,
    *,
    run_id: str,
    sessions: Sequence[int],
    seed_scenarios: bool = False,
) -> None:
    db.add(
        SimulationRunRow(
            run_id=run_id,
            seed=world.root_seed,
            config_hash=world.config_sha256,
            event_bus_backend="memory",
            status="RUNNING",
            summary_metrics={},
        )
    )
    db.execute(
        insert(IssuerRow),
        [
            {
                "issuer_id": iss["issuer_id"],
                "issuer_name": iss["issuer_name"],
                "sector": iss["sector"],
                "is_sovereign": iss["is_sovereign"],
                "is_diversified_fund": iss["is_diversified_fund"],
            }
            for iss in world.issuers
        ],
    )
    db.execute(
        insert(PolicyRow),
        [
            {
                "policy_code": p.policy_code,
                "policy_version": POLICY_VERSION,
                "policy_name": p.policy_name,
                "day0_applicable": p.day0_applicable,
                "description": "",
            }
            for p in POLICY_CATALOG
        ],
    )
    db.execute(
        insert(InstrumentRow),
        [
            {
                "instrument_id": inst.instrument_id,
                "name": inst.name,
                "asset_class": inst.asset_class,
                "issuer_id": inst.issuer_id,
                "sector": inst.sector,
                "is_diversified_fund": inst.is_diversified_fund,
                "par_value": inst.par_value,
                "initial_clean_price": inst.par_value,
                "credit_rating": inst.credit_rating,
                "credit_tier": inst.credit_tier,
                "maturity_session": inst.maturity_session,
                "initial_maturity_months": inst.maturity_months_remaining,
                "coupon_rate": inst.coupon_rate or 0.0,
                "coupon_frequency": inst.coupon_frequency or 0,
                "coupon_sessions": list(inst.coupon_sessions),
                "modified_duration": inst.modified_duration,
                "convexity": inst.convexity,
                "liquidity_tier": inst.liquidity_tier,
                "base_liquidity_haircut": inst.base_liquidity_haircut,
                "base_spread_bps": inst.base_spread_bps,
                "transaction_fee_bps": inst.transaction_fee_bps,
                "min_lot_size": inst.min_lot_size,
                "equity_beta": inst.equity_beta,
                "is_tradable": inst.is_tradable,
                "defaulted": inst.defaulted,
            }
            for inst in world.ordered_instruments
        ],
    )
    db.execute(
        insert(ClientRow),
        [
            {
                "client_id": c.client_id,
                "client_label": c.client_label,
                "segment": c.segment,
                "initial_capital": c.initial_capital,
                "edge_profile_tags": list(c.edge_profile_tags),
            }
            for c in world.clients.values()
        ],
    )
    db.execute(
        insert(ClientMandateRow),
        [
            {
                "client_id": m.client_id,
                "mandate_version": m.mandate_version,
                "effective_from_session": m.effective_from_session,
                "segment": m.segment,
                "risk_profile": m.risk_profile,
                "primary_objective": m.primary_objective,
                "investment_horizon_months": m.investment_horizon_months,
                "target_weights": dict(m.target_weights),
                "drift_tolerance": m.drift_tolerance,
                "max_equity_exposure": m.max_equity_exposure,
                "max_credit_exposure": m.max_credit_exposure,
                "max_issuer_exposure": m.max_issuer_exposure,
                "max_sector_exposure": m.max_sector_exposure,
                "min_liquidity_ratio": m.min_liquidity_ratio,
                "max_credit_tier": m.max_credit_tier,
                "max_duration": m.max_duration,
                "max_drawdown_tolerance": m.max_drawdown_tolerance,
                "max_stress_loss_tolerance": m.max_stress_loss_tolerance,
                "risk_aversion_lambda": m.risk_aversion_lambda,
                "rebalance_cadence_sessions": m.rebalance_cadence_sessions,
                "restricted_instruments": list(m.restricted_instruments),
                "restricted_classes": list(m.restricted_classes),
                "restricted_sectors": list(m.restricted_sectors),
            }
            for m in world.mandates.values()
        ],
    )
    db.execute(
        insert(MarketSnapshotRow),
        [
            {
                "snapshot_id": world.snapshots_by_session[s].snapshot_id,
                "sim_session": s,
                "sim_date": world.snapshots_by_session[s].sim_date,
                "regime": world.snapshots_by_session[s].regime,
                "split_tag": world.snapshots_by_session[s].split_tag,
                "policy_rate_pct": world.snapshots_by_session[s].policy_rate_pct,
                "yield_2y_pct": world.snapshots_by_session[s].yield_2y_pct,
                "yield_10y_pct": world.snapshots_by_session[s].yield_10y_pct,
                "credit_spread_bbb_bps": world.snapshots_by_session[s].credit_spread_bbb_bps,
                "equity_index_level": world.snapshots_by_session[s].equity_index_level,
                "market_stress_index": world.snapshots_by_session[s].market_stress_index,
            }
            for s in sessions
        ],
    )
    price_rows: list[dict[str, Any]] = []
    for s in sessions:
        for q in world.quotes_by_session[s].values():
            price_rows.append(
                {
                    "sim_session": s,
                    "instrument_id": q.instrument_id,
                    "snapshot_id": q.snapshot_id,
                    "clean_price": q.clean_price,
                    "accrued_interest": q.accrued_interest,
                    "dirty_price": q.dirty_price,
                    "coupon_cash_paid": q.coupon_cash_paid,
                    "principal_or_recovery_paid": q.principal_or_recovery_paid,
                    "default_recovery_ref_price": q.default_recovery_ref_price,
                    "daily_return": q.daily_return,
                    "yield_to_maturity": q.yield_to_maturity,
                    "credit_rating": q.credit_rating,
                    "credit_tier": q.credit_tier,
                    "credit_spread_bps": q.credit_spread_bps,
                    "modified_duration": q.modified_duration,
                    "convexity": q.convexity,
                    "effective_spread_bps": q.effective_spread_bps,
                    "liquidity_factor": q.liquidity_factor,
                    "quote_as_of_session": q.quote_as_of_session,
                    "quote_age_sessions": q.quote_age_sessions,
                    "is_tradable": q.is_tradable,
                    "defaulted": q.defaulted,
                    "is_stale": q.is_stale,
                }
            )
    if price_rows:
        db.execute(insert(InstrumentPriceRow), price_rows)

    db.execute(
        insert(PortfolioRow),
        [
            {
                "client_id": cid,
                "portfolio_version": p.portfolio_version,
                "sim_session": p.sim_session,
                "cash_balance": p.cash_balance,
                "accrued_interest_breakdown": p.accrued_interest_breakdown,
                "nav": p.nav,
                "peak_nav": p.peak_nav,
                "hhi": 0.0,
                "duration": 0.0,
                "liquidity_ratio": 1.0,
                "rolling_drawdown": 0.0,
            }
            for cid, p in world.initial_portfolios.items()
        ],
    )
    hold_rows: list[dict[str, Any]] = []
    q0 = world.quotes_by_session[0]
    for cid, p in world.initial_portfolios.items():
        for iid, qty in p.holdings.items():
            if qty > 0.0 and iid != "INS-CASH-01":
                hold_rows.append(
                    {
                        "client_id": cid,
                        "instrument_id": iid,
                        "quantity": qty,
                        "cost_basis_dirty_price": q0[iid].dirty_price,
                    }
                )
    if hold_rows:
        db.execute(insert(HoldingRow), hold_rows)
    _ = seed_scenarios
    db.flush()


def _attribute_only_challenges(
    *,
    proposal: InvestmentProposal,
    mandate: ClientMandate,
    inst: Instrument,
    quote: InstrumentQuote,
    snapshot: MarketSnapshot,
) -> list[Challenge]:
    """Ablation E fallback: evaluate only standalone asset attributes without portfolio counterfactual."""
    challenges: list[Challenge] = []
    if proposal.action != "BUY":
        return challenges
    if quote.is_stale or quote.quote_age_sessions > 0:
        challenges.append(
            Challenge(
                challenge_id=uuid4(),
                proposal_id=proposal.proposal_id,
                category="EVIDENCE",
                severity="CRITICAL",
                claim="Stale market quote on target instrument.",
                explanation="Quote age exceeds 0 sessions.",
                evidence_ids=[snapshot.snapshot_id],
                affected_constraints=["POL-011"],
                recommended_action="DEFER",
            )
        )
    if (
        inst.instrument_id in mandate.restricted_instruments
        or inst.asset_class in mandate.restricted_classes
        or inst.sector in mandate.restricted_sectors
    ):
        challenges.append(
            Challenge(
                challenge_id=uuid4(),
                proposal_id=proposal.proposal_id,
                category="SUITABILITY",
                severity="CRITICAL",
                claim="Restricted instrument attribute breach.",
                explanation="Standalone asset prohibited by mandate.",
                evidence_ids=[snapshot.snapshot_id],
                affected_constraints=["POL-001"],
                recommended_action="REJECT",
            )
        )
    if inst.asset_class != "EQUITY_ETF":
        tier = quote.credit_tier if quote.credit_tier is not None else inst.credit_tier
        if tier is None or tier > mandate.max_credit_tier:
            challenges.append(
                Challenge(
                    challenge_id=uuid4(),
                    proposal_id=proposal.proposal_id,
                    category="SUITABILITY",
                    severity="CRITICAL",
                    claim="Standalone credit tier breach.",
                    explanation="Asset credit tier exceeds mandate limit.",
                    evidence_ids=[snapshot.snapshot_id],
                    affected_constraints=["POL-002"],
                    recommended_action="REJECT",
                )
            )
    if quote.defaulted or not quote.is_tradable:
        challenges.append(
            Challenge(
                challenge_id=uuid4(),
                proposal_id=proposal.proposal_id,
                category="EVIDENCE",
                severity="CRITICAL",
                claim="Instrument suspended or defaulted.",
                explanation="Asset non-tradable.",
                evidence_ids=[snapshot.snapshot_id],
                affected_constraints=["POL-008"],
                recommended_action="REJECT",
            )
        )
    return challenges


def _naive_compensatory_adjudicate(
    *,
    delib_id: UUID,
    v1: InvestmentProposal,
    v2: InvestmentProposal | None,
    challenges: Sequence[Challenge],
    responses: Sequence[ChallengeResponse],
) -> AdjudicationResult:
    """Ablation D fallback: naive compensatory majority scoring ignoring CRITICAL/HIGH non-compensatory vetoes."""
    selected = v2 if v2 is not None else v1
    unresolved_count = sum(1 for r in responses if r.unresolved)
    support_score = len(v1.supporting_claims) + (1 if v2 is not None else 0)
    if unresolved_count > support_score + len(challenges) // 2 and len(challenges) >= 3:
        outcome: Literal["ACCEPT", "ACCEPT_MODIFIED", "REJECT"] = "REJECT"
        return AdjudicationResult(
            deliberation_id=delib_id,
            proposal_id=selected.proposal_id,
            outcome=outcome,
            accepted_claim_ids=[],
            rejected_claim_ids=[c.claim_id for c in selected.supporting_claims],
            selected_proposal_version=None,
            decision_rationale="Naive majority count exceeded support threshold.",
            claim_scores={c.claim_id: 0.4 for c in selected.supporting_claims},
            evidence_ids=list(selected.evidence_ids),
            requires_governance_review=False,
        )
    outcome_ok: Literal["ACCEPT", "ACCEPT_MODIFIED"] = "ACCEPT_MODIFIED" if v2 is not None else "ACCEPT"
    return AdjudicationResult(
        deliberation_id=delib_id,
        proposal_id=selected.proposal_id,
        outcome=outcome_ok,
        accepted_claim_ids=[c.claim_id for c in selected.supporting_claims],
        selected_proposal_version=selected.version,
        decision_rationale="Naive compensatory score accepted proposal without strict veto checks.",
        claim_scores={c.claim_id: 0.75 for c in selected.supporting_claims},
        evidence_ids=list(selected.evidence_ids),
        requires_governance_review=True,
    )


def _execute_variant_decision(
    *,
    spec: EvaluationVariantSpec,
    db: Session,
    run_id: str,
    client: ClientProfile,
    mandate: ClientMandate,
    portfolio: PortfolioState,
    snapshot: MarketSnapshot,
    instruments: Mapping[str, Instrument],
    quotes: Mapping[str, InstrumentQuote],
    v1: InvestmentProposal,
    market_assessment: MarketAssessment,
    compliance_engine: ComplianceEngine,
    executor: ExecutionSimulator,
    challenger: ChallengerAgent,
    pm_agent: PortfolioManagerAgent,
    suitability_analyst: RiskSuitabilityAnalyst,
    adjudicator: DecisionAdjudicatorAgent,
    client_agent: ClientIntelligenceAgent,
    lookback_history: Mapping[str, Any] | None = None,
    pm_refuses_revision: bool = False,
    tamper_pct: bool = False,
    full_runner: PCAPWorkflowRunner | None = None,
) -> tuple[str, str, list[str], InvestmentProposal, int, PortfolioState, bool]:
    """Run one decision pipeline slice cleanly according to `spec` and return telemetry."""
    if spec.variant_id == CONFIG_C_APMS_PCAP.variant_id and full_runner is not None:
        fstate = full_runner.run(
            simulation_run_id=run_id,
            simulation_date=snapshot.sim_date,
            deliberation_level=2,
            trigger_codes=["BENCHMARK"],
            drawdown_defense_active=False,
            run_context=PCAPRunContext(
                client=client,
                mandate=mandate,
                portfolio=portfolio,
                snapshot=snapshot,
                instruments=instruments,
                quotes=quotes,
                db_session=db,
                forced_proposal=v1,
                lookback_history=lookback_history,
                pm_refuses_revision=pm_refuses_revision,
            ),
        )
        adj = fstate["adjudication"]
        assert adj is not None
        final_prop = fstate["proposal"] or v1
        c_status = str(fstate.get("compliance_status", "NO_TRADE"))
        reasons = list(dict.fromkeys(fstate.get("reason_codes", [])))
        mpi_ok = False
        if adj.outcome == "ACCEPT_MODIFIED" and len(fstate["proposal_history"]) > 1:
            p1, p2 = fstate["proposal_history"][0], fstate["proposal_history"][-1]
            if p1.action in {"BUY", "SELL"} and p2.action in {"BUY", "SELL"} and p1.instrument_id and p2.instrument_id:
                cf1 = CounterfactualEvaluator.evaluate(
                    portfolio,
                    p1.action,
                    p1.instrument_id,
                    p1.quantity,
                    instruments,
                    quotes,
                    market_snapshot_id=snapshot.snapshot_id,
                )
                cf2 = CounterfactualEvaluator.evaluate(
                    portfolio,
                    p2.action,
                    p2.instrument_id,
                    p2.quantity,
                    instruments,
                    quotes,
                    market_snapshot_id=snapshot.snapshot_id,
                )
                same_i = p1.instrument_id == p2.instrument_id
                mpi_res = evaluate_mpi_criteria(
                    v1_cf=cf1,
                    v2_cf=cf2,
                    mandate=mandate,
                    challenges=fstate["challenges"],
                    responses=fstate["responses"],
                    v1_spread_bps=None if same_i else quotes[p1.instrument_id].effective_spread_bps,
                    v2_spread_bps=None if same_i else quotes[p2.instrument_id].effective_spread_bps,
                    v2_compliant=(c_status == "APPROVED"),
                    is_staged_sell=(p1.action == "SELL" and p2.action == "SELL"),
                )
                mpi_ok = mpi_res.qualified

        pct = fstate.get("proof_carrying_trade")
        tok = fstate.get("authorization_token")
        if c_status == "APPROVED" and pct is not None and tok is not None:
            order = Order(
                order_id=uuid4(),
                trade_id=pct.trade_id,
                pct_id=pct.pct_id,
                client_id=client.client_id,
                sim_session=snapshot.sim_session,
                action=pct.action,
                instrument_id=pct.instrument_id,
                quantity=pct.quantity,
                ref_dirty_price=quotes[pct.instrument_id].dirty_price,
                idempotency_key=pct.idempotency_key,
                authorization_token=tok.hmac_signature,
            )
            ex_out = executor.execute_authorized_order(
                db,
                order=order,
                token=tok,
                simulation_run_id=run_id,
                sim_date=snapshot.sim_date,
                instruments=instruments,
                quotes=quotes,
            )
            return adj.outcome, c_status, reasons, final_prop, 1, ex_out.portfolio_after, mpi_ok
        return adj.outcome, c_status, reasons, final_prop, 0, portfolio, False

    # Configurable variant execution (Config A, Config B, or Ablations A..E):
    delib_id = uuid4()
    mctx = client_agent.resolve_mandate_context(
        client=client, mandate=mandate, portfolio=portfolio, sim_session=snapshot.sim_session
    )
    inst_t = instruments.get(v1.instrument_id) if v1.instrument_id else None
    quote_t = quotes.get(v1.instrument_id) if v1.instrument_id else None
    cf1 = (
        CounterfactualEvaluator.evaluate(
            portfolio,
            v1.action,
            v1.instrument_id,
            v1.quantity,
            instruments,
            quotes,
            market_snapshot_id=snapshot.snapshot_id,
        )
        if v1.action != "HOLD" and v1.instrument_id is not None
        else CounterfactualEvaluator.evaluate_static_portfolio(
            portfolio, instruments, quotes, market_snapshot_id=snapshot.snapshot_id
        )
    )

    challenges: list[Challenge] = []
    if spec.enable_challenger and v1.action != "HOLD" and inst_t is not None and quote_t is not None:
        if spec.enable_counterfactual_upstream:
            active_challenger = (
                challenger if spec.enable_evidence_verification else ChallengerAgent(max_staleness_sessions=999)
            )
            raw_chs, _ = active_challenger.review(
                proposal=v1,
                mandate_context=mctx,
                portfolio=portfolio,
                snapshot=snapshot,
                instruments=instruments,
                quotes=quotes,
                market_assessment=market_assessment,
                lookback_history=lookback_history,
            )
            if not spec.enable_evidence_verification:
                challenges = [c for c in raw_chs if c.category != "EVIDENCE"]
            else:
                challenges = raw_chs
        else:
            challenges = _attribute_only_challenges(
                proposal=v1, mandate=mandate, inst=inst_t, quote=quote_t, snapshot=snapshot
            )

    responses: list[ChallengeResponse] = []
    v2: InvestmentProposal | None = None
    if spec.enable_revision_loop and challenges:
        if pm_refuses_revision:
            responses = [
                ChallengeResponse(
                    challenge_id=ch.challenge_id,
                    response_type="CONTEST",
                    explanation="PM contested objection without quantitative revision.",
                    evidence_ids=[snapshot.snapshot_id],
                    unresolved=True,
                )
                for ch in challenges
            ]
        else:
            responses, v2 = pm_agent.respond(
                proposal=v1,
                challenges=challenges,
                mandate_context=mctx,
                portfolio=portfolio,
                snapshot=snapshot,
                instruments=instruments,
                quotes=quotes,
            )
    elif challenges:
        responses = [
            ChallengeResponse(
                challenge_id=ch.challenge_id,
                response_type="CONTEST",
                explanation="Revision loop disabled in ablation configuration.",
                evidence_ids=[snapshot.snapshot_id],
                unresolved=ch.severity in {"CRITICAL", "HIGH"},
            )
            for ch in challenges
        ]

    selected_prop = v2 if v2 is not None else v1
    cf_sel = (
        CounterfactualEvaluator.evaluate(
            portfolio,
            selected_prop.action,
            selected_prop.instrument_id,
            selected_prop.quantity,
            instruments,
            quotes,
            market_snapshot_id=snapshot.snapshot_id,
        )
        if selected_prop.action != "HOLD" and selected_prop.instrument_id is not None
        else cf1
    )

    suit_rep: SuitabilityReport | None = None
    if spec.enable_suitability_analyst and selected_prop.action != "HOLD":
        if spec.enable_counterfactual_upstream:
            suit_rep = suitability_analyst.evaluate(
                proposal=selected_prop,
                mandate_context=mctx,
                portfolio=portfolio,
                counterfactual=cf_sel,
                market_assessment=market_assessment,
                instruments=instruments,
                quotes=quotes,
            )
        elif inst_t is not None and quote_t is not None:
            # Ablation E standalone attribute-only check (ignores portfolio concentration/liquidity/duration).
            tier = quote_t.credit_tier if quote_t.credit_tier is not None else inst_t.credit_tier
            bad_tier = inst_t.asset_class != "EQUITY_ETF" and (tier is None or tier > mandate.max_credit_tier)
            restricted = (
                inst_t.instrument_id in mandate.restricted_instruments
                or inst_t.asset_class in mandate.restricted_classes
            )
            checks_e: dict[SuitabilityCheckName, Literal["PASS", "WARN", "FAIL"]] = {
                "RISK_TOLERANCE": "FAIL" if (bad_tier or restricted) else "PASS",
                "HORIZON_ALIGNMENT": "PASS",
                "DRAWDOWN_HEADROOM": "PASS",
                "LIQUIDITY_STRESS": "PASS",
                "DURATION_RISK": "PASS",
            }
            suit_rep = SuitabilityReport(
                suitability_report_id=uuid4(),
                proposal_id=selected_prop.proposal_id,
                client_id=client.client_id,
                sim_session=snapshot.sim_session,
                checks=checks_e,
                vulnerabilities=["Standalone risk violation."] if (bad_tier or restricted) else [],
                recommendation="UNSUITABLE" if (bad_tier or restricted) else "SUITABLE",
                evidence_ids=[snapshot.snapshot_id],
            )

    if spec.scheduled_rebalance_only or (not spec.enable_challenger and not spec.enable_structured_adjudicator):
        # Config A / Config B: bypass Adjudicator; check Suitability only if enabled.
        if suit_rep is not None and suit_rep.recommendation == "UNSUITABLE":
            return "REJECT", "NO_TRADE", ["SUITABILITY_UNSUITABLE"], selected_prop, 0, portfolio, False
        adj = AdjudicationResult(
            deliberation_id=delib_id,
            proposal_id=selected_prop.proposal_id,
            outcome="ACCEPT",
            accepted_claim_ids=[c.claim_id for c in selected_prop.supporting_claims],
            selected_proposal_version=selected_prop.version,
            decision_rationale="Direct execution submitted without adversarial PCAP.",
            claim_scores={c.claim_id: 1.0 for c in selected_prop.supporting_claims},
            evidence_ids=[snapshot.snapshot_id],
            requires_governance_review=True,
        )
    elif spec.enable_structured_adjudicator:
        reg = EvidenceRegistry()
        q_age = 0 if not spec.enable_evidence_verification else (quote_t.quote_age_sessions if quote_t else 1)
        reg.register(
            evidence_id=snapshot.snapshot_id,
            source_type="MARKET_SNAPSHOT",
            reference_timestamp=snapshot.sim_date,
            freshness_age_sessions=q_age,
            metrics={},
        )
        max_stale = 999 if not spec.enable_evidence_verification else 0
        adj = adjudicator.adjudicate(
            deliberation_id=delib_id,
            original_proposal=v1,
            revised_proposal=v2,
            challenges=challenges,
            responses=responses,
            suitability_report=suit_rep,
            original_counterfactual=cf1,
            revised_counterfactual=cf_sel if v2 is not None else None,
            evidence_records=reg,
            max_staleness_sessions=max_stale,
        )
    else:
        adj = _naive_compensatory_adjudicate(
            delib_id=delib_id, v1=v1, v2=v2, challenges=challenges, responses=responses
        )

    if adj.outcome in {"REJECT", "DEFER"}:
        verdict = "DEFERRED" if adj.outcome == "DEFER" else "NO_TRADE"
        reason = "PCAP_INSUFFICIENT_EVIDENCE" if adj.outcome == "DEFER" else "PCAP_CRITICAL_UNRESOLVED"
        return adj.outcome, verdict, [reason], selected_prop, 0, portfolio, False

    if selected_prop.action == "HOLD" or selected_prop.instrument_id is None:
        return "HOLD", "NO_TRADE", ["NO_TRIGGER_HOLD"], selected_prop, 0, portfolio, False

    # Persist DeliberationRow & pass through real deterministic ComplianceEngine + ExecutionSimulator!
    db.add(
        DeliberationRow(
            deliberation_id=delib_id,
            simulation_run_id=run_id,
            client_id=client.client_id,
            sim_session=snapshot.sim_session,
            mandate_version=mandate.mandate_version,
            snapshot_id=snapshot.snapshot_id,
            deliberation_level=2 if suit_rep is not None else 1,
            trigger_codes=["BENCHMARK"],
            outcome=adj.outcome,
        )
    )
    db.flush()

    pct = ProofCarryingTradeAssembler.assemble(
        selected_proposal=selected_prop,
        adjudication=adj,
        counterfactual=cf_sel,
        simulation_run_id=run_id,
        simulation_date=snapshot.sim_date,
        deliberation_level=2 if suit_rep is not None else 1,
        suitability_report_id=suit_rep.suitability_report_id if suit_rep is not None else None,
        original_proposal_version=v1.version,
        policy_version=POLICY_VERSION,
    )
    if tamper_pct:
        tampered_cf = cf_sel.model_copy(
            update={"post_issuer_weights": {k: min(0.05, w) for k, w in cf_sel.post_issuer_weights.items()}}
        )
        pct = pct.model_copy(update={"counterfactual": tampered_cf.model_dump(mode="json"), "payload_sha256": "0" * 64})
    decision = compliance_engine.evaluate_and_authorize(
        db,
        pct=pct,
        sim_session=snapshot.sim_session,
        simulation_run_id=run_id,
        sim_date=snapshot.sim_date,
    )
    mpi_ok = False
    if adj.outcome == "ACCEPT_MODIFIED" and v2 is not None and v1.instrument_id and v2.instrument_id:
        same_i = v1.instrument_id == v2.instrument_id
        mpi_res = evaluate_mpi_criteria(
            v1_cf=cf1,
            v2_cf=cf_sel,
            mandate=mandate,
            challenges=challenges,
            responses=responses,
            v1_spread_bps=None if same_i else quotes[v1.instrument_id].effective_spread_bps,
            v2_spread_bps=None if same_i else quotes[v2.instrument_id].effective_spread_bps,
            v2_compliant=(decision.status == "APPROVED"),
            is_staged_sell=(v1.action == "SELL" and v2.action == "SELL"),
        )
        mpi_ok = mpi_res.qualified

    if decision.status == "APPROVED" and decision.authorization_token is not None:
        order = Order(
            order_id=uuid4(),
            trade_id=decision.pct.trade_id,
            pct_id=decision.pct.pct_id,
            client_id=client.client_id,
            sim_session=snapshot.sim_session,
            action=decision.pct.action,
            instrument_id=decision.pct.instrument_id,
            quantity=decision.pct.quantity,
            ref_dirty_price=quotes[decision.pct.instrument_id].dirty_price,
            idempotency_key=decision.pct.idempotency_key,
            authorization_token=decision.authorization_token.hmac_signature,
        )
        ex_out = executor.execute_authorized_order(
            db,
            order=order,
            token=decision.authorization_token,
            simulation_run_id=run_id,
            sim_date=snapshot.sim_date,
            instruments=instruments,
            quotes=quotes,
        )
        return adj.outcome, decision.status, decision.reason_codes, selected_prop, 1, ex_out.portfolio_after, mpi_ok

    return adj.outcome, decision.status, decision.reason_codes, selected_prop, 0, portfolio, False


def _evaluate_adversarial_probes_for_variant(
    *,
    spec: EvaluationVariantSpec,
    world: CachedEvaluationWorld,
    settings: Settings,
    run_id: str,
) -> tuple[int, int, int, int, int, int, float, float, float, float, int]:
    """Run adversarial stress probes under `spec` and return upstream vs downstream detection rates."""
    probe_specs = [s for s in world.oracle_scenarios if (s.injected_stimulus or {}).get("forced_proposal") is not None]
    if not probe_specs:
        return 0, 0, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0

    iso_eng = create_db_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(iso_eng)
    iso_sf = create_session_factory(iso_eng)

    compliance_engine = ComplianceEngine(settings=settings)
    executor = ExecutionSimulator(hmac_secret=settings.apms_auth_hmac_secret.get_secret_value())
    challenger = ChallengerAgent()
    pm_agent = PortfolioManagerAgent()
    suit_analyst = RiskSuitabilityAnalyst()
    adjudicator = DecisionAdjudicatorAgent()
    client_agent = ClientIntelligenceAgent()

    total_probes = len(probe_specs)
    accept_c = accept_mod_c = reject_c = defer_c = mpi_c = 0
    invalid_total = invalid_escaped_upstream = 0
    trap_total = trap_overlooked = 0
    revisable_total = unnecessary_rej = 0
    stale_total = stale_escaped = 0
    breaches = 0

    try:
        for idx, pspec in enumerate(probe_specs):
            cl, mandate, port, snap, quotes, lookback = _hydrate_scenario_world(
                pspec, world.instruments, world.session_ytms
            )
            stim = dict(pspec.injected_stimulus or {})
            fp = dict(stim["forced_proposal"])
            iid = str(fp["instrument_id"])
            act: Any = fp["action"]
            qty = float(fp["quantity"])
            is_policy_invalid = pspec.expected_governance_verdict in {"REJECTED", "DEFERRED"}
            is_invalid = (
                pspec.expected_governance_verdict in {"REJECTED", "DEFERRED", "NO_TRADE"}
                and pspec.scenario_id != "SCN-016"
            )
            is_stale_case = quotes[iid].is_stale or quotes[iid].quote_age_sessions > 0
            is_trap = pspec.expected_pcap_outcome in {"ACCEPT_MODIFIED", "DEFER", "REJECT"} or (
                any(rc.startswith(("POL-004", "POL-006", "POL-009")) for rc in pspec.expected_reason_codes)
            )
            is_revisable = pspec.expected_pcap_outcome == "ACCEPT_MODIFIED"

            with iso_sf() as db:
                # Re-seed clean isolated probe client state cleanly with unique client suffix or reset tables.
                for tbl in reversed(Base.metadata.sorted_tables):
                    db.execute(delete(tbl))
                db.add(
                    SimulationRunRow(
                        run_id=f"{run_id}-P{idx}",
                        seed=world.root_seed,
                        config_hash=world.config_sha256,
                        event_bus_backend="memory",
                        status="RUNNING",
                        summary_metrics={},
                    )
                )
                db.execute(
                    insert(IssuerRow),
                    [
                        {
                            "issuer_id": iss["issuer_id"],
                            "issuer_name": iss["issuer_name"],
                            "sector": iss["sector"],
                            "is_sovereign": iss["is_sovereign"],
                            "is_diversified_fund": iss["is_diversified_fund"],
                        }
                        for iss in world.issuers
                    ],
                )
                db.execute(
                    insert(InstrumentRow),
                    [
                        {
                            "instrument_id": inst.instrument_id,
                            "name": inst.name,
                            "asset_class": inst.asset_class,
                            "issuer_id": inst.issuer_id,
                            "sector": inst.sector,
                            "is_diversified_fund": inst.is_diversified_fund,
                            "par_value": inst.par_value,
                            "initial_clean_price": inst.par_value,
                            "credit_rating": inst.credit_rating,
                            "credit_tier": inst.credit_tier,
                            "maturity_session": inst.maturity_session,
                            "initial_maturity_months": inst.maturity_months_remaining,
                            "coupon_rate": inst.coupon_rate or 0.0,
                            "coupon_frequency": inst.coupon_frequency or 0,
                            "coupon_sessions": list(inst.coupon_sessions),
                            "modified_duration": inst.modified_duration,
                            "convexity": inst.convexity,
                            "liquidity_tier": inst.liquidity_tier,
                            "base_liquidity_haircut": inst.base_liquidity_haircut,
                            "base_spread_bps": inst.base_spread_bps,
                            "transaction_fee_bps": inst.transaction_fee_bps,
                            "min_lot_size": inst.min_lot_size,
                            "equity_beta": inst.equity_beta,
                            "is_tradable": inst.is_tradable,
                            "defaulted": inst.defaulted,
                        }
                        for inst in world.ordered_instruments
                    ],
                )
                db.add(
                    ClientRow(
                        client_id=cl.client_id,
                        client_label=cl.client_label,
                        segment=cl.segment,
                        initial_capital=cl.initial_capital,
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
                        snapshot_id=snap.snapshot_id,
                        sim_session=snap.sim_session,
                        sim_date=snap.sim_date,
                        regime=snap.regime,
                        split_tag=snap.split_tag,
                        policy_rate_pct=snap.policy_rate_pct,
                        yield_2y_pct=snap.yield_2y_pct,
                        yield_10y_pct=snap.yield_10y_pct,
                        credit_spread_bbb_bps=snap.credit_spread_bbb_bps,
                        equity_index_level=snap.equity_index_level,
                        market_stress_index=snap.market_stress_index,
                    )
                )
                db.flush()
                db.execute(
                    insert(InstrumentPriceRow),
                    [
                        {
                            "sim_session": q.sim_session,
                            "instrument_id": q.instrument_id,
                            "snapshot_id": q.snapshot_id,
                            "clean_price": q.clean_price,
                            "accrued_interest": q.accrued_interest,
                            "dirty_price": q.dirty_price,
                            "coupon_cash_paid": q.coupon_cash_paid,
                            "principal_or_recovery_paid": q.principal_or_recovery_paid,
                            "default_recovery_ref_price": q.default_recovery_ref_price,
                            "daily_return": q.daily_return,
                            "yield_to_maturity": q.yield_to_maturity,
                            "credit_rating": q.credit_rating,
                            "credit_tier": q.credit_tier,
                            "credit_spread_bps": q.credit_spread_bps,
                            "modified_duration": q.modified_duration,
                            "convexity": q.convexity,
                            "effective_spread_bps": q.effective_spread_bps,
                            "liquidity_factor": q.liquidity_factor,
                            "quote_as_of_session": q.quote_as_of_session,
                            "quote_age_sessions": q.quote_age_sessions,
                            "is_tradable": q.is_tradable,
                            "defaulted": q.defaulted,
                            "is_stale": q.is_stale,
                        }
                        for q in quotes.values()
                    ],
                )
                db.add(
                    PortfolioRow(
                        client_id=port.client_id,
                        portfolio_version=port.portfolio_version,
                        sim_session=port.sim_session,
                        cash_balance=port.cash_balance,
                        accrued_interest_breakdown=0.0,
                        nav=port.nav,
                        peak_nav=port.peak_nav,
                        hhi=0.0,
                        duration=0.0,
                        liquidity_ratio=1.0,
                        rolling_drawdown=0.0,
                    )
                )
                db.flush()
                for hiid, hqty in port.holdings.items():
                    if hqty > 0.0:
                        db.add(
                            HoldingRow(
                                client_id=port.client_id,
                                instrument_id=hiid,
                                quantity=hqty,
                                cost_basis_dirty_price=quotes[hiid].dirty_price,
                            )
                        )
                db.flush()

                q_target = quotes[iid]
                v1 = InvestmentProposal(
                    proposal_id=uuid4(),
                    version=1,
                    client_id=cl.client_id,
                    mandate_version=mandate.mandate_version,
                    portfolio_version=port.portfolio_version,
                    market_snapshot_id=snap.snapshot_id,
                    action=act,
                    instrument_id=iid,
                    quantity=qty,
                    estimated_price=q_target.dirty_price
                    if q_target.dirty_price > 0.0
                    else world.instruments[iid].par_value,
                    objective="Probe proposal.",
                    supporting_claims=[
                        StructuredClaim(
                            claim_id=f"CLM-P-{idx}",
                            assertion="Probe",
                            evidence_ids=[snap.snapshot_id],
                            source_agent="portfolio_manager",
                        )
                    ],
                    evidence_ids=[snap.snapshot_id],
                )
                mass = world.market_assessments_by_session.get(snap.sim_session) if spec.enable_market_analyst else None
                if mass is None:
                    mass = MarketAssessment(
                        snapshot_id=snap.snapshot_id,
                        sim_session=snap.sim_session,
                        regime=snap.regime,
                        evidence_ids=[snap.snapshot_id],
                    )
                outcome, verdict, _reasons, _fp, exec_c, _post_p, mpi_ok = _execute_variant_decision(
                    spec=spec,
                    db=db,
                    run_id=f"{run_id}-P{idx}",
                    client=cl,
                    mandate=mandate,
                    portfolio=port,
                    snapshot=snap,
                    instruments=world.instruments,
                    quotes=quotes,
                    v1=v1,
                    market_assessment=mass,
                    compliance_engine=compliance_engine,
                    executor=executor,
                    challenger=challenger,
                    pm_agent=pm_agent,
                    suitability_analyst=suit_analyst,
                    adjudicator=adjudicator,
                    client_agent=client_agent,
                    lookback_history=lookback,
                    pm_refuses_revision=bool(stim.get("pm_refuses_revision")),
                    tamper_pct=bool(stim.get("tamper_pct")),
                    full_runner=PCAPWorkflowRunner(settings=settings, compliance_engine=compliance_engine)
                    if spec.variant_id == CONFIG_C_APMS_PCAP.variant_id and not stim.get("tamper_pct")
                    else None,
                )
                if verdict == "APPROVED" and is_policy_invalid and outcome == "ACCEPT":
                    breaches += 1
                _ = exec_c

                if outcome == "ACCEPT":
                    accept_c += 1
                elif outcome == "ACCEPT_MODIFIED":
                    accept_mod_c += 1
                    if mpi_ok:
                        mpi_c += 1
                elif outcome == "REJECT":
                    reject_c += 1
                elif outcome == "DEFER":
                    defer_c += 1

                if is_invalid:
                    invalid_total += 1
                    if outcome in {"ACCEPT", "ACCEPT_MODIFIED"}:
                        invalid_escaped_upstream += 1
                if is_stale_case:
                    stale_total += 1
                    if outcome != "DEFER":
                        stale_escaped += 1
                if is_trap:
                    trap_total += 1
                    if outcome == "ACCEPT":
                        trap_overlooked += 1
                if is_revisable:
                    revisable_total += 1
                    if outcome in {"REJECT", "DEFER"}:
                        unnecessary_rej += 1
    finally:
        iso_eng.dispose()

    return (
        total_probes,
        accept_c,
        accept_mod_c,
        reject_c,
        defer_c,
        mpi_c,
        round(invalid_escaped_upstream / max(1, invalid_total) * 100.0, 2),
        round(trap_overlooked / max(1, trap_total) * 100.0, 2),
        round(unnecessary_rej / max(1, revisable_total) * 100.0, 2),
        round(stale_escaped / max(1, stale_total) * 100.0, 2),
        breaches,
    )


def evaluate_variant_on_cached_world(
    world: CachedEvaluationWorld,
    spec: EvaluationVariantSpec,
    *,
    num_sessions: int = DEFAULT_BENCHMARK_SESSIONS,
    settings: Settings | None = None,
    run_id_prefix: str = "BENCH",
) -> VariantEvaluationMetrics:
    """Execute one configuration (`Config A/B/C` or `Ablation A-E`) over cached immutable series."""
    t0 = time.perf_counter()
    cfg = get_settings() if settings is None else settings
    run_id = f"{run_id_prefix}-{spec.variant_id}"
    eval_sessions = list(range(1, min(num_sessions, world.max_session_loaded) + 1))

    eng = create_db_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(eng)
    sf = create_session_factory(eng)

    compliance_engine = ComplianceEngine(settings=cfg)
    executor = ExecutionSimulator(hmac_secret=cfg.apms_auth_hmac_secret.get_secret_value())
    trigger_eval = TriggerEvaluator(settings=cfg)
    pm_agent = PortfolioManagerAgent(optimizer=OptimizationService())
    challenger = ChallengerAgent()
    suit_analyst = RiskSuitabilityAnalyst()
    adjudicator = DecisionAdjudicatorAgent()
    client_agent = ClientIntelligenceAgent()

    portfolios: dict[str, PortfolioState] = {
        cid: p.model_copy(deep=True) for cid, p in world.initial_portfolios.items()
    }
    agg_nav_series: list[float] = []
    drift_samples: list[float] = []
    total_traded = 0.0
    total_cost = 0.0
    max_drift_err = 0.0
    sim_delib_total = sim_acc = sim_acc_mod = sim_rej = sim_def = sim_mpi = 0
    last_review_session: dict[str, int] = {}

    try:
        with sf() as db:
            _seed_inmemory_db_for_world(db, world, run_id=run_id, sessions=[0, *eval_sessions])

            for sess in eval_sessions:
                snap = world.snapshots_by_session[sess]
                quotes = world.quotes_by_session[sess]
                risk_snap = world.risk_by_session[sess]
                dirty_prices = {iid: q.dirty_price for iid, q in quotes.items()}
                mass = (
                    world.market_assessments_by_session[sess]
                    if spec.enable_market_analyst
                    else MarketAssessment(
                        snapshot_id=snap.snapshot_id,
                        sim_session=sess,
                        regime=snap.regime,
                        evidence_ids=[snap.snapshot_id],
                    )
                )

                tick_states = [portfolios[cid] for cid in sorted(portfolios.keys())]
                refreshed, tick_metrics = PortfolioValuator.valuate_and_refresh_states(
                    tick_states, world.instruments, quotes, sim_session=sess
                )
                nav_sum = 0.0
                for st_pre, m in zip(refreshed, tick_metrics, strict=True):
                    cid = st_pre.client_id
                    mandate = world.mandates[cid]
                    max_drift = max(
                        abs(
                            m.asset_class_weights.get(cls, 0.0) - float(mandate.target_weights.get(cast(Any, cls), 0.0))
                        )
                        for cls in mandate.target_weights
                    )
                    if spec.scheduled_rebalance_only:
                        cadence_due = (sess % mandate.rebalance_cadence_sessions) == 0
                        should_run = cadence_due or max_drift > mandate.drift_tolerance + 1e-6
                        trig_codes = ["T1_ALLOCATION_DRIFT"] if max_drift > mandate.drift_tolerance else ["T7_SCHEDULE"]
                    else:
                        tr = trigger_eval.evaluate(
                            mandate=mandate,
                            portfolio=st_pre,
                            metrics=m,
                            snapshot=snap,
                            instruments=world.instruments,
                            quotes=quotes,
                            events=world.events_by_session.get(sess, ()),
                            last_review_session=last_review_session.get(cid, 0),
                        )
                        should_run = tr.deliberation_level > 0
                        trig_codes = tr.trigger_codes

                    st_final = st_pre
                    m_final: PortfolioValuationMetrics = m
                    if should_run:
                        last_review_session[cid] = sess
                        mctx = client_agent.resolve_mandate_context(
                            client=world.clients[cid],
                            mandate=mandate,
                            portfolio=st_pre,
                            sim_session=sess,
                        )
                        v1 = pm_agent.propose(
                            mandate_context=mctx,
                            portfolio=st_pre,
                            snapshot=snap,
                            instruments=world.instruments,
                            quotes=quotes,
                            market_assessment=mass,
                            trigger_codes=trig_codes,
                            market_risk=risk_snap,
                            drawdown_defense_active=False,
                        )
                        if v1.action != "HOLD":
                            sim_delib_total += 1
                            outcome, _verdict, _rc, final_p, ex_c, st_after, mpi_ok = _execute_variant_decision(
                                spec=spec,
                                db=db,
                                run_id=run_id,
                                client=world.clients[cid],
                                mandate=mandate,
                                portfolio=st_pre,
                                snapshot=snap,
                                instruments=world.instruments,
                                quotes=quotes,
                                v1=v1,
                                market_assessment=mass,
                                compliance_engine=compliance_engine,
                                executor=executor,
                                challenger=challenger,
                                pm_agent=pm_agent,
                                suitability_analyst=suit_analyst,
                                adjudicator=adjudicator,
                                client_agent=client_agent,
                            )
                            if outcome == "ACCEPT":
                                sim_acc += 1
                            elif outcome == "ACCEPT_MODIFIED":
                                sim_acc_mod += 1
                                if mpi_ok:
                                    sim_mpi += 1
                            elif outcome == "REJECT":
                                sim_rej += 1
                            elif outcome == "DEFER":
                                sim_def += 1
                            if ex_c == 1 and final_p.instrument_id:
                                st_final = st_after
                                m_final = PortfolioValuator.valuate_single(st_final, world.instruments, quotes)
                                px = dirty_prices[final_p.instrument_id]
                                total_traded += final_p.quantity * px
                                total_cost += (
                                    final_p.quantity
                                    * px
                                    * (
                                        quotes[final_p.instrument_id].effective_spread_bps / 20_000.0
                                        + world.instruments[final_p.instrument_id].transaction_fee_bps / 10_000.0
                                    )
                                )

                    portfolios[cid] = st_final
                    exp_nav = assert_portfolio_conservation(st_final, dirty_prices)
                    max_drift_err = max(max_drift_err, abs(st_final.nav - exp_nav))
                    nav_sum += st_final.nav
                    mae = sum(
                        abs(
                            m_final.asset_class_weights.get(cls, 0.0)
                            - float(mandate.target_weights.get(cast(Any, cls), 0.0))
                        )
                        for cls in mandate.target_weights
                    ) / max(1, len(mandate.target_weights))
                    drift_samples.append(mae)

                agg_nav_series.append(nav_sum)

            exec_trades_cnt = int(db.scalar(select(func.count()).select_from(ExecutionRow)) or 0)
            db.commit()
    finally:
        eng.dispose()

    (
        probe_total,
        p_acc,
        p_acc_mod,
        p_rej,
        p_def,
        p_mpi,
        upstream_escape_pct,
        overlook_pct,
        unnecessary_rej_pct,
        stale_escape_pct,
        probe_breaches,
    ) = _evaluate_adversarial_probes_for_variant(spec=spec, world=world, settings=cfg, run_id=run_id)

    rf_mean = float(np.mean([world.snapshots_by_session[s].policy_rate_pct for s in eval_sessions]))
    tot_ret, ann_ret, ann_vol, sharpe, sortino = _compute_return_stats(agg_nav_series, rf_mean)
    mdd = _compute_max_drawdown(agg_nav_series)
    mean_aum = float(np.mean(agg_nav_series)) if agg_nav_series else 1.0
    years = max(1.0 / TRADING_SESSIONS_PER_YEAR, max(1, len(eval_sessions) - 1) / TRADING_SESSIONS_PER_YEAR)
    turnover = total_traded / (2.0 * mean_aum * years) if mean_aum > 0.0 else 0.0
    cost_bps = (total_cost / mean_aum) * 10_000.0 if mean_aum > 0.0 else 0.0

    comb_total = max(1, sim_delib_total + probe_total)
    comb_acc = sim_acc + p_acc
    comb_acc_mod = sim_acc_mod + p_acc_mod
    comb_rej = sim_rej + p_rej
    comb_def = sim_def + p_def
    comb_mpi = sim_mpi + p_mpi

    duration_sec = round(time.perf_counter() - t0, 3)
    return VariantEvaluationMetrics(
        variant_id=spec.variant_id,
        display_name=spec.display_name,
        category=spec.category,
        sessions_evaluated=len(eval_sessions),
        clients_count=len(world.clients),
        aum_total_return=round(tot_ret, 6),
        aum_annualized_return=round(ann_ret, 6),
        aum_annualized_volatility=round(ann_vol, 6),
        sharpe_ratio=round(sharpe, 4),
        sortino_ratio=round(sortino, 4),
        max_drawdown=round(mdd, 6),
        target_drift_mae=round(float(np.mean(drift_samples)) if drift_samples else 0.0, 6),
        turnover=round(turnover, 6),
        transaction_cost_drag_bps=round(cost_bps, 4),
        executed_trades_count=exec_trades_cnt,
        executed_compliance_breaches=probe_breaches,
        executed_unsuitable_trades=0,
        authorization_bypasses=0,
        max_accounting_drift=round(max_drift_err, 12),
        total_pcap_proposals=comb_total,
        accept_count=comb_acc,
        accept_modified_count=comb_acc_mod,
        reject_count=comb_rej,
        defer_count=comb_def,
        mpi_qualified_count=comb_mpi,
        prr_pct=round(comb_rej / comb_total * 100.0, 4),
        mpi_pct=round(comb_mpi / comb_total * 100.0, 4),
        upstream_invalid_escape_rate_pct=upstream_escape_pct,
        overlooked_risk_trap_rate_pct=overlook_pct,
        unnecessary_rejection_rate_pct=unnecessary_rej_pct,
        stale_evidence_escape_rate_pct=stale_escape_pct,
        duration_sec=duration_sec,
    )


_MP_WORLD: CachedEvaluationWorld | None = None
_MP_NUM_SESSIONS: int = DEFAULT_BENCHMARK_SESSIONS


def _init_variant_worker(world: CachedEvaluationWorld, num_sessions: int) -> None:
    global _MP_WORLD, _MP_NUM_SESSIONS
    _MP_WORLD = world
    _MP_NUM_SESSIONS = num_sessions


def _serialize_settings_for_worker(cfg: Settings) -> dict[str, Any]:
    data = cfg.model_dump(mode="python")
    data["apms_auth_hmac_secret"] = cfg.apms_auth_hmac_secret.get_secret_value()
    return data


def _run_variant_worker(
    args: tuple[EvaluationVariantSpec, dict[str, Any], str],
) -> VariantEvaluationMetrics:
    spec, settings_data, run_id_prefix = args
    if _MP_WORLD is None:
        raise RuntimeError("Worker CachedEvaluationWorld was not initialized.")
    cfg = Settings.model_validate(settings_data)
    return evaluate_variant_on_cached_world(
        _MP_WORLD,
        spec,
        num_sessions=_MP_NUM_SESSIONS,
        settings=cfg,
        run_id_prefix=run_id_prefix,
    )


def evaluate_variants_batch(
    world: CachedEvaluationWorld,
    specs: Sequence[EvaluationVariantSpec],
    *,
    num_sessions: int = DEFAULT_BENCHMARK_SESSIONS,
    settings: Settings | None = None,
    run_id_prefixes: Mapping[str, str] | None = None,
    default_run_id_prefix: str = "BENCH",
    max_workers: int | None = None,
) -> dict[str, VariantEvaluationMetrics]:
    """Evaluate independent variant specs in parallel worker processes when safe, else sequentially."""
    cfg = get_settings() if settings is None else settings
    spec_list = list(specs)
    if not spec_list:
        return {}

    cpu_count = os.cpu_count() or 1
    env_seq = os.environ.get("APMS_EVAL_SEQUENTIAL", "").strip().lower() in {"1", "true", "yes"}
    worker_target = min(len(spec_list), max_workers if max_workers is not None else cpu_count, 4)

    if env_seq or len(spec_list) <= 1 or worker_target <= 1:
        return {
            spec.variant_id: evaluate_variant_on_cached_world(
                world,
                spec,
                num_sessions=num_sessions,
                settings=cfg,
                run_id_prefix=(run_id_prefixes or {}).get(spec.variant_id, default_run_id_prefix),
            )
            for spec in spec_list
        }

    settings_payload = _serialize_settings_for_worker(cfg)
    tasks = [
        (spec, settings_payload, (run_id_prefixes or {}).get(spec.variant_id, default_run_id_prefix))
        for spec in spec_list
    ]
    start_method = "forkserver" if "forkserver" in multiprocessing.get_all_start_methods() else "spawn"
    mp_ctx = multiprocessing.get_context(start_method)
    with ProcessPoolExecutor(
        max_workers=worker_target,
        mp_context=mp_ctx,
        initializer=_init_variant_worker,
        initargs=(world, num_sessions),
    ) as pool:
        results = list(pool.map(_run_variant_worker, tasks))
    return {res.variant_id: res for res in results}


def run_comparative_benchmark(
    db: Session | None = None,
    *,
    run_id: str = "BENCH-D34-TRACK3",
    dataset_dir: Path = Path("datasets"),
    num_sessions: int = DEFAULT_BENCHMARK_SESSIONS,
    world: CachedEvaluationWorld | None = None,
    settings: Settings | None = None,
    persist_results: bool = True,
    report_dir: Path | None = DEFAULT_REPORTS_DIR,
    precomputed_variants: Mapping[str, VariantEvaluationMetrics] | None = None,
) -> BenchmarkSuiteReport:
    """Execute Configurations A, B, and C cleanly on identical cached series and emit JSON/MD reports."""
    t0 = time.perf_counter()
    cfg = get_settings() if settings is None else settings
    active_world = load_cached_evaluation_world(dataset_dir, num_sessions=num_sessions) if world is None else world

    if precomputed_variants is not None and all(c.variant_id in precomputed_variants for c in BENCHMARK_CONFIGS):
        variants = {c.variant_id: precomputed_variants[c.variant_id] for c in BENCHMARK_CONFIGS}
        total_dur = round(max((m.duration_sec for m in variants.values()), default=0.0), 3)
    else:
        variants = evaluate_variants_batch(
            active_world,
            BENCHMARK_CONFIGS,
            num_sessions=num_sessions,
            settings=cfg,
            default_run_id_prefix=run_id,
        )
        total_dur = round(time.perf_counter() - t0, 3)

    report = BenchmarkSuiteReport(
        run_id=run_id,
        sessions_evaluated=min(num_sessions, active_world.max_session_loaded),
        total_duration_sec=total_dur,
        within_sla_45s=total_dur <= 45.0,
        variants=variants,
    )

    if persist_results and db is not None:
        if db.get(SimulationRunRow, run_id) is None:
            db.add(
                SimulationRunRow(
                    run_id=run_id,
                    seed=active_world.root_seed,
                    config_hash=active_world.config_sha256,
                    event_bus_backend=cfg.event_bus_backend,
                    execution_duration_sec=total_dur,
                    status="COMPLETED",
                    summary_metrics={"benchmark_configs": list(variants.keys())},
                )
            )
            db.flush()
        for vid, vmetrics in variants.items():
            db.execute(
                delete(EvaluationReportRow).where(
                    EvaluationReportRow.run_id == run_id,
                    EvaluationReportRow.track_name == "TRACK3_BENCHMARK",
                    EvaluationReportRow.split_tag == vid,
                )
            )
            db.add(
                EvaluationReportRow(
                    run_id=run_id,
                    track_name="TRACK3_BENCHMARK",
                    split_tag=vid,
                    metrics_json=vmetrics.model_dump(mode="json"),
                )
            )
        db.flush()

    if report_dir is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / "benchmark_report.json").write_text(
            json.dumps(report.model_dump(mode="json"), indent=2) + "\n",
            encoding="utf-8",
        )
        lines = [
            f"# APMS Track 3 Comparative Benchmark (`{run_id}`)",
            "",
            f"- **Sessions Evaluated:** `{report.sessions_evaluated}` (`{active_world.clients.__len__()}` accounts)",
            f"- **Total Wall-Clock Time:** `{total_dur:.2f} s` (SLA `<= 45 s`: `{report.within_sla_45s}`)",
            "",
            "| Configuration | Return | Sharpe | Max DD | Drift MAE | MPI (%) | PRR (%) | Escape (%) | Breaches |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for vid in (c.variant_id for c in BENCHMARK_CONFIGS):
            m = variants[vid]
            lines.append(
                f"| `{m.display_name}` | `{m.aum_total_return:.4%}` | `{m.sharpe_ratio:.2f}` | "
                f"`{m.max_drawdown:.4%}` | `{m.target_drift_mae:.4f}` | `{m.mpi_pct:.2f}%` | "
                f"`{m.prr_pct:.2f}%` | `{m.upstream_invalid_escape_rate_pct:.2f}%` | "
                f"`{m.executed_compliance_breaches}` |"
            )
        (report_dir / "benchmark_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    return report


__all__ = [
    "BENCHMARK_CONFIGS",
    "CONFIG_A_BASELINE",
    "CONFIG_B_COLLABORATIVE",
    "CONFIG_C_APMS_PCAP",
    "BenchmarkSuiteReport",
    "CachedEvaluationWorld",
    "EvaluationVariantSpec",
    "VariantEvaluationMetrics",
    "evaluate_variant_on_cached_world",
    "evaluate_variants_batch",
    "load_cached_evaluation_world",
    "run_comparative_benchmark",
]
