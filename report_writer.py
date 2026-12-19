"""Writes JSON and Markdown research/backtest reports to ``output/``."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backtester import BacktestResult


class ReportWriter:
    """Persists formatted research, backtest, and paper-session reports."""

    def __init__(self, output_dir: str | Path = "output") -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def write_backtest_report(
        self,
        results: list[BacktestResult],
        filename_prefix: str = "backtest_report",
    ) -> tuple[Path, Path]:
        """Write JSON and Markdown summaries of backtest results."""
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        json_path = self.output_dir / f"{filename_prefix}_{ts}.json"
        md_path = self.output_dir / f"{filename_prefix}_{ts}.md"

        payload = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "results": [
                {
                    "symbol": r.symbol,
                    "strategy": r.strategy_name,
                    "trade_count": len(r.trades),
                    "metrics": asdict(r.metrics),
                }
                for r in results
            ],
        }
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        lines = [
            "# AuSight AI Backtest Report",
            "",
            f"Generated: `{payload['generated_at_utc']}`",
            "",
            "| Symbol | Strategy | Trades | Total Return | Win Rate | Profit Factor | Max DD | Sharpe | Sortino |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for r in results:
            m = r.metrics
            lines.append(
                f"| {r.symbol} | {r.strategy_name} | {len(r.trades)} | "
                f"{m.total_return:.2%} | {m.win_rate:.2%} | {m.profit_factor:.2f} | "
                f"{m.max_drawdown:.2%} | {m.sharpe:.2f} | {m.sortino:.2f} |"
            )
        md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return json_path, md_path

    def write_json(self, name: str, data: dict[str, Any]) -> Path:
        path = self.output_dir / name
        path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
        return path
