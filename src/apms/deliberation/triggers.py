"""Deterministic 8-trigger classifier (T1..T8) and Level 0/1/2 activation policy (D2.12)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from apms.config import Settings, get_settings
from apms.financial.portfolio import PortfolioValuationMetrics
from apms.financial.schemas import (
    ClientMandate,
    Instrument,
    InstrumentQuote,
    MarketEvent,
    MarketSnapshot,
    PortfolioState,
    RegimeType,
)

TRIGGER_LEVEL2_SET: frozenset[str] = frozenset(
    {
        "T3_CREDIT_MIGRATION",
        "T4_LIQUIDITY_EROSION",
        "T5_MARKET_SHOCK",
        "T8_DRAWDOWN_DEFENSE",
    }
)


@dataclass(frozen=True)
class TriggerEvaluationResult:
    """Deterministic trigger evaluation output driving Level 0/1/2 selective PCAP activation."""

    client_id: str
    sim_session: int
    trigger_codes: list[str]
    deliberation_level: Literal[0, 1, 2]
    drawdown_defense_active: bool
    details: dict[str, str]


class TriggerEvaluator:
    """Evaluates deterministic portfolio, market, and cadence triggers T1..T8 per client."""

    def __init__(self, *, settings: Settings | None = None, liquidity_buffer: float = 0.02) -> None:
        self._settings = settings
        self._liquidity_buffer = liquidity_buffer

    def _effective_settings(self) -> Settings:
        return get_settings() if self._settings is None else self._settings

    def evaluate(
        self,
        *,
        mandate: ClientMandate,
        portfolio: PortfolioState,
        metrics: PortfolioValuationMetrics,
        snapshot: MarketSnapshot,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
        events: Sequence[MarketEvent] = (),
        prev_regime: RegimeType | None = None,
        rolling_asset_vol: Mapping[str, float] | None = None,
        last_review_session: int = 0,
        cashflow_credited: bool = False,
        settled_hold_weights: Mapping[str, float] | None = None,
    ) -> TriggerEvaluationResult:
        """Classify triggers T1..T8 and assign selective activation level (0, 1, or 2)."""
        cfg = self._effective_settings()
        triggers: list[str] = []
        details: dict[str, str] = {}
        hard_breach_detected = False

        # T1: Allocation drift |w_k - w_target_k| > mandate.drift_tolerance.
        mandate_weights_map: dict[str, float] = {str(k): v for k, v in mandate.target_weights.items()}
        all_classes = set(mandate_weights_map.keys()) | set(metrics.asset_class_weights.keys())
        max_drift = max(
            abs(metrics.asset_class_weights.get(cls, 0.0) - mandate_weights_map.get(cls, 0.0)) for cls in all_classes
        )
        settled_unchanged = False
        if settled_hold_weights is not None and not cashflow_credited:
            drift_since_hold = max(
                abs(metrics.asset_class_weights.get(cls, 0.0) - settled_hold_weights.get(cls, 0.0))
                for cls in (all_classes | set(settled_hold_weights.keys()))
            )
            hold_anchor_band = max(cfg.min_rebalance_notional_pct, min(0.038, mandate.drift_tolerance * 0.85))
            settled_unchanged = drift_since_hold <= hold_anchor_band + 1e-6
        if max_drift > mandate.drift_tolerance + 1e-6 and not settled_unchanged:
            triggers.append("T1_ALLOCATION_DRIFT")
            details["T1_ALLOCATION_DRIFT"] = f"max_drift={max_drift:.4f} > {mandate.drift_tolerance:.4f}"

        # T2: Approaching (>= approach_limit_ratio * cap) or breaching any hard limit.
        ratio = cfg.approach_limit_ratio
        eq_w = metrics.asset_class_weights.get("EQUITY_ETF", 0.0)
        cred_w = metrics.asset_class_weights.get("CORP_BOND", 0.0)
        max_iss_w = max(metrics.issuer_weights.values(), default=0.0)
        max_sec_w = max(metrics.sector_weights.values(), default=0.0)

        t2_hits: list[str] = []
        if mandate.max_equity_exposure > 0.0 and eq_w >= ratio * mandate.max_equity_exposure:
            t2_hits.append(f"eq={eq_w:.3f}/{mandate.max_equity_exposure:.3f}")
        elif mandate.max_equity_exposure == 0.0 and eq_w > 1e-6:
            t2_hits.append(f"eq={eq_w:.3f}/0.0")
            hard_breach_detected = True

        if mandate.max_credit_exposure > 0.0 and cred_w >= ratio * mandate.max_credit_exposure:
            t2_hits.append(f"cred={cred_w:.3f}/{mandate.max_credit_exposure:.3f}")
        elif mandate.max_credit_exposure == 0.0 and cred_w > 1e-6:
            t2_hits.append(f"cred={cred_w:.3f}/0.0")
            hard_breach_detected = True

        if max_iss_w >= ratio * mandate.max_issuer_exposure:
            t2_hits.append(f"iss={max_iss_w:.3f}/{mandate.max_issuer_exposure:.3f}")
            if max_iss_w > mandate.max_issuer_exposure + 1e-6:
                hard_breach_detected = True
        if max_sec_w >= ratio * mandate.max_sector_exposure:
            t2_hits.append(f"sec={max_sec_w:.3f}/{mandate.max_sector_exposure:.3f}")
            if max_sec_w > mandate.max_sector_exposure + 1e-6:
                hard_breach_detected = True
        if metrics.duration >= ratio * mandate.max_duration:
            t2_hits.append(f"dur={metrics.duration:.2f}/{mandate.max_duration:.2f}")
            if metrics.duration > mandate.max_duration + 1e-6:
                hard_breach_detected = True
        if t2_hits and (hard_breach_detected or not settled_unchanged):
            triggers.append("T2_APPROACH_LIMIT")
            details["T2_APPROACH_LIMIT"] = ", ".join(t2_hits)

        # T3: Credit migration / downgrade / default on held instrument or event.
        t3_reasons: list[str] = []
        for iid, qty in portfolio.holdings.items():
            if qty <= 0.0 or iid not in instruments or iid not in quotes:
                continue
            inst = instruments[iid]
            q = quotes[iid]
            if q.defaulted:
                t3_reasons.append(f"{iid}:DEFAULTED")
            elif q.credit_tier is not None and inst.asset_class != "EQUITY_ETF":
                if q.credit_tier > mandate.max_credit_tier:
                    t3_reasons.append(f"{iid}:TIER_{q.credit_tier}>{mandate.max_credit_tier}")
                elif inst.credit_tier is not None and q.credit_tier > inst.credit_tier:
                    t3_reasons.append(f"{iid}:MIGRATION_{inst.credit_tier}->{q.credit_tier}")
        for ev in events:
            if ev.event_type in {"CREDIT_DOWNGRADE", "ISSUER_DEFAULT", "BOND_MATURITY"}:
                t3_reasons.append(f"{ev.event_id}:{ev.event_type}")
        if t3_reasons:
            triggers.append("T3_CREDIT_MIGRATION")
            details["T3_CREDIT_MIGRATION"] = ", ".join(t3_reasons)

        # T4: Liquidity buffer erosion (L_{c,t} < L_min + buffer).
        if metrics.liquidity_ratio < mandate.min_liquidity_ratio + self._liquidity_buffer - 1e-6:
            triggers.append("T4_LIQUIDITY_EROSION")
            details["T4_LIQUIDITY_EROSION"] = (
                f"liq={metrics.liquidity_ratio:.4f} < {mandate.min_liquidity_ratio + self._liquidity_buffer:.4f}"
            )

        # T5: Market/volatility shock (> 2.5 sigma move or regime transition / macro shock event).
        t5_reasons: list[str] = []
        if prev_regime is not None and snapshot.regime != prev_regime:
            t5_reasons.append(f"REGIME:{prev_regime}->{snapshot.regime}")
        if snapshot.regime == "CREDIT_LIQUIDITY_STRESS" and not settled_unchanged:
            t5_reasons.append("REGIME:CREDIT_LIQUIDITY_STRESS")
        for ev in events:
            if ev.event_type in {"RATE_HIKE", "SECTOR_SHOCK"}:
                t5_reasons.append(f"{ev.event_id}:{ev.event_type}")
        z_threshold = max(cfg.shock_zscore_threshold, 3.2) if settled_unchanged else cfg.shock_zscore_threshold
        for iid in portfolio.holdings:
            inst_h = instruments.get(iid)
            if inst_h is not None and inst_h.asset_class == "CASH":
                continue
            q_asset = quotes.get(iid)
            sigma = rolling_asset_vol.get(iid) if rolling_asset_vol is not None else None
            if q_asset is not None and sigma is not None and sigma > 1e-8:
                z = abs(q_asset.daily_return) / sigma
                if z > z_threshold:
                    t5_reasons.append(f"{iid}:z={z:.2f}>{z_threshold}")
        if t5_reasons:
            triggers.append("T5_MARKET_SHOCK")
            details["T5_MARKET_SHOCK"] = ", ".join(t5_reasons)

        # T6: Cash-flow / cash-drag event creating excess cash above cash_drag_threshold.
        cash_w = portfolio.cash_balance / metrics.nav
        target_cash_anchor = max(mandate.target_weights.get("CASH", 0.0), mandate.min_liquidity_ratio)
        excess_cash = cash_w - target_cash_anchor
        if cashflow_credited or (excess_cash > cfg.cash_drag_threshold + 1e-6 and not settled_unchanged):
            triggers.append("T6_CASH_DRAG")
            details["T6_CASH_DRAG"] = f"cash_w={cash_w:.4f}, excess={excess_cash:.4f}"

        # T7: Scheduled periodic review cadence.
        cadence = min(cfg.periodic_review_interval, mandate.rebalance_cadence_sessions)
        if snapshot.sim_session > 0 and (snapshot.sim_session - last_review_session) >= cadence:
            triggers.append("T7_PERIODIC_REVIEW")
            details["T7_PERIODIC_REVIEW"] = f"session={snapshot.sim_session}, last_review={last_review_session}"

        # T8: Drawdown tolerance defense (DD >= 0.85 * max_drawdown_tolerance).
        dd_threshold = cfg.drawdown_warning_ratio * mandate.max_drawdown_tolerance
        dd_defense = metrics.rolling_drawdown >= dd_threshold - 1e-6
        if dd_defense:
            triggers.append("T8_DRAWDOWN_DEFENSE")
            details["T8_DRAWDOWN_DEFENSE"] = f"dd={metrics.rolling_drawdown:.4f} >= {dd_threshold:.4f}"

        if not triggers:
            level: Literal[0, 1, 2] = 0
        elif not TRIGGER_LEVEL2_SET.isdisjoint(triggers) or hard_breach_detected or len(triggers) >= 3:
            level = 2
        else:
            level = 1

        return TriggerEvaluationResult(
            client_id=mandate.client_id,
            sim_session=snapshot.sim_session,
            trigger_codes=triggers,
            deliberation_level=level,
            drawdown_defense_active=dd_defense,
            details=details,
        )


__all__ = ["TRIGGER_LEVEL2_SET", "TriggerEvaluationResult", "TriggerEvaluator"]
