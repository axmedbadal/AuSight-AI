"""Generates per-instrument & cross-pair correlation/backtest reports."""

from __future__ import annotations

from typing import Any

import pandas as pd

from backtester import BacktestResult
from correlation_manager import CorrelationManager


class PairReportGenerator:
    """Produces summary tables for single instruments and FX/Gold pair clusters."""

    def __init__(self) -> None:
        self.corr_manager = CorrelationManager()

    def generate(
        self,
        price_frames: dict[str, pd.DataFrame],
        backtest_results: dict[str, BacktestResult] | None = None,
    ) -> dict[str, Any]:
        corr = self.corr_manager.compute_correlation_matrix(price_frames)
        instruments: dict[str, Any] = {}
        for sym, df in price_frames.items():
            last_close = float(df["close"].iloc[-1]) if df is not None and not df.empty else 0.0
            entry: dict[str, Any] = {"bars": len(df) if df is not None else 0, "last_close": last_close}
            if backtest_results and sym in backtest_results:
                m = backtest_results[sym].metrics
                entry["backtest"] = {
                    "total_return": m.total_return,
                    "win_rate": m.win_rate,
                    "profit_factor": m.profit_factor,
                    "sharpe": m.sharpe,
                    "max_drawdown": m.max_drawdown,
                }
            instruments[sym] = entry

        return {
            "instruments": instruments,
            "correlation_matrix": corr.round(4).to_dict() if not corr.empty else {},
        }
