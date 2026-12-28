# AuSight AI Roadmap

## Verified & Implemented (v1.0.0)

- 5-instrument FX & Gold universe (`XAU_USD`, `EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`) with pip-aware accounting.
- Free/keyless multi-source failover `DataCollector` (Yahoo Finance primary; optional OANDA practice; synthetic offline fallback) + fail-safe `FeedHealthMonitor`. `XAU_USD` uses real `GC=F` futures volume (volume gate active); FX pairs use synthetic constant volume, so the gate skips volume for them and enforces the other 7 checks.
- 24/5 `SessionClock` (Asian/London/NY/Overlap, Friday close, Sunday open) and `EconomicCalendar` (NFP/CPI/FOMC/ECB/BoE/BoJ + Forex Factory weekly XML with fail-closed builtin fallback).
- 70+ causal indicators (`FeatureEngineer`) + 4-state Gaussian HMM (`RegimeDetector`).
- 15-agent `CouncilOrchestrator` across 4 committees with hierarchical consensus, diversity tracking, and auto-disable.
- Fail-closed 8-check `SignalIntegrityGate`, 7-layer `CircuitBreakerManager`, and leverage-aware `RiskManager`.
- `PaperTradingEngine` (spread, ECN commission, adaptive slippage) — strictly paper-only.
- PyTorch (`LSTM`, `GRU`, `BiLSTM`, `Attention`), XGBoost `MetaLabeler`, `HeterogeneousEnsemble`, `ConformalPredictor`, `ShapExplainer`.
- `Backtester` with 16 metrics, `DatabaseManager` (SQLite WAL + TimescaleDB with async routing/fallback), CLI (`main.py`), and zero-CDN Flask/Socket.IO dashboard.
- 15-agent `CouncilOrchestrator` as the default live path, including implemented `DRLAgent` (deterministic tabular Q-learning) and `AdaptiveGAAgent` (deterministic GA over indicator-signal weights).
- Optional read-only OANDA v20 practice pricing stream (`price_streamer.py`) wired into `monitor`/`trade` plus read-only `scripts/verify_oanda_practice.py` verifier, and multi-currency paper accounting (`account_currency` + static `fx_rates_usd_per_unit` fail-safe defaults + optional freshness-checked keyless Yahoo FX cache via `scripts/refresh_fx_rates.py`).
- `MLTrainer.predict_with_uncertainty()` Monte-Carlo-dropout bands, `AdaptiveRetrainingMonitor`/`ProbationManager` runtime wiring, `/api/reports/pairs`, reproducible real-data retraining (`scripts/retrain_models.py`), causal DRL/GA validation (`scripts/validate_agents.py`, `AGENT_VALIDATION.md`), live DB verifier (`scripts/verify_timescaledb.py`), and Playwright browser E2E tests with Chromium in CI.

---

## Current Priorities

1. Complete 3-month continuous forward paper-testing soak against OANDA v20 practice data (run `scripts/verify_oanda_practice.py` first; live connectivity still requires operator credentials).
2. Calibrate and validate `MetaLabeler`/LSTM on longer histories and out-of-sample folds; current `models/` artifacts were retrained on real Yahoo Finance history but remain uncalibrated (meta walk-forward flagged unstable) with no demonstrated edge.
3. Improve or reconsider `DRLAgent` and `AdaptiveGAAgent`; causal validation shows no robust out-of-sample edge, so they remain single council votes only.
4. Schedule periodic refresh of the optional keyless FX cache (`data/fx_rates.json`) and monitor third-party free feed availability (Forex Factory rate limits).

_Note: the 2026-12-20 audit fixes, the 2026-12-23 remaining-items completion, and the 2026-12-25 gap-closure pass are recorded in [AUDIT_REPORT.md](AUDIT_REPORT.md), [CHANGELOG.md](CHANGELOG.md), and [REMAINING_ISSUES.md](REMAINING_ISSUES.md)._

---

## Planned Research Work

- Expand `EconomicCalendar` with additional free/keyless structured event calendar parsing and resilience against third-party feed changes/rate limits.
- Scheduled automatic refresh and staleness alerting for `data/fx_rates.json` (current refresh is an explicit script).
- Extend Playwright browser E2E coverage across more dashboard views and API error states.
