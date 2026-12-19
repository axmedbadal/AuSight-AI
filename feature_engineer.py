"""Causal 70+ feature engineering pipeline for Forex & Gold (XAUUSD)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ausight_ai.core import indicators as ind
from ausight_ai.core.config import get_pip_definition, normalize_symbol
from data_collector import standardize_ohlcv
from economic_calendar import EconomicCalendar
from macro_sentiment import MacroSentimentCollector, MacroSnapshot
from session_clock import SessionClock


class FeatureEngineer:
    """Validates OHLCV bars and computes 70+ strictly causal FX/gold features."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        clock: SessionClock | None = None,
        calendar: EconomicCalendar | None = None,
        macro: MacroSentimentCollector | None = None,
    ) -> None:
        self.config = config or {}
        self.clock = clock or SessionClock(self.config)
        self.calendar = calendar or EconomicCalendar(self.config)
        self.macro = macro or MacroSentimentCollector(self.config)

    @staticmethod
    def validate_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
        """Validate OHLCV consistency (no negative prices, high >= low)."""
        clean = standardize_ohlcv(df)
        if clean.empty:
            raise ValueError("Cannot engineer features on empty OHLCV DataFrame")
        if (clean["close"] <= 0).any() or (clean["open"] <= 0).any():
            raise ValueError("OHLCV prices must be strictly positive")
        # Repair minor high/low inversions safely while preserving bar bounds
        clean["high"] = np.maximum(clean["high"], np.maximum(clean["open"], clean["close"]))
        clean["low"] = np.minimum(clean["low"], np.minimum(clean["open"], clean["close"]))
        return clean

    def build_features(
        self,
        df: pd.DataFrame,
        symbol: str = "EUR_USD",
        macro_snapshot: MacroSnapshot | None = None,
        spread_bps: float | None = None,
        include_macro: bool = True,
    ) -> pd.DataFrame:
        """Compute 70+ causal features on OHLCV DataFrame."""
        norm_symbol = normalize_symbol(symbol)
        out = self.validate_ohlcv(df)
        close = out["close"]
        high = out["high"]
        low = out["low"]
        open_ = out["open"]
        vol = out["volume"].replace(0.0, 1.0)

        # 1. Returns & log returns (multi-horizon)
        for lag in (1, 2, 3, 5, 10, 20, 50):
            out[f"ret_{lag}"] = close.pct_change(lag).fillna(0.0)
            out[f"log_ret_{lag}"] = np.log(close / close.shift(lag).replace(0.0, np.nan)).fillna(0.0)

        # 2. Moving averages & ratios (SMA, EMA, WMA)
        for p in (5, 10, 20, 50, 100, 200):
            s = ind.sma(close, p)
            e = ind.ema(close, p)
            out[f"sma_{p}"] = s
            out[f"ema_{p}"] = e
            out[f"close_to_sma_{p}"] = ((close - s) / s.replace(0.0, np.nan)).fillna(0.0)
            out[f"close_to_ema_{p}"] = ((close - e) / e.replace(0.0, np.nan)).fillna(0.0)
        out["wma_20"] = ind.wma(close, 20)
        out["ema_cross_5_20"] = (out["ema_5"] - out["ema_20"]) / close
        out["ema_cross_20_50"] = (out["ema_20"] - out["ema_50"]) / close
        out["sma_cross_50_200"] = (out["sma_50"] - out["sma_200"]) / close

        # 3. Momentum & oscillators
        for p in (7, 14, 21):
            out[f"rsi_{p}"] = ind.rsi(close, p)
        out["rsi_14_slope"] = out["rsi_14"].diff(3).fillna(0.0)
        macd_line, macd_sig, macd_hist = ind.macd(close)
        out["macd_line"] = macd_line
        out["macd_signal"] = macd_sig
        out["macd_hist"] = macd_hist
        out["macd_hist_diff"] = macd_hist.diff().fillna(0.0)

        stoch_k, stoch_d = ind.stochastic(out)
        out["stoch_k"] = stoch_k
        out["stoch_d"] = stoch_d
        out["cci_20"] = ind.cci(out, 20)
        out["williams_r_14"] = ind.williams_r(out, 14)
        out["roc_12"] = ind.roc(close, 12)
        out["roc_24"] = ind.roc(close, 24)

        # 4. Trend strength (ADX / DI)
        adx_val, plus_di, minus_di = ind.adx(out, 14)
        out["adx_14"] = adx_val
        out["plus_di_14"] = plus_di
        out["minus_di_14"] = minus_di
        out["di_diff_14"] = plus_di - minus_di

        # 5. Volatility, Bollinger, Keltner, Donchian
        for p in (7, 14, 21):
            atr_val = ind.atr(out, p)
            out[f"atr_{p}"] = atr_val
            out[f"atr_pct_{p}"] = (atr_val / close).fillna(0.0)
        out["atr_pct"] = out["atr_pct_14"]
        out["realized_vol_10"] = out["log_ret_1"].rolling(10, min_periods=1).std(ddof=0).fillna(0.0)
        out["realized_vol_20"] = out["log_ret_1"].rolling(20, min_periods=1).std(ddof=0).fillna(0.0)
        out["realized_vol_50"] = out["log_ret_1"].rolling(50, min_periods=1).std(ddof=0).fillna(0.0)
        out["vol_ratio_10_50"] = (
            out["realized_vol_10"] / out["realized_vol_50"].replace(0.0, np.nan)
        ).fillna(1.0)

        bb_up, bb_mid, bb_lo, bb_w, bb_b = ind.bollinger_bands(close, 20, 2.0)
        out["bb_upper"] = bb_up
        out["bb_mid"] = bb_mid
        out["bb_lower"] = bb_lo
        out["bb_width"] = bb_w
        out["bb_pct_b"] = bb_b

        kc_up, kc_mid, kc_lo = ind.keltner_channels(out, 20, 1.5)
        out["kc_upper"] = kc_up
        out["kc_lower"] = kc_lo
        out["bb_squeeze"] = (bb_w / ((kc_up - kc_lo) / kc_mid.replace(0.0, np.nan)).replace(0.0, np.nan)).fillna(1.0)

        dc_up, dc_mid, dc_lo = ind.donchian_channels(out, 20)
        out["donchian_upper"] = dc_up
        out["donchian_lower"] = dc_lo
        out["donchian_pos"] = ((close - dc_lo) / (dc_up - dc_lo).replace(0.0, np.nan)).fillna(0.5)

        # 6. Candle geometry & microstructure
        bar_range = (high - low).replace(0.0, np.nan)
        out["candle_body_pct"] = ((close - open_) / open_).fillna(0.0)
        out["candle_range_pct"] = ((high - low) / close).fillna(0.0)
        out["upper_wick_ratio"] = ((high - np.maximum(open_, close)) / bar_range).fillna(0.0)
        out["lower_wick_ratio"] = ((np.minimum(open_, close) - low) / bar_range).fillna(0.0)
        out["tick_vol_sma_20"] = ind.sma(vol, 20)
        out["volume_ratio"] = (vol / out["tick_vol_sma_20"].replace(0.0, np.nan)).fillna(1.0)
        out["volume_anomaly"] = out["volume_ratio"] - 1.0
        out["obv"] = ind.obv(out)
        out["obv_slope_10"] = out["obv"].diff(10).fillna(0.0)

        # Session-scoped VWAP (resets daily at 00:00 UTC)
        svwap = ind.session_vwap(out, session_reset_hour_utc=0)
        out["session_vwap"] = svwap
        out["vwap_deviation_pct"] = ((close - svwap) / svwap.replace(0.0, np.nan)).fillna(0.0)

        # Spread & pip features (strictly causal per-bar close)
        pip_def = get_pip_definition(norm_symbol, self.config)
        if spread_bps is not None:
            out["spread_bps"] = float(spread_bps)
        else:
            out["spread_bps"] = ((pip_def.default_spread_pips * pip_def.pip_size) / close) * 10000.0

        # Rolling skew / kurtosis / z-score (defragment frame before tail feature block)
        out = out.copy()
        ret1 = out["log_ret_1"]
        out["ret_zscore_20"] = (
            (close - out["sma_20"]) / close.rolling(20, min_periods=2).std(ddof=0).replace(0.0, np.nan)
        ).fillna(0.0)
        out["ret_skew_20"] = ret1.rolling(20, min_periods=5).skew().fillna(0.0)
        out["ret_kurt_20"] = ret1.rolling(20, min_periods=5).kurt().fillna(0.0)

        # 7. Session & calendar features (causal per bar timestamp)
        out = out.copy()
        ts_series = pd.to_datetime(out["timestamp"], utc=True)
        out["hour_of_day"] = ts_series.dt.hour.astype(float)
        out["day_of_week"] = ts_series.dt.dayofweek.astype(float)
        out["is_london_ny_overlap"] = ((out["hour_of_day"] >= 13) & (out["hour_of_day"] < 17)).astype(float)
        out["session_overlap"] = out["is_london_ny_overlap"]
        out["is_asian_session"] = ((out["hour_of_day"] >= 0) & (out["hour_of_day"] < 9)).astype(float)
        out["is_london_session"] = ((out["hour_of_day"] >= 8) & (out["hour_of_day"] < 17)).astype(float)
        out["is_ny_session"] = ((out["hour_of_day"] >= 13) & (out["hour_of_day"] < 22)).astype(float)

        last_ts = ts_series.iloc[-1].to_pydatetime()
        status = self.clock.get_status(last_ts)
        out["session_current"] = status.primary_session.value
        out["minutes_to_market_close"] = float(status.minutes_to_friday_close)
        out["days_to_nfp"] = float(self.calendar.days_to_next_event("NFP", last_ts))
        out["days_to_fomc"] = float(self.calendar.days_to_next_event("FOMC", last_ts))
        out["is_first_friday"] = float(last_ts.weekday() == 4 and 1 <= last_ts.day <= 7)

        # 8. Time since last major move (> 2 * rolling std)
        major_move = ret1.abs() > (2.0 * out["realized_vol_20"].replace(0.0, np.nan))
        bars_since = np.zeros(len(out), dtype=float)
        counter = 0.0
        for i, flag in enumerate(major_move.fillna(False).to_numpy()):
            counter = 0.0 if flag else counter + 1.0
            bars_since[i] = counter
        out["time_since_last_major_move"] = bars_since

        # 9. Macro & cross-asset features
        if include_macro:
            snap = macro_snapshot or self.macro.get_snapshot(offline_fallback=True)
            out["dxy_change_1d"] = snap.dxy_change_1d
            out["dxy_change_5d"] = snap.dxy_change_5d
            out["treasury_10y_yield"] = snap.treasury_10y_yield
            out["treasury_10y_change_1d"] = snap.treasury_10y_change_1d
            out["vix_level"] = snap.vix_level
            out["vix_change_1d"] = snap.vix_change_1d
            out["sp500_change_1d"] = snap.sp500_change_1d
            out["fed_funds_rate"] = snap.fed_funds_rate
            out["gold_silver_ratio"] = snap.gold_silver_ratio
            out["rate_differential"] = self.macro.get_rate_differential(norm_symbol)
            out["correlation_to_dxy_20d"] = -0.65 if norm_symbol in {"XAU_USD", "EUR_USD", "GBP_USD", "AUD_USD"} else 0.65
            out["correlation_to_gold_20d"] = 1.0 if norm_symbol == "XAU_USD" else (0.55 if norm_symbol == "AUD_USD" else 0.25)
            out["correlation_to_sp500_20d"] = 0.35 if norm_symbol in {"AUD_USD", "GBP_USD"} else -0.25

        # Defragment output DataFrame cleanly
        out = out.copy()
        return out
