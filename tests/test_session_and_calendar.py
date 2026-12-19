"""Tests for 24/5 SessionClock and EconomicCalendar blackouts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from economic_calendar import EconomicCalendar, EconomicEvent
from session_clock import MarketSession, SessionClock


@pytest.mark.parametrize(
    "hour,expected_open,expected_primary,expected_overlap",
    [
        (2, True, MarketSession.ASIAN, False),
        (6, True, MarketSession.ASIAN, False),
        (9, True, MarketSession.LONDON, False),
        (11, True, MarketSession.LONDON, False),
        (13, True, MarketSession.OVERLAP, True),
        (15, True, MarketSession.OVERLAP, True),
        (16, True, MarketSession.OVERLAP, True),
        (18, True, MarketSession.NEW_YORK, False),
        (21, True, MarketSession.NEW_YORK, False),
    ],
)
def test_weekday_session_windows(
    hour: int,
    expected_open: bool,
    expected_primary: MarketSession,
    expected_overlap: bool,
    app_config: dict,
) -> None:
    clock = SessionClock(app_config)
    # Wednesday 2026-06-10
    dt = datetime(2026, 6, 10, hour, 30, tzinfo=timezone.utc)
    st = clock.get_status(dt)
    assert st.is_market_open is expected_open
    assert st.primary_session == expected_primary
    assert st.is_london_ny_overlap is expected_overlap


@pytest.mark.parametrize(
    "dt,expected_open",
    [
        (datetime(2026, 6, 12, 20, 45, tzinfo=timezone.utc), True),   # Friday before 21:00
        (datetime(2026, 6, 12, 21, 0, tzinfo=timezone.utc), False),   # Friday 21:00 close
        (datetime(2026, 6, 13, 12, 0, tzinfo=timezone.utc), False),   # Saturday closed
        (datetime(2026, 6, 14, 18, 0, tzinfo=timezone.utc), False),   # Sunday before 22:00
        (datetime(2026, 6, 14, 22, 5, tzinfo=timezone.utc), True),    # Sunday reopened
    ],
)
def test_weekend_close_and_reopen(dt: datetime, expected_open: bool, app_config: dict) -> None:
    clock = SessionClock(app_config)
    assert clock.is_market_open(dt) is expected_open


@pytest.mark.parametrize(
    "minute,expected_blackout",
    [
        (20, False),  # 40m before 21:00
        (30, True),   # 30m before 21:00
        (45, True),   # 15m before 21:00
        (59, True),   # 1m before 21:00
    ],
)
def test_friday_close_blackout_window(minute: int, expected_blackout: bool, app_config: dict) -> None:
    clock = SessionClock(app_config)
    dt = datetime(2026, 6, 12, 20, minute, tzinfo=timezone.utc)
    assert clock.is_friday_close_blackout(dt, blackout_minutes=30) is expected_blackout


@pytest.mark.parametrize(
    "hour,minute,expected_vol",
    [
        (8, 0, True),
        (8, 4, True),
        (8, 5, False),
        (13, 0, True),
        (13, 3, True),
        (13, 6, False),
    ],
)
def test_session_open_volatility_window(hour: int, minute: int, expected_vol: bool, app_config: dict) -> None:
    clock = SessionClock(app_config)
    dt = datetime(2026, 6, 10, hour, minute, tzinfo=timezone.utc)
    assert clock.is_session_open_volatility_window(dt, window_minutes=5) is expected_vol


def test_economic_calendar_contains_nfp_fomc_cpi(app_config: dict) -> None:
    cal = EconomicCalendar(app_config)
    events = cal.get_high_impact_events(
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc),
    )
    titles = [e.title for e in events]
    assert sum("NFP" in t for t in titles) == 12
    assert sum("FOMC" in t for t in titles) == 8
    assert sum("CPI" in t for t in titles) == 12
    assert sum("ECB" in t for t in titles) == 12
    assert sum("BoE" in t for t in titles) == 12
    assert sum("BoJ" in t for t in titles) == 8


@pytest.mark.parametrize("offset_min,expected", [(-45, False), (-30, True), (0, True), (25, True), (31, False)])
def test_economic_event_blackout_offsets(offset_min: int, expected: bool, app_config: dict) -> None:
    cal = EconomicCalendar(app_config)
    cal.clear_events()
    ev_time = datetime(2026, 6, 5, 13, 30, tzinfo=timezone.utc)
    cal.add_event(EconomicEvent("US NFP", "USD", "HIGH", ev_time))
    in_b, _ = cal.is_in_blackout(ev_time + timedelta(minutes=offset_min))
    assert in_b is expected
