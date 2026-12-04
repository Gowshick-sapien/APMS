"""Constrained CVXPY DPP portfolio optimizer with feasibility-projection fallback (D2.3)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

import cvxpy as cp
import numpy as np
import numpy.typing as npt

from apms.financial.pricing import FEE_DIVISOR, SLIPPAGE_DIVISOR, compute_execution_quote
from apms.financial.risk import (
    TickMarketRiskSnapshot,
    compute_instrument_stress_coefficients,
)
from apms.financial.schemas import (
    OPERATING_CASH_INSTRUMENT_ID,
    AssetClass,
    ClientMandate,
    Instrument,
    InstrumentQuote,
    PortfolioState,
)
from apms.governance.policies import is_issuer_cap_applicable, is_sector_cap_applicable

_EPS = 1e-6
_CP: Any = cp
_ORDERED_ASSET_CLASSES: tuple[AssetClass, ...] = (
    "CASH",
    "MONEY_MARKET",
    "GOV_BOND",
    "CORP_BOND",
    "BOND_ETF",
    "EQUITY_ETF",
)


@dataclass(frozen=True)
class OptimizedOrderSpec:
    """Actionable rebalancing order produced from continuous target weights."""

    instrument_id: str
    action: Literal["BUY", "SELL"]
    quantity: float
    estimated_notional: float
    weight_before: float
    weight_after: float
    mandatory_compliance_trade: bool
    reason: str


@dataclass(frozen=True)
class OptimizationResult:
    """Complete optimization outcome including target weights, discrete orders, and solver telemetry."""

    client_id: str
    sim_session: int
    status: Literal["OPTIMAL_QP", "FEASIBILITY_FALLBACK", "NO_OP"]
    is_dpp: bool
    used_fallback: bool
    drawdown_defense_active: bool
    target_weights: dict[str, float]
    target_operating_cash_weight: float
    orders: list[OptimizedOrderSpec]
    suppressed_micro_trades: int
    expected_portfolio_return: float
    expected_portfolio_vol: float


@dataclass
class _CompiledTickDppProgram:
    """Pre-compiled zero-warning CVXPY DPP problem keyed by (tick, covariance, risk aversion)."""

    problem: cp.Problem
    w: cp.Variable
    z: cp.Variable
    mu_param: cp.Parameter
    w_curr_param: cp.Parameter
    w_target_param: cp.Parameter
    lb_param: cp.Parameter
    ub_param: cp.Parameter
    max_eq_param: cp.Parameter
    max_cred_param: cp.Parameter
    max_iss_param: cp.Parameter | None
    max_sec_param: cp.Parameter | None
    min_liq_param: cp.Parameter
    max_dur_param: cp.Parameter
    max_stress_param: cp.Parameter


def _is_eligible_to_buy(
    inst: Instrument,
    quote: InstrumentQuote | None,
    mandate: ClientMandate,
    *,
    drawdown_defense_active: bool,
) -> bool:
    if quote is not None and (quote.defaulted or not quote.is_tradable):
        return False
    if inst.defaulted or not inst.is_tradable:
        return False
    if drawdown_defense_active and inst.asset_class != "CASH":
        return False
    if inst.instrument_id in mandate.restricted_instruments:
        return False
    if inst.asset_class in mandate.restricted_classes:
        return False
    if inst.sector in mandate.restricted_sectors:
        return False
    if inst.maturity_months_remaining is not None:
        if inst.maturity_months_remaining > float(mandate.investment_horizon_months) + _EPS:
            return False

    tier = quote.credit_tier if quote is not None else inst.credit_tier
    if inst.asset_class != "EQUITY_ETF":
        if tier is None or tier > mandate.max_credit_tier:
            return False

    if mandate.risk_profile == "CONSERVATIVE":
        if inst.asset_class == "EQUITY_ETF" and inst.equity_beta > 1.05:
            return False
        if inst.asset_class != "EQUITY_ETF" and tier is not None and tier >= 5:
            return False
    return True


def _is_eligible_to_hold(
    inst: Instrument,
    quote: InstrumentQuote | None,
    mandate: ClientMandate,
) -> bool:
    if quote is not None and quote.defaulted:
        return False
    if inst.defaulted:
        return False
    if inst.instrument_id in mandate.restricted_instruments:
        return False
    if inst.asset_class in mandate.restricted_classes:
        return False
    if inst.sector in mandate.restricted_sectors:
        return False
    if inst.asset_class != "EQUITY_ETF":
        tier = quote.credit_tier if quote is not None else inst.credit_tier
        if tier is None or tier > mandate.max_credit_tier:
            return False
    return True


class OptimizationService:
    """CVXPY DPP portfolio optimizer with deterministic feasibility-projection fallback."""

    def __init__(
        self,
        *,
        turnover_cost_scale: float = 1.0,
        drift_penalty_gamma: float = 2.0,
        drawdown_warning_ratio: float = 0.85,
        min_rebalance_notional_pct: float = 0.01,
    ) -> None:
        self._turnover_cost_scale = turnover_cost_scale
        self._drift_penalty_gamma = drift_penalty_gamma
        self._drawdown_warning_ratio = drawdown_warning_ratio
        self._min_rebalance_notional_pct = min_rebalance_notional_pct
        self._dpp_cache: dict[tuple[int, tuple[str, ...], float], _CompiledTickDppProgram] = {}

    def clear_cache(self) -> None:
        """Clear cached compiled CVXPY DPP problem instances."""
        self._dpp_cache.clear()

    def optimize(
        self,
        mandate: ClientMandate,
        portfolio: PortfolioState,
        instruments: Sequence[Instrument],
        quotes: Mapping[str, InstrumentQuote],
        market_risk: TickMarketRiskSnapshot,
        *,
        drawdown_defense_active: bool | None = None,
        min_rebalance_notional_pct: float | None = None,
    ) -> OptimizationResult:
        """Solve mandate-constrained rebalancing QP or project infeasible holdings toward compliance."""
        min_notional_pct = (
            self._min_rebalance_notional_pct if min_rebalance_notional_pct is None else min_rebalance_notional_pct
        )
        inst_list = list(instruments)
        m = len(inst_list)
        if tuple(i.instrument_id for i in inst_list) != market_risk.instrument_ids:
            raise ValueError("Instrument ordering must match TickMarketRiskSnapshot.instrument_ids.")

        rolling_dd = max(0.0, 1.0 - (portfolio.nav / max(portfolio.peak_nav, portfolio.nav)))
        dd_defense = (
            rolling_dd >= self._drawdown_warning_ratio * mandate.max_drawdown_tolerance - _EPS
            if drawdown_defense_active is None
            else drawdown_defense_active
        )

        # Build current weights [w_0, ..., w_{M-1}, w_cash_op].
        n_vars = m + 1
        w_curr = np.zeros(n_vars, dtype=np.float64)
        for idx, inst in enumerate(inst_list):
            qty = portfolio.holdings.get(inst.instrument_id, 0.0)
            if qty > 0.0:
                price = quotes[inst.instrument_id].dirty_price
                w_curr[idx] = (qty * price) / portfolio.nav
        w_curr[m] = portfolio.cash_balance / portfolio.nav
        total_w = float(np.sum(w_curr))
        if total_w > 0.0:
            w_curr /= total_w

        liq_vec = np.ones(n_vars, dtype=np.float64)
        dur_vec = np.zeros(n_vars, dtype=np.float64)
        tc_vec = np.zeros(n_vars, dtype=np.float64)
        for idx, inst in enumerate(inst_list):
            q = quotes.get(inst.instrument_id)
            liq_vec[idx] = (
                1.0
                if inst.asset_class == "CASH"
                else (q.liquidity_factor if q is not None else inst.base_liquidity_haircut)
            )
            dur_vec[idx] = q.modified_duration if q is not None else inst.modified_duration
            eff_spread = q.effective_spread_bps if q is not None else inst.base_spread_bps
            tc_vec[idx] = (eff_spread / SLIPPAGE_DIVISOR) + (inst.transaction_fee_bps / FEE_DIVISOR)

        sr_inst, ss_inst = compute_instrument_stress_coefficients(inst_list, quotes)
        stress_rate_vec = np.concatenate([sr_inst, np.zeros(1, dtype=np.float64)])
        stress_spread_vec = np.concatenate([ss_inst, np.zeros(1, dtype=np.float64)])

        # Compute pre-trade duration and liquidity for drawdown-defense directional guard.
        pre_dur = float(dur_vec @ w_curr)
        pre_liq = float(liq_vec @ w_curr)

        lb = np.zeros(n_vars, dtype=np.float64)
        ub = np.ones(n_vars, dtype=np.float64)
        can_hold = np.ones(m, dtype=bool)
        for idx, inst in enumerate(inst_list):
            q = quotes.get(inst.instrument_id)
            tradable = inst.is_tradable and (q is None or (q.is_tradable and not q.defaulted))
            if not tradable:
                # Suspended/non-tradable held positions cannot be bought or sold; pin weight cleanly.
                lb[idx] = w_curr[idx]
                ub[idx] = w_curr[idx]
                can_hold[idx] = False
                continue

            can_hold[idx] = _is_eligible_to_hold(inst, q, mandate)
            can_buy = _is_eligible_to_buy(inst, q, mandate, drawdown_defense_active=dd_defense)
            if not can_buy:
                ub[idx] = w_curr[idx]
            if not can_hold[idx]:
                # Eligible-to-sell-down only; primary QP targets 0.0 when feasible.
                ub[idx] = min(ub[idx], w_curr[idx])

        lam = round(mandate.risk_aversion_lambda, 6)
        prog = self._get_or_compile_dpp(
            sim_session=market_risk.sim_session,
            inst_list=inst_list,
            market_risk=market_risk,
            lam=lam,
            liq_vec=liq_vec,
            dur_vec=dur_vec,
            tc_vec=tc_vec,
            stress_rate_vec=stress_rate_vec,
            stress_spread_vec=stress_spread_vec,
        )

        # Populate client parameters in the compiled DPP program.
        mu_ext = np.concatenate([market_risk.expected_returns_ann, np.array([0.0], dtype=np.float64)])
        if dd_defense:
            # In DRAWDOWN_DEFENSE, eliminate return-chasing incentive on risky assets and drive into cash.
            mu_scaled = np.zeros(n_vars, dtype=np.float64)
        else:
            mu_scaled = mu_ext / lam

        prog.mu_param.value = mu_scaled
        prog.w_curr_param.value = w_curr
        prog.w_target_param.value = np.array(
            [mandate.target_weights.get(cls, 0.0) for cls in _ORDERED_ASSET_CLASSES],
            dtype=np.float64,
        )
        # In primary clean solve, force banned holdings down to 0 unless suspended.
        clean_ub = ub.copy()
        for idx in range(m):
            if lb[idx] == 0.0 and not can_hold[idx]:
                clean_ub[idx] = 0.0
        prog.lb_param.value = lb
        prog.ub_param.value = np.maximum(lb, clean_ub)
        prog.max_eq_param.value = mandate.max_equity_exposure
        prog.max_cred_param.value = mandate.max_credit_exposure
        if prog.max_iss_param is not None:
            prog.max_iss_param.value = mandate.max_issuer_exposure
        if prog.max_sec_param is not None:
            prog.max_sec_param.value = mandate.max_sector_exposure
        prog.min_liq_param.value = (
            max(mandate.min_liquidity_ratio, pre_liq) if dd_defense else mandate.min_liquidity_ratio
        )
        prog.max_dur_param.value = min(mandate.max_duration, pre_dur) if dd_defense else mandate.max_duration
        prog.max_stress_param.value = mandate.max_stress_loss_tolerance

        solved_clean = self._solve_problem(prog.problem)
        used_fallback = False
        if solved_clean and prog.w.value is not None:
            w_opt = np.clip(np.asarray(prog.w.value, dtype=np.float64), 0.0, 1.0)
            w_opt /= np.sum(w_opt)
            status: Literal["OPTIMAL_QP", "FEASIBILITY_FALLBACK", "NO_OP"] = "OPTIMAL_QP"
        else:
            used_fallback = True
            w_opt = self._solve_feasibility_projection(
                inst_list=inst_list,
                mandate=mandate,
                w_curr=w_curr,
                lb=lb,
                ub=ub,
                can_hold=can_hold,
                liq_vec=liq_vec,
                dur_vec=dur_vec,
                tc_vec=tc_vec,
                stress_rate_vec=stress_rate_vec,
                stress_spread_vec=stress_spread_vec,
                pre_dur=pre_dur,
                pre_liq=pre_liq,
                dd_defense=dd_defense,
            )
            status = "FEASIBILITY_FALLBACK"

        orders, suppressed = self._weights_to_orders(
            inst_list=inst_list,
            portfolio=portfolio,
            quotes=quotes,
            w_curr=w_curr,
            w_opt=w_opt,
            can_hold=can_hold,
            min_notional_pct=min_notional_pct,
        )
        if not orders and not used_fallback:
            status = "NO_OP"

        w_assets = w_opt[:m]
        exp_ret = float(market_risk.expected_returns_ann @ w_assets)
        exp_var = float(w_assets @ market_risk.covariance_ann @ w_assets)
        exp_vol = math.sqrt(max(0.0, exp_var))

        return OptimizationResult(
            client_id=portfolio.client_id,
            sim_session=portfolio.sim_session,
            status=status,
            is_dpp=bool(prog.problem.is_dpp()),
            used_fallback=used_fallback,
            drawdown_defense_active=dd_defense,
            target_weights={inst.instrument_id: float(w_opt[i]) for i, inst in enumerate(inst_list) if w_opt[i] > 1e-8},
            target_operating_cash_weight=float(w_opt[m]),
            orders=orders,
            suppressed_micro_trades=suppressed,
            expected_portfolio_return=exp_ret,
            expected_portfolio_vol=exp_vol,
        )

    def _get_or_compile_dpp(
        self,
        *,
        sim_session: int,
        inst_list: Sequence[Instrument],
        market_risk: TickMarketRiskSnapshot,
        lam: float,
        liq_vec: npt.NDArray[np.float64],
        dur_vec: npt.NDArray[np.float64],
        tc_vec: npt.NDArray[np.float64],
        stress_rate_vec: npt.NDArray[np.float64],
        stress_spread_vec: npt.NDArray[np.float64],
    ) -> _CompiledTickDppProgram:
        key = (sim_session, market_risk.instrument_ids, lam)
        if key in self._dpp_cache:
            return self._dpp_cache[key]

        m = len(inst_list)
        n_vars = m + 1
        w = cp.Variable(n_vars, nonneg=True)
        z = cp.Variable(n_vars, nonneg=True)

        mu_param = cp.Parameter(n_vars)
        w_curr_param = cp.Parameter(n_vars, nonneg=True)
        w_target_param = cp.Parameter(len(_ORDERED_ASSET_CLASSES), nonneg=True)
        lb_param = cp.Parameter(n_vars, nonneg=True)
        ub_param = cp.Parameter(n_vars, nonneg=True)
        max_eq_param = cp.Parameter(nonneg=True)
        max_cred_param = cp.Parameter(nonneg=True)
        min_liq_param = cp.Parameter(nonneg=True)
        max_dur_param = cp.Parameter(nonneg=True)
        max_stress_param = cp.Parameter(nonneg=True)

        # Embed SPD covariance over (M + 1) variables with tiny cash variance 1e-8 for strict convexity.
        cov_ext = np.zeros((n_vars, n_vars), dtype=np.float64)
        if m > 0:
            cov_ext[:m, :m] = market_risk.covariance_ann
        cov_ext[m, m] = 1e-8
        cov_wrapped = _CP.psd_wrap(cov_ext)

        # Asset-class aggregation matrix A_class (6 x (M + 1)).
        class_idx = {cls_name: idx for idx, cls_name in enumerate(_ORDERED_ASSET_CLASSES)}
        a_class = np.zeros((len(_ORDERED_ASSET_CLASSES), n_vars), dtype=np.float64)
        for i, inst in enumerate(inst_list):
            a_class[class_idx[inst.asset_class], i] = 1.0
        a_class[class_idx["CASH"], m] = 1.0

        tc_scaled = (self._turnover_cost_scale / lam) * tc_vec
        gamma_scaled = self._drift_penalty_gamma / lam

        w_expr: Any = w
        z_expr: Any = z
        objective = cp.Maximize(
            mu_param @ w_expr
            - 0.5 * _CP.quad_form(w_expr, cov_wrapped)
            - tc_scaled @ z_expr
            - gamma_scaled * _CP.sum_squares(a_class @ w_expr - w_target_param)
        )

        eq_mask = np.array(
            [1.0 if inst.asset_class == "EQUITY_ETF" else 0.0 for inst in inst_list] + [0.0], dtype=np.float64
        )
        cred_mask = np.array(
            [1.0 if inst.asset_class == "CORP_BOND" else 0.0 for inst in inst_list] + [0.0], dtype=np.float64
        )

        constraints: list[Any] = [
            _CP.sum(w_expr) == 1.0,
            w_expr >= lb_param,
            w_expr <= ub_param,
            z_expr >= w_expr - w_curr_param,
            z_expr >= w_curr_param - w_expr,
            eq_mask @ w_expr <= max_eq_param,
            cred_mask @ w_expr <= max_cred_param,
            liq_vec @ w_expr >= min_liq_param,
            dur_vec @ w_expr <= max_dur_param,
            stress_rate_vec @ w_expr <= max_stress_param,
            stress_spread_vec @ w_expr <= max_stress_param,
        ]

        capped_issuers = sorted({i.issuer_id for i in inst_list if is_issuer_cap_applicable(i)})
        max_iss_param: cp.Parameter | None = None
        if capped_issuers:
            max_iss_param = cp.Parameter(nonneg=True)
            c_iss = np.zeros((len(capped_issuers), n_vars), dtype=np.float64)
            iss_map = {iss: r for r, iss in enumerate(capped_issuers)}
            for col, inst in enumerate(inst_list):
                if is_issuer_cap_applicable(inst):
                    c_iss[iss_map[inst.issuer_id], col] = 1.0
            constraints.append(c_iss @ w_expr <= max_iss_param)

        capped_sectors = sorted({i.sector for i in inst_list if is_sector_cap_applicable(i)})
        max_sec_param: cp.Parameter | None = None
        if capped_sectors:
            max_sec_param = cp.Parameter(nonneg=True)
            c_sec = np.zeros((len(capped_sectors), n_vars), dtype=np.float64)
            sec_map = {sec: r for r, sec in enumerate(capped_sectors)}
            for col, inst in enumerate(inst_list):
                if is_sector_cap_applicable(inst):
                    c_sec[sec_map[inst.sector], col] = 1.0
            constraints.append(c_sec @ w_expr <= max_sec_param)

        problem = cp.Problem(objective, constraints)
        if not problem.is_dpp():
            raise RuntimeError("Compiled CVXPY portfolio optimization problem failed DPP verification.")

        compiled = _CompiledTickDppProgram(
            problem=problem,
            w=w,
            z=z,
            mu_param=mu_param,
            w_curr_param=w_curr_param,
            w_target_param=w_target_param,
            lb_param=lb_param,
            ub_param=ub_param,
            max_eq_param=max_eq_param,
            max_cred_param=max_cred_param,
            max_iss_param=max_iss_param,
            max_sec_param=max_sec_param,
            min_liq_param=min_liq_param,
            max_dur_param=max_dur_param,
            max_stress_param=max_stress_param,
        )
        self._dpp_cache[key] = compiled
        return compiled

    @staticmethod
    def _solve_problem(problem: cp.Problem) -> bool:
        prob_any = cast(Any, problem)
        for solver in (cp.CLARABEL, cp.OSQP, cp.SCS):
            try:
                prob_any.solve(solver=solver)
            except cp.SolverError:
                continue
            if problem.status in {cp.OPTIMAL, cp.OPTIMAL_INACCURATE}:
                return True
        return False

    def _solve_feasibility_projection(
        self,
        *,
        inst_list: Sequence[Instrument],
        mandate: ClientMandate,
        w_curr: npt.NDArray[np.float64],
        lb: npt.NDArray[np.float64],
        ub: npt.NDArray[np.float64],
        can_hold: npt.NDArray[np.bool_],
        liq_vec: npt.NDArray[np.float64],
        dur_vec: npt.NDArray[np.float64],
        tc_vec: npt.NDArray[np.float64],
        stress_rate_vec: npt.NDArray[np.float64],
        stress_spread_vec: npt.NDArray[np.float64],
        pre_dur: float,
        pre_liq: float,
        dd_defense: bool,
    ) -> npt.NDArray[np.float64]:
        """Minimize mandate constraint slack plus L1 transaction cost to project toward compliance."""
        m = len(inst_list)
        n_vars = m + 1
        w = cp.Variable(n_vars, nonneg=True)
        w_expr: Any = w

        s_eq = cp.Variable(nonneg=True)
        s_cred = cp.Variable(nonneg=True)
        s_liq = cp.Variable(nonneg=True)
        s_dur = cp.Variable(nonneg=True)
        s_sr = cp.Variable(nonneg=True)
        s_ss = cp.Variable(nonneg=True)

        eq_mask = np.array([1.0 if i.asset_class == "EQUITY_ETF" else 0.0 for i in inst_list] + [0.0], dtype=np.float64)
        cred_mask = np.array(
            [1.0 if i.asset_class == "CORP_BOND" else 0.0 for i in inst_list] + [0.0], dtype=np.float64
        )

        constraints: list[Any] = [
            _CP.sum(w_expr) == 1.0,
            w_expr >= lb,
            w_expr <= ub,
            eq_mask @ w_expr <= mandate.max_equity_exposure + s_eq,
            cred_mask @ w_expr <= mandate.max_credit_exposure + s_cred,
            liq_vec @ w_expr + s_liq
            >= (max(mandate.min_liquidity_ratio, pre_liq) if dd_defense else mandate.min_liquidity_ratio),
            dur_vec @ w_expr <= (min(mandate.max_duration, pre_dur) if dd_defense else mandate.max_duration) + s_dur,
            stress_rate_vec @ w_expr <= mandate.max_stress_loss_tolerance + s_sr,
            stress_spread_vec @ w_expr <= mandate.max_stress_loss_tolerance + s_ss,
        ]
        slack_terms: list[Any] = [s_eq, s_cred, s_liq, s_dur, s_sr, s_ss]

        capped_issuers = sorted({i.issuer_id for i in inst_list if is_issuer_cap_applicable(i)})
        if capped_issuers:
            s_iss = cp.Variable(len(capped_issuers), nonneg=True)
            c_iss = np.zeros((len(capped_issuers), n_vars), dtype=np.float64)
            iss_map = {iss: r for r, iss in enumerate(capped_issuers)}
            for col, inst in enumerate(inst_list):
                if is_issuer_cap_applicable(inst):
                    c_iss[iss_map[inst.issuer_id], col] = 1.0
            constraints.append(c_iss @ w_expr <= mandate.max_issuer_exposure + s_iss)
            slack_terms.append(_CP.sum(s_iss))

        capped_sectors = sorted({i.sector for i in inst_list if is_sector_cap_applicable(i)})
        if capped_sectors:
            s_sec = cp.Variable(len(capped_sectors), nonneg=True)
            c_sec = np.zeros((len(capped_sectors), n_vars), dtype=np.float64)
            sec_map = {sec: r for r, sec in enumerate(capped_sectors)}
            for col, inst in enumerate(inst_list):
                if is_sector_cap_applicable(inst):
                    c_sec[sec_map[inst.sector], col] = 1.0
            constraints.append(c_sec @ w_expr <= mandate.max_sector_exposure + s_sec)
            slack_terms.append(_CP.sum(s_sec))

        # Penalize holding downgraded/restricted positions that are tradable.
        ineligible_penalty = np.zeros(n_vars, dtype=np.float64)
        for i in range(m):
            if not can_hold[i] and ub[i] > lb[i]:
                ineligible_penalty[i] = 100.0

        cost_weights = np.maximum(tc_vec, 1e-4)
        objective = cp.Minimize(
            1000.0 * sum(slack_terms) + ineligible_penalty @ w_expr + cost_weights @ _CP.abs(w_expr - w_curr)
        )
        proj_prob = cp.Problem(objective, constraints)
        if self._solve_problem(proj_prob) and w.value is not None:
            projected = np.clip(np.asarray(w.value, dtype=np.float64), 0.0, 1.0)
            projected /= np.sum(projected)
            return projected

        return w_curr.copy()

    @staticmethod
    def _weights_to_orders(
        *,
        inst_list: Sequence[Instrument],
        portfolio: PortfolioState,
        quotes: Mapping[str, InstrumentQuote],
        w_curr: npt.NDArray[np.float64],
        w_opt: npt.NDArray[np.float64],
        can_hold: npt.NDArray[np.bool_],
        min_notional_pct: float,
    ) -> tuple[list[OptimizedOrderSpec], int]:
        """Convert continuous target weights to lot-aligned SELL-then-BUY orders respecting cash."""
        nav = portfolio.nav
        min_notional = min_notional_pct * nav
        suppressed = 0
        available_cash = portfolio.cash_balance
        sells: list[OptimizedOrderSpec] = []
        buys: list[OptimizedOrderSpec] = []

        # Pass 1: Process SELL deltas first to free cash accurately.
        for idx, inst in enumerate(inst_list):
            if inst.instrument_id == OPERATING_CASH_INSTRUMENT_ID:
                continue
            delta_w = float(w_opt[idx] - w_curr[idx])
            if delta_w >= -1e-7:
                continue
            q = quotes.get(inst.instrument_id)
            if q is None or q.dirty_price <= 0.0 or not q.is_tradable or q.defaulted:
                continue

            held_qty = portfolio.holdings.get(inst.instrument_id, 0.0)
            if held_qty <= 0.0:
                continue
            mandatory_exit = not can_hold[idx]
            raw_notional = abs(delta_w) * nav
            if not mandatory_exit and raw_notional < min_notional:
                suppressed += 1
                continue

            lot = inst.min_lot_size
            if w_opt[idx] <= 1e-6 or raw_notional >= 0.98 * held_qty * q.dirty_price:
                qty = math.floor((held_qty + 1e-9) / lot) * lot
            else:
                raw_qty = raw_notional / q.dirty_price
                qty = math.floor(raw_qty / lot) * lot
                qty = min(qty, math.floor((held_qty + 1e-9) / lot) * lot)

            if qty <= 0.0:
                continue

            q_brk = compute_execution_quote(
                "SELL", qty, q.dirty_price, q.effective_spread_bps, inst.transaction_fee_bps
            )
            available_cash += -q_brk.cash_delta
            w_after = max(0.0, ((held_qty - qty) * q.dirty_price) / nav)
            sells.append(
                OptimizedOrderSpec(
                    instrument_id=inst.instrument_id,
                    action="SELL",
                    quantity=qty,
                    estimated_notional=qty * q.dirty_price,
                    weight_before=float(w_curr[idx]),
                    weight_after=w_after,
                    mandatory_compliance_trade=mandatory_exit,
                    reason="Mandate compliance de-risking liquidation"
                    if mandatory_exit
                    else "Portfolio rebalance trim",
                )
            )

        # Pass 2: Process BUY deltas bounded by post-sell available cash.
        for idx, inst in enumerate(inst_list):
            if inst.instrument_id == OPERATING_CASH_INSTRUMENT_ID:
                continue
            delta_w = float(w_opt[idx] - w_curr[idx])
            if delta_w <= 1e-7:
                continue
            q = quotes.get(inst.instrument_id)
            if q is None or q.dirty_price <= 0.0 or not q.is_tradable or q.defaulted:
                continue

            raw_notional = delta_w * nav
            if raw_notional < min_notional:
                suppressed += 1
                continue

            lot = inst.min_lot_size
            unit_cost = (
                q.dirty_price
                * (1.0 + q.effective_spread_bps / SLIPPAGE_DIVISOR)
                * (1.0 + inst.transaction_fee_bps / FEE_DIVISOR)
            )
            budget = min(raw_notional, available_cash)
            qty = math.floor(budget / (unit_cost * lot)) * lot
            if qty <= 0.0:
                continue

            q_brk = compute_execution_quote("BUY", qty, q.dirty_price, q.effective_spread_bps, inst.transaction_fee_bps)
            if available_cash + q_brk.cash_delta < -1e-6:
                continue
            available_cash += q_brk.cash_delta
            held_qty = portfolio.holdings.get(inst.instrument_id, 0.0)
            w_after = ((held_qty + qty) * q.dirty_price) / nav
            buys.append(
                OptimizedOrderSpec(
                    instrument_id=inst.instrument_id,
                    action="BUY",
                    quantity=qty,
                    estimated_notional=qty * q.dirty_price,
                    weight_before=float(w_curr[idx]),
                    weight_after=w_after,
                    mandatory_compliance_trade=False,
                    reason="Constrained mean-variance rebalance buy",
                )
            )

        return [*sells, *buys], suppressed


__all__ = [
    "OptimizationResult",
    "OptimizationService",
    "OptimizedOrderSpec",
]
