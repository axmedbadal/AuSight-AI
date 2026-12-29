"""Forex & Gold Backtester with 16 performance metrics and zero look-ahead execution."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from ausight_ai.core import indicators as ind
from ausight_ai.core.config import (
    CurrencyConverter,
    get_account_currency,
    get_currency_converter,
    get_pip_definition,
    normalize_symbol,
)
from slippage_model import AdaptiveSlippageModel


@dataclass
class BacktestConfig:
    """Backtest simulation parameters (Section 18)."""

    initial_capital: float = 100000.0
    commission_pct: float = 0.0002     # 0.02% ECN typical
    base_bps: float = 1.0
    impact_factor_bps_per_percent: float = 5.0
    max_slippage_bps: float = 25.0
    position_size_pct: float = 0.05
    leverage: float = 10.0
    max_holding_bars: int = 24
    timeframe_minutes: int = 15
    # Overnight swap/funding realism. Costs are charged per held bar in basis points of
    # notional per 24h: ``bps_per_day`` is prorated by ``timeframe_minutes / 1440``.
    funding_enabled: bool = True
    default_funding_long_bps_per_day: float = 0.0
    default_funding_short_bps_per_day: float = 0.0


@dataclass
class PerformanceMetrics:
    """All 16 mandatory backtest metrics (Section 18)."""

    total_return: float
    annualized_return: float
    win_rate: float
    profit_factor: float
    avg_winning_trade: float
    avg_losing_trade: float
    expectancy: float
    max_drawdown: float
    sharpe: float
    sortino: float
    calmar: float
    recovery_factor: float
    avg_holding_period: float
    trade_frequency: float
    fee_impact: float
    slippage_impact: float


@dataclass
class BacktestResult:
    """Complete backtest output for one symbol & strategy."""

    symbol: str
    strategy_name: str
    metrics: PerformanceMetrics
    trades: list[dict[str, Any]] = field(default_factory=list)
    equity_curve: list[float] = field(default_factory=list)


class BaseStrategy:
    name = "BaseStrategy"

    def generate_signal(self, history_df: pd.DataFrame) -> str:
        """Return BUY, SELL, or NEUTRAL strictly from bars up to index t (no look-ahead)."""
        return "NEUTRAL"


class SMAStrategy(BaseStrategy):
    name = "SMAStrategy"

    def __init__(self, fast: int = 10, slow: int = 30) -> None:
        self.fast = fast
        self.slow = slow

    def generate_signal(self, history_df: pd.DataFrame) -> str:
        if len(history_df) < self.slow + 2:
            return "NEUTRAL"
        c = history_df["close"]
        f_now = float(ind.sma(c, self.fast).iloc[-1])
        s_now = float(ind.sma(c, self.slow).iloc[-1])
        f_prev = float(ind.sma(c, self.fast).iloc[-2])
        s_prev = float(ind.sma(c, self.slow).iloc[-2])
        if f_prev <= s_prev and f_now > s_now:
            return "BUY"
        if f_prev >= s_prev and f_now < s_now:
            return "SELL"
        return "NEUTRAL"


class RSIStrategy(BaseStrategy):
    name = "RSIStrategy"

    def __init__(self, period: int = 14, oversold: float = 35.0, overbought: float = 65.0) -> None:
        self.period = period
        self.oversold = oversold
        self.overbought = overbought

    def generate_signal(self, history_df: pd.DataFrame) -> str:
        if len(history_df) < self.period + 2:
            return "NEUTRAL"
        r = float(ind.rsi(history_df["close"], self.period).iloc[-1])
        if r <= self.oversold:
            return "BUY"
        if r >= self.overbought:
            return "SELL"
        return "NEUTRAL"


class MACDStrategy(BaseStrategy):
    name = "MACDStrategy"

    def generate_signal(self, history_df: pd.DataFrame) -> str:
        if len(history_df) < 30:
            return "NEUTRAL"
        _, _, hist = ind.macd(history_df["close"])
        h_now = float(hist.iloc[-1])
        h_prev = float(hist.iloc[-2])
        if h_prev <= 0 < h_now:
            return "BUY"
        if h_prev >= 0 > h_now:
            return "SELL"
        return "NEUTRAL"


class CustomStrategy(BaseStrategy):
    """Wraps a user-supplied signal function ``fn(history_df) -> str``."""

    def __init__(self, fn: Callable[[pd.DataFrame], str], name: str = "CustomStrategy") -> None:
        self.fn = fn
        self.name = name

    def generate_signal(self, history_df: pd.DataFrame) -> str:
        return self.fn(history_df)


class AISignalStrategy(BaseStrategy):
    """Delegates to the AuSight AI council + regime stack."""

    name = "AISignalStrategy"

    def __init__(self, council: Any | None = None, symbol: str = "EUR_USD") -> None:
        from council_v2 import CouncilOrchestrator

        self.council = council or CouncilOrchestrator()
        self.symbol = symbol

    def generate_signal(self, history_df: pd.DataFrame) -> str:
        if len(history_df) < 30:
            return "NEUTRAL"
        sig = self.council.evaluate(history_df, symbol=self.symbol)
        if sig.confidence >= 0.45 and sig.direction in {"BUY", "SELL"}:
            return sig.direction
        return "NEUTRAL"


class Backtester:
    """Bar-by-bar simulator: signal generated on bar t close, filled on bar t+1 open."""

    def __init__(
        self,
        app_config: dict[str, Any] | None = None,
        bt_config: BacktestConfig | None = None,
    ) -> None:
        self.app_config = app_config or {}
        self.bt_config = bt_config or BacktestConfig()
        self.slippage = AdaptiveSlippageModel(self.app_config)
        self.account_currency: str = get_account_currency(self.app_config)
        self.converter: CurrencyConverter = get_currency_converter(self.app_config)
        self.account_currency = self.converter.account_currency
        fund_cfg = self.app_config.get("funding_costs", {}) or {}
        # Per-instrument funding bps/day, falling back to BacktestConfig defaults.
        self.funding_long_bps: dict[str, float] = {
            k: float(v.get("long_bps_per_day", 0.0)) if isinstance(v, dict) else float(v)
            for k, v in fund_cfg.items()
            if isinstance(v, (int, float, dict))
        }
        self.funding_short_bps: dict[str, float] = {
            k: float(v.get("short_bps_per_day", 0.0)) if isinstance(v, dict) else float(v)
            for k, v in fund_cfg.items()
            if isinstance(v, (int, float, dict))
        }

    def _funding_bps_per_day(self, norm: str, direction: str) -> float:
        """Return funding bps/day for the instrument/direction (0.0 when disabled)."""
        if not self.bt_config.funding_enabled:
            return 0.0
        table = self.funding_long_bps if direction == "BUY" else self.funding_short_bps
        val = table.get(norm)
        if val is not None:
            return val
        if direction == "BUY":
            return self.bt_config.default_funding_long_bps_per_day
        return self.bt_config.default_funding_short_bps_per_day

    def run(
        self,
        df: pd.DataFrame,
        strategy: BaseStrategy,
        symbol: str = "EUR_USD",
    ) -> BacktestResult:
        """Execute backtest with zero look-ahead bias and full cost accounting."""
        norm = normalize_symbol(symbol)
        pip_def = get_pip_definition(norm, self.app_config)
        data = df.reset_index(drop=True)
        n = len(data)
        if n < 35:
            raise ValueError(f"Need at least 35 bars to backtest, got {n}")

        capital = self.bt_config.initial_capital
        equity_curve: list[float] = [capital]
        trades: list[dict[str, Any]] = []

        open_pos: dict[str, Any] | None = None
        pending_signal: str = "NEUTRAL"

        rm = self.app_config.get("risk_management", {})
        sl_pips = float(rm.get("stop_loss_pips", {}).get(norm, 30.0))
        tp_pips = float(rm.get("take_profit_pips", {}).get(norm, 60.0))
        sl_dist = pip_def.pips_to_price(sl_pips)
        tp_dist = pip_def.pips_to_price(tp_pips)

        for i in range(1, n):
            bar = data.iloc[i]
            open_px = float(bar["open"])
            high_px = float(bar["high"])
            low_px = float(bar["low"])
            close_px = float(bar["close"])

            # 1. Fill pending signal from previous bar's close at current bar's open
            if open_pos is None and pending_signal in {"BUY", "SELL"}:
                notional_acct = capital * self.bt_config.position_size_pct * self.bt_config.leverage
                notional_usd = float(self.converter.account_to_usd(notional_acct))
                equity_usd = float(self.converter.account_to_usd(capital))
                slip = self.slippage.estimate(norm, pending_signal, open_px, notional_usd, equity_usd)
                units = notional_usd / slip.fill_price
                lots = pip_def.units_to_lots(units)
                entry_fee = float(self.converter.usd_to_account(notional_usd * self.bt_config.commission_pct))
                open_pos = {
                    "direction": pending_signal,
                    "entry_idx": i,
                    "entry_price": slip.fill_price,
                    "units": units,
                    "lots": lots,
                    "sl": slip.fill_price - sl_dist if pending_signal == "BUY" else slip.fill_price + sl_dist,
                    "tp": slip.fill_price + tp_dist if pending_signal == "BUY" else slip.fill_price - tp_dist,
                    "entry_fee": entry_fee,
                    "entry_slip_cost": float(
                        self.converter.usd_to_account(notional_usd * (slip.slippage_bps / 10000.0))
                    ),
                }
                pending_signal = "NEUTRAL"

            # 2. Check SL/TP/expiry on active position
            if open_pos is not None:
                exit_px: float | None = None
                reason = ""
                d = open_pos["direction"]
                if d == "BUY":
                    if low_px <= open_pos["sl"]:
                        exit_px = open_pos["sl"]
                        reason = "stop_loss"
                    elif high_px >= open_pos["tp"]:
                        exit_px = open_pos["tp"]
                        reason = "take_profit"
                else:
                    if high_px >= open_pos["sl"]:
                        exit_px = open_pos["sl"]
                        reason = "stop_loss"
                    elif low_px <= open_pos["tp"]:
                        exit_px = open_pos["tp"]
                        reason = "take_profit"

                held_bars = i - open_pos["entry_idx"]
                if exit_px is None and (held_bars >= self.bt_config.max_holding_bars or i == n - 1):
                    exit_px = close_px
                    reason = "max_hold_expired" if i < n - 1 else "end_of_data"

                if exit_px is not None:
                    exit_dir = "SELL" if d == "BUY" else "BUY"
                    notional_usd = open_pos["units"] * exit_px
                    equity_usd = float(self.converter.account_to_usd(capital))
                    slip_exit = self.slippage.estimate(norm, exit_dir, exit_px, notional_usd, equity_usd)
                    exit_fee = float(self.converter.usd_to_account(notional_usd * self.bt_config.commission_pct))
                    signed_diff = (
                        (slip_exit.fill_price - open_pos["entry_price"])
                        if d == "BUY"
                        else (open_pos["entry_price"] - slip_exit.fill_price)
                    )
                    pips = signed_diff / pip_def.pip_size
                    gross_pnl = (
                        pips
                        * pip_def.pip_value_per_lot_at(
                            open_pos["entry_price"],
                            account_currency=self.account_currency,
                            converter=self.converter,
                        )
                        * open_pos["lots"]
                    )
                    total_fees = open_pos["entry_fee"] + exit_fee
                    total_slip = open_pos["entry_slip_cost"] + float(
                        self.converter.usd_to_account(notional_usd * (slip_exit.slippage_bps / 10000.0))
                    )
                    # Overnight/funding cost: prorate bps/day by bar interval.
                    funding_bps_per_day = self._funding_bps_per_day(norm, d)
                    bars_held = max(1, i - open_pos["entry_idx"])
                    bars_per_day = 1440.0 / max(1, self.bt_config.timeframe_minutes)
                    funding_cost = float(
                        self.converter.usd_to_account(notional_usd * (funding_bps_per_day / 10000.0) / bars_per_day * bars_held)
                    )
                    net_pnl = gross_pnl - total_fees - funding_cost
                    capital += net_pnl
                    trades.append(
                        {
                            "symbol": norm,
                            "direction": d,
                            "entry_idx": open_pos["entry_idx"],
                            "exit_idx": i,
                            "holding_bars": max(1, held_bars),
                            "entry_price": open_pos["entry_price"],
                            "exit_price": slip_exit.fill_price,
                            "gross_pnl": gross_pnl,
                            "fees": total_fees,
                            "slippage_cost": total_slip,
                            "funding_cost": round(funding_cost, 4),
                            "net_pnl": net_pnl,
                            "pips": pips,
                            "exit_reason": reason,
                        }
                    )
                    open_pos = None

            equity_curve.append(capital)

            # 3. Generate signal at bar i close (strictly causal slice data.iloc[:i+1])
            if open_pos is None and i < n - 1:
                pending_signal = strategy.generate_signal(data.iloc[: i + 1])

        metrics = self._compute_metrics(trades, equity_curve, n)
        return BacktestResult(
            symbol=norm,
            strategy_name=strategy.name,
            metrics=metrics,
            trades=trades,
            equity_curve=equity_curve,
        )

    def _compute_metrics(
        self,
        trades: list[dict[str, Any]],
        equity_curve: list[float],
        total_bars: int,
    ) -> PerformanceMetrics:
        init_cap = self.bt_config.initial_capital
        final_cap = equity_curve[-1] if equity_curve else init_cap
        total_return = (final_cap - init_cap) / init_cap

        bars_per_year = (365.0 * 24.0 * 60.0) / max(1, self.bt_config.timeframe_minutes)
        years = max(1e-4, total_bars / bars_per_year)
        annualized_return = ((max(final_cap, 1e-6) / init_cap) ** (1.0 / years)) - 1.0

        eq = np.asarray(equity_curve, dtype=float)
        peaks = np.maximum.accumulate(eq)
        drawdowns = (peaks - eq) / np.where(peaks > 0, peaks, 1.0)
        max_dd = float(np.max(drawdowns)) if len(drawdowns) else 0.0

        bar_rets = np.diff(eq) / np.where(eq[:-1] > 0, eq[:-1], 1.0) if len(eq) > 1 else np.array([0.0])
        mean_r = float(np.mean(bar_rets))
        std_r = float(np.std(bar_rets))
        downside = bar_rets[bar_rets < 0]
        down_std = float(np.std(downside)) if len(downside) > 0 else 0.0
        ann_factor = math.sqrt(bars_per_year)
        sharpe = (mean_r / std_r * ann_factor) if std_r > 1e-12 else 0.0
        sortino = (mean_r / down_std * ann_factor) if down_std > 1e-12 else 0.0
        calmar = (annualized_return / max_dd) if max_dd > 1e-9 else 0.0
        recovery = (total_return / max_dd) if max_dd > 1e-9 else 0.0

        if not trades:
            return PerformanceMetrics(
                total_return=total_return,
                annualized_return=annualized_return,
                win_rate=0.0,
                profit_factor=0.0,
                avg_winning_trade=0.0,
                avg_losing_trade=0.0,
                expectancy=0.0,
                max_drawdown=max_dd,
                sharpe=sharpe,
                sortino=sortino,
                calmar=calmar,
                recovery_factor=recovery,
                avg_holding_period=0.0,
                trade_frequency=0.0,
                fee_impact=0.0,
                slippage_impact=0.0,
            )

        nets = [float(t["net_pnl"]) for t in trades]
        wins = [x for x in nets if x > 0]
        losses = [x for x in nets if x <= 0]
        win_rate = len(wins) / len(trades)
        gross_wins = sum(wins)
        gross_losses = abs(sum(losses))
        profit_factor = (gross_wins / gross_losses) if gross_losses > 1e-9 else (10.0 if gross_wins > 0 else 0.0)
        avg_win = float(np.mean(wins)) if wins else 0.0
        avg_loss = float(np.mean(losses)) if losses else 0.0
        expectancy = float(np.mean(nets))
        avg_hold = float(np.mean([t["holding_bars"] for t in trades]))
        weeks = max(1e-4, (total_bars * self.bt_config.timeframe_minutes) / (7.0 * 24.0 * 60.0))
        trade_freq = len(trades) / weeks

        gross_abs = sum(abs(float(t["gross_pnl"])) for t in trades) or 1.0
        total_fees = sum(float(t["fees"]) for t in trades)
        total_slip = sum(float(t["slippage_cost"]) for t in trades)

        return PerformanceMetrics(
            total_return=round(total_return, 6),
            annualized_return=round(annualized_return, 6),
            win_rate=round(win_rate, 4),
            profit_factor=round(profit_factor, 4),
            avg_winning_trade=round(avg_win, 2),
            avg_losing_trade=round(avg_loss, 2),
            expectancy=round(expectancy, 2),
            max_drawdown=round(max_dd, 6),
            sharpe=round(sharpe, 4),
            sortino=round(sortino, 4),
            calmar=round(calmar, 4),
            recovery_factor=round(recovery, 4),
            avg_holding_period=round(avg_hold, 2),
            trade_frequency=round(trade_freq, 2),
            fee_impact=round(total_fees / gross_abs, 4),
            slippage_impact=round(total_slip / gross_abs, 4),
        )
