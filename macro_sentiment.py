"""Macroeconomic cross-asset sentiment & yield features for FX and Gold."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import requests

from ausight_ai.core.config import normalize_symbol

logger = logging.getLogger(__name__)

# Quarterly-updated reference policy rates (%)
DEFAULT_POLICY_RATES: dict[str, float] = {
    "USD": 4.25,
    "EUR": 2.75,
    "GBP": 4.25,
    "JPY": 0.50,
    "AUD": 3.85,
    "XAU": 0.00,
}

DEFAULT_MACRO_VALUES: dict[str, float] = {
    "dxy_level": 103.5,
    "dxy_change_1d": 0.0,
    "dxy_change_5d": 0.0,
    "treasury_10y_yield": 4.25,
    "treasury_10y_change_1d": 0.0,
    "vix_level": 16.5,
    "vix_change_1d": 0.0,
    "sp500_change_1d": 0.0,
    "gold_silver_ratio": 85.0,
    "fed_funds_rate": 4.25,
}


@dataclass(frozen=True)
class MacroSnapshot:
    """Point-in-time macro indicators used by feature engineering & meta-labeler."""

    dxy_level: float
    dxy_change_1d: float
    dxy_change_5d: float
    treasury_10y_yield: float
    treasury_10y_change_1d: float
    vix_level: float
    vix_change_1d: float
    sp500_change_1d: float
    gold_silver_ratio: float
    fed_funds_rate: float
    fetched_at_utc: datetime


class MacroSentimentCollector:
    """Fetches and caches daily macro proxies (DXY, US10Y, VIX, S&P 500, Gold/Silver)."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or {}
        macro_cfg = self.config.get("macro_indicators", {})
        self.dxy_ticker: str = macro_cfg.get("dxy_ticker", "DX-Y.NYB")
        self.us10y_ticker: str = macro_cfg.get("treasury_10y_ticker", "^TNX")
        self.vix_ticker: str = macro_cfg.get("vix_ticker", "^VIX")
        self.sp500_ticker: str = macro_cfg.get("sp500_ticker", "^GSPC")
        self.refresh_minutes: int = int(macro_cfg.get("refresh_interval_minutes", 60))
        self._cache: MacroSnapshot | None = None

    @staticmethod
    def default_snapshot() -> MacroSnapshot:
        return MacroSnapshot(
            dxy_level=DEFAULT_MACRO_VALUES["dxy_level"],
            dxy_change_1d=DEFAULT_MACRO_VALUES["dxy_change_1d"],
            dxy_change_5d=DEFAULT_MACRO_VALUES["dxy_change_5d"],
            treasury_10y_yield=DEFAULT_MACRO_VALUES["treasury_10y_yield"],
            treasury_10y_change_1d=DEFAULT_MACRO_VALUES["treasury_10y_change_1d"],
            vix_level=DEFAULT_MACRO_VALUES["vix_level"],
            vix_change_1d=DEFAULT_MACRO_VALUES["vix_change_1d"],
            sp500_change_1d=DEFAULT_MACRO_VALUES["sp500_change_1d"],
            gold_silver_ratio=DEFAULT_MACRO_VALUES["gold_silver_ratio"],
            fed_funds_rate=DEFAULT_MACRO_VALUES["fed_funds_rate"],
            fetched_at_utc=datetime.now(timezone.utc),
        )

    def _fetch_ticker_changes(self, ticker_symbol: str) -> tuple[float, float, float]:
        """Return (last_close, pct_change_1d, pct_change_5d) from Yahoo's free chart endpoint."""
        resp = requests.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker_symbol}",
            params={"range": "15d", "interval": "1d"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15,
        )
        resp.raise_for_status()
        chart = (resp.json().get("chart") or {})
        results = chart.get("result") or []
        if not results:
            err = chart.get("error") or {}
            raise RuntimeError(f"Yahoo Finance error for {ticker_symbol}: {err.get('description', 'no result')}")
        quote = ((results[0].get("indicators") or {}).get("quote") or [{}])[0]
        closes = [float(c) for c in (quote.get("close") or []) if c is not None]
        if len(closes) < 2:
            raise RuntimeError(f"Insufficient daily data for {ticker_symbol}")
        last = closes[-1]
        prev_1 = closes[-2] if len(closes) >= 2 else last
        prev_5 = closes[-6] if len(closes) >= 6 else closes[0]
        chg_1d = (last - prev_1) / prev_1 if prev_1 else 0.0
        chg_5d = (last - prev_5) / prev_5 if prev_5 else 0.0
        return last, chg_1d, chg_5d

    def get_snapshot(self, force_refresh: bool = False, offline_fallback: bool = True) -> MacroSnapshot:
        """Return cached or freshly fetched macro snapshot."""
        now = datetime.now(timezone.utc)
        if not force_refresh and self._cache is not None:
            age_min = (now - self._cache.fetched_at_utc).total_seconds() / 60.0
            if age_min < self.refresh_minutes:
                return self._cache

        try:
            dxy_lvl, dxy_1d, dxy_5d = self._fetch_ticker_changes(self.dxy_ticker)
            tnx_lvl, tnx_1d, _ = self._fetch_ticker_changes(self.us10y_ticker)
            # ^TNX is quoted as yield*10 on Yahoo Finance (e.g. 42.5 -> 4.25%)
            tnx_yield = tnx_lvl / 10.0 if tnx_lvl > 15.0 else tnx_lvl
            vix_lvl, vix_1d, _ = self._fetch_ticker_changes(self.vix_ticker)
            _, sp_1d, _ = self._fetch_ticker_changes(self.sp500_ticker)

            gs_ratio = DEFAULT_MACRO_VALUES["gold_silver_ratio"]
            try:
                xau_px, _, _ = self._fetch_ticker_changes("GC=F")
                xag_px, _, _ = self._fetch_ticker_changes("SI=F")
                if xag_px > 0:
                    gs_ratio = xau_px / xag_px
            except Exception:
                pass

            snap = MacroSnapshot(
                dxy_level=dxy_lvl,
                dxy_change_1d=dxy_1d,
                dxy_change_5d=dxy_5d,
                treasury_10y_yield=tnx_yield,
                treasury_10y_change_1d=tnx_1d,
                vix_level=vix_lvl,
                vix_change_1d=vix_1d,
                sp500_change_1d=sp_1d,
                gold_silver_ratio=gs_ratio,
                fed_funds_rate=DEFAULT_POLICY_RATES["USD"],
                fetched_at_utc=now,
            )
            self._cache = snap
            return snap
        except Exception as exc:
            if not offline_fallback:
                raise
            logger.warning("Macro indicator fetch failed; using cached/default values: %s", exc)
            if self._cache is not None:
                return self._cache
            self._cache = self.default_snapshot()
            return self._cache

    @staticmethod
    def get_rate_differential(symbol: str) -> float:
        """Return base-minus-quote central bank policy rate differential (%)."""
        norm = normalize_symbol(symbol)
        parts = norm.split("_")
        if len(parts) != 2:
            return 0.0
        base, quote = parts
        base_rate = DEFAULT_POLICY_RATES.get(base, 0.0)
        quote_rate = DEFAULT_POLICY_RATES.get(quote, 0.0)
        return base_rate - quote_rate
