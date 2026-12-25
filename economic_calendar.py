"""In-memory and RSS-backed economic event calendar for high-impact FX/Gold releases."""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import feedparser
import requests

logger = logging.getLogger(__name__)

FOREX_FACTORY_RSS_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.xml"
_MAX_FEED_BYTES = 5 * 1024 * 1024
_MAX_FEED_EVENTS = 1000

_TIMESTAMP_FORMATS = (
    "%m-%d-%Y %I:%M%p",
    "%m-%d-%Y %I:%M %p",
    "%m-%d-%Y %H:%M",
    "%m-%d-%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%a, %d %b %Y %H:%M:%S %z",
    "%a, %d %b %Y %H:%M:%S %Z",
)


def _parse_feed_timestamp(value: Any) -> datetime | None:
    """Parse heterogeneous feed timestamp representations into an aware UTC datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, (tuple, list)) and len(value) >= 6:
        try:
            return datetime(
                int(value[0]), int(value[1]), int(value[2]),
                int(value[3]), int(value[4]), int(value[5]),
                tzinfo=timezone.utc,
            )
        except (TypeError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    iso_candidate = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso_candidate)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        pass
    for fmt in _TIMESTAMP_FORMATS:
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except ValueError:
            continue
    try:
        dt = parsedate_to_datetime(text)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except (TypeError, ValueError, IndexError):
        return None


def _as_mapping_lower(entry: Any) -> dict[str, Any]:
    """Return a lowercase-keyed shallow dict for mapping-like feed entries."""
    if isinstance(entry, dict):
        return {str(k).lower(): v for k, v in entry.items()}
    getter = getattr(entry, "get", None)
    if callable(getter):
        try:
            keys = list(entry.keys())  # type: ignore[arg-type]
        except Exception:
            keys = []
        return {str(k).lower(): getter(k) for k in keys}
    return {}


def _normalize_ff_entry(entry: Any) -> EconomicEvent | None:
    """Normalize a Forex Factory-style event record, tolerating renamed/missing fields."""
    data = _as_mapping_lower(entry)
    if not data:
        return None

    impact = ""
    for key in ("impact", "ff_impact", "importance", "volatility", "event_impact"):
        val = data.get(key)
        if val is not None and str(val).strip():
            impact = str(val).strip().upper()
            break
    if not any(tag in impact for tag in ("HIGH", "RED")) and impact not in {"3", "3.0"}:
        return None

    title = ""
    for key in ("title", "event", "event_title", "summary", "name"):
        val = data.get(key)
        if val is not None and str(val).strip():
            title = re.sub(r"\s+", " ", str(val)).strip()[:200]
            break
    if not title:
        return None

    currency = ""
    for key in ("country", "currency", "currency_code", "ccy"):
        val = data.get(key)
        if val is not None and str(val).strip():
            currency = str(val).strip().upper()[:3]
            break
    currency = currency if len(currency) == 3 and currency.isalpha() else "USD"

    timestamp: datetime | None = None
    for key in (
        "date", "datetime", "timestamp", "event_date", "time",
        "published_parsed", "updated_parsed", "published", "updated", "created",
    ):
        timestamp = _parse_feed_timestamp(data.get(key))
        if timestamp is not None:
            break
    if timestamp is None:
        return None

    forecast = str(data.get("forecast") or data.get("consensus") or "")[:40]
    previous = str(data.get("previous") or data.get("prior") or "")[:40]
    return EconomicEvent(
        title=title,
        currency=currency,
        impact="HIGH",
        timestamp_utc=timestamp,
        source="forex_factory_rss",
        forecast=forecast,
        previous=previous,
    )


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _parse_ff_xml_events(content: bytes | str) -> list[EconomicEvent]:
    """Parse Forex Factory weekly XML directly with ElementTree (schema drift fallback)."""
    try:
        root = ET.fromstring(content)
    except (ET.ParseError, TypeError, ValueError):
        return []
    events: list[EconomicEvent] = []
    for node in root.iter():
        if _local_name(node.tag) not in {"event", "item", "entry"}:
            continue
        record: dict[str, Any] = {}
        for child in list(node):
            text = (child.text or "").strip()
            if text:
                record[_local_name(child.tag)] = text
        if not record:
            continue
        # Real Forex Factory XML splits date (``12-22-2026``) and time (``8:30am``)
        # into sibling tags. Combine them before timestamp parsing while keeping
        # date-only rows usable (e.g. ``time`` = ``All Day``/``Tentative``).
        date_text = record.get("date")
        time_text = record.get("time")
        if date_text and time_text:
            combined = f"{date_text} {time_text}"
            if _parse_feed_timestamp(combined) is not None:
                record["date"] = combined
            elif _parse_feed_timestamp(date_text) is not None:
                record["date"] = date_text
        ev = _normalize_ff_entry(record)
        if ev is not None:
            events.append(ev)
    return events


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
        """Fetch live high-impact weekly events from Forex Factory XML/RSS feed.

        Handles both RSS-style feeds (via feedparser) and the Forex Factory weekly XML
        ``<weeklyevents><event>`` schema (via ElementTree), tolerating renamed/alternate
        tags and several timestamp formats. Existing ``forex_factory_rss`` events are
        replaced atomically; on empty or drifted payloads the builtin schedule is kept.
        """
        try:
            resp = requests.get(url, timeout=timeout)
            resp.raise_for_status()
            content = getattr(resp, "content", b"") or b""
            if isinstance(content, str):
                content = content.encode("utf-8", errors="ignore")
            if not content or not content.strip():
                logger.warning("Forex Factory feed returned empty payload; keeping schedule fallback")
                return 0
            if len(content) > _MAX_FEED_BYTES:
                logger.warning("Forex Factory feed exceeds %d bytes; keeping schedule fallback", _MAX_FEED_BYTES)
                return 0

            parsed = feedparser.parse(content)
            entries = getattr(parsed, "entries", None)
            candidates: list[Any] = list(entries) if isinstance(entries, (list, tuple)) else []
            events: list[EconomicEvent] = []
            for entry in candidates:
                ev = _normalize_ff_entry(entry)
                if ev is not None:
                    events.append(ev)
            if not events:
                events = _parse_ff_xml_events(content)

            deduped: list[EconomicEvent] = []
            seen: set[tuple[str, str, datetime]] = set()
            for ev in events:
                key = (ev.title.lower(), ev.currency, ev.timestamp_utc)
                if key in seen:
                    continue
                seen.add(key)
                deduped.append(ev)
                if len(deduped) >= _MAX_FEED_EVENTS:
                    break
            if not deduped:
                logger.warning(
                    "Forex Factory feed yielded no HIGH-impact events (possible schema drift); "
                    "keeping schedule fallback"
                )
                return 0

            self._events = [e for e in self._events if e.source != "forex_factory_rss"]
            self._events.extend(deduped)
            return len(deduped)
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
