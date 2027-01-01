"""Free market-data streaming price cache with a REST poller backend.

Read-only market data only. No broker order endpoint exists anywhere in this
module. Prices are populated by polling free keyless sources
(Frankfurter.app for FX spot, Yahoo Finance as fallback) and exposed through a
thread-safe ``StreamingPriceCache`` so the trading orchestrator can read a live
mid without depending on OANDA credentials.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ausight_ai.core.config import normalize_symbol

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PriceTick:
    """One normalized bid/ask tick."""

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
    """Parse a ``PRICE``-style message dict into a ``PriceTick``; ``None`` for invalid."""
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

    if not isinstance(data, dict) or data.get("type") not in ("PRICE", "tick", "quote"):
        return None
    instrument = data.get("instrument") or data.get("symbol")
    bids = data.get("bids") or []
    asks = data.get("asks") or []
    bid = None
    ask = None
    try:
        if bids and asks:
            bid = float(bids[0]["price"])
            ask = float(asks[0]["price"])
        else:
            bid = float(data.get("bid"))
            ask = float(data.get("ask"))
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    if not instrument or bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
        return None

    ts_raw = str(data.get("time", "") or data.get("timestamp", "") or "").strip()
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
            if len(tz_norm) == 5 and tz_norm[0] in "+-":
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


class FreePricePoller:
    """Polls free keyless spot sources and writes ticks into ``StreamingPriceCache``.

    Sources (tried in order): Frankfurter.app (fast, no key, FX pairs), then
    Yahoo Finance last-candle close (any symbol). Runs on a daemon thread loop
    with a configurable poll interval.
    """

    def __init__(
        self,
        collector: Any,
        cache: StreamingPriceCache | None = None,
        instruments: list[str] | None = None,
        poll_interval_seconds: float = 5.0,
    ) -> None:
        self.collector = collector
        self.cache = cache or StreamingPriceCache()
        self.instruments = [normalize_symbol(s) for s in (instruments or [])]
        self.poll_interval_seconds = max(0.5, float(poll_interval_seconds))
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._started = threading.Event()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._started.clear()
        self._thread = threading.Thread(target=self._run, name="ausight-free-price-poller", daemon=True)
        self._thread.start()
        self._started.wait(timeout=2.0)

    def _run(self) -> None:
        self._started.set()
        try:
            while not self._stop_event.is_set():
                for sym in self.instruments:
                    if self._stop_event.is_set():
                        break
                    try:
                        mid, spread_bps = self.collector.fetch_spot(sym)
                        if mid and mid > 0:
                            # Construct a symmetric tick around mid using spread_bps.
                            half = (spread_bps / 10000.0) * mid / 2.0
                            tick = PriceTick(
                                symbol=sym,
                                bid=mid - half,
                                ask=mid + half,
                                timestamp=datetime.now(timezone.utc),
                            )
                            self.cache.update(tick)
                    except Exception as exc:
                        logger.debug("Free price poll failed for %s: %s", sym, exc)
                self._stop_event.wait(self.poll_interval_seconds)
        finally:
            self._started.set()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)


def create_price_poller(
    config: dict[str, Any],
    collector: Any,
    cache: StreamingPriceCache | None = None,
) -> FreePricePoller | None:
    """Build a free price poller from config. Returns ``None`` when disabled."""
    stream_cfg = config.get("streaming", {}) or {}
    if not bool(stream_cfg.get("enabled", True)):
        return None
    instruments = list(config.get("fx_universe", []))
    if not instruments:
        return None
    shared_cache = cache or StreamingPriceCache()
    return FreePricePoller(
        collector=collector,
        cache=shared_cache,
        instruments=instruments,
        poll_interval_seconds=float(stream_cfg.get("poll_interval_seconds", 5.0)),
    )
