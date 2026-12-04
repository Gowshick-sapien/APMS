"""Deterministic business-day SimulationClock for APMS market & session stepping (D2.14)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta


def build_weekday_calendar(start_date: date | str, max_session: int) -> dict[int, str]:
    """Build deterministic Mon-Fri ISO date map for sessions 0..max_session."""
    if max_session < 0:
        raise ValueError(f"max_session cannot be negative, got {max_session}.")
    cur = start_date if isinstance(start_date, date) else date.fromisoformat(start_date)
    dates: dict[int, str] = {}
    sess = 0
    while sess <= max_session:
        if cur.weekday() < 5:
            dates[sess] = cur.isoformat()
            sess += 1
        cur += timedelta(days=1)
    return dates


class SimulationClock:
    """Monotonic trading-session clock mapping integer sessions to Mon-Fri calendar dates."""

    def __init__(
        self,
        *,
        start_date: date | str = date(2025, 1, 1),
        max_session: int = 500,
        session_dates: Mapping[int, str] | None = None,
    ) -> None:
        self._dates: dict[int, str] = (
            build_weekday_calendar(start_date, max_session)
            if session_dates is None
            else dict(sorted(session_dates.items()))
        )
        if 0 not in self._dates:
            raise ValueError("SimulationClock calendar must contain baseline session 0.")
        self._max_session = max(self._dates.keys())
        self._current_session = 0

    @property
    def current_session(self) -> int:
        return self._current_session

    @property
    def current_date(self) -> str:
        return self._dates[self._current_session]

    @property
    def max_session(self) -> int:
        return self._max_session

    @property
    def session_dates(self) -> dict[int, str]:
        return dict(self._dates)

    def date_for(self, sim_session: int) -> str:
        """Return ISO date string YYYY-MM-DD for a trading session index."""
        if sim_session not in self._dates:
            raise KeyError(f"Session {sim_session} outside SimulationClock bounds [0, {self._max_session}].")
        return self._dates[sim_session]

    def advance(self) -> tuple[int, str]:
        """Advance clock by exactly 1 session and return (sim_session, sim_date)."""
        nxt = self._current_session + 1
        if nxt > self._max_session:
            raise StopIteration(f"SimulationClock reached max_session={self._max_session}.")
        self._current_session = nxt
        return nxt, self._dates[nxt]

    def reset(self, session: int = 0) -> None:
        """Reset clock cursor to a specific valid session."""
        if session not in self._dates:
            raise KeyError(f"Cannot reset clock to unknown session {session}.")
        self._current_session = session


__all__ = ["SimulationClock", "build_weekday_calendar"]
