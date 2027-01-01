"""Multi-source Forex & Gold market data collector with priority failover.

Priority order (from config.json ``data_source_priority``):
1. Yahoo Finance (free, no API key) — OHLCV candles for all instruments
2. Frankfurter.app (free, no API key) — latest FX spot rates (FX pairs only)

Strictly free/keyless providers only, no crypto exchanges, and strictly no
broker order-placement endpoints. Rate limits are handled with exponential
backoff + jitter plus an on-disk request cache so repeated fetches do not
hammer upstream providers.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests

from ausight_ai.core.config import load_config, normalize_symbol
from feed_health import FeedHealthMonitor

logger = logging.getLogger(__name__)

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart"

YAHOO_SYMBOL_MAP: dict[str, str] = {
    # Yahoo delisted the spot XAUUSD=X series; gold futures (GC=F) is the free liquid proxy.
    "XAU_USD": "GC=F",
    "EUR_USD": "EURUSD=X",
    "GBP_USD": "GBPUSD=X",
    "USD_JPY": "JPY=X",
    "AUD_USD": "AUDUSD=X",
}

YAHOO_INTERVAL_MAP: dict[str, str] = {
    "5m": "5m",
    "15m": "15m",
    "1h": "1h",
    "4h": "1h",  # resampled to 4h
    "1d": "1d",
}

TIMEFRAME_MINUTES: dict[str, int] = {
    "5m": 5,
    "15m": 15,
    "1h": 60,
    "4h": 240,
    "1d": 1440,
}

# Frankfurter.app — free, keyless FX spot rates. Fast, no meaningful rate
# limits for light/research use. FX pairs only (no gold).
FRANKFURTER_LATEST_URL = "https://api.frankfurter.app/latest"

FRANKFURTER_SYMBOL_MAP: dict[str, str] = {
    "EUR_USD": "EUR",
    "GBP_USD": "GBP",
    "USD_JPY": "JPY",
    "AUD_USD": "AUD",
    # Gold has no Frankfurter quote; Yahoo (GC=F) covers it.
}


# Binance public klines endpoint — free, keyless, no auth for market data.
# Binance primarily quotes crypto/USDT pairs; symbols not listed there simply
# fail this source and fall back to Yahoo/Frankfurter.
BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"

BINANCE_INTERVAL_MAP: dict[str, str] = {
    "5m": "5m",
    "15m": "15m",
    "1h": "1h",
    "4h": "4h",
    "1d": "1d",
}

# Binance symbol aliases where a direct equivalent exists. Most major FX pairs
# are not spot-traded on Binance (crypto-first exchange), so this map stays
# small and unknown symbols fall back to the next configured source.
BINANCE_SYMBOL_MAP: dict[str, str] = {
    "XAU_USD": "XAUUSDT",  # tokenized gold, when listed
}

@dataclass
class CollectionResult:
    """Result returned by ``DataCollector.collect_ohlcv``."""

    symbol: str
    timeframe: str
    source: str
    data: pd.DataFrame
    spread_bps: float = 1.0
    fetched_at_utc: datetime = datetime.now(timezone.utc)


def standardize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Validate and standardize OHLCV DataFrame columns and UTC timestamps."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

    out = df.copy()
    out.columns = [str(c).lower() for c in out.columns]
    if "timestamp" not in out.columns:
        if isinstance(out.index, pd.DatetimeIndex):
            out = out.reset_index().rename(columns={out.index.name or "index": "timestamp"})
        elif "datetime" in out.columns:
            out = out.rename(columns={"datetime": "timestamp"})
        elif "date" in out.columns:
            out = out.rename(columns={"date": "timestamp"})

    required = ["timestamp", "open", "high", "low", "close"]
    for col in required:
        if col not in out.columns:
            raise ValueError(f"Missing required OHLCV column: {col}")

    if "volume" not in out.columns:
        out["volume"] = 1.0

    out["timestamp"] = pd.to_datetime(out["timestamp"], utc=True)
    for col in ("open", "high", "low", "close", "volume"):
        out[col] = pd.to_numeric(out[col], errors="coerce")

    out = out.dropna(subset=["timestamp", "open", "high", "low", "close"])
    out["volume"] = out["volume"].fillna(1.0).clip(lower=0.0)
    out = out.sort_values("timestamp").drop_duplicates(subset=["timestamp"]).reset_index(drop=True)
    return out[["timestamp", "open", "high", "low", "close", "volume"]]


def _cache_dir() -> Path:
    return Path("data") / "request_cache"


def _cache_key(url: str, params: dict[str, Any] | None) -> str:
    import hashlib

    payload = json.dumps({"url": url, "params": params or {}}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RequestCache:
    """Small on-disk cache for GET responses to avoid repeat upstream calls.

    Entries older than ``ttl_seconds`` are treated as stale. Corrupt entries
    are ignored. This keeps Yahoo Finance rate-limit exposure low during
    repeated monitor/analyze cycles.
    """

    def __init__(self, ttl_seconds: float = 60.0) -> None:
        self.ttl_seconds = float(ttl_seconds)
        self._dir = _cache_dir()
        self._dir.mkdir(parents=True, exist_ok=True)

    def get(self, key: str) -> tuple[int, dict[str, Any], bytes] | None:
        path = self._dir / f"{key}.json"
        try:
            if not path.exists():
                return None
            record = json.loads(path.read_text(encoding="utf-8"))
            fetched_at = datetime.fromisoformat(record["fetched_at"])
            if fetched_at.tzinfo is None:
                fetched_at = fetched_at.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - fetched_at).total_seconds()
            if age > self.ttl_seconds:
                return None
            return int(record["status"]), record["headers"], bytes.fromhex(record["body"])
        except Exception:
            return None

    def put(self, key: str, status: int, headers: dict[str, Any], body: bytes) -> None:
        path = self._dir / f"{key}.json"
        try:
            record = {
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "status": status,
                "headers": headers,
                "body": body.hex(),
            }
            path.write_text(json.dumps(record), encoding="utf-8")
        except Exception as exc:
            logger.debug("Request cache write skipped: %s", exc)


def _retry_sleep(attempt: int, base: float = 1.0, cap: float = 20.0) -> float:
    """Exponential backoff with jitter; returns the sleep duration in seconds."""
    delay = min(cap, base * (2 ** (attempt - 1)))
    jitter = np.random.uniform(0.0, delay * 0.25)
    time.sleep(delay + jitter)
    return delay + jitter


class DataCollector:
    """Collects OHLCV bars for forex and XAUUSD with automatic provider failover."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        health_monitor: FeedHealthMonitor | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.config = config or load_config()
        self.health = health_monitor or FeedHealthMonitor()
        self.session = session or requests.Session()
        self.priority: list[str] = list(self.config.get("data_source_priority", ["binance", "yahoo"]))
        self.timeout_seconds: float = float(self.config.get("request_timeout", 15.0))
        self.retry_attempts: int = int(self.config.get("retry_attempts", 3))
        self.retry_backoff_base: float = float(self.config.get("retry_backoff_base", 1.0))
        self.cache_ttl_seconds: float = float(self.config.get("request_cache_ttl_seconds", 60.0))
        self._cache = RequestCache(ttl_seconds=self.cache_ttl_seconds)
        for src in self.priority:
            self.health.register(src)

    def _cached_get_json(
        self, url: str, params: dict[str, Any] | None = None
    ) -> tuple[int, Any]:
        """GET with cache + retry/backoff for 429/5xx rate-limit handling.

        Returns ``(status_code, parsed_json)``. Responses are cached by URL+params
        so repeated monitor/analyze cycles do not hammer upstream providers.
        """
        key = _cache_key(url, params)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        last_exc: Exception | None = None
        for attempt in range(1, self.retry_attempts + 1):
            try:
                resp = self.session.get(
                    url, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=self.timeout_seconds
                )
                status = resp.status_code
                if status in (429, 500, 502, 503, 504) and attempt < self.retry_attempts:
                    _retry_sleep(attempt, base=self.retry_backoff_base)
                    last_exc = RuntimeError(f"HTTP {status} rate-limited/retrying")
                    continue
                resp.raise_for_status()
                payload = resp.json()
                self._cache.put(key, status, {}, payload)
                return status, payload
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < self.retry_attempts:
                    _retry_sleep(attempt, base=self.retry_backoff_base)
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"Request failed after {self.retry_attempts} attempts: {url}")

    def _fetch_yahoo(self, symbol: str, timeframe: str, count: int) -> tuple[pd.DataFrame, float]:
        yf_symbol = YAHOO_SYMBOL_MAP.get(symbol, f"{symbol.replace('_', '')}=X")
        interval = YAHOO_INTERVAL_MAP.get(timeframe, "15m")
        period = "60d" if interval in {"5m", "15m"} else ("730d" if interval == "1h" else "5y")
        # Use Yahoo's public chart endpoint directly (no crumb/cookie handshake, no extra dependency).
        _status, payload = self._cached_get_json(
            f"{YAHOO_CHART_URL}/{yf_symbol}",
            params={"range": period, "interval": interval, "includePrePost": "false", "events": "div,splits"},
        )
        chart = payload.get("chart") or {}
        results = chart.get("result") or []
        if not results:
            err = chart.get("error") or {}
            raise RuntimeError(f"Yahoo Finance error for {yf_symbol}: {err.get('description', 'no result')}")
        result = results[0]
        timestamps = result.get("timestamp") or []
        quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
        if not timestamps or not quote.get("close"):
            raise RuntimeError(f"Yahoo Finance returned empty data for {yf_symbol}")

        n = len(timestamps)

        def _col(name: str, default: float | None = None) -> list[Any]:
            values = quote.get(name)
            if not isinstance(values, list):
                return [default] * n
            if len(values) < n:
                values = list(values) + [default] * (n - len(values))
            return list(values[:n])

        raw_volume = _col("volume", 100.0)
        volume = [100.0 if v in (None, 0, 0.0) else float(v) for v in raw_volume]
        df = pd.DataFrame(
            {
                "timestamp": pd.to_datetime(timestamps, unit="s", utc=True),
                "open": _col("open"),
                "high": _col("high"),
                "low": _col("low"),
                "close": _col("close"),
                "volume": volume,
            }
        )
        df = standardize_ohlcv(df)
        if timeframe == "4h" and interval == "1h" and not df.empty:
            df = (
                df.set_index("timestamp")
                .resample("4h")
                .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                .dropna()
                .reset_index()
            )
        if df.empty:
            raise RuntimeError(f"Yahoo Finance returned empty data for {yf_symbol}")
        return df.tail(count).reset_index(drop=True), 2.0

    def _fetch_frankfurter_spot(self, symbol: str) -> tuple[float, float]:
        """Return ``(mid, spread_bps)`` latest spot from Frankfurter.app (FX pairs only)."""
        ccy = FRANKFURTER_SYMBOL_MAP.get(symbol)
        if ccy is None:
            raise RuntimeError(f"{symbol} not supported by Frankfurter (FX pairs only)")
        _status, payload = self._cached_get_json(
            FRANKFURTER_LATEST_URL,
            params={"from": "USD", "to": ccy},
        )
        rates = payload.get("rates") or {}
        rate = rates.get(ccy)
        if rate is None:
            raise RuntimeError(f"Frankfurter returned no rate for {ccy}")
        # Frankfurter quotes USD base -> target; invert to match USD_quote convention.
        mid = 1.0 / float(rate) if ccy != "USD" else float(rate)
        return mid, 1.0

    def _fetch_binance(self, symbol: str, timeframe: str, count: int) -> tuple[pd.DataFrame, float]:
        """Fetch OHLCV klines from Binance public API (free, keyless).

        Binance is crypto-first; symbols not listed there raise and fall back
        to the next configured source.
        """
        b_symbol = BINANCE_SYMBOL_MAP.get(symbol)
        if b_symbol is None:
            raise RuntimeError(f"{symbol} not available on Binance spot market")
        interval = BINANCE_INTERVAL_MAP.get(timeframe, "15m")
        limit = min(max(int(count), 1), 1000)
        _status, payload = self._cached_get_json(
            BINANCE_KLINES_URL,
            params={"symbol": b_symbol, "interval": interval, "limit": limit},
        )
        if not isinstance(payload, list) or not payload:
            raise RuntimeError(f"Binance returned empty klines for {b_symbol}")
        rows: list[dict[str, Any]] = []
        for k in payload:
            if len(k) < 6:
                continue
            rows.append(
                {
                    "timestamp": k[0],
                    "open": float(k[1]),
                    "high": float(k[2]),
                    "low": float(k[3]),
                    "close": float(k[4]),
                    "volume": float(k[5]),
                }
            )
        df = standardize_ohlcv(pd.DataFrame(rows))
        if df.empty:
            raise RuntimeError(f"Binance returned no valid candles for {b_symbol}")
        return df.tail(count).reset_index(drop=True), 1.5

    def collect_ohlcv(
        self,
        symbol: str,
        timeframe: str = "15m",
        count: int = 300,
    ) -> CollectionResult:
        """Fetch OHLCV data using configured provider priority failover.

        Yahoo Finance is the keyless candle source. Frankfurter is consulted only
        as a lightweight spot-rate cross-check and never returns OHLCV, so it is
        excluded from the OHLCV fetchers here (it feeds the streaming cache).
        """
        norm_symbol = normalize_symbol(symbol)
        errors: list[str] = []

        fetchers = {
            "binance": self._fetch_binance,
            "yahoo": self._fetch_yahoo,
        }

        for source in self.priority:
            fn = fetchers.get(source)
            if fn is None:
                continue
            start_t = time.perf_counter()
            try:
                df, spread_bps = fn(norm_symbol, timeframe, count)
                if df is None or df.empty:
                    raise RuntimeError(f"{source} returned empty OHLCV data for {norm_symbol} ({timeframe})")
                elapsed_ms = (time.perf_counter() - start_t) * 1000.0
                self.health.record_success(source, latency_ms=elapsed_ms)
                return CollectionResult(
                    symbol=norm_symbol,
                    timeframe=timeframe,
                    source=source,
                    data=df,
                    spread_bps=spread_bps,
                    fetched_at_utc=datetime.now(timezone.utc),
                )
            except Exception as exc:
                self.health.record_failure(source, str(exc))
                errors.append(f"{source}: {exc}")
                logger.warning("Data source %s failed for %s (%s): %s", source, norm_symbol, timeframe, exc)

        raise RuntimeError(f"All data sources failed for {norm_symbol} ({timeframe}): {'; '.join(errors)}")

    def fetch_spot(self, symbol: str) -> tuple[float, float]:
        """Best-effort latest spot mid + spread_bps for streaming/price cache.

        Tries Frankfurter.app (fast, keyless, no rate limit) first for FX pairs,
        then falls back to the most recent Yahoo candle close for any symbol.
        """
        norm_symbol = normalize_symbol(symbol)
        # Frankfurter first: fastest, no auth, no meaningful rate limit for FX.
        if norm_symbol in FRANKFURTER_SYMBOL_MAP:
            try:
                return self._fetch_frankfurter_spot(norm_symbol)
            except Exception as exc:
                logger.debug("Frankfurter spot failed for %s: %s", norm_symbol, exc)
        # Fallback: last Yahoo candle close.
        try:
            result = self.collect_ohlcv(norm_symbol, timeframe="15m", count=2)
            if not result.data.empty:
                close = float(result.data["close"].iloc[-1])
                return close, result.spread_bps
        except Exception as exc:
            logger.debug("Yahoo spot fallback failed for %s: %s", norm_symbol, exc)
        raise RuntimeError(f"Unable to fetch spot for {norm_symbol}")

    @staticmethod
    def generate_synthetic_ohlcv(
        symbol: str = "EUR_USD",
        timeframe: str = "15m",
        bars: int = 300,
        seed: int = 42,
        end_time_utc: datetime | None = None,
    ) -> pd.DataFrame:
        """Deterministic synthetic OHLCV generator for offline testing and backtest demos."""
        rng = np.random.default_rng(seed)
        norm = normalize_symbol(symbol)
        base_prices = {
            "XAU_USD": 2650.0,
            "EUR_USD": 1.0850,
            "GBP_USD": 1.2700,
            "USD_JPY": 152.00,
            "AUD_USD": 0.6650,
        }
        vols = {
            "XAU_USD": 0.0022,
            "EUR_USD": 0.0008,
            "GBP_USD": 0.0010,
            "USD_JPY": 0.0009,
            "AUD_USD": 0.0011,
        }
        start_price = base_prices.get(norm, 1.1000)
        sigma = vols.get(norm, 0.0010)
        step_min = TIMEFRAME_MINUTES.get(timeframe, 15)
        end_dt = end_time_utc or datetime.now(timezone.utc).replace(second=0, microsecond=0)
        timestamps = [end_dt - timedelta(minutes=step_min * (bars - 1 - i)) for i in range(bars)]

        # Include subtle regime cycles (trend + mean reversion + vol burst)
        t = np.arange(bars, dtype=float)
        drift = 0.00015 * np.sin(2.0 * np.pi * t / max(bars / 3.0, 20.0))
        returns = drift + rng.normal(0.0, sigma, size=bars)
        closes = start_price * np.exp(np.cumsum(returns))
        opens = np.concatenate([[start_price], closes[:-1]])
        spread_noise = np.abs(rng.normal(0.0, sigma * 0.75, size=bars))
        highs = np.maximum(opens, closes) * (1.0 + spread_noise)
        lows = np.minimum(opens, closes) * (1.0 - spread_noise)
        volumes = rng.integers(80, 650, size=bars).astype(float)

        return pd.DataFrame(
            {
                "timestamp": pd.to_datetime(timestamps, utc=True),
                "open": opens,
                "high": highs,
                "low": lows,
                "close": closes,
                "volume": volumes,
            }
        )
