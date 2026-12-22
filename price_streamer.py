"""OANDA v20 streaming pricing consumer with a thread-safe latest-tick cache.

Read-only market data only: the streaming endpoint used here is the OANDA practice
pricing stream. No order endpoint exists anywhere in this module.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ausight_ai.core.config import normalize_symbol

logger = logging.getLogger(__name__)

# Practice pricing stream (read-only). Intentionally no live/trade endpoint constant.
OANDA_PRACTICE_STREAM_BASE = "wss://stream-fxpractice.oanda.com/v3/accounts"
OANDA_PRACTICE_STREAM_HTTP_BASE = "https://stream-fxpractice.oanda.com/v3/accounts"


@dataclass(frozen=True)
class PriceTick:
    """One normalized bid/ask tick from the OANDA pricing stream."""

    symbol: str
    bid: float
    ask: float
    timestamp: datetime

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0

    @property
    def spread_bps(self) -> float:
        mid = self.mid
        if mid <= 0:
            return 0.0
        return ((self.ask - self.bid) / mid) * 10000.0


def parse_price_message(payload: str | dict[str, Any]) -> PriceTick | None:
    """Parse one OANDA ``PRICE`` stream message; returns ``None`` for heartbeats/invalid data."""
    if isinstance(payload, (bytes, bytearray)):
        try:
            payload = payload.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(payload, str):
        text = payload.strip()
        if not text:
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
    elif isinstance(payload, dict):
        data = payload
    else:
        return None

    if not isinstance(data, dict) or data.get("type") != "PRICE":
        return None
    instrument = data.get("instrument")
    bids = data.get("bids") or []
    asks = data.get("asks") or []
    try:
        bid = float(bids[0]["price"])
        ask = float(asks[0]["price"])
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    if not instrument or bid <= 0 or ask <= 0 or ask < bid:
        return None

    ts_raw = str(data.get("time", "") or "").strip()
    timestamp: datetime | None = None
    try:
        match = re.match(
            r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$", ts_raw
        )
        if match:
            base, frac, tz_part = match.group(1), match.group(2) or "", match.group(3) or "Z"
            if frac:
                frac = "." + (frac[1:] + "000000")[:6]
            tz_norm = "+00:00" if tz_part == "Z" else tz_part
            if len(tz_norm) == 5 and tz_norm[0] in "+-":  # +0100 -> +01:00
                tz_norm = tz_norm[:3] + ":" + tz_norm[3:]
            timestamp = datetime.fromisoformat(base + frac + tz_norm)
        else:
            timestamp = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        timestamp = timestamp.astimezone(timezone.utc)
    except ValueError:
        timestamp = datetime.now(timezone.utc)
    return PriceTick(symbol=normalize_symbol(str(instrument)), bid=bid, ask=ask, timestamp=timestamp)


class StreamingPriceCache:
    """Thread-safe store of the most recent streaming tick per symbol."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ticks: dict[str, PriceTick] = {}

    def update(self, tick: PriceTick) -> None:
        with self._lock:
            self._ticks[tick.symbol] = tick

    def latest(self, symbol: str) -> PriceTick | None:
        with self._lock:
            return self._ticks.get(normalize_symbol(symbol))

    def latest_mid(
        self,
        symbol: str,
        max_age_seconds: float | None = None,
        now_utc: datetime | None = None,
    ) -> float | None:
        tick = self.latest(symbol)
        if tick is None:
            return None
        if max_age_seconds is not None:
            now = now_utc or datetime.now(timezone.utc)
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            age = (now - tick.timestamp).total_seconds()
            if age > max_age_seconds or age < -max_age_seconds:
                return None
        return tick.mid

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                sym: {
                    "bid": tick.bid,
                    "ask": tick.ask,
                    "mid": tick.mid,
                    "spread_bps": tick.spread_bps,
                    "timestamp": tick.timestamp.isoformat(),
                }
                for sym, tick in self._ticks.items()
            }

    def clear(self) -> None:
        with self._lock:
            self._ticks.clear()


class OandaPriceStreamer:
    """Read-only OANDA v20 streaming pricing consumer (newline-delimited HTTP stream)."""

    def __init__(
        self,
        account_id: str,
        api_key: str,
        instruments: list[str],
        cache: StreamingPriceCache | None = None,
        base_url: str = OANDA_PRACTICE_STREAM_HTTP_BASE,
        reconnect_seconds: float = 2.0,
        max_reconnect_seconds: float = 30.0,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.account_id = account_id
        self.api_key = api_key
        self.instruments = [normalize_symbol(s) for s in instruments]
        self.cache = cache or StreamingPriceCache()
        self.base_url = base_url.rstrip("/")
        self.reconnect_seconds = max(0.05, float(reconnect_seconds))
        self.max_reconnect_seconds = max(self.reconnect_seconds, float(max_reconnect_seconds))
        self.timeout_seconds = max(1.0, float(timeout_seconds))

    @property
    def stream_url(self) -> str:
        return f"{self.base_url}/{self.account_id}/pricing/stream"

    async def consume(self, session: Any, stop_event: asyncio.Event | None = None) -> int:
        """Consume one stream connection until closed or ``stop_event`` is set."""
        import aiohttp

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept-Datetime-Format": "RFC3339",
        }
        params = {"instruments": ",".join(self.instruments)}
        timeout = aiohttp.ClientTimeout(total=None, sock_read=self.timeout_seconds)
        received = 0
        async with session.get(self.stream_url, headers=headers, params=params, timeout=timeout) as resp:
            resp.raise_for_status()
            async for raw_line in resp.content:
                if stop_event is not None and stop_event.is_set():
                    break
                tick = parse_price_message(raw_line)
                if tick is not None:
                    self.cache.update(tick)
                    received += 1
        return received

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        """Run with exponential-backoff reconnect until stopped (cancellation-safe)."""
        import aiohttp

        stop = stop_event or asyncio.Event()
        backoff = self.reconnect_seconds
        while not stop.is_set():
            try:
                async with aiohttp.ClientSession() as session:
                    await self.consume(session, stop)
                backoff = self.reconnect_seconds
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("OANDA pricing stream disconnected (%s); reconnecting in %.1fs", exc, backoff)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(self.max_reconnect_seconds, backoff * 2.0)
                continue
            if not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass


class PriceStreamRunner:
    """Runs an ``OandaPriceStreamer`` on a daemon thread with its own asyncio loop."""

    def __init__(self, streamer: OandaPriceStreamer, cache: StreamingPriceCache | None = None) -> None:
        self.streamer = streamer
        self.cache = cache or streamer.cache
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._started = threading.Event()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._started.clear()
        self._thread = threading.Thread(target=self._run, name="ausight-price-stream", daemon=True)
        self._thread.start()
        self._started.wait(timeout=2.0)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            stop_event = asyncio.Event()
            self._stop_event = stop_event
            self._started.set()
            loop.run_until_complete(self.streamer.run(stop_event))
        except Exception as exc:
            logger.warning("Price stream thread stopped: %s", exc)
        finally:
            self._started.set()
            try:
                loop.close()
            except Exception:
                pass

    def stop(self, timeout: float = 5.0) -> None:
        loop, stop_event = self._loop, self._stop_event
        if loop is not None and stop_event is not None:
            try:
                loop.call_soon_threadsafe(stop_event.set)
            except RuntimeError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=timeout)


def create_stream_runner(
    config: dict[str, Any],
    cache: StreamingPriceCache | None = None,
) -> PriceStreamRunner | None:
    """Build a runner from config; returns ``None`` when disabled or credentials are absent."""
    stream_cfg = config.get("streaming", {}) or {}
    if not bool(stream_cfg.get("enabled", True)):
        return None
    api_key = str(config.get("oanda_api_key", "") or "")
    account_id = str(config.get("oanda_account_id", "") or "")
    if not api_key or not account_id:
        return None
    instruments = list(config.get("fx_universe", []))
    if not instruments:
        return None
    shared_cache = cache or StreamingPriceCache()
    streamer = OandaPriceStreamer(
        account_id=account_id,
        api_key=api_key,
        instruments=instruments,
        cache=shared_cache,
        reconnect_seconds=float(stream_cfg.get("reconnect_seconds", 2.0)),
        max_reconnect_seconds=float(stream_cfg.get("max_reconnect_seconds", 30.0)),
        timeout_seconds=float(stream_cfg.get("timeout_seconds", 30.0)),
    )
    return PriceStreamRunner(streamer, cache=shared_cache)
