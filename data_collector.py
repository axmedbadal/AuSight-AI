"""Multi-source Forex & Gold market data collector with priority failover.

Priority order (from config.json ``data_source_priority``):
1. OANDA v20 REST API (read-only practice candles & pricing)
2. Twelve Data
3. Yahoo Finance FX fallback
4. Alpha Vantage FX endpoint

Strictly no crypto exchanges and strictly no broker order-placement endpoints.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import pandas as pd
import requests

from ausight_ai.core.config import load_config, normalize_symbol
from feed_health import FeedHealthMonitor

logger = logging.getLogger(__name__)

OANDA_PRACTICE_URL = "https://api-fxpractice.oanda.com/v3"

OANDA_GRANULARITY_MAP: dict[str, str] = {
    "5m": "M5",
    "15m": "M15",
    "1h": "H1",
    "4h": "H4",
    "1d": "D",
}

TWELVEDATA_SYMBOL_MAP: dict[str, str] = {
    "XAU_USD": "XAU/USD",
    "EUR_USD": "EUR/USD",
    "GBP_USD": "GBP/USD",
    "USD_JPY": "USD/JPY",
    "AUD_USD": "AUD/USD",
}

TWELVEDATA_INTERVAL_MAP: dict[str, str] = {
    "5m": "5min",
    "15m": "15min",
    "1h": "1h",
    "4h": "4h",
    "1d": "1day",
}

YAHOO_SYMBOL_MAP: dict[str, str] = {
    "XAU_USD": "XAUUSD=X",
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
        self.priority: list[str] = list(
            self.config.get("data_source_priority", ["oanda", "twelvedata", "yahoo", "alpha_vantage"])
        )
        self.oanda_api_key: str = str(self.config.get("oanda_api_key", "") or "")
        self.oanda_account_id: str = str(self.config.get("oanda_account_id", "") or "")
        self.twelvedata_api_key: str = str(self.config.get("twelvedata_api_key", "") or "")
        self.alphavantage_api_key: str = str(self.config.get("alphavantage_api_key", "") or "")
        self.timeout_seconds: float = float(self.config.get("request_timeout", 15.0))
        self.retry_attempts: int = int(self.config.get("retry_attempts", 2))
        for src in self.priority:
            self.health.register(src)

    def _fetch_oanda(self, symbol: str, timeframe: str, count: int) -> tuple[pd.DataFrame, float]:
        if not self.oanda_api_key:
            raise RuntimeError("OANDA_API_KEY is not configured")
        granularity = OANDA_GRANULARITY_MAP.get(timeframe, "M15")
        url = f"{OANDA_PRACTICE_URL}/instruments/{symbol}/candles"
        headers = {"Authorization": f"Bearer {self.oanda_api_key}"}
        params = {"granularity": granularity, "count": min(count, 5000), "price": "MBA"}
        resp = self.session.get(url, headers=headers, params=params, timeout=self.timeout_seconds)
        if resp.status_code == 429:
            raise RuntimeError("OANDA rate limited (429)")
        resp.raise_for_status()
        payload = resp.json()
        candles = payload.get("candles", [])
        rows: list[dict[str, Any]] = []
        spreads_bps: list[float] = []
        for c in candles:
            if not c.get("complete", True):
                continue
            mid = c.get("mid") or {}
            bid = c.get("bid") or mid
            ask = c.get("ask") or mid
            close_mid = float(mid.get("c", 0.0))
            if close_mid > 0 and ask.get("c") and bid.get("c"):
                spreads_bps.append(((float(ask["c"]) - float(bid["c"])) / close_mid) * 10000.0)
            rows.append(
                {
                    "timestamp": c["time"],
                    "open": float(mid["o"]),
                    "high": float(mid["h"]),
                    "low": float(mid["l"]),
                    "close": close_mid,
                    "volume": float(c.get("volume", 1.0)),
                }
            )
        if not rows:
            raise RuntimeError(f"OANDA returned zero complete candles for {symbol}")
        avg_spread_bps = float(np.mean(spreads_bps)) if spreads_bps else 1.0
        return standardize_ohlcv(pd.DataFrame(rows)), avg_spread_bps

    def _fetch_twelvedata(self, symbol: str, timeframe: str, count: int) -> tuple[pd.DataFrame, float]:
        if not self.twelvedata_api_key:
            raise RuntimeError("TWELVEDATA_API_KEY is not configured")
        td_symbol = TWELVEDATA_SYMBOL_MAP.get(symbol, symbol.replace("_", "/"))
        interval = TWELVEDATA_INTERVAL_MAP.get(timeframe, "15min")
        url = "https://api.twelvedata.com/time_series"
        params = {
            "symbol": td_symbol,
            "interval": interval,
            "outputsize": min(count, 5000),
            "apikey": self.twelvedata_api_key,
        }
        resp = self.session.get(url, params=params, timeout=self.timeout_seconds)
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("status") == "error" or "values" not in payload:
            raise RuntimeError(f"Twelve Data error: {payload.get('message', 'no values')}")
        rows = [
            {
                "timestamp": item["datetime"],
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"]),
                "volume": float(item.get("volume", 100.0) or 100.0),
            }
            for item in payload["values"]
        ]
        return standardize_ohlcv(pd.DataFrame(rows)), 1.5

    def _fetch_yahoo(self, symbol: str, timeframe: str, count: int) -> tuple[pd.DataFrame, float]:
        import yfinance as yf

        yf_symbol = YAHOO_SYMBOL_MAP.get(symbol, f"{symbol.replace('_', '')}=X")
        interval = YAHOO_INTERVAL_MAP.get(timeframe, "15m")
        period = "60d" if interval in {"5m", "15m"} else ("730d" if interval == "1h" else "5y")
        ticker = yf.Ticker(yf_symbol)
        hist = ticker.history(period=period, interval=interval, auto_adjust=False)
        if hist is None or hist.empty:
            raise RuntimeError(f"Yahoo Finance returned empty data for {yf_symbol}")
        hist = hist.reset_index()
        ts_col = "Datetime" if "Datetime" in hist.columns else ("Date" if "Date" in hist.columns else hist.columns[0])
        df = pd.DataFrame(
            {
                "timestamp": hist[ts_col],
                "open": hist["Open"],
                "high": hist["High"],
                "low": hist["Low"],
                "close": hist["Close"],
                "volume": hist["Volume"].replace(0, 100.0) if "Volume" in hist.columns else 100.0,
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
        return df.tail(count).reset_index(drop=True), 2.0

    def _fetch_alpha_vantage(self, symbol: str, timeframe: str, count: int) -> tuple[pd.DataFrame, float]:
        if not self.alphavantage_api_key:
            raise RuntimeError("ALPHAVANTAGE_API_KEY is not configured")
        from_sym, to_sym = symbol.split("_", 1)
        url = "https://www.alphavantage.co/query"
        if timeframe == "1d":
            params = {
                "function": "FX_DAILY",
                "from_symbol": from_sym,
                "to_symbol": to_sym,
                "outputsize": "full" if count > 100 else "compact",
                "apikey": self.alphavantage_api_key,
            }
            ts_key = "Time Series FX (Daily)"
        else:
            interval = "60min" if timeframe in {"1h", "4h"} else timeframe.replace("m", "min")
            params = {
                "function": "FX_INTRADAY",
                "from_symbol": from_sym,
                "to_symbol": to_sym,
                "interval": interval,
                "outputsize": "full" if count > 100 else "compact",
                "apikey": self.alphavantage_api_key,
            }
            ts_key = f"Time Series FX ({interval})"

        resp = self.session.get(url, params=params, timeout=self.timeout_seconds)
        resp.raise_for_status()
        payload = resp.json()
        series = payload.get(ts_key)
        if not series:
            raise RuntimeError(f"Alpha Vantage missing key {ts_key}")
        rows = [
            {
                "timestamp": ts_str,
                "open": float(vals["1. open"]),
                "high": float(vals["2. high"]),
                "low": float(vals["3. low"]),
                "close": float(vals["4. close"]),
                "volume": 100.0,
            }
            for ts_str, vals in series.items()
        ]
        return standardize_ohlcv(pd.DataFrame(rows)).tail(count).reset_index(drop=True), 2.5

    def collect_ohlcv(
        self,
        symbol: str,
        timeframe: str = "15m",
        count: int = 300,
    ) -> CollectionResult:
        """Fetch OHLCV data using configured provider priority failover."""
        norm_symbol = normalize_symbol(symbol)
        errors: list[str] = []

        fetchers = {
            "oanda": self._fetch_oanda,
            "twelvedata": self._fetch_twelvedata,
            "yahoo": self._fetch_yahoo,
            "alpha_vantage": self._fetch_alpha_vantage,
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
