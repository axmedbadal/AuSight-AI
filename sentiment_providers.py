"""Multi-provider forex & gold news sentiment feeds with priority failover."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import feedparser
import requests

logger = logging.getLogger(__name__)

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
        """Fetch and parse a single RSS provider."""
        url = RSS_FEEDS.get(provider_name)
        if not url or not self._is_enabled(provider_name):
            return []
        try:
            parsed = feedparser.parse(url)
            items: list[NewsItem] = []
            for entry in getattr(parsed, "entries", [])[:limit]:
                published = entry.get("published_parsed") or entry.get("updated_parsed")
                ts = datetime(*published[:6], tzinfo=timezone.utc) if published else datetime.now(timezone.utc)
                items.append(
                    NewsItem(
                        title=str(entry.get("title", "")).strip(),
                        summary=str(entry.get("summary", "") or entry.get("description", "")).strip(),
                        source=provider_name,
                        published_utc=ts,
                        url=str(entry.get("link", "")),
                    )
                )
            return [i for i in items if i.title]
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
