# AuSight AI — Implementation & AI Handoff Plan

> **Purpose:** This document is both the master engineering blueprint and a **live handoff state tracker** so any AI engineer or developer can immediately understand what is built, what is verified, and what remains — without re-discovering the architecture.

**Source specification:** [AuSight-AI-build-prompt.md](AuSight-AI-build-prompt.md)

---

## 1. Non-Negotiable Architecture Rules

1. **Paper Trading Only (Hard Non-Goal):** Never add broker-side live order placement or real-money execution paths. All fills go through `monitoring_system.execution_engine.PaperTradingEngine` / `order_executor.OrderExecutor`.
2. **Fail-Closed Everywhere:** `SignalIntegrityGate`, `RiskManager`, `CircuitBreakerManager`, and `FeedHealthMonitor` reject on any exception or missing data — never approve on error.
3. **Forex != Crypto (24/5 Market Microstructure):**
   - Universe: `XAU_USD`, `EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`.
   - Timeframes: `5m`, `15m`, `1h`, `4h`, `1d` (default `15m`).
   - Pip-aware accounting via `config.json -> pip_definitions` (`XAU_USD`: 0.1 / 100 oz, `USD_JPY`: 0.01 / 100k, majors: 0.0001 / 100k).
   - 24/5 Sessions (UTC): Asian `00:00-09:00`, London `08:00-17:00`, NY `13:00-22:00`, Overlap `13:00-17:00`, Friday close `21:00 UTC`, Sunday open `22:00 UTC`.
   - Economic Event Blackout: 30 min before/after NFP, CPI, FOMC, ECB, BoE, BoJ.
4. **Leakage Prevention (ML):** Chronological splits only, scaler fit on train fold only, purge/embargo overlapping horizon bars, strictly causal features.
5. **No CDN in Dashboard:** All HTML/CSS/JS served locally from `monitoring_system/static/` and `monitoring_system/templates/`.
6. **Lazy ML Imports:** `main.py` imports heavy ML modules (`torch`, `ml_trainer`, `heterogeneous_ensemble`, `shap_explainer`) lazily so CLI startup stays fast.
7. **Honesty Standard:** README, `AuSight-AI-build-prompt.md` Sections 21/23, and `REMAINING_ISSUES.md` must stay synced with actual behavior and preserve the disclaimer block verbatim. Current truth: the 15-agent `CouncilOrchestrator` is the live path; `DRLAgent` (tabular Q-learning) and `AdaptiveGAAgent` (deterministic GA) are implemented and causally validated with no robust demonstrated edge (`AGENT_VALIDATION.md`); shipped `models/` artifacts were retrained on real Yahoo Finance history but are uncalibrated research weights with an unstable walk-forward; live OANDA practice connectivity is unverified without operator credentials (`scripts/verify_oanda_practice.py` ready); plain PostgreSQL roundtrip verified live locally while true TimescaleDB hypertables are enforced by CI.

---

## 2. Phase Tracker & Module Checklist

### Phase 1: Repository Scaffold & Tooling
- [x] `HANDOFF_PLAN.md` (this file)
- [x] `LICENSE` (MIT)
- [x] `.gitignore`, `.env.example`
- [x] `config.json` (Section 15 schema + `account_currency`, `fx_rates_usd_per_unit`, `streaming`)
- [x] `requirements.txt`, `requirements-dev.txt`
- [x] `pyproject.toml` (ruff + project metadata), `mypy.ini`, `pytest.ini`
- [x] `Makefile` (`test`, `test-fast`, `test-smoke`, `lint`, `typecheck`, `compile`)
- [x] `Dockerfile`, `docker-compose.yml` (AuSight AI + TimescaleDB)
- [x] `.github/workflows/ci.yml` (lint, compile, pytest + TimescaleDB service, API smoke, dependency audit, Docker build)

### Phase 2: Forex Core, Clock, Calendar & Data Feeds
- [x] `logging_config.py` — structured logging (`LOG_LEVEL` env override)
- [x] `ausight_ai/__init__.py`, `ausight_ai/core/config.py`, `ausight_ai/core/indicators.py`
- [x] `session_clock.py` — UTC session detector, overlap flag, Friday-close proximity, weekend check
- [x] `economic_calendar.py` — NFP/FOMC/CPI/ECB/BoE/BoJ schedule + free Forex Factory RSS + blackout checker
- [x] `feed_health.py` — fail-safe `DEGRADED` default until fresh bar/tick arrives
- [x] `data_collector.py` — free-only priority failover (`oanda` -> `yahoo`) with synthetic offline fallback, OHLCV normalization
- [x] `sentiment_providers.py` — free/keyless FXStreet, Investing.com, MarketWatch RSS (Forex Factory weekly XML is parsed by `EconomicCalendar`)
- [x] `news_analyzer.py` — VADER + keyword forex sentiment scoring (`[-1, +1]`)
- [x] `macro_sentiment.py` — DXY, US10Y, VIX, S&P 500, Gold-Silver ratio, Fed funds rate, rate differentials
- [x] `price_streamer.py` — read-only OANDA v20 practice pricing-stream consumer + `StreamingPriceCache` (optional, wired into orchestrator/CLI); OHLCV candles still REST-polled

### Phase 3: Feature Engineering, Regime Detection & ML Stack
- [x] `feature_engineer.py` — OHLCV validation, 70+ technical/microstructure/macro indicators, strictly causal
- [x] `regime_detector.py` — 4-state Gaussian HMM (`TRENDING_UP`, `TRENDING_DOWN`, `SIDEWAYS`, `VOLATILE`, `UNKNOWN`)
- [x] `meta_labeler.py` — XGBoost meta-labeler with exact 26 `FEATURE_NAMES` (Section 11), walk-forward CV (30 rounds)
- [x] `ml_trainer.py` — PyTorch `LSTM`, `GRU`, `BiLSTM`, `Attention`, `ModelConfig`, chronological walk-forward, CPU-safe, `predict_with_uncertainty()` Monte-Carlo dropout bands
- [x] `heterogeneous_ensemble.py` — `LSTMBaseLearner`, `XGBoostBaseLearner`, `TabNetBaseLearner`, `Ridge` meta-learner
- [x] `conformal_prediction.py` — split/walk-forward conformal intervals at 95%
- [x] `shap_explainer.py` — TreeExplainer/KernelExplainer feature attributions
- [x] `adaptive_retraining.py` — performance-decay detection + retraining trigger + auto-disable hook

### Phase 4: 15-Agent Council, Integrity Gate, Risk & Execution
- [x] `ausight_ai/agents/seasonality_agent.py` — `WEEKLY_SEASONAL_BIAS` + EOM/overlap/Friday-squaring/quarter-end USD
- [x] `ausight_ai/agents/pairs_trading_agent.py` — cointegration / spread z-score using `PAIR_MAP`
- [x] `council_v2.py` — 15 agents across 4 committees (`Technical 1.0`, `ML 0.9`, `Execution 0.8`, `Sentiment 0.6`), `CouncilOrchestrator`, `CouncilSignal`, `AgentPerformance` auto-disable; `DRLAgent` deterministic tabular Q-learning and `AdaptiveGAAgent` deterministic GA (implemented; causal validation shows no robust edge, see `AGENT_VALIDATION.md`)
- [x] `hierarchical_consensus_manager.py`, `dynamic_committee_weights.py`, `ensemble_diversity_tracker.py`
- [x] `signal_integrity_gate.py` — 8 mandatory fail-closed checks + session/news-blackout/Friday-close checks + `MTF_RULES` + `REGIME_PERMISSIONS`
- [x] `alpha_filters.py`, `signal_preprocessor.py`, `signal_generator.py`, `probation_manager.py`
- [x] `correlation_manager.py`, `portfolio_optimizer.py`
- [x] `circuit_breakers.py` — 7 breakers (daily loss, consecutive losses, trailing WR, ATR spike, news blackout, weekend gap, session open volatility)
- [x] `risk_manager.py` — `PositionSizer`, `StopLossManager`, `MarketRiskCalculator`, `PortfolioRiskMonitor`, `RiskManager`, `RiskCheck`, pip-aware stops, 30:1 leverage cap, weekend VaR surcharge
- [x] `slippage_model.py`, `order_executor.py`, `monitoring_system/execution_engine.py` (`PaperTradingEngine`)

### Phase 5: Persistence, Backtester, Orchestration, CLI & Dashboard
- [x] `db_layer.py` — `DatabaseManager` (SQLite WAL default + TimescaleDB/asyncpg optional with async repository methods, sync routing, SQLite fallback, audit forensics tables)
- [x] `migrate_to_postgres.py`, `migrate_to_timescaledb.py`
- [x] `backtester.py` — `SMAStrategy`, `RSIStrategy`, `MACDStrategy`, `CustomStrategy`, `AISignalStrategy`, `BacktestConfig`, `PerformanceMetrics` (all 16 metrics)
- [x] `pair_report_generator.py`, `performance_profiler.py`, `report_writer.py`, `trading_orchestrator.py`
- [x] `main.py` — CLI modes (`collect`, `analyze`, `monitor`, `trade`, `backtest`, `train`) with lazy ML imports
- [x] `monitoring_system/monitoring_api.py` — Flask + Socket.IO REST + WebSocket API
- [x] `monitoring_system/templates/` & `monitoring_system/static/` — 9 views (Live, Trading, Forensics, Backtest, Intelligence, Agents, Validation, Reports, Settings), 100% local assets (no CDN)

### Phase 6: Verification, Scripts, Tests (700+) & Documentation
- [x] `scripts/` — `dependency_audit.py`, `import_smoke.py`, `benchmark_pipeline.py`, `refresh_fx_rates.py`, `verify_oanda_practice.py`, `verify_timescaledb.py`, `retrain_models.py`, `validate_agents.py`
- [x] `tests/` — 704 pytest tests (701 non-smoke + 3 smoke; unit, integration, property-based accounting, ML, Playwright browser E2E, TimescaleDB/plain-PG routing, gap-solution script tests)
- [x] `docs/` — architecture SVG/banner artwork
- [x] All 17 mandatory docs (`README.md`, `ARCHITECTURE.md`, `INSTALLATION.md`, `CONFIGURATION.md`, `DATABASE.md`, `BACKTESTING.md`, `RISK_MANAGEMENT.md`, `MODEL_TRAINING.md`, `API.md`, `TROUBLESHOOTING.md`, `ROADMAP.md`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `CHANGELOG.md`, `RELEASE_NOTES.md`, `REMAINING_ISSUES.md`, `FINSIGHT_PARITY.md`)

---

## 3. Standard Verification Commands (For Any AI Continuing Work)

```powershell
# Compile check
python -m compileall .

# Lint check
ruff check .

# Fast unit + integration suite (excludes slow ML / network smoke tests)
pytest -m "not smoke"

# Smoke tests (CLI & API startup)
pytest -m smoke

# Typecheck
mypy ausight_ai session_clock.py economic_calendar.py risk_manager.py signal_integrity_gate.py
```

### Latest verification snapshot (2026-12-25)

- `python -m compileall -q .` — pass
- `ruff check .` — all checks passed
- `mypy ausight_ai session_clock.py economic_calendar.py risk_manager.py signal_integrity_gate.py feed_health.py` — no issues (12 files)
- `python scripts/import_smoke.py` — 44 modules imported cleanly; `python scripts/dependency_audit.py` — 16 runtime modules verified
- `pytest -m "not smoke and not browser"` — 700 tests passed; `pytest tests/test_browser_e2e.py -m browser` — 1 passed (Playwright + Chromium locally; 701 non-smoke total; ~6.5 min + ~1.5 min on CPU)
- `pytest -m smoke` — all 3 CLI/API smoke tests passed
- Live checks: `scripts/refresh_fx_rates.py` wrote 7 keyless Yahoo rates; `scripts/retrain_models.py --source yahoo` retrained both models on 1,200 real XAU_USD 1h bars; `scripts/validate_agents.py` produced honest baseline comparisons (`AGENT_VALIDATION.md`); `scripts/verify_timescaledb.py` passed a full live plain-PostgreSQL roundtrip against a temporary local database (extension absent) and correctly fails with `--require-timescale`.
- Dashboard assets verified 100% local (no CDN) by browser E2E request capture and no broker order-submission endpoints exist
- Open verification gap: live OANDA practice connectivity/credentials remains unverified in this environment (see `REMAINING_ISSUES.md`); true TimescaleDB hypertables are enforced by the CI service container.

---

## 4. Key Contracts Between Modules (Do Not Break)

1. **`ausight_ai.core.config.load_config(path="config.json") -> dict[str, Any]`**: Loads JSON and applies env overrides (`DATABASE_URL`, `DB_BACKEND`, `OANDA_API_KEY`, `OANDA_ACCOUNT_ID`, `AUSIGHT_SECRET_KEY`, `LOG_LEVEL`). No paid or key-based provider variables exist.
2. **OHLCV DataFrame contract**: Columns `["timestamp", "open", "high", "low", "close", "volume"]` (or UTC `DatetimeIndex` + OHLCV columns); `timestamp` is timezone-aware UTC.
3. **Agent contract**: `agent.evaluate(df, context) -> AgentVote(agent_name, direction, confidence, reason, metadata)` where `direction in {"BUY", "SELL", "NEUTRAL"}` and `0.0 <= confidence <= 1.0`. Exceptions inside an agent return `NEUTRAL, 0.0` and log traceback.
4. **Gate contract**: `SignalIntegrityGate.evaluate(signal, market_data, context) -> GateResult(passed, reasons, checks_passed, checks_failed, metadata)`. Always fail-closed.
5. **Risk contract**: `RiskManager.evaluate_trade(...) -> RiskCheck(approved, recommended_size, recommended_lots, risk_score, violations, warnings, leverage_used, margin_required)`.
6. **Paper-only invariant**: `PaperTradingEngine` never connects to any live or practice order-submission endpoint; OANDA is strictly read-only (`GET /v3/instruments/{instrument}/candles`, `GET /v3/accounts/{id}/pricing`, and the read-only practice pricing stream `/v3/accounts/{id}/pricing/stream`).
