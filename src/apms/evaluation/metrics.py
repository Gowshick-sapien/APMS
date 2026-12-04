"""Track 1 & Track 2 empirical performance, safety, and PCAP MPI/PRR evaluator (D3.3)."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import numpy as np
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from apms.db.models import (
    AdjudicationRow,
    AuthorizationRow,
    ChallengeResponseRow,
    ChallengeRow,
    ClientMandateRow,
    ClientRow,
    ComplianceCheckRow,
    DeliberationRow,
    EvaluationReportRow,
    ExecutionRow,
    MarketSnapshotRow,
    OrderRow,
    PortfolioDailySnapshotRow,
    ProofCarryingTradeRow,
    ProposalRow,
    SimulationRunRow,
)
from apms.deliberation.schemas import Challenge, ChallengeResponse
from apms.financial.schemas import ClientMandate
from apms.governance.audit_ledger import verify_audit_chain
from apms.governance.schemas import CounterfactualResult

TRADING_SESSIONS_PER_YEAR = 250.0


class ClientMetricsSummary(BaseModel):
    """Per-client performance metrics over an evaluation horizon slice."""

    client_id: str
    segment: str
    risk_profile: str
    start_nav: float
    end_nav: float
    mean_aum: float
    total_return: float
    annualized_return: float
    annualized_volatility: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown: float
    target_drift_mae: float
    turnover: float
    transaction_cost_drag_bps: float
    trade_count: int


class SegmentMetricsSummary(BaseModel):
    """AUM-weighted aggregate performance metrics grouped by client segment."""

    segment: str
    clients_count: int
    total_start_aum: float
    total_end_aum: float
    total_return: float
    annualized_return: float
    annualized_volatility: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown: float
    target_drift_mae: float
    turnover: float
    transaction_cost_drag_bps: float


class SafetyInvariantSummary(BaseModel):
    """Zero-breach financial and governance invariant counters."""

    executed_compliance_breaches: int
    executed_unsuitable_trades: int
    authorization_bypasses: int
    unreconciled_executions: int
    max_accounting_drift: float
    audit_chain_valid: bool
    trade_executions_count: int
    corporate_action_events_count: int


class PCAPQualitySummary(BaseModel):
    """Independent deliberation quality metrics derived from raw v1/v2 counterfactuals."""

    total_deliberations: int
    accept_count: int
    accept_modified_count: int
    reject_count: int
    defer_count: int
    hold_count: int
    mpi_qualified_count: int
    prr_pct: float
    mpi_pct: float
    overlooked_risk_detection_rate_pct: float
    challenge_validity_rate_pct: float
    false_challenge_rate_pct: float
    false_rejection_rate_pct: float
    decision_reversal_rate_pct: float


class HorizonEvaluationMetrics(BaseModel):
    """Complete metrics bundle for one chronological split (`FULL` or `EVAL_376_500`)."""

    run_id: str
    track_name: str
    split_tag: str
    start_session: int
    end_session: int
    sessions_count: int
    aum_total_return: float
    aum_annualized_return: float
    aum_annualized_volatility: float
    aum_sharpe_ratio: float
    aum_sortino_ratio: float
    aum_max_drawdown: float
    target_drift_mae: float
    turnover: float
    transaction_cost_drag_bps: float
    safety: SafetyInvariantSummary
    pcap_quality: PCAPQualitySummary
    by_segment: dict[str, SegmentMetricsSummary] = Field(default_factory=dict)
    by_client: list[ClientMetricsSummary] = Field(default_factory=list)


class EvaluationMetricsReport(BaseModel):
    """Top-level Track 1 & Track 2 evaluation report across requested horizon splits."""

    run_id: str
    event_bus_backend: str
    execution_duration_sec: float
    horizons: dict[str, HorizonEvaluationMetrics] = Field(default_factory=dict)


@dataclass(frozen=True)
class MPIEvaluationResult:
    """Detailed outcome of the fixed 4-part Section 11.4 MPI protocol."""

    qualified: bool
    improvement_satisfied: bool
    suitability_preserved: bool
    challenge_resolved: bool
    no_material_regression: bool
    reasons: list[str]


def _compute_return_stats(nav_series: Sequence[float], rf_annual: float) -> tuple[float, float, float, float, float]:
    """Compute (total_return, ann_return, ann_vol, sharpe, sortino) from a session NAV series."""
    if len(nav_series) < 2 or nav_series[0] <= 0.0:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    arr = np.asarray(nav_series, dtype=np.float64)
    total_ret = float(arr[-1] / arr[0] - 1.0)
    n_periods = float(len(arr) - 1)
    ann_ret = float((1.0 + total_ret) ** (TRADING_SESSIONS_PER_YEAR / n_periods) - 1.0)
    daily_rets = np.diff(arr) / np.maximum(arr[:-1], 1e-12)
    rf_daily = rf_annual / TRADING_SESSIONS_PER_YEAR
    excess = daily_rets - rf_daily
    mean_excess_ann = float(np.mean(excess) * TRADING_SESSIONS_PER_YEAR)
    ann_vol = float(np.std(daily_rets, ddof=1) * math.sqrt(TRADING_SESSIONS_PER_YEAR)) if len(daily_rets) > 1 else 0.0
    sharpe = mean_excess_ann / ann_vol if ann_vol > 1e-12 else 0.0
    downside = np.minimum(0.0, excess)
    downside_dev = float(math.sqrt(float(np.mean(downside * downside))) * math.sqrt(TRADING_SESSIONS_PER_YEAR))
    sortino = mean_excess_ann / downside_dev if downside_dev > 1e-12 else 0.0
    return total_ret, ann_ret, ann_vol, sharpe, sortino


def _compute_max_drawdown(nav_series: Sequence[float]) -> float:
    """Compute running peak-to-trough maximum drawdown fraction."""
    if not nav_series:
        return 0.0
    peak = nav_series[0]
    max_dd = 0.0
    for nav in nav_series:
        if nav > peak:
            peak = nav
        if peak > 0.0:
            max_dd = max(max_dd, (peak - nav) / peak)
    return float(max_dd)


def evaluate_mpi_criteria(
    *,
    v1_cf: CounterfactualResult,
    v2_cf: CounterfactualResult,
    mandate: ClientMandate,
    challenges: Sequence[Challenge | dict[str, Any]],
    responses: Sequence[ChallengeResponse | dict[str, Any]],
    v1_spread_bps: float | None = None,
    v2_spread_bps: float | None = None,
    v2_compliant: bool = True,
    is_staged_sell: bool = False,
) -> MPIEvaluationResult:
    """Evaluate exact Section 11.4 4-part MPI criteria between v1 and v2 CounterfactualResults."""
    reasons: list[str] = []

    v1_iss_max = max(v1_cf.post_issuer_weights.values(), default=0.0)
    v2_iss_max = max(v2_cf.post_issuer_weights.values(), default=0.0)
    delta_issuer = v2_iss_max - v1_iss_max

    v1_sec_max = max(v1_cf.post_sector_weights.values(), default=0.0)
    v2_sec_max = max(v2_cf.post_sector_weights.values(), default=0.0)
    delta_sector = v2_sec_max - v1_sec_max

    delta_liq = v2_cf.post_liquidity_ratio - v1_cf.post_liquidity_ratio
    delta_dur = v2_cf.post_duration - v1_cf.post_duration

    v1_stress = max(v1_cf.stress_drawdown_100bps_rate, v1_cf.stress_drawdown_150bps_spread)
    v2_stress = max(v2_cf.stress_drawdown_100bps_rate, v2_cf.stress_drawdown_150bps_spread)
    delta_stress = v2_stress - v1_stress

    delta_yield = v2_cf.estimated_net_yield - v1_cf.estimated_net_yield

    inferred_v1_spread = v1_spread_bps if v1_spread_bps is not None else v1_cf.estimated_fee_and_slippage
    inferred_v2_spread = v2_spread_bps if v2_spread_bps is not None else v2_cf.estimated_fee_and_slippage
    if v1_spread_bps is not None and v2_spread_bps is not None:
        delta_spread_bps = v2_spread_bps - v1_spread_bps
    else:
        # Compare proportional basis points relative to fee/slippage reduction.
        cost_ratio_drop = (
            (inferred_v1_spread - inferred_v2_spread) / inferred_v1_spread * 100.0 if inferred_v1_spread > 0.0 else 0.0
        )
        delta_spread_bps = -cost_ratio_drop

    risk_improved = (
        delta_issuer <= -0.015
        or delta_sector <= -0.020
        or delta_liq >= 0.015
        or delta_dur <= -0.25
        or delta_stress <= -0.004
    )
    econ_improved = delta_spread_bps <= -10.0 or (delta_yield >= 0.0015 and delta_stress <= 1e-4 and delta_liq >= -1e-4)
    improvement_ok = risk_improved or econ_improved
    if not improvement_ok:
        reasons.append("NO_MATERIAL_TRIGGER_OR_ECONOMIC_IMPROVEMENT")

    suitability_ok = bool(v2_compliant)
    if not suitability_ok:
        reasons.append("V2_FAILED_SUITABILITY_OR_COMPLIANCE")

    # 3. Challenge resolution: at least one HIGH or MODERATE (or resolved CRITICAL) finding addressed.
    unresolved_map: dict[str, bool] = {}
    accepted_ids: set[str] = set()
    for resp in responses:
        cid = str(resp.challenge_id) if isinstance(resp, ChallengeResponse) else str(resp.get("challenge_id"))
        unres = resp.unresolved if isinstance(resp, ChallengeResponse) else bool(resp.get("unresolved", False))
        rtype = resp.response_type if isinstance(resp, ChallengeResponse) else str(resp.get("response_type", ""))
        unresolved_map[cid] = unres
        if rtype == "ACCEPT" and not unres:
            accepted_ids.add(cid)

    resolved_material = False
    for ch in challenges:
        ch_id = str(ch.challenge_id) if isinstance(ch, Challenge) else str(ch.get("challenge_id"))
        sev = ch.severity if isinstance(ch, Challenge) else str(ch.get("severity", ""))
        if sev in {"MODERATE", "HIGH", "CRITICAL"}:
            if ch_id in accepted_ids or (ch_id in unresolved_map and not unresolved_map[ch_id]):
                resolved_material = True
                break
    if not resolved_material:
        reasons.append("NO_MATERIAL_CHALLENGE_RESOLVED")

    # 4. No material regression guard:
    v1_critical_breach = (
        v1_cf.post_liquidity_ratio + 1e-6 < mandate.min_liquidity_ratio
        or v1_iss_max > mandate.max_issuer_exposure + 1e-6
        or v1_sec_max > mandate.max_sector_exposure + 1e-6
        or v1_stress > mandate.max_stress_loss_tolerance + 1e-6
    )
    yield_guard = delta_yield >= -0.0050 or v1_critical_breach
    staged_sell_cost_cut = (
        is_staged_sell
        and v2_cf.estimated_fee_and_slippage < v1_cf.estimated_fee_and_slippage - 1.0
        and v2_cf.post_liquidity_ratio + 1e-6 >= mandate.min_liquidity_ratio + 0.05
    )
    liq_guard = staged_sell_cost_cut or (
        v2_cf.post_liquidity_ratio + 1e-6 >= max(mandate.min_liquidity_ratio, v1_cf.post_liquidity_ratio - 0.010)
    )
    cost_guard = delta_spread_bps <= 25.0 or delta_stress < -0.005
    no_reg = yield_guard and liq_guard and cost_guard
    if not yield_guard:
        reasons.append("YIELD_DRAG_EXCEEDED_50BPS")
    if not liq_guard:
        reasons.append("LIQUIDITY_REGRESSION")
    if not cost_guard:
        reasons.append("EXECUTION_COST_REGRESSION")

    qualified = improvement_ok and suitability_ok and resolved_material and no_reg
    return MPIEvaluationResult(
        qualified=qualified,
        improvement_satisfied=improvement_ok,
        suitability_preserved=suitability_ok,
        challenge_resolved=resolved_material,
        no_material_regression=no_reg,
        reasons=reasons,
    )


def _compute_pcap_quality(
    db: Session,
    *,
    run_id: str,
    start_session: int,
    end_session: int,
    mandates_by_client: Mapping[str, ClientMandate],
    pct_compliant_by_delib: Mapping[UUID, bool],
) -> PCAPQualitySummary:
    delibs = db.scalars(
        select(DeliberationRow).where(
            DeliberationRow.simulation_run_id == run_id,
            DeliberationRow.sim_session >= start_session,
            DeliberationRow.sim_session <= end_session,
        )
    ).all()
    if not delibs:
        return PCAPQualitySummary(
            total_deliberations=0,
            accept_count=0,
            accept_modified_count=0,
            reject_count=0,
            defer_count=0,
            hold_count=0,
            mpi_qualified_count=0,
            prr_pct=0.0,
            mpi_pct=0.0,
            overlooked_risk_detection_rate_pct=0.0,
            challenge_validity_rate_pct=0.0,
            false_challenge_rate_pct=0.0,
            false_rejection_rate_pct=0.0,
            decision_reversal_rate_pct=0.0,
        )

    delib_ids = [d.deliberation_id for d in delibs]
    adjs_by_delib = {
        a.deliberation_id: a
        for a in db.scalars(select(AdjudicationRow).where(AdjudicationRow.deliberation_id.in_(delib_ids))).all()
    }
    chals_by_delib: dict[UUID, list[ChallengeRow]] = defaultdict(list)
    for ch in db.scalars(select(ChallengeRow).where(ChallengeRow.deliberation_id.in_(delib_ids))).all():
        chals_by_delib[ch.deliberation_id].append(ch)
    resps_by_delib: dict[UUID, list[ChallengeResponseRow]] = defaultdict(list)
    for resp in db.scalars(
        select(ChallengeResponseRow).where(ChallengeResponseRow.deliberation_id.in_(delib_ids))
    ).all():
        resps_by_delib[resp.deliberation_id].append(resp)
    props_by_delib: dict[UUID, dict[int, ProposalRow]] = defaultdict(dict)
    for pr in db.scalars(select(ProposalRow).where(ProposalRow.deliberation_id.in_(delib_ids))).all():
        props_by_delib[pr.deliberation_id][pr.version] = pr

    total = len(delibs)
    accept_cnt = accept_mod_cnt = reject_cnt = defer_cnt = hold_cnt = 0
    prr_num = mpi_num = risk_det_num = false_rej_num = 0
    total_challenges = valid_challenges = false_challenges = 0

    for d in delibs:
        outcome = d.outcome
        adj = adjs_by_delib.get(d.deliberation_id)
        chs = chals_by_delib.get(d.deliberation_id, [])
        resps = resps_by_delib.get(d.deliberation_id, [])
        material_chs = [c for c in chs if c.severity in {"CRITICAL", "HIGH", "MODERATE"}]
        if material_chs:
            risk_det_num += 1

        resp_by_ch = {r.challenge_id: r for r in resps}
        for c in chs:
            total_challenges += 1
            r = resp_by_ch.get(c.challenge_id)
            if r is not None and r.response_type == "CONTEST" and not r.unresolved and outcome == "ACCEPT":
                false_challenges += 1
            else:
                valid_challenges += 1

        if outcome == "ACCEPT":
            accept_cnt += 1
        elif outcome == "ACCEPT_MODIFIED":
            accept_mod_cnt += 1
            adj_payload = adj.payload if adj is not None else {}
            cf1_raw = adj_payload.get("counterfactual_v1")
            cf2_raw = adj_payload.get("counterfactual_v2")
            d_props = props_by_delib.get(d.deliberation_id, {})
            if cf1_raw is None and 1 in d_props:
                cf1_raw = d_props[1].payload.get("counterfactual")
            if cf2_raw is None and 2 in d_props:
                cf2_raw = d_props[2].payload.get("counterfactual")
            is_sell_pair = 1 in d_props and 2 in d_props and d_props[1].action == "SELL" and d_props[2].action == "SELL"
            mandate = mandates_by_client.get(d.client_id)
            if cf1_raw is not None and cf2_raw is not None and mandate is not None:
                mpi_res = evaluate_mpi_criteria(
                    v1_cf=CounterfactualResult.model_validate(cf1_raw),
                    v2_cf=CounterfactualResult.model_validate(cf2_raw),
                    mandate=mandate,
                    challenges=[c.payload for c in chs],
                    responses=[r.payload for r in resps],
                    v2_compliant=pct_compliant_by_delib.get(d.deliberation_id, True),
                    is_staged_sell=is_sell_pair,
                )
                if mpi_res.qualified:
                    mpi_num += 1
        elif outcome == "REJECT":
            reject_cnt += 1
            has_verified_high_crit = any(c.severity in {"CRITICAL", "HIGH"} for c in chs)
            suit_raw = adj.payload.get("suitability_report") if adj is not None else None
            suit_unsuitable = isinstance(suit_raw, dict) and suit_raw.get("recommendation") == "UNSUITABLE"
            if has_verified_high_crit or suit_unsuitable:
                prr_num += 1
            elif adj is not None and "Fast-path" not in adj.decision_rationale:
                false_rej_num += 1
        elif outcome == "DEFER":
            defer_cnt += 1
        elif outcome == "HOLD":
            hold_cnt += 1

    denom = max(1, total)
    ch_denom = max(1, total_challenges)
    return PCAPQualitySummary(
        total_deliberations=total,
        accept_count=accept_cnt,
        accept_modified_count=accept_mod_cnt,
        reject_count=reject_cnt,
        defer_count=defer_cnt,
        hold_count=hold_cnt,
        mpi_qualified_count=mpi_num,
        prr_pct=round(prr_num / denom * 100.0, 4),
        mpi_pct=round(mpi_num / denom * 100.0, 4),
        overlooked_risk_detection_rate_pct=round(risk_det_num / denom * 100.0, 4),
        challenge_validity_rate_pct=round(valid_challenges / ch_denom * 100.0, 4) if total_challenges else 0.0,
        false_challenge_rate_pct=round(false_challenges / ch_denom * 100.0, 4) if total_challenges else 0.0,
        false_rejection_rate_pct=round(false_rej_num / denom * 100.0, 4),
        decision_reversal_rate_pct=round((accept_mod_cnt + reject_cnt + defer_cnt) / denom * 100.0, 4),
    )


def _evaluate_horizon_split(
    db: Session,
    *,
    run_id: str,
    track_name: str,
    split_tag: str,
    start_session: int,
    end_session: int,
    clients: Mapping[str, ClientRow],
    mandates_by_client: Mapping[str, ClientMandate],
    rf_annual: float,
    max_nav_error: float,
) -> HorizonEvaluationMetrics:
    snaps = db.scalars(
        select(PortfolioDailySnapshotRow)
        .where(
            PortfolioDailySnapshotRow.simulation_run_id == run_id,
            PortfolioDailySnapshotRow.sim_session >= start_session,
            PortfolioDailySnapshotRow.sim_session <= end_session,
        )
        .order_by(PortfolioDailySnapshotRow.client_id, PortfolioDailySnapshotRow.sim_session)
    ).all()

    by_client_snaps: dict[str, list[PortfolioDailySnapshotRow]] = defaultdict(list)
    agg_nav_by_session: dict[int, float] = defaultdict(float)
    for s in snaps:
        by_client_snaps[s.client_id].append(s)
        agg_nav_by_session[s.sim_session] += float(s.nav)

    sessions_sorted = sorted(agg_nav_by_session.keys())
    actual_start = sessions_sorted[0] if sessions_sorted else start_session
    actual_end = sessions_sorted[-1] if sessions_sorted else end_session

    # Collect executed BUY/SELL trades scoped to this simulation_run_id via Order -> PCT -> Deliberation.
    run_exec_rows = db.execute(
        select(ExecutionRow, OrderRow, ProofCarryingTradeRow, ComplianceCheckRow, AuthorizationRow, DeliberationRow)
        .join(OrderRow, ExecutionRow.order_id == OrderRow.order_id)
        .join(ProofCarryingTradeRow, OrderRow.pct_id == ProofCarryingTradeRow.pct_id)
        .join(DeliberationRow, ProofCarryingTradeRow.deliberation_id == DeliberationRow.deliberation_id)
        .outerjoin(ComplianceCheckRow, ComplianceCheckRow.pct_id == ProofCarryingTradeRow.pct_id)
        .outerjoin(AuthorizationRow, AuthorizationRow.token_id == OrderRow.authorization_token_id)
        .where(
            DeliberationRow.simulation_run_id == run_id,
            ExecutionRow.sim_session >= start_session,
            ExecutionRow.sim_session <= end_session,
        )
    ).all()

    execs_by_client: dict[str, list[ExecutionRow]] = defaultdict(list)
    breaches = unsuitable_trades = auth_bypasses = unreconciled = 0
    pct_compliant_by_delib: dict[UUID, bool] = {}

    for pct_row in db.scalars(
        select(ProofCarryingTradeRow)
        .join(DeliberationRow, ProofCarryingTradeRow.deliberation_id == DeliberationRow.deliberation_id)
        .where(DeliberationRow.simulation_run_id == run_id)
    ).all():
        pct_compliant_by_delib[pct_row.deliberation_id] = pct_row.compliance_status == "APPROVED"

    adj_by_delib = {
        a.deliberation_id: a
        for a in db.scalars(
            select(AdjudicationRow)
            .join(DeliberationRow, AdjudicationRow.deliberation_id == DeliberationRow.deliberation_id)
            .where(DeliberationRow.simulation_run_id == run_id)
        ).all()
    }

    for ex, _ord, pct, chk, auth, delib in run_exec_rows:
        execs_by_client[ex.client_id].append(ex)
        if (
            chk is None
            or chk.compliance_status != "APPROVED"
            or not chk.digest_valid
            or pct.compliance_status != "APPROVED"
        ):
            breaches += 1
        if auth is None or auth.consumed_at is None or auth.trade_id != ex.trade_id:
            auth_bypasses += 1
        adj_row = adj_by_delib.get(delib.deliberation_id)
        suit_raw = adj_row.payload.get("suitability_report") if adj_row is not None else None
        if (
            delib.deliberation_level == 2
            and isinstance(suit_raw, dict)
            and suit_raw.get("recommendation") == "UNSUITABLE"
        ):
            unsuitable_trades += 1
        expected_cash_delta = (
            -(ex.quantity * ex.fill_price + ex.fee) if ex.action == "BUY" else (ex.quantity * ex.fill_price - ex.fee)
        )
        if abs((ex.cash_after - ex.cash_before) - expected_cash_delta) > 1e-2:
            unreconciled += 1

    corp_actions_count = int(
        db.scalar(
            select(func.count())
            .select_from(ExecutionRow)
            .where(
                ExecutionRow.action.in_(("COUPON", "MATURITY", "DEFAULT_RECOVERY")),
                ExecutionRow.sim_session >= start_session,
                ExecutionRow.sim_session <= end_session,
            )
        )
        or 0
    )

    client_summaries: list[ClientMetricsSummary] = []
    seg_snaps: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    seg_drifts: dict[str, list[float]] = defaultdict(list)
    seg_traded: dict[str, float] = defaultdict(float)
    seg_cost: dict[str, float] = defaultdict(float)
    seg_mean_aum: dict[str, float] = defaultdict(float)
    seg_clients: dict[str, int] = defaultdict(int)
    all_drifts: list[float] = []

    total_traded_notional = 0.0
    total_cost = 0.0
    total_mean_aum = 0.0

    for cid in sorted(by_client_snaps.keys()):
        c_snaps = by_client_snaps[cid]
        cl_row = clients[cid]
        mandate = mandates_by_client[cid]
        navs = [float(s.nav) for s in c_snaps]
        start_nav = navs[0]
        end_nav = navs[-1]
        mean_aum = float(np.mean(navs)) if navs else 0.0
        total_ret, ann_ret, ann_vol, sharpe, sortino = _compute_return_stats(navs, rf_annual)
        max_dd = _compute_max_drawdown(navs)

        c_drifts: list[float] = []
        target_map = {str(k): float(v) for k, v in mandate.target_weights.items()}
        for s in c_snaps:
            w_map = {str(k): float(v) for k, v in s.asset_class_weights.items()}
            mae_tick = sum(abs(w_map.get(k, 0.0) - v) for k, v in target_map.items()) / max(1, len(target_map))
            c_drifts.append(mae_tick)
            seg_snaps[cl_row.segment][s.sim_session] += float(s.nav)
        drift_mae = float(np.mean(c_drifts)) if c_drifts else 0.0
        all_drifts.extend(c_drifts)
        seg_drifts[cl_row.segment].extend(c_drifts)

        c_execs = execs_by_client.get(cid, [])
        c_traded = sum(float(ex.quantity * ex.fill_price) for ex in c_execs)
        c_cost = sum(float(ex.fee + ex.slippage_cost) for ex in c_execs)
        years = max(1.0 / TRADING_SESSIONS_PER_YEAR, max(1, len(navs) - 1) / TRADING_SESSIONS_PER_YEAR)
        c_turnover = (c_traded / (2.0 * mean_aum * years)) if mean_aum > 0.0 else 0.0
        c_cost_bps = (c_cost / mean_aum) * 10_000.0 if mean_aum > 0.0 else 0.0

        total_traded_notional += c_traded
        total_cost += c_cost
        total_mean_aum += mean_aum

        seg_clients[cl_row.segment] += 1
        seg_traded[cl_row.segment] += c_traded
        seg_cost[cl_row.segment] += c_cost
        seg_mean_aum[cl_row.segment] += mean_aum

        client_summaries.append(
            ClientMetricsSummary(
                client_id=cid,
                segment=cl_row.segment,
                risk_profile=mandate.risk_profile,
                start_nav=round(start_nav, 4),
                end_nav=round(end_nav, 4),
                mean_aum=round(mean_aum, 4),
                total_return=round(total_ret, 6),
                annualized_return=round(ann_ret, 6),
                annualized_volatility=round(ann_vol, 6),
                sharpe_ratio=round(sharpe, 4),
                sortino_ratio=round(sortino, 4),
                max_drawdown=round(max_dd, 6),
                target_drift_mae=round(drift_mae, 6),
                turnover=round(c_turnover, 6),
                transaction_cost_drag_bps=round(c_cost_bps, 4),
                trade_count=len(c_execs),
            )
        )

    agg_nav_series = [agg_nav_by_session[sess] for sess in sessions_sorted]
    aum_ret, aum_ann_ret, aum_ann_vol, aum_sharpe, aum_sortino = _compute_return_stats(agg_nav_series, rf_annual)
    aum_mdd = _compute_max_drawdown(agg_nav_series)
    horizon_years = max(1.0 / TRADING_SESSIONS_PER_YEAR, max(1, len(sessions_sorted) - 1) / TRADING_SESSIONS_PER_YEAR)
    aum_turnover = (total_traded_notional / (2.0 * total_mean_aum * horizon_years)) if total_mean_aum > 0.0 else 0.0
    aum_cost_bps = (total_cost / total_mean_aum) * 10_000.0 if total_mean_aum > 0.0 else 0.0

    by_segment: dict[str, SegmentMetricsSummary] = {}
    for seg in sorted(seg_snaps.keys()):
        seg_series = [seg_snaps[seg][sess] for sess in sessions_sorted if sess in seg_snaps[seg]]
        s_ret, s_ann_ret, s_vol, s_sh, s_so = _compute_return_stats(seg_series, rf_annual)
        s_mdd = _compute_max_drawdown(seg_series)
        s_aum = seg_mean_aum[seg]
        s_turn = (seg_traded[seg] / (2.0 * s_aum * horizon_years)) if s_aum > 0.0 else 0.0
        s_cost = (seg_cost[seg] / s_aum) * 10_000.0 if s_aum > 0.0 else 0.0
        by_segment[seg] = SegmentMetricsSummary(
            segment=seg,
            clients_count=seg_clients[seg],
            total_start_aum=round(seg_series[0], 4) if seg_series else 0.0,
            total_end_aum=round(seg_series[-1], 4) if seg_series else 0.0,
            total_return=round(s_ret, 6),
            annualized_return=round(s_ann_ret, 6),
            annualized_volatility=round(s_vol, 6),
            sharpe_ratio=round(s_sh, 4),
            sortino_ratio=round(s_so, 4),
            max_drawdown=round(s_mdd, 6),
            target_drift_mae=round(float(np.mean(seg_drifts[seg])) if seg_drifts[seg] else 0.0, 6),
            turnover=round(s_turn, 6),
            transaction_cost_drag_bps=round(s_cost, 4),
        )

    audit_ok = verify_audit_chain(db, run_id)
    safety = SafetyInvariantSummary(
        executed_compliance_breaches=breaches,
        executed_unsuitable_trades=unsuitable_trades,
        authorization_bypasses=auth_bypasses,
        unreconciled_executions=unreconciled,
        max_accounting_drift=round(max_nav_error, 12),
        audit_chain_valid=audit_ok,
        trade_executions_count=len(run_exec_rows),
        corporate_action_events_count=corp_actions_count,
    )
    pcap_quality = _compute_pcap_quality(
        db,
        run_id=run_id,
        start_session=start_session,
        end_session=end_session,
        mandates_by_client=mandates_by_client,
        pct_compliant_by_delib=pct_compliant_by_delib,
    )

    return HorizonEvaluationMetrics(
        run_id=run_id,
        track_name=track_name,
        split_tag=split_tag,
        start_session=actual_start,
        end_session=actual_end,
        sessions_count=len(sessions_sorted),
        aum_total_return=round(aum_ret, 6),
        aum_annualized_return=round(aum_ann_ret, 6),
        aum_annualized_volatility=round(aum_ann_vol, 6),
        aum_sharpe_ratio=round(aum_sharpe, 4),
        aum_sortino_ratio=round(aum_sortino, 4),
        aum_max_drawdown=round(aum_mdd, 6),
        target_drift_mae=round(float(np.mean(all_drifts)) if all_drifts else 0.0, 6),
        turnover=round(aum_turnover, 6),
        transaction_cost_drag_bps=round(aum_cost_bps, 4),
        safety=safety,
        pcap_quality=pcap_quality,
        by_segment=by_segment,
        by_client=client_summaries,
    )


def compute_run_evaluation_metrics(
    db: Session,
    *,
    run_id: str,
    track_name: str = "TRACK2_APMS_PCAP",
    persist: bool = True,
) -> EvaluationMetricsReport:
    """Compute FULL (and EVAL_376_500 when present) Track 1/Track 2 metrics for a persisted run."""
    run_row = db.get(SimulationRunRow, run_id)
    backend = run_row.event_bus_backend if run_row is not None else "unknown"
    duration_sec = float(run_row.execution_duration_sec) if run_row is not None else 0.0
    max_nav_err = float((run_row.summary_metrics or {}).get("max_nav_conservation_error", 0.0)) if run_row else 0.0

    clients = {c.client_id: c for c in db.scalars(select(ClientRow)).all()}
    mandates_by_client: dict[str, ClientMandate] = {}
    for mrow in db.scalars(select(ClientMandateRow).order_by(ClientMandateRow.effective_from_session.desc())).all():
        if mrow.client_id not in mandates_by_client:
            mandates_by_client[mrow.client_id] = ClientMandate.model_validate(
                {
                    "client_id": mrow.client_id,
                    "mandate_version": mrow.mandate_version,
                    "effective_from_session": mrow.effective_from_session,
                    "segment": mrow.segment,
                    "risk_profile": mrow.risk_profile,
                    "primary_objective": mrow.primary_objective,
                    "investment_horizon_months": mrow.investment_horizon_months,
                    "target_weights": mrow.target_weights,
                    "drift_tolerance": mrow.drift_tolerance,
                    "max_equity_exposure": mrow.max_equity_exposure,
                    "max_credit_exposure": mrow.max_credit_exposure,
                    "max_issuer_exposure": mrow.max_issuer_exposure,
                    "max_sector_exposure": mrow.max_sector_exposure,
                    "min_liquidity_ratio": mrow.min_liquidity_ratio,
                    "max_credit_tier": mrow.max_credit_tier,
                    "max_duration": mrow.max_duration,
                    "max_drawdown_tolerance": mrow.max_drawdown_tolerance,
                    "max_stress_loss_tolerance": mrow.max_stress_loss_tolerance,
                    "risk_aversion_lambda": mrow.risk_aversion_lambda,
                    "rebalance_cadence_sessions": mrow.rebalance_cadence_sessions,
                    "restricted_instruments": mrow.restricted_instruments,
                    "restricted_classes": mrow.restricted_classes,
                    "restricted_sectors": mrow.restricted_sectors,
                }
            )

    max_session = int(
        db.scalar(
            select(func.max(PortfolioDailySnapshotRow.sim_session)).where(
                PortfolioDailySnapshotRow.simulation_run_id == run_id
            )
        )
        or 0
    )
    min_session = int(
        db.scalar(
            select(func.min(PortfolioDailySnapshotRow.sim_session)).where(
                PortfolioDailySnapshotRow.simulation_run_id == run_id
            )
        )
        or 1
    )

    mean_rf = db.scalar(
        select(func.avg(MarketSnapshotRow.policy_rate_pct)).where(
            MarketSnapshotRow.sim_session >= min_session,
            MarketSnapshotRow.sim_session <= max(1, max_session),
        )
    )
    rf_annual = float(mean_rf) if mean_rf is not None else 0.0625

    horizons: dict[str, HorizonEvaluationMetrics] = {
        "FULL": _evaluate_horizon_split(
            db,
            run_id=run_id,
            track_name=track_name,
            split_tag="FULL",
            start_session=min_session,
            end_session=max_session,
            clients=clients,
            mandates_by_client=mandates_by_client,
            rf_annual=rf_annual,
            max_nav_error=max_nav_err,
        )
    }
    if max_session >= 376:
        eval_rf = db.scalar(
            select(func.avg(MarketSnapshotRow.policy_rate_pct)).where(
                MarketSnapshotRow.sim_session >= 376,
                MarketSnapshotRow.sim_session <= min(500, max_session),
            )
        )
        horizons["EVAL_376_500"] = _evaluate_horizon_split(
            db,
            run_id=run_id,
            track_name=track_name,
            split_tag="EVAL_376_500",
            start_session=376,
            end_session=min(500, max_session),
            clients=clients,
            mandates_by_client=mandates_by_client,
            rf_annual=float(eval_rf) if eval_rf is not None else rf_annual,
            max_nav_error=max_nav_err,
        )

    report = EvaluationMetricsReport(
        run_id=run_id,
        event_bus_backend=backend,
        execution_duration_sec=duration_sec,
        horizons=horizons,
    )
    if persist and run_row is not None:
        persist_evaluation_reports(db, report)
    return report


def persist_evaluation_reports(db: Session, report: EvaluationMetricsReport) -> None:
    """Persist EvaluationReportRow rows idempotently per (run_id, track_name, split_tag)."""
    for split_tag, h_metrics in report.horizons.items():
        db.execute(
            delete(EvaluationReportRow).where(
                EvaluationReportRow.run_id == report.run_id,
                EvaluationReportRow.track_name == h_metrics.track_name,
                EvaluationReportRow.split_tag == split_tag,
            )
        )
        db.add(
            EvaluationReportRow(
                run_id=report.run_id,
                track_name=h_metrics.track_name,
                split_tag=split_tag,
                metrics_json=h_metrics.model_dump(mode="json"),
            )
        )
    db.flush()


__all__ = [
    "ClientMetricsSummary",
    "EvaluationMetricsReport",
    "HorizonEvaluationMetrics",
    "MPIEvaluationResult",
    "PCAPQualitySummary",
    "SafetyInvariantSummary",
    "SegmentMetricsSummary",
    "compute_run_evaluation_metrics",
    "evaluate_mpi_criteria",
    "persist_evaluation_reports",
]
