# AuSight AI Roadmap

## Verified & Implemented (v1.0.0)

- 5-instrument FX & Gold universe (`XAU_USD`, `EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`) with pip-aware accounting.
- Multi-source failover `DataCollector` (OANDA practice -> Twelve Data -> Yahoo Finance -> Alpha Vantage) + fail-safe `FeedHealthMonitor`.
- 24/5 `SessionClock` (Asian/London/NY/Overlap, Friday close, Sunday open) and `EconomicCalendar` (NFP/CPI/FOMC/ECB/BoE/BoJ + Forex Factory RSS).
- 70+ causal indicators (`FeatureEngineer`) + 4-state Gaussian HMM (`RegimeDetector`).
- 15-agent `CouncilOrchestrator` across 4 committees with hierarchical consensus, diversity tracking, and auto-disable.
- Fail-closed 8-check `SignalIntegrityGate`, 7-layer `CircuitBreakerManager`, and leverage-aware `RiskManager`.
- `PaperTradingEngine` (spread, ECN commission, adaptive slippage) — strictly paper-only.
- PyTorch (`LSTM`, `GRU`, `BiLSTM`, `Attention`), XGBoost `MetaLabeler`, `HeterogeneousEnsemble`, `ConformalPredictor`, `ShapExplainer`.
- `Backtester` with 16 metrics, `DatabaseManager` (SQLite WAL + TimescaleDB), CLI (`main.py`), and zero-CDN Flask/Socket.IO dashboard.

---

## Current Priorities

1. Complete 3-month continuous forward paper-testing soak against OANDA v20 practice data.
2. Wire `CouncilOrchestrator` as the unified default live path across all monitoring entry points and train uncertainty heads.
3. Add live OANDA streaming price consumer to complement REST polling.

---

## Planned Research Work

- Replace `DRLAgent` and `AdaptiveGAAgent` stubs with validated, walk-forward-tested implementations (or remove if out-of-sample Sharpe does not beat baseline).
- Expand `EconomicCalendar` with live Trading Economics structured event calendar parsing.
- Add multi-currency account base conversion (EUR/GBP account denomination support).
