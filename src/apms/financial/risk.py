"""Portfolio risk analytics, per-tick covariance estimation/caching, and stress calculators (D2.3)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

from apms.financial.schemas import Instrument, InstrumentQuote

DEFAULT_RISK_FREE_RATE = 0.06
TRADING_SESSIONS_PER_YEAR = 250.0
MIN_COV_EIGENVALUE = 1e-6


@dataclass(frozen=True)
class TickMarketRiskSnapshot:
    """Globally cached per-tick expected return vector and SPD covariance matrix."""

    sim_session: int
    instrument_ids: tuple[str, ...]
    expected_returns_ann: npt.NDArray[np.float64]
    covariance_ann: npt.NDArray[np.float64]
    asset_vols_ann: npt.NDArray[np.float64]


@dataclass(frozen=True)
class PortfolioRiskMetrics:
    """Historical performance, volatility, drawdown, and turnover analytics for one client."""

    annualized_return: float
    annualized_volatility: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown: float
    total_turnover: float


def compute_instrument_stress_coefficients(
    instruments: Sequence[Instrument],
    quotes: Mapping[str, InstrumentQuote],
    *,
    rate_shock_bps: int = 100,
    spread_shock_bps: int = 150,
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Compute per-instrument unit stress loss vectors under +rate and +credit-spread shocks."""
    rate_dec = rate_shock_bps * 1e-4
    spread_dec = spread_shock_bps * 1e-4
    n = len(instruments)
    rate_vec = np.zeros(n, dtype=np.float64)
    spread_vec = np.zeros(n, dtype=np.float64)

    for idx, inst in enumerate(instruments):
        q = quotes.get(inst.instrument_id)
        dur = q.modified_duration if q is not None else inst.modified_duration
        rate_loss = dur * rate_dec
        if inst.asset_class == "EQUITY_ETF":
            rate_loss += 0.04 * inst.equity_beta
        elif inst.asset_class == "CORP_BOND":
            spread_vec[idx] = dur * spread_dec
        rate_vec[idx] = max(0.0, rate_loss)
    return rate_vec, spread_vec


def compute_portfolio_stress_losses(
    weights_by_instrument: Mapping[str, float],
    instruments: Mapping[str, Instrument],
    quotes: Mapping[str, InstrumentQuote],
    *,
    rate_shock_bps: int = 100,
    spread_shock_bps: int = 150,
) -> tuple[float, float]:
    """Compute portfolio one-step stress losses (+rate shock, +spread shock) bounded to [0, 1]."""
    rate_dec = rate_shock_bps * 1e-4
    spread_dec = spread_shock_bps * 1e-4
    stress_rate = 0.0
    stress_spread = 0.0

    for iid, w in weights_by_instrument.items():
        if w <= 0.0 or iid not in instruments:
            continue
        inst = instruments[iid]
        q = quotes.get(iid)
        dur = q.modified_duration if q is not None else inst.modified_duration
        stress_rate += w * dur * rate_dec
        if inst.asset_class == "CORP_BOND":
            stress_spread += w * dur * spread_dec
        elif inst.asset_class == "EQUITY_ETF":
            stress_rate += w * 0.04 * inst.equity_beta

    return min(1.0, max(0.0, stress_rate)), min(1.0, max(0.0, stress_spread))


def compute_portfolio_performance_metrics(
    nav_series: Sequence[float],
    traded_notionals: Sequence[float] = (),
    *,
    risk_free_rate: float = DEFAULT_RISK_FREE_RATE,
) -> PortfolioRiskMetrics:
    """Compute annualized return/volatility, Sharpe, Sortino, max drawdown, and turnover."""
    if len(nav_series) < 2:
        return PortfolioRiskMetrics(
            annualized_return=0.0,
            annualized_volatility=0.0,
            sharpe_ratio=0.0,
            sortino_ratio=0.0,
            max_drawdown=0.0,
            total_turnover=0.0,
        )

    nav_arr = np.asarray(nav_series, dtype=np.float64)
    if np.any(nav_arr <= 0.0):
        raise ValueError("NAV series must contain strictly positive values.")

    rets = np.diff(nav_arr) / nav_arr[:-1]
    mean_daily = float(np.mean(rets))
    ann_ret = mean_daily * TRADING_SESSIONS_PER_YEAR
    std_daily = float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0
    ann_vol = std_daily * math.sqrt(TRADING_SESSIONS_PER_YEAR)
    sharpe = (ann_ret - risk_free_rate) / ann_vol if ann_vol > 1e-12 else 0.0

    downside = np.minimum(0.0, rets)
    downside_dev_ann = float(np.sqrt(np.mean(np.square(downside)) * TRADING_SESSIONS_PER_YEAR))
    sortino = (ann_ret - risk_free_rate) / downside_dev_ann if downside_dev_ann > 1e-12 else 0.0

    running_peak = np.maximum.accumulate(nav_arr)
    drawdowns = 1.0 - (nav_arr / running_peak)
    max_dd = float(np.clip(np.max(drawdowns), 0.0, 1.0))

    mean_nav = float(np.mean(nav_arr))
    turnover = float(sum(traded_notionals) / (2.0 * mean_nav)) if traded_notionals and mean_nav > 0.0 else 0.0

    return PortfolioRiskMetrics(
        annualized_return=ann_ret,
        annualized_volatility=ann_vol,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        max_drawdown=max_dd,
        total_turnover=turnover,
    )


def _prior_expected_return(inst: Instrument, quote: InstrumentQuote | None, risk_free_rate: float) -> float:
    if quote is not None and (quote.defaulted or not quote.is_tradable):
        return 0.0
    if inst.asset_class == "EQUITY_ETF":
        return risk_free_rate + 0.045 * max(0.5, inst.equity_beta)
    if inst.asset_class == "CASH":
        if quote is not None and quote.yield_to_maturity > 0.0:
            return quote.yield_to_maturity
        return 0.80 * risk_free_rate
    if quote is not None and quote.yield_to_maturity > 0.0:
        return quote.yield_to_maturity
    return risk_free_rate + max(0.0, inst.base_spread_bps * 1e-4)


def _prior_volatility(inst: Instrument, quote: InstrumentQuote | None) -> float:
    if inst.asset_class == "CASH":
        return 0.0025
    if inst.asset_class == "MONEY_MARKET":
        return 0.008
    if inst.asset_class == "EQUITY_ETF":
        return 0.16 * max(0.6, inst.equity_beta)
    dur = quote.modified_duration if quote is not None else inst.modified_duration
    tier_spread = (quote.credit_spread_bps if quote is not None else inst.base_spread_bps) * 1e-4
    return max(0.015, 0.012 * max(0.5, dur) + 0.5 * tier_spread)


class RiskEngine:
    """Rolling EWMA return and shrinkage SPD covariance estimator with per-tick caching."""

    def __init__(
        self,
        *,
        ewma_lambda: float = 0.94,
        shrinkage_alpha: float = 0.25,
        risk_free_rate: float = DEFAULT_RISK_FREE_RATE,
        min_eigenvalue: float = MIN_COV_EIGENVALUE,
    ) -> None:
        if not 0.0 < ewma_lambda < 1.0:
            raise ValueError(f"ewma_lambda must lie in (0, 1), got {ewma_lambda}.")
        if not 0.0 <= shrinkage_alpha <= 1.0:
            raise ValueError(f"shrinkage_alpha must lie in [0, 1], got {shrinkage_alpha}.")
        self._ewma_lambda = ewma_lambda
        self._shrinkage_alpha = shrinkage_alpha
        self._risk_free_rate = risk_free_rate
        self._min_eigenvalue = min_eigenvalue
        self._tick_cache: dict[tuple[int, tuple[str, ...]], TickMarketRiskSnapshot] = {}

    def clear_cache(self) -> None:
        """Reset cached per-tick risk matrices."""
        self._tick_cache.clear()

    def get_tick_market_risk(
        self,
        sim_session: int,
        instruments: Sequence[Instrument],
        quotes: Mapping[str, InstrumentQuote],
        return_history: npt.NDArray[np.float64] | None = None,
    ) -> TickMarketRiskSnapshot:
        """Return cached (or newly estimated) global expected returns and SPD covariance for tick t."""
        ordered_ids = tuple(inst.instrument_id for inst in instruments)
        cache_key = (sim_session, ordered_ids)
        if cache_key in self._tick_cache:
            return self._tick_cache[cache_key]

        n = len(instruments)
        if n == 0:
            snap = TickMarketRiskSnapshot(
                sim_session=sim_session,
                instrument_ids=(),
                expected_returns_ann=np.zeros(0, dtype=np.float64),
                covariance_ann=np.zeros((0, 0), dtype=np.float64),
                asset_vols_ann=np.zeros(0, dtype=np.float64),
            )
            self._tick_cache[cache_key] = snap
            return snap

        prior_mu = np.array(
            [
                _prior_expected_return(inst, quotes.get(inst.instrument_id), self._risk_free_rate)
                for inst in instruments
            ],
            dtype=np.float64,
        )
        prior_vols = np.array(
            [_prior_volatility(inst, quotes.get(inst.instrument_id)) for inst in instruments],
            dtype=np.float64,
        )
        prior_cov = np.diag(np.square(prior_vols))

        if return_history is None or return_history.shape[0] < 3:
            mu_ann = prior_mu
            cov_ann = self._ensure_spd(prior_cov)
        else:
            if return_history.shape[1] != n:
                raise ValueError(f"return_history column count {return_history.shape[1]} != instrument count {n}.")
            t_len = return_history.shape[0]
            exponents = np.arange(t_len - 1, -1, -1, dtype=np.float64)
            weights = (1.0 - self._ewma_lambda) * np.power(self._ewma_lambda, exponents)
            weights /= np.sum(weights)

            emp_daily_mu = weights @ return_history
            emp_ann_mu = np.clip(emp_daily_mu * TRADING_SESSIONS_PER_YEAR, -0.10, 0.15)
            history_blend = min(1.0, t_len / 60.0)
            mu_ann = (1.0 - 0.05 * history_blend) * prior_mu + (0.05 * history_blend) * emp_ann_mu

            centered = return_history - emp_daily_mu[None, :]
            weighted_centered = centered * weights[:, None]
            sample_cov_ann = (weighted_centered.T @ centered) * TRADING_SESSIONS_PER_YEAR
            diag_target = np.diag(np.maximum(np.diag(sample_cov_ann), np.square(prior_vols) * 0.25))
            shrunk = (1.0 - self._shrinkage_alpha) * sample_cov_ann + self._shrinkage_alpha * diag_target
            blended_cov = history_blend * shrunk + (1.0 - history_blend) * prior_cov
            cov_ann = self._ensure_spd(blended_cov)

        vols_ann = np.sqrt(np.maximum(np.diag(cov_ann), self._min_eigenvalue))
        snap = TickMarketRiskSnapshot(
            sim_session=sim_session,
            instrument_ids=ordered_ids,
            expected_returns_ann=mu_ann,
            covariance_ann=cov_ann,
            asset_vols_ann=vols_ann,
        )
        self._tick_cache[cache_key] = snap
        return snap

    def _ensure_spd(self, mat: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
        """Project symmetric matrix onto SPD cone with minimum eigenvalue floor."""
        sym: npt.NDArray[np.float64] = 0.5 * (mat + mat.T)
        eigvals, eigvecs = np.linalg.eigh(sym)
        clipped = np.maximum(eigvals, self._min_eigenvalue)
        spd_raw: Any = (eigvecs * clipped[None, :]) @ eigvecs.T
        spd = 0.5 * (spd_raw + spd_raw.T)
        return np.asarray(spd, dtype=np.float64)


__all__ = [
    "DEFAULT_RISK_FREE_RATE",
    "MIN_COV_EIGENVALUE",
    "PortfolioRiskMetrics",
    "RiskEngine",
    "TRADING_SESSIONS_PER_YEAR",
    "TickMarketRiskSnapshot",
    "compute_instrument_stress_coefficients",
    "compute_portfolio_performance_metrics",
    "compute_portfolio_stress_losses",
]
