"""Tests for free price poller (Frankfurter.app + Yahoo fallback), cache, and orchestrator wiring."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from data_collector import DataCollector
from price_streamer import (
    FreePricePoller,
    PriceTick,
    StreamingPriceCache,
    create_price_poller,
    parse_price_message,
)
from trading_orchestrator import TradingOrchestrator


def test_parse_price_message_and_validation() -> None:
    raw = json.dumps(
        {
            "type": "PRICE",
            "instrument": "EUR_USD",
            "time": "2026-06-10T14:30:00.000000000Z",
            "bid": "1.10000",
            "ask": "1.10020",
        }
    )
    tick = parse_price_message(raw)
    assert tick is not None
    assert tick.symbol == "EUR_USD"
    assert tick.mid == pytest.approx(1.1001)
    assert tick.timestamp == datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)

    assert parse_price_message("not json") is None
    assert parse_price_message({"type": "HEARTBEAT"}) is None
    assert parse_price_message({"type": "PRICE", "instrument": "EUR_USD", "bid": None, "ask": None}) is None
    assert (
        parse_price_message(
            {"type": "PRICE", "instrument": "EUR_USD", "bid": "1.2", "ask": "1.1"}
        )
        is None
    )


def test_streaming_price_cache_freshness() -> None:
    cache = StreamingPriceCache()
    t0 = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    cache.update(PriceTick("XAU_USD", 2649.0, 2651.0, t0))
    assert cache.latest_mid("XAU_USD", max_age_seconds=60.0, now_utc=t0 + timedelta(seconds=10)) == pytest.approx(2650.0)
    assert cache.latest_mid("XAU_USD", max_age_seconds=60.0, now_utc=t0 + timedelta(seconds=90)) is None
    assert cache.latest("EUR_USD") is None
    snap = cache.snapshot()
    assert snap["XAU_USD"]["mid"] == pytest.approx(2650.0)
    cache.clear()
    assert cache.snapshot() == {}


class _IdlePoller(FreePricePoller):
    def _run(self) -> None:
        self._started.set()
        self._stop_event.wait()


def test_free_poller_starts_and_stops_cleanly(app_config: dict) -> None:
    collector = DataCollector(app_config)
    poller = FreePricePoller(collector, instruments=["EUR_USD"], poll_interval_seconds=0.5)
    poller.start()
    assert poller.is_running is True
    poller.stop(timeout=3.0)
    assert poller.is_running is False


def test_create_price_poller_requires_enabled_flag(app_config: dict) -> None:
    collector = DataCollector(app_config)
    app_config["streaming"]["enabled"] = False
    assert create_price_poller(app_config, collector) is None
    app_config["streaming"]["enabled"] = True
    poller = create_price_poller(app_config, collector)
    assert poller is not None
    assert poller.instruments == ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"]


def test_orchestrator_marks_positions_with_fresh_streaming_price(app_config: dict) -> None:
    cache = StreamingPriceCache()
    orch = TradingOrchestrator(app_config, price_cache=cache)
    t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
    orch.paper_engine.open_order("EUR_USD", "BUY", 10000.0, 1.1000, stop_loss=1.0950, take_profit=1.2000, now_utc=t0)

    now = t0 + timedelta(minutes=15)
    df = DataCollector.generate_synthetic_ohlcv("EUR_USD", "15m", bars=120, end_time_utc=now)
    # Make the bar itself not touch the stop so only the streamed tick can trigger it
    df.loc[df.index[-1], ["open", "high", "low", "close"]] = [1.1000, 1.1005, 1.0995, 1.1000]
    cache.update(PriceTick("EUR_USD", 1.0945, 1.0947, now))
    orch.run_symbol_cycle("EUR_USD", timeframe="15m", df_override=df, extra_context={"now_utc": now})
    assert len(orch.paper_engine.open_positions) == 0
    assert orch.paper_engine.closed_trades[-1].exit_reason == "stop_loss"


def test_free_poller_writes_tick_to_cache(app_config: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    collector = DataCollector(app_config)

    def fake_fetch_spot(symbol: str) -> tuple[float, float]:
        return 1.1000, 1.0

    monkeypatch.setattr(collector, "fetch_spot", fake_fetch_spot)
    cache = StreamingPriceCache()
    poller = FreePricePoller(collector, cache=cache, instruments=["EUR_USD"], poll_interval_seconds=0.05)
    poller.start()
    import time as _time

    _time.sleep(0.2)
    poller.stop(timeout=3.0)
    tick = cache.latest("EUR_USD")
    assert tick is not None
    assert tick.mid == pytest.approx(1.1000)
