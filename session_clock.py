"""24/5 Forex & Gold session awareness clock (all timestamps UTC)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from enum import Enum
from typing import Any


class MarketSession(str, Enum):
    """Major global FX trading sessions."""

    ASIAN = "asian"
    LONDON = "london"
    NEW_YORK = "ny"
    OVERLAP = "overlap"
    CLOSED = "closed"


@dataclass(frozen=True)
class SessionStatus:
    """Snapshot of the forex market clock at a given UTC timestamp."""

    timestamp_utc: datetime
    is_market_open: bool
    primary_session: MarketSession
    active_sessions: tuple[MarketSession, ...]
    is_london_ny_overlap: bool
    is_friday_close_blackout: bool
    is_session_open_volatility: bool
    minutes_to_friday_close: float
    minutes_since_session_open: float
    liquidity_score: float  # 0.0 (closed) .. 1.0 (London/NY overlap)


def _parse_hhmm(value: str, fallback: time) -> time:
    try:
        parts = value.strip().split(":")
        return time(hour=int(parts[0]), minute=int(parts[1]))
    except (ValueError, IndexError, AttributeError):
        return fallback


def _in_window(t: time, start: time, end: time) -> bool:
    if start <= end:
        return start <= t < end
    return t >= start or t < end


class SessionClock:
    """Forex 24/5 session clock handling Asian/London/NY windows and weekend close."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        sessions_cfg = (config or {}).get("sessions", {})
        self.asian_start = _parse_hhmm(sessions_cfg.get("asian_start_utc", "00:00"), time(0, 0))
        self.asian_end = _parse_hhmm(sessions_cfg.get("asian_end_utc", "09:00"), time(9, 0))
        self.london_start = _parse_hhmm(sessions_cfg.get("london_start_utc", "08:00"), time(8, 0))
        self.london_end = _parse_hhmm(sessions_cfg.get("london_end_utc", "17:00"), time(17, 0))
        self.ny_start = _parse_hhmm(sessions_cfg.get("ny_start_utc", "13:00"), time(13, 0))
        self.ny_end = _parse_hhmm(sessions_cfg.get("ny_end_utc", "22:00"), time(22, 0))
        self.overlap_start = _parse_hhmm(sessions_cfg.get("overlap_start_utc", "13:00"), time(13, 0))
        self.overlap_end = _parse_hhmm(sessions_cfg.get("overlap_end_utc", "17:00"), time(17, 0))
        self.friday_close = _parse_hhmm(sessions_cfg.get("friday_close_utc", "21:00"), time(21, 0))
        self.sunday_open = _parse_hhmm(sessions_cfg.get("sunday_open_utc", "22:00"), time(22, 0))

    @staticmethod
    def ensure_utc(dt: datetime | None) -> datetime:
        if dt is None:
            return datetime.now(timezone.utc)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def is_market_open(self, dt: datetime | None = None) -> bool:
        """Return True if the 24/5 FX market is open at ``dt``."""
        ts = self.ensure_utc(dt)
        wd = ts.weekday()  # Mon=0 .. Sun=6
        t = ts.time()
        if wd == 5:  # Saturday
            return False
        if wd == 4 and t >= self.friday_close:  # Friday after close
            return False
        if wd == 6 and t < self.sunday_open:  # Sunday before open
            return False
        return True

    def minutes_to_friday_close(self, dt: datetime | None = None) -> float:
        """Compute minutes remaining until the next Friday close."""
        ts = self.ensure_utc(dt)
        days_ahead = (4 - ts.weekday()) % 7
        candidate = datetime.combine(ts.date() + timedelta(days=days_ahead), self.friday_close, tzinfo=timezone.utc)
        if candidate < ts:
            candidate += timedelta(days=7)
        return (candidate - ts).total_seconds() / 60.0

    def is_friday_close_blackout(self, dt: datetime | None = None, blackout_minutes: int = 30) -> bool:
        """Return True within ``blackout_minutes`` before Friday close (or while closed on Friday)."""
        ts = self.ensure_utc(dt)
        if ts.weekday() != 4:
            return False
        mins = self.minutes_to_friday_close(ts)
        return 0.0 <= mins <= float(blackout_minutes)

    def is_session_open_volatility_window(self, dt: datetime | None = None, window_minutes: int = 5) -> bool:
        """Return True during the first ``window_minutes`` of London or NY open."""
        ts = self.ensure_utc(dt)
        if not self.is_market_open(ts):
            return False
        for open_t in (self.london_start, self.ny_start):
            open_dt = datetime.combine(ts.date(), open_t, tzinfo=timezone.utc)
            delta_min = (ts - open_dt).total_seconds() / 60.0
            if 0.0 <= delta_min < float(window_minutes):
                return True
        return False

    def get_status(
        self,
        dt: datetime | None = None,
        friday_blackout_minutes: int = 30,
        open_volatility_minutes: int = 5,
    ) -> SessionStatus:
        """Return full session breakdown for ``dt``."""
        ts = self.ensure_utc(dt)
        market_open = self.is_market_open(ts)
        mins_to_close = self.minutes_to_friday_close(ts)

        if not market_open:
            return SessionStatus(
                timestamp_utc=ts,
                is_market_open=False,
                primary_session=MarketSession.CLOSED,
                active_sessions=(),
                is_london_ny_overlap=False,
                is_friday_close_blackout=ts.weekday() == 4,
                is_session_open_volatility=False,
                minutes_to_friday_close=mins_to_close,
                minutes_since_session_open=0.0,
                liquidity_score=0.0,
            )

        t = ts.time()
        active: list[MarketSession] = []
        if _in_window(t, self.asian_start, self.asian_end):
            active.append(MarketSession.ASIAN)
        if _in_window(t, self.london_start, self.london_end):
            active.append(MarketSession.LONDON)
        if _in_window(t, self.ny_start, self.ny_end):
            active.append(MarketSession.NEW_YORK)

        overlap = _in_window(t, self.overlap_start, self.overlap_end)
        if overlap:
            primary = MarketSession.OVERLAP
            liquidity = 1.0
        elif MarketSession.LONDON in active:
            primary = MarketSession.LONDON
            liquidity = 0.85
        elif MarketSession.NEW_YORK in active:
            primary = MarketSession.NEW_YORK
            liquidity = 0.80
        elif MarketSession.ASIAN in active:
            primary = MarketSession.ASIAN
            liquidity = 0.55
        else:
            primary = MarketSession.ASIAN
            liquidity = 0.35

        # Minutes since most recent session open
        since_open = 60.0
        for open_t in (self.asian_start, self.london_start, self.ny_start):
            open_dt = datetime.combine(ts.date(), open_t, tzinfo=timezone.utc)
            if ts >= open_dt:
                since_open = min(since_open, (ts - open_dt).total_seconds() / 60.0)

        return SessionStatus(
            timestamp_utc=ts,
            is_market_open=True,
            primary_session=primary,
            active_sessions=tuple(active),
            is_london_ny_overlap=overlap,
            is_friday_close_blackout=self.is_friday_close_blackout(ts, friday_blackout_minutes),
            is_session_open_volatility=self.is_session_open_volatility_window(ts, open_volatility_minutes),
            minutes_to_friday_close=mins_to_close,
            minutes_since_session_open=since_open,
            liquidity_score=liquidity,
        )
