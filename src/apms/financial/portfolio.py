"""Vectorized NumPy batch portfolio valuation and exposure metrics engine (Deliverable D2.2)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from apms.financial.accounting import ACCOUNTING_NAV_TOLERANCE, AccountingConservationError
from apms.financial.schemas import (
    OPERATING_CASH_INSTRUMENT_ID,
    Instrument,
    InstrumentQuote,
    PortfolioState,
)
from apms.governance.policies import is_issuer_cap_applicable, is_sector_cap_applicable


@dataclass(frozen=True)
class PortfolioValuationMetrics:
    """Point-in-time valuation, exposure, concentration, liquidity, and drawdown metrics."""

    client_id: str
    nav: float
    peak_nav: float
    cash_balance: float
    holdings_value: float
    accrued_interest_breakdown: float
    rolling_drawdown: float
    liquidity_ratio: float
    duration: float
    hhi: float
    asset_class_weights: dict[str, float]
    issuer_weights: dict[str, float]
    sector_weights: dict[str, float]
    instrument_weights: dict[str, float]


def _extract_group_weights(
    weights_row: np.ndarray[Any, np.dtype[np.float64]],
    groups: Sequence[str | None],
) -> dict[str, float]:
    """Aggregate instrument weights over non-null category labels."""
    totals: dict[str, float] = {}
    for w_val, label in zip(weights_row.tolist(), groups, strict=True):
        if label is not None and w_val > 0.0:
            totals[label] = totals.get(label, 0.0) + float(w_val)
    return totals


class PortfolioValuator:
    """Vectorized NumPy batch valuation engine enforcing accounting conservation across clients."""

    @staticmethod
    def batch_valuate(
        portfolios: Sequence[PortfolioState],
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
    ) -> list[PortfolioValuationMetrics]:
        """Compute NAV, weights, duration, HHI, dynamic liquidity reserve, and drawdown for N portfolios."""
        if not portfolios:
            return []

        ordered_ids: list[str] = []
        seen_ids: set[str] = set()
        for portfolio in portfolios:
            for iid, qty in portfolio.holdings.items():
                if iid == OPERATING_CASH_INSTRUMENT_ID:
                    raise AccountingConservationError(
                        f"{OPERATING_CASH_INSTRUMENT_ID} must reside solely in cash_balance."
                    )
                if qty < 0.0:
                    raise AccountingConservationError(f"Negative holding for {portfolio.client_id} in {iid}: {qty}.")
                if qty > 0.0 and iid not in seen_ids:
                    if iid not in instruments:
                        raise AccountingConservationError(
                            f"Unknown instrument {iid} in {portfolio.client_id} holdings."
                        )
                    if iid not in quotes:
                        raise AccountingConservationError(f"Missing quote for active holding {iid}.")
                    seen_ids.add(iid)
                    ordered_ids.append(iid)

        n_clients = len(portfolios)
        n_inst = len(ordered_ids)
        id_to_col = {iid: idx for idx, iid in enumerate(ordered_ids)}

        q_mat = np.zeros((n_clients, n_inst), dtype=np.float64)
        cash_vec = np.empty(n_clients, dtype=np.float64)
        prev_peak_vec = np.empty(n_clients, dtype=np.float64)

        for r_idx, portfolio in enumerate(portfolios):
            if portfolio.cash_balance < 0.0:
                raise AccountingConservationError(
                    f"Negative cash_balance for {portfolio.client_id}: {portfolio.cash_balance}."
                )
            cash_vec[r_idx] = portfolio.cash_balance
            prev_peak_vec[r_idx] = portfolio.peak_nav
            for iid, qty in portfolio.holdings.items():
                if qty > 0.0:
                    q_mat[r_idx, id_to_col[iid]] = qty

        dirty_vec = np.array([quotes[iid].dirty_price for iid in ordered_ids], dtype=np.float64)
        ai_vec = np.array([quotes[iid].accrued_interest for iid in ordered_ids], dtype=np.float64)
        dur_vec = np.array([quotes[iid].modified_duration for iid in ordered_ids], dtype=np.float64)
        liq_fac_vec = np.array(
            [1.0 if instruments[iid].asset_class == "CASH" else quotes[iid].liquidity_factor for iid in ordered_ids],
            dtype=np.float64,
        )
        non_cash_mask = np.array([instruments[iid].asset_class != "CASH" for iid in ordered_ids], dtype=bool)

        asset_classes = [instruments[iid].asset_class for iid in ordered_ids]
        issuer_labels = [
            instruments[iid].issuer_id if is_issuer_cap_applicable(instruments[iid]) else None for iid in ordered_ids
        ]
        sector_labels = [
            instruments[iid].sector if is_sector_cap_applicable(instruments[iid]) else None for iid in ordered_ids
        ]

        # Vectorized batch market valuation across N x M matrix.
        val_mat = q_mat * dirty_vec[None, :]
        holdings_val_vec = val_mat.sum(axis=1)
        nav_vec = cash_vec + holdings_val_vec
        if np.any(nav_vec <= 0.0) or not np.all(np.isfinite(nav_vec)):
            raise AccountingConservationError("Batch valuation produced non-positive or non-finite NAV.")

        ai_totals = (q_mat * ai_vec[None, :]).sum(axis=1)
        w_mat = val_mat / nav_vec[:, None]
        liq_reserve_vec = (cash_vec + (val_mat * liq_fac_vec[None, :]).sum(axis=1)) / nav_vec
        port_dur_vec = (w_mat * dur_vec[None, :]).sum(axis=1)
        if n_inst > 0 and bool(np.any(non_cash_mask)):
            hhi_vec = np.square(w_mat[:, non_cash_mask]).sum(axis=1)
        else:
            hhi_vec = np.zeros(n_clients, dtype=np.float64)

        peak_nav_vec = np.maximum(prev_peak_vec, nav_vec)
        dd_vec = np.clip(1.0 - (nav_vec / peak_nav_vec), 0.0, 1.0)

        results: list[PortfolioValuationMetrics] = []
        for idx, portfolio in enumerate(portfolios):
            nav_val = float(nav_vec[idx])
            cash_val = float(cash_vec[idx])
            hval = float(holdings_val_vec[idx])
            if abs(nav_val - (cash_val + hval)) >= ACCOUNTING_NAV_TOLERANCE:
                raise AccountingConservationError(f"Vectorized NAV conservation failure on {portfolio.client_id}.")

            w_row = w_mat[idx]
            class_weights: dict[str, float] = {"CASH": cash_val / nav_val}
            for cls_name, w_cls in _extract_group_weights(w_row, asset_classes).items():
                class_weights[cls_name] = class_weights.get(cls_name, 0.0) + w_cls
            if class_weights.get("CASH", 0.0) <= 0.0:
                class_weights.pop("CASH", None)

            inst_weights = {iid: float(w_row[col_i]) for col_i, iid in enumerate(ordered_ids) if w_row[col_i] > 0.0}

            results.append(
                PortfolioValuationMetrics(
                    client_id=portfolio.client_id,
                    nav=nav_val,
                    peak_nav=float(peak_nav_vec[idx]),
                    cash_balance=cash_val,
                    holdings_value=hval,
                    accrued_interest_breakdown=float(ai_totals[idx]),
                    rolling_drawdown=float(dd_vec[idx]),
                    liquidity_ratio=float(liq_reserve_vec[idx]),
                    duration=float(port_dur_vec[idx]),
                    hhi=float(hhi_vec[idx]),
                    asset_class_weights=class_weights,
                    issuer_weights=_extract_group_weights(w_row, issuer_labels),
                    sector_weights=_extract_group_weights(w_row, sector_labels),
                    instrument_weights=inst_weights,
                )
            )
        return results

    @classmethod
    def valuate_single(
        cls,
        portfolio: PortfolioState,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
    ) -> PortfolioValuationMetrics:
        """Valuate one portfolio via a lightweight pure-Python path matching batch_valuate."""
        cash_val = float(portfolio.cash_balance)
        if cash_val < 0.0:
            raise AccountingConservationError(f"Negative cash_balance for {portfolio.client_id}: {cash_val}.")

        holdings_val = 0.0
        ai_total = 0.0
        liq_num = cash_val
        weighted_vals: list[tuple[str, Instrument, InstrumentQuote, float]] = []

        for iid, qty in portfolio.holdings.items():
            if iid == OPERATING_CASH_INSTRUMENT_ID:
                raise AccountingConservationError(f"{OPERATING_CASH_INSTRUMENT_ID} must reside solely in cash_balance.")
            if qty < 0.0:
                raise AccountingConservationError(f"Negative holding for {portfolio.client_id} in {iid}: {qty}.")
            if qty <= 0.0:
                continue
            inst = instruments.get(iid)
            if inst is None:
                raise AccountingConservationError(f"Unknown instrument {iid} in {portfolio.client_id} holdings.")
            q = quotes.get(iid)
            if q is None:
                raise AccountingConservationError(f"Missing quote for active holding {iid}.")
            val = qty * q.dirty_price
            holdings_val += val
            ai_total += qty * q.accrued_interest
            liq_fac = 1.0 if inst.asset_class == "CASH" else q.liquidity_factor
            liq_num += val * liq_fac
            weighted_vals.append((iid, inst, q, val))

        nav_val = cash_val + holdings_val
        if nav_val <= 0.0 or not float(np.isfinite(nav_val)):
            raise AccountingConservationError("Batch valuation produced non-positive or non-finite NAV.")
        if abs(nav_val - (cash_val + holdings_val)) >= ACCOUNTING_NAV_TOLERANCE:
            raise AccountingConservationError(f"Vectorized NAV conservation failure on {portfolio.client_id}.")

        peak_nav = max(float(portfolio.peak_nav), nav_val)
        dd_val = min(1.0, max(0.0, 1.0 - (nav_val / peak_nav)))
        liq_ratio = liq_num / nav_val

        class_weights: dict[str, float] = {}
        if cash_val > 0.0:
            class_weights["CASH"] = cash_val / nav_val
        issuer_weights: dict[str, float] = {}
        sector_weights: dict[str, float] = {}
        inst_weights: dict[str, float] = {}
        dur_val = 0.0
        hhi_val = 0.0

        for iid, inst, q, val in weighted_vals:
            w = val / nav_val
            inst_weights[iid] = w
            dur_val += w * q.modified_duration
            class_weights[inst.asset_class] = class_weights.get(inst.asset_class, 0.0) + w
            if is_issuer_cap_applicable(inst):
                issuer_weights[inst.issuer_id] = issuer_weights.get(inst.issuer_id, 0.0) + w
            if is_sector_cap_applicable(inst):
                sector_weights[inst.sector] = sector_weights.get(inst.sector, 0.0) + w
            if inst.asset_class != "CASH":
                hhi_val += w * w

        return PortfolioValuationMetrics(
            client_id=portfolio.client_id,
            nav=nav_val,
            peak_nav=peak_nav,
            cash_balance=cash_val,
            holdings_value=holdings_val,
            accrued_interest_breakdown=ai_total,
            rolling_drawdown=dd_val,
            liquidity_ratio=liq_ratio,
            duration=dur_val,
            hhi=hhi_val,
            asset_class_weights=class_weights,
            issuer_weights=issuer_weights,
            sector_weights=sector_weights,
            instrument_weights=inst_weights,
        )

    @classmethod
    def valuate_and_refresh_states(
        cls,
        portfolios: Sequence[PortfolioState],
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
        *,
        sim_session: int | None = None,
    ) -> tuple[list[PortfolioState], list[PortfolioValuationMetrics]]:
        """Batch-valuate N portfolios and return refreshed immutable PortfolioState snapshots."""
        metrics = cls.batch_valuate(portfolios, instruments, quotes)
        refreshed: list[PortfolioState] = []
        for portfolio, m in zip(portfolios, metrics, strict=True):
            refreshed.append(
                PortfolioState.model_construct(
                    client_id=portfolio.client_id,
                    portfolio_version=portfolio.portfolio_version,
                    sim_session=portfolio.sim_session if sim_session is None else sim_session,
                    cash_balance=m.cash_balance,
                    accrued_interest_breakdown=m.accrued_interest_breakdown,
                    holdings={k: v for k, v in portfolio.holdings.items() if v > 0.0},
                    cost_basis=dict(portfolio.cost_basis),
                    nav=m.nav,
                    peak_nav=m.peak_nav,
                )
            )
        return refreshed, metrics


__all__ = [
    "PortfolioValuationMetrics",
    "PortfolioValuator",
]
