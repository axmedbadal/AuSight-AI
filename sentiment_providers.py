"""Multi-provider forex & gold news sentiment feeds with priority failover."""

from __future__ import annotations

import html
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import feedparser
import requests

logger = logging.getLogger(__name__)

_MAX_FEED_BYTES = 5 * 1024 * 1024
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_MAX_RETRIES = 2
_RETRY_BACKOFF_SECONDS = 1.5
_CACHE_MAX_AGE_SECONDS = 4 * 60 * 60  # cached headlines remain usable for 4 hours

_PUBLISHED_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%m-%d-%Y %I:%M%p",
    "%a, %d %b %Y %H:%M:%S %z",
    "%a, %d %b %Y %H:%M:%S %Z",
)


def _clean_feed_text(value: Any, max_len: int) -> str:
    if value is None:
        return ""
    text = _TAG_RE.sub(" ", html.unescape(str(value)))
    return _WS_RE.sub(" ", text).strip()[:max_len]


def _parse_feed_datetime(value: Any) -> datetime | None:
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
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        pass
    for fmt in _PUBLISHED_FORMATS:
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


def _entry_get(entry: Any, key: str, default: Any = None) -> Any:
    if isinstance(entry, dict):
        return entry.get(key, default)
    getter = getattr(entry, "get", None)
    if callable(getter):
        try:
            return getter(key, default)
        except Exception:
            return default
    return default


def _parse_rss_entry(entry: Any, provider_name: str, now_utc: datetime | None = None) -> NewsItem | None:
    """Normalize one feed entry, returning ``None`` for malformed/drifted records."""
    if entry is None or isinstance(entry, (str, bytes, int, float)):
        return None
    title = _clean_feed_text(_entry_get(entry, "title"), 500)
    if not title:
        return None

    summary_raw = _entry_get(entry, "summary") or _entry_get(entry, "description") or _entry_get(entry, "subtitle")
    if not summary_raw:
        content = _entry_get(entry, "content")
        if isinstance(content, list) and content:
            first = content[0]
            summary_raw = _entry_get(first, "value") if not isinstance(first, str) else first
        elif isinstance(content, dict):
            summary_raw = content.get("value")
        elif isinstance(content, str):
            summary_raw = content
    summary = _clean_feed_text(summary_raw, 1000)

    ts = None
    for key in ("published_parsed", "updated_parsed", "published", "updated", "created"):
        ts = _parse_feed_datetime(_entry_get(entry, key))
        if ts is not None:
            break
    if ts is None:
        ts = now_utc or datetime.now(timezone.utc)

    link = _entry_get(entry, "link") or ""
    if not link:
        links = _entry_get(entry, "links")
        if isinstance(links, list) and links:
            first_link = links[0]
            if isinstance(first_link, dict):
                link = first_link.get("href") or first_link.get("url") or ""
    url = str(link).strip()[:2000] if link else ""
    return NewsItem(title=title, summary=summary, source=provider_name, published_utc=ts, url=url)


# Keyless public RSS feeds verified live in December 2026. The former DailyFX feed
# now returns HTTP 403/timeouts and the Forex Factory weekly XML is consumed by
# ``EconomicCalendar.refresh_from_forex_factory`` instead of the headline scraper.
RSS_FEEDS: dict[str, str] = {
    "fxstreet_rss": "https://www.fxstreet.com/rss/news",
    "investing_rss": "https://www.investing.com/rss/news_1.rss",
    "marketwatch_rss": "http://feeds.marketwatch.com/marketwatch/topstories/",
}


@dataclass(frozen=True)
class NewsItem:
    """Normalized news headline from a free RSS feed."""

    title: str
    summary: str
    source: str
    published_utc: datetime
    url: str = ""


def _cache_path(config: dict[str, Any] | None) -> Path:
    data_dir = (config or {}).get("data_dir", "data")
    return Path(data_dir) / "sentiment_cache.json"


class SentimentFeedCache:
    """Persistent, timestamped cache of the last successful per-provider headlines.

    Used only as a graceful degradation layer: when every live provider fails
    (rate-limit, network, 429), the most recent cached headlines are served so
    sentiment analysis is not reduced to an empty vector.
    """

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.path = _cache_path(config)
        self._entries: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        try:
            if not self.path.exists():
                return
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._entries = raw
        except Exception as exc:
            logger.warning("Sentiment cache load failed (%s); starting empty", exc)
            self._entries = {}

    def _persist(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._entries, default=str), encoding="utf-8")
        except Exception as exc:
            logger.warning("Sentiment cache persist failed: %s", exc)

    def get(self, provider_name: str, max_age_seconds: int = _CACHE_MAX_AGE_SECONDS) -> list[NewsItem]:
        entry = self._entries.get(provider_name)
        if not entry:
            return []
        fetched_at = entry.get("fetched_at")
        if fetched_at is None:
            return []
        try:
            fetched = datetime.fromisoformat(str(fetched_at).replace("Z", "+00:00"))
            if fetched.tzinfo is None:
                fetched = fetched.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            return []
        if (datetime.now(timezone.utc) - fetched).total_seconds() > max_age_seconds:
            return []
        items_raw = entry.get("items") or []
        items: list[NewsItem] = []
        for it in items_raw:
            try:
                items.append(
                    NewsItem(
                        title=str(it.get("title", "")),
                        summary=str(it.get("summary", "")),
                        source=str(it.get("source", provider_name)),
                        published_utc=datetime.fromisoformat(str(it.get("published_utc"))),
                        url=str(it.get("url", "")),
                    )
                )
            except Exception:
                continue
        return items

    def store(self, provider_name: str, items: list[NewsItem]) -> None:
        self._entries[provider_name] = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "items": [
                {
                    "title": it.title,
                    "summary": it.summary,
                    "source": it.source,
                    "published_utc": it.published_utc.isoformat(),
                    "url": it.url,
                }
                for it in items
            ],
        }
        self._persist()


class SentimentProviderManager:
    """Fetches forex & gold headlines across free RSS feeds."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.config = config or {}
        self.providers_cfg: dict[str, Any] = self.config.get("sentiment_providers", {})
        self.session = session or requests.Session()
        self.cache = SentimentFeedCache(self.config)

    def _is_enabled(self, name: str, default: bool = True) -> bool:
        cfg = self.providers_cfg.get(name, {})
        return bool(cfg.get("enabled", default))

    def _fetch_once(self, provider_name: str, limit: int = 20) -> list[NewsItem]:
        url = RSS_FEEDS.get(provider_name)
        if not url or not self._is_enabled(provider_name):
            return []
        try:
            timeout = float(self.providers_cfg.get(provider_name, {}).get("timeout", 15))
            resp = self.session.get(url, timeout=timeout)
            resp.raise_for_status()
            content = getattr(resp, "content", b"") or b""
            if isinstance(content, str):
                content = content.encode("utf-8", errors="ignore")
            if not content or not content.strip():
                logger.warning("RSS provider %s returned empty payload", provider_name)
                return []
            if len(content) > _MAX_FEED_BYTES:
                logger.warning("RSS provider %s payload exceeds %d bytes; skipping", provider_name, _MAX_FEED_BYTES)
                return []
            parsed = feedparser.parse(content)
            entries = getattr(parsed, "entries", None)
            if not isinstance(entries, (list, tuple)):
                return []
            now = datetime.now(timezone.utc)
            items: list[NewsItem] = []
            for entry in entries[: max(1, int(limit))]:
                item = _parse_rss_entry(entry, provider_name, now_utc=now)
                if item is not None:
                    items.append(item)
            return items
        except Exception as exc:
            logger.warning("RSS provider %s failed: %s", provider_name, exc)
            return []

    def fetch_rss(self, provider_name: str, limit: int = 20) -> list[NewsItem]:
        """Fetch and parse a single RSS provider with retry, cache, and fallback."""
        items = self._fetch_once(provider_name, limit=limit)
        if items:
            try:
                self.cache.store(provider_name, items)
            except Exception:
                pass
            return items
        # Transient failure: retry once after a short backoff.
        for attempt in range(1, _MAX_RETRIES + 1):
            time.sleep(_RETRY_BACKOFF_SECONDS * attempt)
            items = self._fetch_once(provider_name, limit=limit)
            if items:
                try:
                    self.cache.store(provider_name, items)
                except Exception:
                    pass
                return items
        # All live attempts failed: degrade to cached headlines if available.
        cached = self.cache.get(provider_name)
        if cached:
            logger.info("RSS provider %s unavailable; serving %d cached headlines", provider_name, len(cached))
        return cached

    def fetch_all(self, limit_per_provider: int = 15) -> list[NewsItem]:
        """Collect headlines from all enabled providers ordered by priority.

        Falls back to the persistent cache for any provider that is completely
        unavailable, so transient outages do not wipe sentiment signal.
        """
        ordered = sorted(
            RSS_FEEDS.keys(),
            key=lambda k: int(self.providers_cfg.get(k, {}).get("priority", 5)),
        )
        all_items: list[NewsItem] = []
        for provider in ordered:
            all_items.extend(self.fetch_rss(provider, limit=limit_per_provider))
        return all_items
