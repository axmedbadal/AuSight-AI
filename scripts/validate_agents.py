"""Causal out-of-sample validation for DRLAgent and AdaptiveGAAgent vs baselines.

Replays historical bars chronologically. At each rebalance point only bars up to
that point are passed to the agents, positions are held until the next stride, and
turnover is charged ``cost_bps``. Reports total return, Sharpe, max drawdown, hit
rate, and trade count for each strategy plus buy-and-hold and SMA baselines.

Usage:
    python scripts/validate_agents.py --source yahoo --symbol XAU_USD \
        --timeframe 1h --bars 1000 --report-path output/agent_validation.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TIMEFRAME_MINUTES = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}


def load_validation_data(
    config: dict[str, Any],
    symbol: str,
    timeframe: str,
    bars: int,
    source: str = "yahoo",
    session: Any = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load historical bars from keyless Yahoo Finance or deterministic synthetic data."""
    from data_collector import DataCollector

    src = source.lower()
    if src == "synthetic":
        df = DataCollector.generate_synthetic_ohlcv(symbol, timeframe=timeframe, bars=bars)
        prov = {
            "source": "synthetic",
            "symbol": symbol,
            "timeframe": timeframe,
            "bars": int(len(df)),
            "start_utc": df["timestamp"].iloc[0].isoformat(),
            "end_utc": df["timestamp"].iloc[-1].isoformat(),
        }
        return df, prov
    if src == "yahoo":
        cfg = dict(config)
        cfg["data_source_priority"] = ["yahoo"]
        collector = DataCollector(cfg, session=session) if session is not None else DataCollector(cfg)
        res = collector.collect_ohlcv(symbol, timeframe=timeframe, count=bars)
        df = res.data
        prov = {
            "source": res.source,
            "feed": "Yahoo Finance public chart endpoint (keyless)",
            "symbol": symbol,
            "timeframe": timeframe,
            "bars": int(len(df)),
            "start_utc": df["timestamp"].iloc[0].isoformat(),
            "end_utc": df["timestamp"].iloc[-1].isoformat(),
        }
        return df, prov
    raise ValueError(f"Unsupported validation source: {source}")


def _simple_regime(window: pd.DataFrame) -> str:
    close = pd.to_numeric(window["close"], errors="coerce").astype(float)
    fast = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    slow = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    last = float(close.iloc[-1]) or 1.0
    spread = (fast - slow) / last
    if abs(spread) < 0.001:
        return "SIDEWAYS"
    return "TRENDING_UP" if spread > 0 else "TRENDING_DOWN"


def _metrics(returns: np.ndarray, positions: np.ndarray, periods_per_year: float) -> dict[str, Any]:
    rets = np.nan_to_num(np.asarray(returns, dtype=float), nan=0.0, posinf=0.0, neginf=0.0)
    pos = np.asarray(positions, dtype=float)
    equity = np.concatenate([[1.0], np.cumprod(1.0 + rets)])
    total_return = float(equity[-1] - 1.0)
    std = float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0
    mean = float(np.mean(rets)) if len(rets) else 0.0
    sharpe = float(mean / std * math.sqrt(periods_per_year)) if std > 1e-12 else 0.0
    peaks = np.maximum.accumulate(equity)
    drawdowns = (equity - peaks) / np.where(peaks == 0, 1.0, peaks)
    max_dd = float(drawdowns.min()) if len(drawdowns) else 0.0
    active = pos != 0
    active_count = int(active.sum())
    hit_rate = float(np.mean(rets[active] > 0)) if active_count else 0.0
    changes = int(np.sum(np.diff(np.concatenate([[0.0], pos])) != 0))
    return {
        "total_return": round(total_return, 6),
        "sharpe_annualized": round(sharpe, 4),
        "max_drawdown": round(max_dd, 6),
        "hit_rate": round(hit_rate, 4),
        "active_periods": active_count,
        "trades": changes,
        "avg_period_return_bps": round(mean * 10000.0, 4),
    }


def validate_agents(
    df: pd.DataFrame,
    timeframe: str = "1h",
    stride: int = 10,
    window: int = 260,
    warmup: int = 120,
    cost_bps: float = 1.0,
) -> dict[str, Any]:
    """Run causal walk-forward validation and return per-strategy metrics."""
    from council_v2 import AdaptiveGAAgent, DRLAgent

    data = df.reset_index(drop=True)
    close = pd.to_numeric(data["close"], errors="coerce").to_numpy(dtype=float)
    n = len(close)
    stride = max(1, int(stride))
    window = max(60, int(window))
    warmup = max(60, int(warmup))
    cost = float(cost_bps) / 10000.0
    decision_idx = list(range(warmup, n - stride, stride))
    if len(decision_idx) < 2:
        raise ValueError(f"Insufficient bars ({n}) for warmup={warmup}, stride={stride}")

    names = ["drl_q_learning", "adaptive_ga", "sma_20_50", "buy_hold", "flat_cash"]
    period_returns: dict[str, list[float]] = {name: [] for name in names}
    positions_hist: dict[str, list[float]] = {name: [] for name in names}
    prev_pos = {name: 0.0 for name in names}
    last_actions: dict[str, str] = {}

    drl = DRLAgent()
    ga = AdaptiveGAAgent()
    for t in decision_idx:
        start = max(0, t - window + 1)
        hist = data.iloc[start : t + 1]
        regime = _simple_regime(hist)
        ctx = {"regime": regime, "symbol": "UNKNOWN"}

        drl_action = drl.evaluate(hist, ctx)[0]
        ga_action = ga.evaluate(hist, ctx)[0]
        last_actions = {"drl_q_learning": drl_action, "adaptive_ga": ga_action}

        c = close[start : t + 1]
        sma_fast = float(pd.Series(c).rolling(20).mean().iloc[-1])
        sma_slow = float(pd.Series(c).rolling(50).mean().iloc[-1])
        sma_action = "BUY" if sma_fast > sma_slow else ("SELL" if sma_fast < sma_slow else "NEUTRAL")

        def _to_pos(action: str) -> float:
            if action == "BUY":
                return 1.0
            if action == "SELL":
                return -1.0
            return 0.0

        desired = {
            "drl_q_learning": _to_pos(drl_action),
            "adaptive_ga": _to_pos(ga_action),
            "sma_20_50": _to_pos(sma_action),
            "buy_hold": 1.0,
            "flat_cash": 0.0,
        }
        fwd_ret = (close[t + stride] - close[t]) / close[t] if close[t] else 0.0
        for name, pos in desired.items():
            cost_drag = abs(pos - prev_pos[name]) * cost
            period_returns[name].append(pos * fwd_ret - cost_drag)
            positions_hist[name].append(pos)
            prev_pos[name] = pos

    tf_min = TIMEFRAME_MINUTES.get(timeframe, 60)
    bars_per_year = (252.0 * 24.0 * 60.0) / tf_min if tf_min > 0 else 252.0
    # Each observation spans ``stride`` bars, so there are fewer decision periods per year.
    periods_per_year = bars_per_year / stride
    results = {
        name: _metrics(
            np.asarray(period_returns[name], dtype=float),
            np.asarray(positions_hist[name], dtype=float),
            periods_per_year,
        )
        for name in names
    }
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "evaluation": {
            "scheme": "causal walk-forward, rebalance every stride bars, rolling window passed to agents, turnover cost applied",
            "decision_points": len(decision_idx),
            "stride_bars": stride,
            "window_bars": window,
            "warmup_bars": warmup,
            "cost_bps_per_turnover": cost_bps,
        },
        "final_actions": last_actions,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Out-of-sample validation for DRL/GA agents")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--source", choices=["yahoo", "synthetic"], default="yahoo")
    parser.add_argument("--symbol", default="XAU_USD")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--bars", type=int, default=1000)
    parser.add_argument("--stride", type=int, default=10)
    parser.add_argument("--window", type=int, default=260)
    parser.add_argument("--warmup", type=int, default=120)
    parser.add_argument("--cost-bps", type=float, default=1.0)
    parser.add_argument("--report-path", default="output/agent_validation.json")
    args = parser.parse_args(argv)
    from ausight_ai.core.config import load_config, normalize_symbol

    cfg = load_config(args.config)
    symbol = normalize_symbol(args.symbol)
    try:
        df, prov = load_validation_data(cfg, symbol, args.timeframe, args.bars, source=args.source)
        report = validate_agents(
            df,
            timeframe=args.timeframe,
            stride=args.stride,
            window=args.window,
            warmup=args.warmup,
            cost_bps=args.cost_bps,
        )
    except Exception as exc:  # noqa: BLE001 - CLI failure path
        print(f"[VALIDATE] failed: {type(exc).__name__}: {exc}")
        return 1
    report["provenance"] = prov
    out_path = Path(args.report_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[VALIDATE] {prov['symbol']} {prov['timeframe']} source={prov['source']} range={prov['start_utc']}..{prov['end_utc']}")
    for name, m in report["results"].items():
        print(
            f"[VALIDATE] {name:14s} ret={m['total_return']:+.2%} sharpe={m['sharpe_annualized']:+.2f} "
            f"dd={m['max_drawdown']:.2%} hit={m['hit_rate']:.1%} trades={m['trades']}"
        )
    print(f"[VALIDATE] report written: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
