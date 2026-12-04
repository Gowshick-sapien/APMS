"""Constrained CVXPY DPP portfolio optimizer with feasibility-projection fallback (D2.3)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, cast

import clarabel  # type: ignore[import-untyped]
import cvxpy as cp
import numpy as np
import numpy.typing as npt
from scipy import sparse  # type: ignore[import-untyped]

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
class _FastTickClarabelTemplate:
    """Pre-built sparse Clarabel matrix template shared across all clients in tick t."""

    n_vars: int
    a_class: npt.NDArray[np.float64]
    p_cov_upper: Any
    p_reg_base_upper: Any
    a_csc: Any
    cones: list[Any]
    has_iss: bool
    has_sec: bool
    n_iss: int
    n_sec: int
    is_dpp: bool
    p_csc_by_lam: dict[float, Any] = field(default_factory=dict)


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
        turnover_cost_scale: float = 35.0,
        drift_penalty_gamma: float = 25.0,
        drawdown_warning_ratio: float = 0.85,
        min_rebalance_notional_pct: float = 0.01,
    ) -> None:
        self._turnover_cost_scale = turnover_cost_scale
        self._drift_penalty_gamma = drift_penalty_gamma
        self._drawdown_warning_ratio = drawdown_warning_ratio
        self._min_rebalance_notional_pct = min_rebalance_notional_pct
        self._dpp_cache: dict[tuple[int, tuple[str, ...], float], _CompiledTickDppProgram] = {}
        self._fast_cache: dict[tuple[int, tuple[str, ...]], _FastTickClarabelTemplate] = {}
        self._dpp_verified_shapes: set[tuple[str, ...]] = set()
        self._clarabel_settings = clarabel.DefaultSettings()
        self._clarabel_settings.verbose = False

    def clear_cache(self) -> None:
        """Clear cached compiled CVXPY DPP problem instances."""
        self._dpp_cache.clear()
        self._fast_cache.clear()
        self._dpp_verified_shapes.clear()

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
        # In primary clean solve, force banned holdings down to 0 unless suspended.
        clean_ub = ub.copy()
        for idx in range(m):
            if lb[idx] == 0.0 and not can_hold[idx]:
                clean_ub[idx] = 0.0
        clean_ub = np.maximum(lb, clean_ub)

        mu_ext = np.concatenate([market_risk.expected_returns_ann, np.array([0.0], dtype=np.float64)])
        liq_caution = np.maximum(0.0, 0.72 - liq_vec) * 0.04
        mu_adj = mu_ext - liq_caution
        mu_scaled = np.zeros(n_vars, dtype=np.float64) if dd_defense else (mu_adj / lam)
        w_target_arr = np.array(
            [mandate.target_weights.get(cls, 0.0) for cls in _ORDERED_ASSET_CLASSES],
            dtype=np.float64,
        )
        min_liq_val = max(mandate.min_liquidity_ratio, pre_liq) if dd_defense else mandate.min_liquidity_ratio
        max_dur_val = min(mandate.max_duration, pre_dur) if dd_defense else mandate.max_duration

        tpl = self._get_or_build_fast_template(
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
        eff_max_iss = 0.88 * mandate.max_issuer_exposure if mandate.max_issuer_exposure > 0.0 else 0.0
        solved_w, solved_clean = self._solve_fast_clarabel(
            tpl=tpl,
            lam=lam,
            mu_scaled=mu_scaled,
            tc_vec=tc_vec,
            w_curr=w_curr,
            w_target=w_target_arr,
            lb=lb,
            ub=clean_ub,
            max_eq=mandate.max_equity_exposure,
            max_cred=mandate.max_credit_exposure,
            min_liq=min_liq_val,
            max_dur=max_dur_val,
            max_stress=mandate.max_stress_loss_tolerance,
            max_iss=eff_max_iss,
            max_sec=mandate.max_sector_exposure,
        )
        if not solved_clean and eff_max_iss < mandate.max_issuer_exposure:
            solved_w, solved_clean = self._solve_fast_clarabel(
                tpl=tpl,
                lam=lam,
                mu_scaled=mu_scaled,
                tc_vec=tc_vec,
                w_curr=w_curr,
                w_target=w_target_arr,
                lb=lb,
                ub=clean_ub,
                max_eq=mandate.max_equity_exposure,
                max_cred=mandate.max_credit_exposure,
                min_liq=min_liq_val,
                max_dur=max_dur_val,
                max_stress=mandate.max_stress_loss_tolerance,
                max_iss=mandate.max_issuer_exposure,
                max_sec=mandate.max_sector_exposure,
            )
        is_dpp_flag = tpl.is_dpp
        used_fallback = False
        if solved_clean and solved_w is not None:
            w_opt = np.clip(solved_w, 0.0, 1.0)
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

        over_cap_iids: set[str] = set()
        nav_cur = max(portfolio.nav, 1e-9)
        cls_w: dict[str, float] = {}
        iss_w_cur: dict[str, float] = {}
        sec_w_cur: dict[str, float] = {}
        for idx, inst in enumerate(inst_list):
            wi = float(w_curr[idx])
            cls_w[inst.asset_class] = cls_w.get(inst.asset_class, 0.0) + wi
            if is_issuer_cap_applicable(inst):
                iss_w_cur[inst.issuer_id] = iss_w_cur.get(inst.issuer_id, 0.0) + wi
            if is_sector_cap_applicable(inst):
                sec_w_cur[inst.sector] = sec_w_cur.get(inst.sector, 0.0) + wi
        _ = nav_cur
        for inst in inst_list:
            if inst.asset_class == "EQUITY_ETF" and cls_w.get("EQUITY_ETF", 0.0) > mandate.max_equity_exposure + 1e-7:
                over_cap_iids.add(inst.instrument_id)
            elif inst.asset_class == "CORP_BOND" and cls_w.get("CORP_BOND", 0.0) > mandate.max_credit_exposure + 1e-7:
                over_cap_iids.add(inst.instrument_id)
            elif (
                is_issuer_cap_applicable(inst)
                and iss_w_cur.get(inst.issuer_id, 0.0) > mandate.max_issuer_exposure + 1e-7
            ):
                over_cap_iids.add(inst.instrument_id)
            elif (
                is_sector_cap_applicable(inst) and sec_w_cur.get(inst.sector, 0.0) > mandate.max_sector_exposure + 1e-7
            ):
                over_cap_iids.add(inst.instrument_id)

        orders, suppressed = self._weights_to_orders(
            inst_list=inst_list,
            portfolio=portfolio,
            quotes=quotes,
            w_curr=w_curr,
            w_opt=w_opt,
            can_hold=can_hold,
            min_notional_pct=min_notional_pct,
            over_cap_iids=over_cap_iids,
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
            is_dpp=is_dpp_flag,
            used_fallback=used_fallback,
            drawdown_defense_active=dd_defense,
            target_weights={inst.instrument_id: float(w_opt[i]) for i, inst in enumerate(inst_list) if w_opt[i] > 1e-8},
            target_operating_cash_weight=float(w_opt[m]),
            orders=orders,
            suppressed_micro_trades=suppressed,
            expected_portfolio_return=exp_ret,
            expected_portfolio_vol=exp_vol,
        )

    def _get_or_build_fast_template(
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
    ) -> _FastTickClarabelTemplate:
        key = (sim_session, market_risk.instrument_ids)
        if key in self._fast_cache:
            return self._fast_cache[key]

        if market_risk.instrument_ids not in self._dpp_verified_shapes:
            # Compile & validate CVXPY DPP compliance once per instrument-universe shape.
            _ = self._get_or_compile_dpp(
                sim_session=sim_session,
                inst_list=inst_list,
                market_risk=market_risk,
                lam=lam,
                liq_vec=liq_vec,
                dur_vec=dur_vec,
                tc_vec=tc_vec,
                stress_rate_vec=stress_rate_vec,
                stress_spread_vec=stress_spread_vec,
            )
            self._dpp_verified_shapes.add(market_risk.instrument_ids)

        m = len(inst_list)
        n_vars = m + 1
        cov_ext = np.zeros((n_vars, n_vars), dtype=np.float64)
        if m > 0:
            cov_ext[:m, :m] = market_risk.covariance_ann
        cov_ext[m, m] = 1e-8

        class_idx = {cls_name: idx for idx, cls_name in enumerate(_ORDERED_ASSET_CLASSES)}
        a_class = np.zeros((len(_ORDERED_ASSET_CLASSES), n_vars), dtype=np.float64)
        for i, inst in enumerate(inst_list):
            a_class[class_idx[inst.asset_class], i] = 1.0
        a_class[class_idx["CASH"], m] = 1.0

        p_reg = 2.0 * self._drift_penalty_gamma * (a_class.T @ a_class) + 2.0 * 0.05 * np.eye(n_vars, dtype=np.float64)

        eq_mask = np.array(
            [1.0 if inst.asset_class == "EQUITY_ETF" else 0.0 for inst in inst_list] + [0.0], dtype=np.float64
        )
        cred_mask = np.array(
            [1.0 if inst.asset_class == "CORP_BOND" else 0.0 for inst in inst_list] + [0.0], dtype=np.float64
        )

        g_rows: list[npt.NDArray[np.float64]] = []
        eye_n = np.eye(n_vars, dtype=np.float64)
        zeros_nn = np.zeros((n_vars, n_vars), dtype=np.float64)
        g_rows.append(np.hstack([-eye_n, zeros_nn]))
        g_rows.append(np.hstack([eye_n, zeros_nn]))
        g_rows.append(np.hstack([zeros_nn, -eye_n]))
        g_rows.append(np.hstack([eye_n, -eye_n]))
        g_rows.append(np.hstack([-eye_n, -eye_n]))

        zero_n = np.zeros(n_vars, dtype=np.float64)
        scalar_ineqs = np.vstack(
            [
                np.concatenate([eq_mask, zero_n]),
                np.concatenate([cred_mask, zero_n]),
                np.concatenate([-liq_vec, zero_n]),
                np.concatenate([dur_vec, zero_n]),
                np.concatenate([stress_rate_vec, zero_n]),
                np.concatenate([stress_spread_vec, zero_n]),
            ]
        )
        g_rows.append(scalar_ineqs)

        capped_issuers = sorted({i.issuer_id for i in inst_list if is_issuer_cap_applicable(i)})
        n_iss = len(capped_issuers)
        if capped_issuers:
            c_iss = np.zeros((n_iss, n_vars), dtype=np.float64)
            iss_map = {iss: r for r, iss in enumerate(capped_issuers)}
            for col, inst in enumerate(inst_list):
                if is_issuer_cap_applicable(inst):
                    c_iss[iss_map[inst.issuer_id], col] = 1.0
            p_reg = p_reg + 2.0 * 1.5 * (c_iss.T @ c_iss)
            g_rows.append(np.hstack([c_iss, np.zeros((n_iss, n_vars), dtype=np.float64)]))

        capped_sectors = sorted({i.sector for i in inst_list if is_sector_cap_applicable(i)})
        n_sec = len(capped_sectors)
        if capped_sectors:
            c_sec = np.zeros((n_sec, n_vars), dtype=np.float64)
            sec_map = {sec: r for r, sec in enumerate(capped_sectors)}
            for col, inst in enumerate(inst_list):
                if is_sector_cap_applicable(inst):
                    c_sec[sec_map[inst.sector], col] = 1.0
            g_rows.append(np.hstack([c_sec, np.zeros((n_sec, n_vars), dtype=np.float64)]))

        eq_row = np.concatenate([np.ones(n_vars, dtype=np.float64), zero_n]).reshape(1, -1)
        g_mat = np.vstack(g_rows)
        a_full = np.vstack([eq_row, g_mat])

        p_cov_full = np.zeros((2 * n_vars, 2 * n_vars), dtype=np.float64)
        p_cov_full[:n_vars, :n_vars] = cov_ext
        p_reg_full = np.zeros((2 * n_vars, 2 * n_vars), dtype=np.float64)
        p_reg_full[:n_vars, :n_vars] = p_reg

        tpl = _FastTickClarabelTemplate(
            n_vars=n_vars,
            a_class=a_class,
            p_cov_upper=sparse.triu(sparse.csc_matrix(p_cov_full), format="csc"),
            p_reg_base_upper=sparse.triu(sparse.csc_matrix(p_reg_full), format="csc"),
            a_csc=sparse.csc_matrix(a_full),
            cones=[clarabel.ZeroConeT(1), clarabel.NonnegativeConeT(g_mat.shape[0])],
            has_iss=bool(capped_issuers),
            has_sec=bool(capped_sectors),
            n_iss=n_iss,
            n_sec=n_sec,
            is_dpp=True,
        )
        self._fast_cache[key] = tpl
        return tpl

    def _solve_fast_clarabel(
        self,
        *,
        tpl: _FastTickClarabelTemplate,
        lam: float,
        mu_scaled: npt.NDArray[np.float64],
        tc_vec: npt.NDArray[np.float64],
        w_curr: npt.NDArray[np.float64],
        w_target: npt.NDArray[np.float64],
        lb: npt.NDArray[np.float64],
        ub: npt.NDArray[np.float64],
        max_eq: float,
        max_cred: float,
        min_liq: float,
        max_dur: float,
        max_stress: float,
        max_iss: float,
        max_sec: float,
    ) -> tuple[npt.NDArray[np.float64] | None, bool]:
        n = tpl.n_vars
        inv_lam = 1.0 / lam
        p_csc = tpl.p_csc_by_lam.get(lam)
        if p_csc is None:
            p_csc = (tpl.p_cov_upper + inv_lam * tpl.p_reg_base_upper).tocsc()
            tpl.p_csc_by_lam[lam] = p_csc
        q_w = -mu_scaled - (2.0 * self._drift_penalty_gamma * inv_lam) * (tpl.a_class.T @ w_target)
        q_z = (self._turnover_cost_scale * inv_lam) * tc_vec
        q = np.concatenate([q_w, q_z])

        b_parts: list[npt.NDArray[np.float64]] = [
            np.array([1.0], dtype=np.float64),
            -lb,
            ub,
            np.zeros(n, dtype=np.float64),
            w_curr,
            -w_curr,
            np.array([max_eq, max_cred, -min_liq, max_dur, max_stress, max_stress], dtype=np.float64),
        ]
        if tpl.n_iss > 0:
            b_parts.append(np.full(tpl.n_iss, max_iss, dtype=np.float64))
        if tpl.n_sec > 0:
            b_parts.append(np.full(tpl.n_sec, max_sec, dtype=np.float64))
        b = np.concatenate(b_parts)

        solver = clarabel.DefaultSolver(p_csc, q, tpl.a_csc, b, tpl.cones, self._clarabel_settings)
        sol = solver.solve()
        if sol.status in {clarabel.SolverStatus.Solved, clarabel.SolverStatus.AlmostSolved} and sol.x is not None:
            return np.asarray(sol.x[:n], dtype=np.float64), True
        return None, False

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
        div_reg = 0.05 / lam
        obj_expr: Any = (
            mu_param @ w_expr
            - 0.5 * _CP.quad_form(w_expr, cov_wrapped)
            - tc_scaled @ z_expr
            - gamma_scaled * _CP.sum_squares(a_class @ w_expr - w_target_param)
            - div_reg * _CP.sum_squares(w_expr)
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
            obj_expr = obj_expr - (1.5 / lam) * _CP.sum_squares(c_iss @ w_expr)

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

        objective = cp.Maximize(obj_expr)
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
        over_cap_iids: set[str] | None = None,
    ) -> tuple[list[OptimizedOrderSpec], int]:
        """Convert continuous target weights to lot-aligned SELL-then-BUY orders respecting cash."""
        nav = portfolio.nav
        min_notional = min_notional_pct * nav
        suppressed = 0
        available_cash = portfolio.cash_balance
        sells: list[OptimizedOrderSpec] = []
        buys: list[OptimizedOrderSpec] = []
        cap_trims = over_cap_iids or set()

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
            mandatory_exit = (not can_hold[idx]) or (inst.instrument_id in cap_trims)
            raw_notional = abs(delta_w) * nav
            if not mandatory_exit and raw_notional < min_notional:
                suppressed += 1
                continue

            lot = inst.min_lot_size
            if w_opt[idx] <= 1e-6 or raw_notional >= 0.98 * held_qty * q.dirty_price:
                qty = math.floor((held_qty + 1e-9) / lot) * lot
            elif inst.instrument_id in cap_trims:
                raw_qty = raw_notional / q.dirty_price
                qty = math.ceil(raw_qty / lot) * lot
                qty = min(qty, math.floor((held_qty + 1e-9) / lot) * lot)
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
