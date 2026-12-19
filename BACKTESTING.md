# Backtesting Guide

`backtester.py` simulates bar-by-bar strategy performance over historical FX and Gold OHLCV series with strict zero look-ahead semantics.

---

## Built-In Strategies

| Class | Logic |
|---|---|
| `SMAStrategy` | Fast/slow SMA crossover (default 10/30) |
| `RSIStrategy` | Oversold/overbought RSI mean-reversion (default 35/65) |
| `MACDStrategy` | MACD histogram zero-line crossover |
| `CustomStrategy` | Wraps any causal callable `fn(history_df) -> str` |
| `AISignalStrategy` | Delegates to `CouncilOrchestrator` |

---

## Cost Model (Pip-Aware)

`BacktestConfig` defaults:
- **Commission:** `0.02%` (`0.0002`, typical ECN) per side
- **Spread:** Configured per instrument in `config.json -> pip_definitions` (`0.8-2.0` pips)
- **Adaptive Slippage:** `base_bps = 1.0`, `impact_factor = 5.0 bps` per `1%` of portfolio notional, capped at `25 bps`
- **PnL Accounting:** Computed via `pip_definitions` (`pip_size`, `pip_value_usd_per_lot`, `lot_size`)

---

## Performance Metrics (16)

1. `total_return`
2. `annualized_return`
3. `win_rate`
4. `profit_factor`
5. `avg_winning_trade`
6. `avg_losing_trade`
7. `expectancy`
8. `max_drawdown`
9. `sharpe`
10. `sortino`
11. `calmar`
12. `recovery_factor`
13. `avg_holding_period`
14. `trade_frequency`
15. `fee_impact`
16. `slippage_impact`

---

## Mandatory Bias Prevention Checklist

- [x] **Signals generated on close, filled on next bar:** `Backtester.run` evaluates `strategy.generate_signal(data.iloc[:i+1])` at bar `i` close and fills on bar `i+1` open.
- [x] **Features computed only from data available at decision time:** All indicators in `ausight_ai/core/indicators.py` and `FeatureEngineer` are strictly causal.
- [x] **Chronological splits, not random:** All ML validation splits preserve strict time order.
- [x] **Parameters chosen on in-sample, checked out-of-sample:** Walk-forward folds evaluate unseen future windows.
- [x] **Fees and slippage enabled:** ECN commissions, pip spreads, and adaptive slippage are enabled by default.
- [x] **Universe matches tradable instruments:** Tested strictly on the 5-instrument FX/Gold universe (`XAU_USD`, `EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`).
- [x] **Sample covers more than one market regime:** Validate across trending, sideways, and volatile periods before trusting metrics.
