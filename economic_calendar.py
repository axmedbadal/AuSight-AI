"""In-memory and RSS-backed economic event calendar for high-impact FX/Gold releases."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import feedparser

logger = logging.getLogger(__name__)

FOREX_FACTORY_RSS_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.xml"


@dataclass(frozen=True)
class EconomicEvent:
    """Scheduled macroeconomic event."""

    title: str
    currency: str
    impact: str  # "HIGH", "MEDIUM", "LOW"
    timestamp_utc: datetime
    source: str = "schedule"
    forecast: str = ""
    previous: str = ""


def _first_friday_of_month(year: int, month: int) -> datetime:
    day = 1
    while datetime(year, month, day, tzinfo=timezone.utc).weekday() != 4:
        day += 1
    return datetime(year, month, day, 13, 30, tzinfo=timezone.utc)


def _third_wednesday_of_month(year: int, month: int) -> datetime:
    first = datetime(year, month, 1, tzinfo=timezone.utc)
    offset = (2 - first.weekday()) % 7
    day = 1 + offset + 14
    return datetime(year, month, day, 18, 0, tzinfo=timezone.utc)


class EconomicCalendar:
    """Tracks high-impact releases (NFP, CPI, FOMC, ECB, BoE, BoJ) and blackout windows."""

    # 8 standard FOMC months (Jan, Mar, May, Jun, Jul, Sep, Nov, Dec)
    FOMC_MONTHS = (1, 3, 5, 6, 7, 9, 11, 12)
    BOJ_MONTHS = (1, 3, 4, 6, 7, 9, 10, 12)

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        ev_cfg = (config or {}).get("economic_events", {})
        self.blackout_before_min: int = int(ev_cfg.get("blackout_minutes_before", 30))
        self.blackout_after_min: int = int(ev_cfg.get("blackout_minutes_after", 30))
        self._events: list[EconomicEvent] = []
        self._loaded_years: set[int] = set()
        now = datetime.now(timezone.utc)
        self.ensure_year_loaded(now.year)

    def ensure_year_loaded(self, year: int) -> None:
        """Populate baseline deterministic NFP/CPI/FOMC/ECB/BoE/BoJ schedule for ``year``."""
        if year in self._loaded_years:
            return
        self._loaded_years.add(year)
        for month in range(1, 13):
            # NFP: first Friday 13:30 UTC
            self._events.append(
                EconomicEvent(
                    title="US Non-Farm Payrolls (NFP)",
                    currency="USD",
                    impact="HIGH",
                    timestamp_utc=_first_friday_of_month(year, month),
                    source="builtin_schedule",
                )
            )
            # US CPI: approx 13th of each month (shift weekend to weekday) 13:30 UTC
            cpi_dt = datetime(year, month, 13, 13, 30, tzinfo=timezone.utc)
            if cpi_dt.weekday() == 5:
                cpi_dt += timedelta(days=2)
            elif cpi_dt.weekday() == 6:
                cpi_dt += timedelta(days=1)
            self._events.append(
                EconomicEvent(
                    title="US CPI",
                    currency="USD",
                    impact="HIGH",
                    timestamp_utc=cpi_dt,
                    source="builtin_schedule",
                )
            )
            # ECB rate decision: first Thursday 12:15 UTC
            first_day = datetime(year, month, 1, tzinfo=timezone.utc)
            ecb_offset = (3 - first_day.weekday()) % 7
            self._events.append(
                EconomicEvent(
                    title="ECB Interest Rate Decision",
                    currency="EUR",
                    impact="HIGH",
                    timestamp_utc=datetime(year, month, 1 + ecb_offset, 12, 15, tzinfo=timezone.utc),
                    source="builtin_schedule",
                )
            )
            # BoE rate decision: first Thursday 11:00 UTC
            self._events.append(
                EconomicEvent(
                    title="BoE Interest Rate Decision",
                    currency="GBP",
                    impact="HIGH",
                    timestamp_utc=datetime(year, month, 1 + ecb_offset, 11, 0, tzinfo=timezone.utc),
                    source="builtin_schedule",
                )
            )
            if month in self.FOMC_MONTHS:
                self._events.append(
                    EconomicEvent(
                        title="FOMC Rate Decision",
                        currency="USD",
                        impact="HIGH",
                        timestamp_utc=_third_wednesday_of_month(year, month),
                        source="builtin_schedule",
                    )
                )
            if month in self.BOJ_MONTHS:
                self._events.append(
                    EconomicEvent(
                        title="BoJ Policy Rate Decision",
                        currency="JPY",
                        impact="HIGH",
                        timestamp_utc=datetime(year, month, 18 if month != 2 else 17, 3, 0, tzinfo=timezone.utc),
                        source="builtin_schedule",
                    )
                )

    def add_event(self, event: EconomicEvent) -> None:
        """Register a custom or externally fetched event."""
        self._events.append(event)

    def clear_events(self) -> None:
        """Clear all registered events (primarily for deterministic testing)."""
        self._events.clear()
        self._loaded_years.clear()

    def refresh_from_forex_factory(self, url: str = FOREX_FACTORY_RSS_URL, timeout: int = 10) -> int:
        """Fetch live high-impact weekly events from Forex Factory XML/RSS feed."""
        try:
            parsed = feedparser.parse(url)
            added = 0
            for entry in getattr(parsed, "entries", []):
                impact = str(entry.get("impact", "") or entry.get("ff_impact", "")).upper()
                if "HIGH" not in impact:
                    continue
                title = str(entry.get("title", "Economic Release"))
                currency = str(entry.get("country", "USD") or entry.get("currency", "USD")).upper()[:3]
                published = entry.get("published_parsed") or entry.get("updated_parsed")
                if published is None:
                    continue
                ts = datetime(
                    int(published[0]),
                    int(published[1]),
                    int(published[2]),
                    int(published[3]),
                    int(published[4]),
                    int(published[5]),
                    tzinfo=timezone.utc,
                )
                self._events.append(
                    EconomicEvent(
                        title=title,
                        currency=currency,
                        impact="HIGH",
                        timestamp_utc=ts,
                        source="forex_factory_rss",
                    )
                )
                added += 1
            return added
        except Exception as exc:
            logger.warning("Forex Factory calendar refresh failed (using schedule fallback): %s", exc)
            return 0

    @staticmethod
    def _ensure_utc(dt: datetime | None) -> datetime:
        if dt is None:
            return datetime.now(timezone.utc)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def get_high_impact_events(self, start: datetime, end: datetime) -> list[EconomicEvent]:
        """Return all HIGH impact events between ``start`` and ``end``."""
        s = self._ensure_utc(start)
        e = self._ensure_utc(end)
        self.ensure_year_loaded(s.year)
        self.ensure_year_loaded(e.year)
        return sorted(
            [ev for ev in self._events if ev.impact.upper() == "HIGH" and s <= ev.timestamp_utc <= e],
            key=lambda x: x.timestamp_utc,
        )

    def is_in_blackout(
        self,
        dt: datetime | None = None,
        before_minutes: int | None = None,
        after_minutes: int | None = None,
    ) -> tuple[bool, EconomicEvent | None]:
        """Return ``(True, event)`` if ``dt`` falls inside a high-impact event blackout window."""
        ts = self._ensure_utc(dt)
        self.ensure_year_loaded(ts.year)
        before = timedelta(minutes=before_minutes if before_minutes is not None else self.blackout_before_min)
        after = timedelta(minutes=after_minutes if after_minutes is not None else self.blackout_after_min)
        for ev in self._events:
            if ev.impact.upper() != "HIGH":
                continue
            if ev.timestamp_utc - before <= ts <= ev.timestamp_utc + after:
                return True, ev
        return False, None

    def days_to_next_event(self, keyword: str, dt: datetime | None = None) -> float:
        """Return days until next event matching ``keyword`` (e.g. ``'NFP'`` or ``'FOMC'``)."""
        ts = self._ensure_utc(dt)
        self.ensure_year_loaded(ts.year)
        self.ensure_year_loaded(ts.year + 1)
        kw = keyword.lower()
        future = [
            ev.timestamp_utc
            for ev in self._events
            if kw in ev.title.lower() and ev.timestamp_utc >= ts
        ]
        if not future:
            return 30.0
        nearest = min(future)
        return max(0.0, (nearest - ts).total_seconds() / 86400.0)
