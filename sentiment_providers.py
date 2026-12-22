"""Multi-provider forex & gold news sentiment feeds with priority failover."""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import feedparser
import requests

logger = logging.getLogger(__name__)

_MAX_FEED_BYTES = 5 * 1024 * 1024
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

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


RSS_FEEDS: dict[str, str] = {
    "dailyfx_rss": "https://www.dailyfx.com/feeds/forex-market-news",
    "fxstreet_rss": "https://www.fxstreet.com/rss/news",
    "investing_rss": "https://www.investing.com/rss/news_1.rss",
    "forex_factory_calendar": "https://nfs.faireconomy.media/ff_calendar_thisweek.xml",
}


@dataclass(frozen=True)
class NewsItem:
    """Normalized news headline from RSS or NewsAPI."""

    title: str
    summary: str
    source: str
    published_utc: datetime
    url: str = ""


class SentimentProviderManager:
    """Fetches forex & gold headlines across RSS feeds and optional NewsAPI."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.config = config or {}
        self.providers_cfg: dict[str, Any] = self.config.get("sentiment_providers", {})
        self.session = session or requests.Session()

    def _is_enabled(self, name: str, default: bool = True) -> bool:
        cfg = self.providers_cfg.get(name, {})
        return bool(cfg.get("enabled", default))

    def fetch_rss(self, provider_name: str, limit: int = 20) -> list[NewsItem]:
        """Fetch and parse a single RSS provider with schema-drift tolerance."""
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
            if getattr(parsed, "bozo", False):
                logger.warning(
                    "RSS provider %s returned malformed feed (%s); attempting lenient parse",
                    provider_name,
                    getattr(parsed, "bozo_exception", "unknown"),
                )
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

    def fetch_newsapi(self, query: str = "forex OR gold XAUUSD OR federal reserve", limit: int = 20) -> list[NewsItem]:
        """Fetch headlines from NewsAPI.org when explicitly enabled with an API key."""
        cfg = self.providers_cfg.get("newsapi", {})
        api_key = str(cfg.get("api_key") or self.config.get("newsapi_key") or "")
        if not cfg.get("enabled", False) or not api_key or api_key == "your_newsapi_key_here":
            return []
        timeout = float(cfg.get("timeout", 15))
        try:
            resp = self.session.get(
                "https://newsapi.org/v2/everything",
                params={"q": query, "language": "en", "sortBy": "publishedAt", "pageSize": limit, "apiKey": api_key},
                timeout=timeout,
            )
            resp.raise_for_status()
            articles = resp.json().get("articles", [])
            items: list[NewsItem] = []
            for art in articles:
                pub_str = art.get("publishedAt", "")
                try:
                    ts = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                except ValueError:
                    ts = datetime.now(timezone.utc)
                items.append(
                    NewsItem(
                        title=str(art.get("title", "")).strip(),
                        summary=str(art.get("description", "") or "").strip(),
                        source="newsapi",
                        published_utc=ts,
                        url=str(art.get("url", "")),
                    )
                )
            return [i for i in items if i.title]
        except Exception as exc:
            logger.warning("NewsAPI fetch failed: %s", exc)
            return []

    def fetch_all(self, limit_per_provider: int = 15) -> list[NewsItem]:
        """Collect headlines from all enabled providers ordered by priority."""
        ordered = sorted(
            RSS_FEEDS.keys(),
            key=lambda k: int(self.providers_cfg.get(k, {}).get("priority", 5)),
        )
        all_items: list[NewsItem] = []
        for provider in ordered:
            all_items.extend(self.fetch_rss(provider, limit=limit_per_provider))
        all_items.extend(self.fetch_newsapi(limit=limit_per_provider))
        return all_items
