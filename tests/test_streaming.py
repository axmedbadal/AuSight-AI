"""Tests for OANDA practice pricing stream parsing, cache, runner, and orchestrator wiring."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from data_collector import DataCollector
from price_streamer import (
    OandaPriceStreamer,
    PriceStreamRunner,
    PriceTick,
    StreamingPriceCache,
    create_stream_runner,
    parse_price_message,
)
from trading_orchestrator import TradingOrchestrator


def test_parse_price_message_and_validation() -> None:
    raw = json.dumps(
        {
            "type": "PRICE",
            "instrument": "EUR_USD",
            "time": "2026-06-10T14:30:00.000000000Z",
            "bids": [{"price": "1.10000"}],
            "asks": [{"price": "1.10020"}],
        }
    )
    tick = parse_price_message(raw)
    assert tick is not None
    assert tick.symbol == "EUR_USD"
    assert tick.mid == pytest.approx(1.1001)
    assert tick.timestamp == datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)

    assert parse_price_message("not json") is None
    assert parse_price_message({"type": "HEARTBEAT"}) is None
    assert parse_price_message({"type": "PRICE", "instrument": "EUR_USD", "bids": [], "asks": []}) is None
    assert (
        parse_price_message(
            {"type": "PRICE", "instrument": "EUR_USD", "bids": [{"price": "1.2"}], "asks": [{"price": "1.1"}]}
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


class _FakeContent:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = lines

    def __aiter__(self):
        self._iter = iter(self._lines)
        return self

    async def __anext__(self) -> bytes:
        try:
            return next(self._iter)
        except StopIteration:
            raise StopAsyncIteration from None


class _FakeResponse:
    def __init__(self, lines: list[bytes]) -> None:
        self.content = _FakeContent(lines)

    def raise_for_status(self) -> None:
        return None

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False


class _FakeSession:
    def __init__(self, lines: list[bytes]) -> None:
        self.lines = lines
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, **kwargs):
        self.calls.append((url, kwargs))
        return _FakeResponse(self.lines)


def test_streamer_consume_updates_cache_and_uses_practice_endpoint() -> None:
    lines = [
        b'{"type":"HEARTBEAT"}\n',
        json.dumps(
            {
                "type": "PRICE",
                "instrument": "XAU_USD",
                "time": "2026-06-10T14:30:00Z",
                "bids": [{"price": "2649.5"}],
                "asks": [{"price": "2650.5"}],
            }
        ).encode()
        + b"\n",
    ]
    cache = StreamingPriceCache()
    streamer = OandaPriceStreamer("acct-1", "tok", ["XAU_USD"], cache=cache)
    session = _FakeSession(lines)
    count = asyncio.run(streamer.consume(session))
    assert count == 1
    assert cache.latest("XAU_USD") is not None
    assert cache.latest_mid("XAU_USD") == pytest.approx(2650.0)
    url, kwargs = session.calls[0]
    assert url == "https://stream-fxpractice.oanda.com/v3/accounts/acct-1/pricing/stream"
    assert kwargs["headers"]["Authorization"] == "Bearer tok"
    assert kwargs["params"]["instruments"] == "XAU_USD"


def test_stream_runner_starts_and_stops_cleanly() -> None:
    class _IdleStreamer(OandaPriceStreamer):
        async def run(self, stop_event=None) -> None:
            assert stop_event is not None
            await stop_event.wait()

    runner = PriceStreamRunner(_IdleStreamer("acct", "key", ["EUR_USD"]))
    runner.start()
    assert runner.is_running is True
    runner.stop(timeout=3.0)
    assert runner.is_running is False


def test_create_stream_runner_requires_credentials_and_enabled_flag(app_config: dict) -> None:
    app_config["oanda_api_key"] = ""
    app_config["oanda_account_id"] = ""
    assert create_stream_runner(app_config) is None
    app_config["oanda_api_key"] = "k"
    app_config["oanda_account_id"] = "a"
    app_config["streaming"]["enabled"] = False
    assert create_stream_runner(app_config) is None
    app_config["streaming"]["enabled"] = True
    runner = create_stream_runner(app_config)
    assert runner is not None
    assert runner.streamer.stream_url.endswith("/a/pricing/stream")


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
