"""Tests for DataCollector failover, FeedHealthMonitor, NewsAnalyzer, and MacroSentiment."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from data_collector import DataCollector, standardize_ohlcv
from feed_health import FeedHealthMonitor, FeedState
from macro_sentiment import MacroSentimentCollector
from news_analyzer import NewsAnalyzer
from sentiment_providers import NewsItem


def test_feed_health_defaults_to_degraded() -> None:
    fh = FeedHealthMonitor(max_stale_seconds=60.0, failure_threshold=3)
    fh.register("yahoo")
    assert fh.get_state("yahoo") == FeedState.DEGRADED
    assert fh.get_state("unregistered") == FeedState.DEGRADED
    assert not fh.is_healthy("yahoo")


def test_feed_health_transitions_healthy_stale_down() -> None:
    fh = FeedHealthMonitor(max_stale_seconds=60.0, failure_threshold=3)
    t0 = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
    fh.record_success("yahoo", latency_ms=12.5, now_utc=t0)
    assert fh.get_state("yahoo", now_utc=t0 + timedelta(seconds=10)) == FeedState.HEALTHY
    assert fh.get_state("yahoo", now_utc=t0 + timedelta(seconds=90)) == FeedState.DEGRADED

    fh.record_failure("yahoo", "429", now_utc=t0)
    fh.record_failure("yahoo", "timeout", now_utc=t0)
    assert fh.get_state("yahoo", now_utc=t0) == FeedState.DEGRADED
    fh.record_failure("yahoo", "500", now_utc=t0)
    assert fh.get_state("yahoo", now_utc=t0) == FeedState.DOWN


def test_data_collector_yahoo_429_retries_then_succeeds(app_config: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    # Focused on Yahoo retry: pin Yahoo-only priority so binance can't consume the mocked responses.
    app_config["data_source_priority"] = ["yahoo"]
    session = MagicMock()
    resp_429 = MagicMock(status_code=429)
    resp_429.raise_for_status = MagicMock(side_effect=RuntimeError("429"))
    resp_ok = MagicMock(status_code=200)
    resp_ok.raise_for_status = MagicMock()
    resp_ok.json.return_value = {
        "chart": {
            "result": [
                {
                    "timestamp": [1781100000, 1781100900],
                    "indicators": {
                        "quote": [
                            {
                                "open": [2650.0, 2651.0],
                                "high": [2655.0, 2656.0],
                                "low": [2649.0, 2650.0],
                                "close": [2654.0, 2655.0],
                                "volume": [0, 150],
                            }
                        ]
                    },
                }
            ]
        }
    }
    session.get.side_effect = [resp_429, resp_ok]

    app_config["retry_attempts"] = 2
    app_config["retry_backoff_base"] = 0.01

    collector = DataCollector(app_config, session=session)

    res = collector.collect_ohlcv("XAU_USD", timeframe="15m", count=2)
    assert res.source == "yahoo"
    assert len(res.data) == 2
    assert collector.health.is_healthy("yahoo")
    assert "GC=F" in session.get.call_args.args[0]


def test_data_collector_defaults_to_free_providers_only(app_config: dict) -> None:
    collector = DataCollector(app_config)
    assert collector.priority == ["binance", "yahoo"]
    assert set(collector.priority) <= {"binance", "yahoo"}
    assert "oanda" not in collector.priority


def test_data_collector_yahoo_chart_endpoint_parses_without_key(app_config: dict) -> None:
    session = MagicMock()
    resp = MagicMock(status_code=200)
    resp.raise_for_status = MagicMock()
    resp.json.return_value = {
        "chart": {
            "result": [
                {
                    "timestamp": [1781100000, 1781100900],
                    "indicators": {
                        "quote": [
                            {
                                "open": [2650.0, 2651.0],
                                "high": [2655.0, 2656.0],
                                "low": [2649.0, 2650.0],
                                "close": [2654.0, 2655.0],
                                "volume": [0, 150],
                            }
                        ]
                    },
                }
            ],
            "error": None,
        }
    }
    session.get.return_value = resp
    collector = DataCollector(app_config, session=session)
    res = collector.collect_ohlcv("XAU_USD", timeframe="15m", count=2)
    assert res.source == "yahoo"
    assert len(res.data) == 2
    assert float(res.data["close"].iloc[-1]) == pytest.approx(2655.0)
    assert collector.health.is_healthy("yahoo")
    assert "GC=F" in session.get.call_args.args[0]


def test_fetch_spot_frankfurter_fallback_to_yahoo(app_config: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    session = MagicMock()
    resp = MagicMock(status_code=200)
    resp.raise_for_status = MagicMock()
    resp.json.return_value = {"rates": {"EUR": 0.92}}
    session.get.return_value = resp

    collector = DataCollector(app_config, session=session)
    mid, spread = collector.fetch_spot("EUR_USD")
    assert mid == pytest.approx(1.0 / 0.92, rel=1e-6)
    assert "api.frankfurter.app" in session.get.call_args.args[0]


def test_fetch_spot_unknown_symbol_raises(app_config: dict) -> None:
    collector = DataCollector(app_config)
    with pytest.raises(RuntimeError, match="Unable to fetch spot"):
        collector.fetch_spot("CRYPTO_USD")


@pytest.mark.parametrize("symbol", ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"])
@pytest.mark.parametrize("tf", ["5m", "15m", "1h", "4h", "1d"])
def test_synthetic_ohlcv_valid_across_universe(symbol: str, tf: str) -> None:
    df = DataCollector.generate_synthetic_ohlcv(symbol, timeframe=tf, bars=60)
    clean = standardize_ohlcv(df)
    assert len(clean) == 60
    assert (clean["high"] >= clean["low"]).all()
    assert (clean["close"] > 0).all()


@pytest.mark.parametrize(
    "symbol,headline,expected_sign",
    [
        ("XAU_USD", "Gold rallies strongly on safe-haven demand and bullish surge", 1),
        ("EUR_USD", "Euro plunges on dovish ECB rate cut selloff", -1),
        ("GBP_USD", "Pound sterling rally continues after hawkish BoE vote", 1),
        ("USD_JPY", "USDJPY rallies strongly on hawkish Fed surge", 1),
        ("AUD_USD", "Aussie slump deepens amid weaker commodity prices", -1),
    ],
)
def test_news_analyzer_fx_lexicon_and_filtering(symbol: str, headline: str, expected_sign: int) -> None:
    analyzer = NewsAnalyzer()
    items = [NewsItem(title=headline, summary="", source="fxstreet_rss", published_utc=datetime.now(timezone.utc))]
    rep = analyzer.score_items(symbol, items)
    assert rep.article_count == 1
    assert rep.score * expected_sign > 0


@pytest.mark.parametrize(
    "symbol,expected_diff",
    [
        ("EUR_USD", 2.75 - 4.25),
        ("USD_JPY", 4.25 - 0.50),
        ("AUD_USD", 3.85 - 4.25),
        ("GBP_USD", 0.0),
    ],
)
def test_macro_rate_differential(symbol: str, expected_diff: float) -> None:
    assert MacroSentimentCollector.get_rate_differential(symbol) == pytest.approx(expected_diff)
