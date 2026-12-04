"""Market Analyst Agent interpreting macro snapshots, spreads, liquidity, and events (D2.10)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from apms.deliberation.schemas import MarketAssessment
from apms.financial.schemas import Instrument, InstrumentQuote, MarketEvent, MarketSnapshot
from apms.llm.deterministic import DeterministicRegimeNarrator
from apms.llm.interface import MarketNarrativeProviderProtocol

ALLOWED_TOOLS: tuple[str, ...] = (
    "get_market_snapshot",
    "get_price_history",
    "get_credit_spread_series",
    "get_market_events",
    "get_liquidity_metrics",
)


class MarketAnalystAgent:
    """Stateless market regime and anomaly analyzer emitting grounded MarketAssessment."""

    role_name: str = "market_analyst"
    allowed_tools: tuple[str, ...] = ALLOWED_TOOLS

    def __init__(self, *, narrative_provider: MarketNarrativeProviderProtocol | None = None) -> None:
        self._narrator: MarketNarrativeProviderProtocol = (
            DeterministicRegimeNarrator() if narrative_provider is None else narrative_provider
        )

    def assess_market(
        self,
        *,
        snapshot: MarketSnapshot,
        instruments: Mapping[str, Instrument],
        quotes: Mapping[str, InstrumentQuote],
        events: Sequence[MarketEvent] = (),
        prev_snapshot: MarketSnapshot | None = None,
        prev_quotes: Mapping[str, InstrumentQuote] | None = None,
    ) -> MarketAssessment:
        """Analyze snapshot indicators, spread/liquidity alerts, and discrete events."""
        curve_shift_bps: dict[str, float] = {}
        if prev_snapshot is not None:
            curve_shift_bps = {
                "policy_rate_bps": round((snapshot.policy_rate_pct - prev_snapshot.policy_rate_pct) * 1e4, 2),
                "yield_2y_bps": round((snapshot.yield_2y_pct - prev_snapshot.yield_2y_pct) * 1e4, 2),
                "yield_10y_bps": round((snapshot.yield_10y_pct - prev_snapshot.yield_10y_pct) * 1e4, 2),
            }
            regime_transition = snapshot.regime != prev_snapshot.regime
        else:
            curve_shift_bps = {"policy_rate_bps": 0.0, "yield_2y_bps": 0.0, "yield_10y_bps": 0.0}
            regime_transition = False

        spread_alerts: list[str] = []
        liquidity_flags: list[str] = []
        impacted_instruments: set[str] = set()
        impacted_issuers: set[str] = set()

        for iid, q in sorted(quotes.items()):
            inst = instruments.get(iid)
            prev_q = prev_quotes.get(iid) if prev_quotes is not None else None

            if prev_q is not None and (q.credit_spread_bps - prev_q.credit_spread_bps) >= 25.0:
                spread_alerts.append(f"{iid}:+{q.credit_spread_bps - prev_q.credit_spread_bps:.1f}bps")
                impacted_instruments.add(iid)
            if (
                inst is not None
                and q.credit_tier is not None
                and inst.credit_tier is not None
                and q.credit_tier > inst.credit_tier
            ):
                spread_alerts.append(f"{iid}:DOWNGRADE_{inst.credit_tier}->{q.credit_tier}")
                impacted_instruments.add(iid)
            if q.defaulted or not q.is_tradable or q.is_stale or q.liquidity_factor < 0.50:
                reason = (
                    "DEFAULTED"
                    if q.defaulted
                    else ("SUSPENDED" if not q.is_tradable else ("STALE" if q.is_stale else "LOW_LIQ"))
                )
                liquidity_flags.append(f"{iid}:{reason}")
                impacted_instruments.add(iid)
            if iid in impacted_instruments and inst is not None:
                impacted_issuers.add(inst.issuer_id)

        evidence_ids: list[str] = [snapshot.snapshot_id]
        for ev in events:
            if ev.event_id not in evidence_ids:
                evidence_ids.append(ev.event_id)
            if ev.target_scope == "INSTRUMENT" and ev.target_id in instruments:
                impacted_instruments.add(ev.target_id)
                impacted_issuers.add(instruments[ev.target_id].issuer_id)
            elif ev.target_scope == "ISSUER":
                impacted_issuers.add(ev.target_id)
                for iid, inst in instruments.items():
                    if inst.issuer_id == ev.target_id:
                        impacted_instruments.add(iid)

        narrative = self._narrator.synthesize_assessment(
            market_snapshot_id=snapshot.snapshot_id,
            indicators={
                "regime": snapshot.regime,
                "market_stress_index": snapshot.market_stress_index,
                "credit_spread_bbb_bps": snapshot.credit_spread_bbb_bps,
                "policy_rate_pct": snapshot.policy_rate_pct,
                "yield_10y_pct": snapshot.yield_10y_pct,
            },
            events=[ev.model_dump(mode="json") for ev in events],
        )

        return MarketAssessment(
            snapshot_id=snapshot.snapshot_id,
            sim_session=snapshot.sim_session,
            regime=snapshot.regime,
            regime_transition_detected=regime_transition,
            yield_curve_shift_bps=curve_shift_bps,
            spread_alerts=sorted(set(spread_alerts)),
            liquidity_flags=sorted(set(liquidity_flags)),
            impacted_instruments=sorted(impacted_instruments),
            impacted_issuers=sorted(impacted_issuers),
            evidence_ids=evidence_ids,
            summary_metrics={
                "market_stress_index": snapshot.market_stress_index,
                "credit_spread_bbb_bps": snapshot.credit_spread_bbb_bps,
                "commentary": str(narrative.get("commentary", "")),
            },
        )


__all__ = ["ALLOWED_TOOLS", "MarketAnalystAgent"]
