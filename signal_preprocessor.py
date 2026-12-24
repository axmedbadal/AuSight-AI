"""Signal preprocessor normalizing timestamps, NaNs, and multi-timeframe context."""

from __future__ import annotations

import pandas as pd

from ausight_ai.core import indicators as ind
from data_collector import standardize_ohlcv


class SignalPreprocessor:
    """Prepares clean OHLCV frames and derives MTF direction consensus."""

    @staticmethod
    def clean_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
        """Normalize OHLCV columns while preserving engineered feature columns."""
        clean = standardize_ohlcv(df)
        if clean.empty or df is None or df.empty:
            return clean

        normalized = df.copy()
        normalized.columns = [str(c).lower() for c in normalized.columns]
        if "timestamp" not in normalized.columns:
            return clean
        normalized["timestamp"] = pd.to_datetime(normalized["timestamp"], utc=True, errors="coerce")

        core_cols = {"timestamp", "open", "high", "low", "close", "volume", "datetime", "date"}
        extra_cols = [c for c in normalized.columns if c not in core_cols]
        if not extra_cols:
            return clean

        extras = (
            normalized[["timestamp", *extra_cols]]
            .dropna(subset=["timestamp"])
            .drop_duplicates(subset=["timestamp"], keep="last")
            .set_index("timestamp")
        )
        aligned = extras.reindex(pd.Index(clean["timestamp"])).reset_index(drop=True)
        return pd.concat([clean.reset_index(drop=True), aligned[extra_cols].reset_index(drop=True)], axis=1)

    @staticmethod
    def infer_trend_direction(df: pd.DataFrame) -> str:
        """Infer simple higher-timeframe trend direction using EMA(20) vs EMA(50)."""
        if df is None or len(df) < 10:
            return "NEUTRAL"
        close = df["close"]
        ema20 = float(ind.ema(close, 20).iloc[-1])
        ema50 = float(ind.ema(close, 50).iloc[-1])
        last = float(close.iloc[-1])
        if last > ema20 > ema50:
            return "BUY"
        if last < ema20 < ema50:
            return "SELL"
        return "NEUTRAL"

    @classmethod
    def build_mtf_directions(cls, frames_by_tf: dict[str, pd.DataFrame]) -> dict[str, str]:
        """Compute directional labels per timeframe for ``SignalIntegrityGate``."""
        return {tf: cls.infer_trend_direction(df) for tf, df in frames_by_tf.items()}
