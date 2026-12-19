"""Pure causal technical indicator helpers for AuSight AI.

All indicators use backward-looking (causal) rolling/exponential windows so no
future bar information ever leaks into historical features.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def sma(series: pd.Series, period: int) -> pd.Series:
    """Simple moving average."""
    return series.rolling(window=period, min_periods=1).mean()


def ema(series: pd.Series, period: int) -> pd.Series:
    """Exponential moving average."""
    return series.ewm(span=period, adjust=False, min_periods=1).mean()


def wma(series: pd.Series, period: int) -> pd.Series:
    """Weighted moving average."""
    weights = np.arange(1, period + 1, dtype=float)

    def _calc(arr: np.ndarray) -> float:
        w = weights[-len(arr) :]
        return float(np.dot(arr, w) / w.sum())

    return series.rolling(window=period, min_periods=1).apply(_calc, raw=True)


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Wilder-smoothed Relative Strength Index in [0, 100]."""
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=1).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=1).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - (100.0 / (1.0 + rs))
    return out.fillna(50.0).clip(0.0, 100.0)


def macd(
    series: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return (macd_line, signal_line, histogram)."""
    fast_ema = ema(series, fast)
    slow_ema = ema(series, slow)
    macd_line = fast_ema - slow_ema
    signal_line = ema(macd_line, signal)
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def bollinger_bands(
    series: pd.Series,
    period: int = 20,
    num_std: float = 2.0,
) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series, pd.Series]:
    """Return (upper, middle, lower, width_pct, pct_b)."""
    mid = sma(series, period)
    std = series.rolling(window=period, min_periods=1).std(ddof=0).fillna(0.0)
    upper = mid + num_std * std
    lower = mid - num_std * std
    width = (upper - lower) / mid.replace(0.0, np.nan)
    span = (upper - lower).replace(0.0, np.nan)
    pct_b = (series - lower) / span
    return upper, mid, lower, width.fillna(0.0), pct_b.fillna(0.5)


def true_range(df: pd.DataFrame) -> pd.Series:
    """Compute Wilder True Range."""
    prev_close = df["close"].shift(1)
    tr1 = df["high"] - df["low"]
    tr2 = (df["high"] - prev_close).abs()
    tr3 = (df["low"] - prev_close).abs()
    return pd.concat([tr1, tr2, tr3], axis=1).max(axis=1).fillna(tr1)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average True Range."""
    tr = true_range(df)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=1).mean()


def adx(df: pd.DataFrame, period: int = 14) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return (adx, plus_di, minus_di)."""
    up_move = df["high"].diff()
    down_move = -df["low"].diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    atr_val = atr(df, period).replace(0.0, np.nan)
    plus_di = 100.0 * pd.Series(plus_dm, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean() / atr_val
    minus_di = 100.0 * pd.Series(minus_dm, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean() / atr_val
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)
    adx_val = dx.ewm(alpha=1.0 / period, adjust=False, min_periods=1).mean()
    return adx_val.fillna(20.0).clip(0.0, 100.0), plus_di.fillna(0.0).clip(0.0, 100.0), minus_di.fillna(0.0).clip(0.0, 100.0)


def stochastic(
    df: pd.DataFrame,
    k_period: int = 14,
    d_period: int = 3,
) -> tuple[pd.Series, pd.Series]:
    """Stochastic oscillator (%K, %D)."""
    low_min = df["low"].rolling(window=k_period, min_periods=1).min()
    high_max = df["high"].rolling(window=k_period, min_periods=1).max()
    denom = (high_max - low_min).replace(0.0, np.nan)
    k = 100.0 * (df["close"] - low_min) / denom
    k = k.fillna(50.0).clip(0.0, 100.0)
    d = sma(k, d_period)
    return k, d


def cci(df: pd.DataFrame, period: int = 20) -> pd.Series:
    """Commodity Channel Index."""
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    tp_sma = sma(tp, period)
    mad = tp.rolling(window=period, min_periods=1).apply(
        lambda x: float(np.mean(np.abs(x - np.mean(x)))),
        raw=True,
    )
    denom = (0.015 * mad).replace(0.0, np.nan)
    return ((tp - tp_sma) / denom).fillna(0.0)


def williams_r(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Williams %R in [-100, 0]."""
    high_max = df["high"].rolling(window=period, min_periods=1).max()
    low_min = df["low"].rolling(window=period, min_periods=1).min()
    denom = (high_max - low_min).replace(0.0, np.nan)
    return (-100.0 * (high_max - df["close"]) / denom).fillna(-50.0)


def roc(series: pd.Series, period: int = 12) -> pd.Series:
    """Rate of change percentage."""
    prev = series.shift(period).replace(0.0, np.nan)
    return ((series - prev) / prev * 100.0).fillna(0.0)


def obv(df: pd.DataFrame) -> pd.Series:
    """On-Balance Volume (using tick volume in forex)."""
    direction = np.sign(df["close"].diff().fillna(0.0))
    return (direction * df["volume"].fillna(0.0)).cumsum()


def keltner_channels(
    df: pd.DataFrame,
    period: int = 20,
    mult: float = 1.5,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return (upper, mid, lower) Keltner Channels."""
    mid = ema(df["close"], period)
    atr_val = atr(df, period)
    return mid + mult * atr_val, mid, mid - mult * atr_val


def donchian_channels(df: pd.DataFrame, period: int = 20) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return (upper, mid, lower) Donchian Channels."""
    upper = df["high"].rolling(window=period, min_periods=1).max()
    lower = df["low"].rolling(window=period, min_periods=1).min()
    mid = 0.5 * (upper + lower)
    return upper, mid, lower


def session_vwap(df: pd.DataFrame, session_reset_hour_utc: int = 0) -> pd.Series:
    """Compute session-scoped VWAP that resets at ``session_reset_hour_utc`` each day.

    Forex VWAP must reset per session rather than accumulating indefinitely.
    """
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    vol = df["volume"].clip(lower=1e-9)

    if "timestamp" in df.columns:
        ts = pd.to_datetime(df["timestamp"], utc=True)
    elif isinstance(df.index, pd.DatetimeIndex):
        ts = df.index.tz_localize("UTC") if df.index.tz is None else df.index.tz_convert("UTC")
    else:
        cum_pv = (tp * vol).cumsum()
        cum_v = vol.cumsum()
        return cum_pv / cum_v

    shifted = ts - pd.Timedelta(hours=session_reset_hour_utc)
    session_key = pd.Series(shifted.dt.date, index=df.index) if isinstance(shifted, pd.Series) else pd.Series(shifted.date, index=df.index)
    pv = tp * vol
    cum_pv = pv.groupby(session_key).cumsum()
    cum_v = vol.groupby(session_key).cumsum()
    return (cum_pv / cum_v).fillna(df["close"])
