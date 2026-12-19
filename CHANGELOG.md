# Changelog

All notable changes to AuSight AI are documented in this file.

## [1.0.0] - 2026-12-17

### Added
- Complete 5-instrument FX & Gold universe (`XAU_USD`, `EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`) with pip-aware accounting.
- 24/5 `SessionClock` (Asian/London/NY/Overlap, Friday close, Sunday open) and `EconomicCalendar` (NFP/CPI/FOMC/ECB/BoE/BoJ + Forex Factory RSS).
- Multi-source `DataCollector` failover (`oanda` -> `twelvedata` -> `yahoo` -> `alpha_vantage`) and `FeedHealthMonitor` (`DEGRADED` fail-safe default).
- `FeatureEngineer` (70+ causal indicators + macro features) and 4-state Gaussian HMM `RegimeDetector`.
- 15-agent `CouncilOrchestrator` across 4 committees (`Technical`, `ML`, `Execution`, `Sentiment`), hierarchical consensus, diversity tracking, and auto-disable.
- Fail-closed 8-check `SignalIntegrityGate`, 7-layer `CircuitBreakerManager`, and leverage-aware `RiskManager`.
- `PaperTradingEngine` (simulated fills + spread + ECN commission + adaptive slippage) with zero real-money path.
- `MetaLabeler` (26 FX features, 30-round walk-forward CV), `MLTrainer` (`LSTM`, `GRU`, `BiLSTM`, `Attention`), `HeterogeneousEnsemble` (LSTM + XGBoost + TabNet -> Ridge), `ConformalPredictor`, `ShapExplainer`, `AdaptiveRetrainingMonitor`.
- `Backtester` with 16 metrics, `DatabaseManager` (SQLite WAL + TimescaleDB), `main.py` CLI, zero-CDN Flask + Socket.IO dashboard, Docker Compose, and CI workflow.

### Fixed
- `DatabaseManager` now always initializes the local SQLite schema so synchronous read/write helpers work even when `DB_BACKEND=timescaledb` / `DATABASE_URL` environment overrides are set.
