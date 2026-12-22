# AuSight AI Roadmap

## Verified & Implemented (v1.0.0)

- 5-instrument FX & Gold universe (`XAU_USD`, `EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`) with pip-aware accounting.
- Free/keyless multi-source failover `DataCollector` (optional OANDA practice -> Yahoo Finance, with synthetic offline fallback) + fail-safe `FeedHealthMonitor`.
- 24/5 `SessionClock` (Asian/London/NY/Overlap, Friday close, Sunday open) and `EconomicCalendar` (NFP/CPI/FOMC/ECB/BoE/BoJ + Forex Factory RSS).
- 70+ causal indicators (`FeatureEngineer`) + 4-state Gaussian HMM (`RegimeDetector`).
- 15-agent `CouncilOrchestrator` across 4 committees with hierarchical consensus, diversity tracking, and auto-disable.
- Fail-closed 8-check `SignalIntegrityGate`, 7-layer `CircuitBreakerManager`, and leverage-aware `RiskManager`.
- `PaperTradingEngine` (spread, ECN commission, adaptive slippage) — strictly paper-only.
- PyTorch (`LSTM`, `GRU`, `BiLSTM`, `Attention`), XGBoost `MetaLabeler`, `HeterogeneousEnsemble`, `ConformalPredictor`, `ShapExplainer`.
- `Backtester` with 16 metrics, `DatabaseManager` (SQLite WAL + TimescaleDB with async routing/fallback), CLI (`main.py`), and zero-CDN Flask/Socket.IO dashboard.
- 15-agent `CouncilOrchestrator` as the default live path, including implemented `DRLAgent` (deterministic tabular Q-learning) and `AdaptiveGAAgent` (deterministic GA over indicator-signal weights).
- Optional read-only OANDA v20 practice pricing stream (`price_streamer.py`) wired into `monitor`/`trade`, plus multi-currency paper accounting (`account_currency` + static `fx_rates_usd_per_unit`).
- `MLTrainer.predict_with_uncertainty()` Monte-Carlo-dropout bands, `AdaptiveRetrainingMonitor`/`ProbationManager` runtime wiring, `/api/reports/pairs`, and Playwright browser E2E tests.

---

## Current Priorities

1. Complete 3-month continuous forward paper-testing soak against OANDA v20 practice data (live connectivity still requires operator credentials).
2. Retrain and calibrate `MetaLabeler` and ML heads on real collected historical candles; current `models/` artifacts are synthetic smoke weights.
3. Validate out-of-sample edge of `DRLAgent` and `AdaptiveGAAgent` against baselines (or tune/replace if they do not add value).
4. Refresh the static `fx_rates_usd_per_unit` table from a market feed (or document a manual update cadence) for non-USD accounts.

_Note: the 2026-12-20 audit fixes and the 2026-12-23 remaining-items completion are recorded in [AUDIT_REPORT.md](AUDIT_REPORT.md), [CHANGELOG.md](CHANGELOG.md), and [REMAINING_ISSUES.md](REMAINING_ISSUES.md)._

---

## Planned Research Work

- Expand `EconomicCalendar` with additional free/keyless structured event calendar parsing.
- Automated FX-rate refresh for multi-currency accounts.
- CI browser-runner job so `tests/test_browser_e2e.py` runs on every push instead of skipping without Chromium.
