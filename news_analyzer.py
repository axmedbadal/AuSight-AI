"""Forex & Gold news sentiment analyzer (VADER + FX keyword lexicon)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from ausight_ai.core.config import normalize_symbol
from sentiment_providers import NewsItem, SentimentProviderManager

SYMBOL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "XAU_USD": ("gold", "xau", "xauusd", "bullion", "precious metal", "safe haven", "treasury", "fed"),
    "EUR_USD": ("eur", "euro", "ecb", "lagarde", "eurozone", "eurusd", "usd", "fed"),
    "GBP_USD": ("gbp", "pound", "sterling", "boe", "bank of england", "cable", "gbpusd", "uk"),
    "USD_JPY": ("jpy", "yen", "boj", "bank of japan", "ueda", "usdjpy", "carry trade"),
    "AUD_USD": ("aud", "aussie", "rba", "australia", "commodity", "iron ore", "audusd"),
}

FX_BULLISH_TERMS: dict[str, float] = {
    "hawkish": 0.25,
    "rate hike": 0.30,
    "rally": 0.25,
    "breakout": 0.20,
    "safe-haven demand": 0.30,
    "surge": 0.25,
    "stronger": 0.15,
}

FX_BEARISH_TERMS: dict[str, float] = {
    "dovish": -0.25,
    "rate cut": -0.30,
    "selloff": -0.25,
    "plunge": -0.30,
    "recession": -0.20,
    "slump": -0.25,
    "weaker": -0.15,
}


@dataclass(frozen=True)
class SentimentReport:
    """Aggregated sentiment score for an instrument."""

    symbol: str
    score: float  # -1.0 .. +1.0
    article_count: int
    bullish_count: int
    bearish_count: int
    neutral_count: int
    source_summary: str


class NewsAnalyzer:
    """Scores forex and gold headlines using VADER + FX-specific keyword adjustments."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        provider_manager: SentimentProviderManager | None = None,
    ) -> None:
        self.config = config or {}
        self.providers = provider_manager or SentimentProviderManager(self.config)
        self._vader = SentimentIntensityAnalyzer()

    def score_text(self, text: str) -> float:
        """Score a headline/snippet in ``[-1.0, +1.0]``."""
        if not text or not text.strip():
            return 0.0
        base = float(self._vader.polarity_scores(text)["compound"])
        lowered = text.lower()
        adj = 0.0
        for phrase, weight in FX_BULLISH_TERMS.items():
            if phrase in lowered:
                adj += weight
        for phrase, weight in FX_BEARISH_TERMS.items():
            if phrase in lowered:
                adj += weight
        return max(-1.0, min(1.0, base + adj))

    def score_items(self, symbol: str, items: list[NewsItem]) -> SentimentReport:
        """Compute symbol-filtered sentiment across supplied ``NewsItem`` objects."""
        norm = normalize_symbol(symbol)
        keywords = SYMBOL_KEYWORDS.get(norm, ())
        matched_scores: list[float] = []

        for item in items:
            text = f"{item.title} {item.summary}".strip()
            lowered = text.lower()
            if keywords and not any(kw in lowered for kw in keywords):
                continue
            matched_scores.append(self.score_text(text))

        if not matched_scores:
            return SentimentReport(
                symbol=norm,
                score=0.0,
                article_count=0,
                bullish_count=0,
                bearish_count=0,
                neutral_count=0,
                source_summary="no_matching_news",
            )

        bull = sum(1 for s in matched_scores if s >= 0.15)
        bear = sum(1 for s in matched_scores if s <= -0.15)
        neut = len(matched_scores) - bull - bear
        mean_score = float(sum(matched_scores) / len(matched_scores))
        return SentimentReport(
            symbol=norm,
            score=max(-1.0, min(1.0, mean_score)),
            article_count=len(matched_scores),
            bullish_count=bull,
            bearish_count=bear,
            neutral_count=neut,
            source_summary=f"{len(matched_scores)} headlines",
        )

    def analyze_symbol(self, symbol: str, items: list[NewsItem] | None = None) -> SentimentReport:
        """Fetch live headlines (if ``items`` not provided) and return ``SentimentReport``."""
        news_items = items if items is not None else self.providers.fetch_all()
        return self.score_items(symbol, news_items)
