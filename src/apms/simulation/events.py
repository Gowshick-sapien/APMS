"""Pre-market discrete event dispatcher for the 14-step simulation loop (D2.14)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from apms.financial.schemas import CreditRating, MarketEvent


@dataclass(frozen=True)
class RatingChangeSpec:
    """Discrete credit rating & tier update for an instrument."""

    new_rating: CreditRating
    new_tier: int
    oas_jump_bps: float = 0.0
    event_liq_mult: float = 1.0


@dataclass(frozen=True)
class PreMarketEventDelta:
    """Consolidated session pre-market shocks, halts, defaults, and mandate activations."""

    sim_session: int
    events: tuple[MarketEvent, ...] = ()
    policy_rate_delta: float = 0.0
    yield_2y_delta: float = 0.0
    yield_10y_delta: float = 0.0
    spread_jumps_bps: dict[str, float] = field(default_factory=dict)
    sector_spread_shocks_bps: dict[str, float] = field(default_factory=dict)
    rating_changes: dict[str, RatingChangeSpec] = field(default_factory=dict)
    suspend_instruments: frozenset[str] = frozenset()
    unsuspend_instruments: frozenset[str] = frozenset()
    stale_instruments: frozenset[str] = frozenset()
    unstale_instruments: frozenset[str] = frozenset()
    default_instruments: frozenset[str] = frozenset()
    matured_instruments: frozenset[str] = frozenset()
    mandate_update_clients: frozenset[str] = frozenset()


class DiscreteEventDispatcher:
    """Indexes and compiles pre-registered discrete MarketEvents per simulation session."""

    def __init__(self, events: Sequence[MarketEvent] = ()) -> None:
        self._by_session: dict[int, list[MarketEvent]] = {}
        for ev in events:
            self._by_session.setdefault(ev.sim_session, []).append(ev)

    def events_for_session(self, sim_session: int) -> list[MarketEvent]:
        return list(self._by_session.get(sim_session, ()))

    def build_session_delta(self, sim_session: int) -> PreMarketEventDelta:
        """Compile all discrete event mutations scheduled strictly for sim_session."""
        sess_events = self.events_for_session(sim_session)
        r0 = 0.0
        r2 = 0.0
        r10 = 0.0
        spread_jumps: dict[str, float] = {}
        sector_shocks: dict[str, float] = {}
        rating_changes: dict[str, RatingChangeSpec] = {}
        suspends: set[str] = set()
        unsuspends: set[str] = set()
        stales: set[str] = set()
        unstales: set[str] = set()
        defaults: set[str] = set()
        maturities: set[str] = set()
        mandate_clients: set[str] = set()

        for ev in sess_events:
            p = ev.parameters
            if ev.event_type == "RATE_HIKE":
                r0 += float(p.get("policy_rate_delta", 0.0))
                r2 += float(p.get("yield_2y_delta", 0.0))
                r10 += float(p.get("yield_10y_delta", 0.0))
            elif ev.event_type in {"CREDIT_DOWNGRADE", "CREDIT_UPGRADE"}:
                oas = float(p.get("oas_jump_bps", 0.0))
                liq_mult = float(p.get("event_liq_mult", 1.0))
                updates = p.get("instrument_updates", {})
                if isinstance(updates, dict):
                    for iid, upd in updates.items():
                        rating_changes[str(iid)] = RatingChangeSpec(
                            new_rating=upd["new_rating"],
                            new_tier=int(upd["new_tier"]),
                            oas_jump_bps=oas,
                            event_liq_mult=liq_mult,
                        )
                        spread_jumps[str(iid)] = spread_jumps.get(str(iid), 0.0) + oas
                elif ev.target_scope == "INSTRUMENT":
                    spread_jumps[ev.target_id] = spread_jumps.get(ev.target_id, 0.0) + oas
            elif ev.event_type == "SECTOR_SHOCK":
                shock = float(p.get("spread_shock_bps", 0.0))
                sectors = p.get("sectors", [ev.target_id])
                for sec in sectors:
                    sector_shocks[str(sec)] = sector_shocks.get(str(sec), 0.0) + shock
            elif ev.event_type == "TRADING_SUSPENSION":
                suspends.add(ev.target_id)
            elif ev.event_type == "SUSPENSION_LIFTED":
                unsuspends.add(ev.target_id)
            elif ev.event_type == "STALE_QUOTE_ANOMALY":
                stales.add(ev.target_id)
            elif ev.event_type == "STALE_QUOTE_CLEARED":
                unstales.add(ev.target_id)
            elif ev.event_type == "ISSUER_DEFAULT":
                defaults.add(str(p.get("target_instrument_id", ev.target_id)))
            elif ev.event_type == "BOND_MATURITY":
                maturities.add(ev.target_id)
            elif ev.event_type == "MANDATE_UPDATE":
                mandate_clients.add(ev.target_id)

        return PreMarketEventDelta(
            sim_session=sim_session,
            events=tuple(sess_events),
            policy_rate_delta=r0,
            yield_2y_delta=r2,
            yield_10y_delta=r10,
            spread_jumps_bps=spread_jumps,
            sector_spread_shocks_bps=sector_shocks,
            rating_changes=rating_changes,
            suspend_instruments=frozenset(suspends),
            unsuspend_instruments=frozenset(unsuspends),
            stale_instruments=frozenset(stales),
            unstale_instruments=frozenset(unstales),
            default_instruments=frozenset(defaults),
            matured_instruments=frozenset(maturities),
            mandate_update_clients=frozenset(mandate_clients),
        )


__all__ = [
    "DiscreteEventDispatcher",
    "PreMarketEventDelta",
    "RatingChangeSpec",
]
