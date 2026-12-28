"""Tests for read-only dashboard candlestick/equity chart support."""

from __future__ import annotations

from typing import Any

from data_collector import DataCollector
from monitoring_system.monitoring_api import create_app


def _seed_candles(app: Any, symbol: str = "XAU_USD", bars: int = 30) -> Any:
    db = app.extensions["ausight"]["db"]
    df = DataCollector.generate_synthetic_ohlcv(symbol, "15m", bars=bars, seed=11)
    db.save_candles(symbol, "15m", df, "yahoo")
    return df


def test_dashboard_candles_api_returns_ascending_ohlcv(app_config: dict[str, Any]) -> None:
    app, _ = create_app(app_config)
    df = _seed_candles(app, "XAU_USD", bars=30)
    client = app.test_client()

    resp = client.get("/api/candles/XAU_USD?timeframe=15m&limit=10")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["symbol"] == "XAU_USD"
    assert payload["timeframe"] == "15m"
    assert payload["count"] == 10
    candles = payload["candles"]
    assert len(candles) == 10
    timestamps = [row["timestamp"] for row in candles]
    assert timestamps == sorted(timestamps)
    assert all(row["source"] == "yahoo" for row in candles)
    for field in ("open", "high", "low", "close", "volume"):
        assert all(isinstance(row[field], (int, float)) for row in candles)
    assert candles[-1]["close"] == float(df["close"].iloc[-1])

    empty = client.get("/api/candles/EUR_USD?timeframe=15m").get_json()
    assert empty["symbol"] == "EUR_USD"
    assert empty["count"] == 0
    assert empty["candles"] == []

    clamped = client.get("/api/candles/XAU_USD?timeframe=15m&limit=not-a-number").get_json()
    assert clamped["count"] == 30


def test_dashboard_html_contains_local_chart_containers(app_config: dict[str, Any]) -> None:
    app, _ = create_app(app_config)
    client = app.test_client()
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert 'id="price-chart"' in html
    assert 'id="equity-chart"' in html
    assert 'id="chart-timeframe"' in html
    assert "https://cdn" not in html.lower()
