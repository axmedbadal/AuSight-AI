# FinSight-AI Parity Matrix

This document maps every FinSight-AI module into AuSight AI, specifying which components were mirrored, adapted for Forex & Gold (24/5), or newly created.

---

## Newly Added Modules (Forex-Specific)

| Module | Purpose |
|---|---|
| `session_clock.py` | 24/5 FX session clock (Asian, London, NY, London/NY overlap, Friday close blackout, Sunday open) |
| `economic_calendar.py` | High-impact macro event tracker (NFP, CPI, FOMC, ECB, BoE, BoJ + Forex Factory RSS/XML) and blackout windows |
| `price_streamer.py` | Read-only OANDA v20 practice pricing-stream consumer (newline-delimited HTTP) + thread-safe tick cache; no order endpoints |

---

## Adapted for Forex & Gold (24/5, Pips, Macro, Tick Volume)

| Module | Forex Adaptation |
|---|---|
| `config.json` & `ausight_ai/core/config.py` | Replaced crypto pairs with `fx_universe` (`XAU_USD`, `EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`), added `pip_definitions`, `sessions`, `economic_events`, `pair_strategy_boosts`, `leverage_cap: 30`, plus `account_currency`/`fx_rates_usd_per_unit` multi-currency conversion and `streaming` settings |
| `data_collector.py` | Replaced crypto exchanges with free/keyless OANDA v20 REST (practice, optional) -> Yahoo Finance FX failover, plus synthetic offline bars |
| `sentiment_providers.py` & `news_analyzer.py` | Replaced crypto feeds with keyless FXStreet, Investing.com, and MarketWatch RSS, Forex Factory weekly XML calendar (parsed by `EconomicCalendar`), and FX keyword lexicon |
| `macro_sentiment.py` | Added DXY (`DX-Y.NYB`), US 10Y (`^TNX`), VIX (`^VIX`), S&P 500 (`^GSPC`), Gold-Silver ratio, Fed funds rate, and policy rate differentials |
| `feature_engineer.py` & `ausight_ai/core/indicators.py` | Added session-scoped VWAP reset, pip spreads, session/NFP/FOMC timing, and macro features |
| `meta_labeler.py` | Replaced crypto microstructure features with the exact 26 FX/macro/session `FEATURE_NAMES` |
| `ausight_ai/agents/seasonality_agent.py` | Replaced crypto seasonality with `WEEKLY_SEASONAL_BIAS`, EOM rebalancing, London/NY overlap, Friday squaring, quarter-end USD demand |
| `ausight_ai/agents/pairs_trading_agent.py` | Retargeted `PAIR_MAP` to `XAU_USD <-> USD_JPY/AUD_USD` and `EUR_USD <-> GBP_USD` |
| `council_v2.py` | Adapted `MarketMakerAgent` to pips, `SmartRouterAgent` to tick volume, `VWAPAgent` to session VWAP, `SeasonalityAgent`/`PairsTradingAgent` to FX |
| `signal_integrity_gate.py` | Added `ScalperAgent` London/NY overlap check, news event blackout, and Friday close blackout inside Regime Consistency |
| `risk_manager.py` & `circuit_breakers.py` | Outputs units + lots, pip-aware SL/TP, 30:1 leverage cap, weekend gap VaR surcharge, news & session-open breakers |
| `slippage_model.py`, `backtester.py`, `monitoring_system/execution_engine.py` | Pip-aware PnL & spread accounting, ECN commission, adaptive slippage capped at 25 bps |
| `correlation_manager.py` | Configured FX/Gold clusters (`XAU_USD/USD_JPY/AUD_USD` and `EUR_USD/GBP_USD`) |

---

## Mirrored Architecture (Preserved Pattern)

| Module | Role |
|---|---|
| `regime_detector.py` | 4-state Gaussian HMM (`TRENDING_UP`, `TRENDING_DOWN`, `SIDEWAYS`, `VOLATILE`, `UNKNOWN`) |
| `ml_trainer.py` | PyTorch `LSTM`, `GRU`, `BiLSTM`, `Attention`, `ModelConfig`, chronological walk-forward CV |
| `heterogeneous_ensemble.py` | `LSTMBaseLearner`, `XGBoostBaseLearner`, `TabNetBaseLearner`, `Ridge` meta-learner |
| `conformal_prediction.py` | Split conformal 95% intervals |
| `shap_explainer.py` | Per-prediction feature attributions |
| `adaptive_retraining.py` | Performance-decay monitoring and agent auto-disable thresholds |
| `hierarchical_consensus_manager.py`, `dynamic_committee_weights.py`, `ensemble_diversity_tracker.py` | Committee aggregation, dynamic weights, entropy & herding |
| `alpha_filters.py`, `signal_preprocessor.py`, `signal_generator.py`, `probation_manager.py` | Signal preprocessing, post-gate filters, probation scaling |
| `portfolio_optimizer.py` | SLSQP risk parity & inverse-volatility allocation |
| `db_layer.py`, `migrate_to_postgres.py`, `migrate_to_timescaledb.py` | SQLite WAL default + TimescaleDB hypertables with async repository routing and SQLite fallback |
| `monitoring_system/monitoring_api.py` & static UI | Flask + Socket.IO 9-view zero-CDN dashboard |
| `main.py`, `trading_orchestrator.py`, `order_executor.py`, `report_writer.py`, `pair_report_generator.py`, `performance_profiler.py`, `feed_health.py`, `logging_config.py` | CLI modes, end-to-end orchestration, reporting, profiling, feed health, logging |

---

## Complete Module Coverage (Every FinSight-AI Module Accounted For)

The matrix below cross-checks every Python module, subpackage, and auxiliary file in the local FinSight-AI repository against AuSight AI. A module is never silently omitted: crypto-only or developer-tooling modules are explicitly marked "Not mirrored" with the reason.

### Top-level FinSight-AI modules

| FinSight-AI module | AuSight AI disposition | AuSight AI counterpart / reason |
|---|---|---|
| `adaptive_retraining.py` | Mirrored | `adaptive_retraining.py` |
| `alpha_filters.py` | Mirrored | `alpha_filters.py` |
| `backtester.py` | Adapted | `backtester.py` (pip-aware costs, 16 metrics, FX strategies) |
| `circuit_breakers.py` | Adapted | `circuit_breakers.py` (news blackout, weekend gap, session-open volatility added) |
| `conformal_prediction.py` | Mirrored | `conformal_prediction.py` |
| `correlation_manager.py` | Adapted | `correlation_manager.py` (FX/Gold clusters) |
| `council_v2.py` | Adapted | `council_v2.py` (15 agents, FX agents and pip-aware execution agents) |
| `data_collector.py` | Adapted | `data_collector.py` (OANDA v20 practice, Yahoo Finance FX, synthetic offline fallback) |
| `db_layer.py` | Adapted | `db_layer.py` (SQLite WAL default + optional TimescaleDB) |
| `dynamic_committee_weights.py` | Mirrored | `dynamic_committee_weights.py` |
| `ensemble_diversity_tracker.py` | Mirrored | `ensemble_diversity_tracker.py` |
| `feature_engineer.py` | Adapted | `feature_engineer.py` + `ausight_ai/core/indicators.py` (session VWAP, pip spreads, macro features) |
| `feed_health.py` | Mirrored | `feed_health.py` (fail-safe `DEGRADED` default) |
| `heterogeneous_ensemble.py` | Mirrored | `heterogeneous_ensemble.py` |
| `hierarchical_consensus_manager.py` | Mirrored | `hierarchical_consensus_manager.py` |
| `logging_config.py` | Mirrored | `logging_config.py` |
| `macro_sentiment.py` | Adapted | `macro_sentiment.py` (DXY, US10Y, VIX, S&P 500, gold/silver ratio, rate differentials) |
| `main.py` | Adapted | `main.py` (CLI modes: collect, analyze, monitor, trade, backtest, train) |
| `meta_labeler.py` | Adapted | `meta_labeler.py` (26 FX `FEATURE_NAMES`, 30-round walk-forward) |
| `migrate_to_postgres.py` | Mirrored | `migrate_to_postgres.py` |
| `migrate_to_timescaledb.py` | Mirrored | `migrate_to_timescaledb.py` |
| `ml_trainer.py` | Mirrored | `ml_trainer.py` (LSTM, GRU, BiLSTM, Attention; chronological walk-forward) |
| `monitoring_system/execution_engine.py` | Adapted | `monitoring_system/execution_engine.py` (`PaperTradingEngine`, pip-aware fills) |
| `monitoring_system/monitoring_api.py` | Adapted | `monitoring_system/monitoring_api.py` (Flask + Socket.IO, 9 views, zero CDN) |
| `news_analyzer.py` | Adapted | `news_analyzer.py` (FX keyword lexicon + VADER) |
| `order_executor.py` | Adapted | `order_executor.py` (paper-only simulation; no real order path) |
| `pair_report_generator.py` | Mirrored | `pair_report_generator.py` |
| `performance_profiler.py` | Mirrored | `performance_profiler.py` |
| `portfolio_optimizer.py` | Mirrored | `portfolio_optimizer.py` (risk parity / inverse volatility) |
| `probation_manager.py` | Mirrored | `probation_manager.py` |
| `regime_detector.py` | Mirrored | `regime_detector.py` (4-state Gaussian HMM) |
| `report_writer.py` | Mirrored | `report_writer.py` |
| `risk_manager.py` | Adapted | `risk_manager.py` (pip-aware stops, lots, 30:1 leverage cap, weekend VaR surcharge) |
| `sentiment_providers.py` | Adapted | `sentiment_providers.py` (free/keyless FXStreet, Investing.com, MarketWatch RSS; Forex Factory weekly XML is parsed by `EconomicCalendar`) |
| `shap_explainer.py` | Mirrored | `shap_explainer.py` |
| `signal_generator.py` | Adapted | `signal_generator.py` (Regime -> Council -> Meta-Labeler -> Gate) |
| `signal_integrity_gate.py` | Adapted | `signal_integrity_gate.py` (8 fail-closed checks + session/news/Friday-close rules) |
| `signal_preprocessor.py` | Mirrored | `signal_preprocessor.py` |
| `slippage_model.py` | Adapted | `slippage_model.py` (FX pip spreads, adaptive impact capped at 25 bps) |
| `trading_orchestrator.py` | Adapted | `trading_orchestrator.py` (paper-only orchestration, OANDA read-only feed + optional streaming cache, probation/retraining wiring) |
| `admin.py` | Not mirrored | FinSight unified admin CLI wrapper; AuSight exposes operations via `main.py` CLI modes |
| `config_schema.py` | Not mirrored as standalone module | AuSight validates/loads config in `ausight_ai/core/config.py`; no Pydantic dependency added |
| `demo_main.py` | Not mirrored | FinSight demo/driver script; AuSight uses `main.py` CLI and tests |
| `dual_correlation_window.py` | Adapted into `correlation_manager.py` | Short/long-window correlation concept covered by `correlation_manager.py`; no separate module |
| `example_adaptive_retraining.py` | Not mirrored | FinSight example script; covered by `adaptive_retraining.py` + tests |
| `onchain_data.py` | Not mirrored | Crypto on-chain data has no forex/gold analogue; forbidden by "Forex != Crypto" rule |
| `whale_tracker.py` | Not mirrored | Crypto whale tracking has no forex/gold analogue; forbidden by "Forex != Crypto" rule |
| `voice_insights.py` | Not mirrored | FinSight natural-language system-status narration; out of scope for AuSight research dashboard |
| `ws_streamer.py` | Adapted (new module) | Binance crypto WebSocket consumer replaced by read-only OANDA v20 practice pricing stream in `price_streamer.py` (optional tick cache) + REST OHLCV polling + Socket.IO dashboard push |
| `signal_replay_validator.py` | Not mirrored | FinSight manual replay helper; AuSight uses forensics persistence (`db_layer.py`) and pytest |
| `validate_docs.py`, `analyze_load.py`, `analyze_pylint.py`, `api_integration_validation.py`, `download_libs.py`, `do_commit.py`, `focused_validation.py`, `hmm_regime_benchmark.py`, `manual_test_error_handling.py`, `run_browser_benchmarks.py`, `simple_test.py` | Not mirrored | FinSight maintenance/benchmark one-off scripts; AuSight equivalents live in `scripts/` (`dependency_audit.py`, `import_smoke.py`, `benchmark_pipeline.py`) and `tests/` |

### FinSight-AI package modules (`finsight_ai/`)

| FinSight-AI module | AuSight AI disposition | AuSight AI counterpart / reason |
|---|---|---|
| `finsight_ai/main.py` | Adapted | `main.py` (CLI entry point) |
| `finsight_ai/agents/base_agent.py` | Adapted | `council_v2.py` agent base + 15 agent classes |
| `finsight_ai/agents/trend_agent.py`, `mean_reversion_agent.py`, `volatility_agent.py`, `analysis_agent.py`, `prediction_agent.py`, `recommendation_agent.py` | Adapted | Analogous committee agents inside the 15-agent `council_v2.py` `CouncilOrchestrator`; no separate 6-expert inline council exists |
| `finsight_ai/agents/consensus_manager.py` | Mirrored/Adapted | `hierarchical_consensus_manager.py` + `council_v2.py` |
| `finsight_ai/agents/seasonality_agent.py` | Adapted | `ausight_ai/agents/seasonality_agent.py` (FX weekly/EOM/quarter-end/Friday close) |
| `finsight_ai/agents/pairs_trading_agent.py` | Adapted | `ausight_ai/agents/pairs_trading_agent.py` (FX `PAIR_MAP`) |
| `finsight_ai/core/config.py` | Adapted | `ausight_ai/core/config.py` (FX universe, pips, sessions, leverage cap) |
| `finsight_ai/core/indicators.py` | Mirrored/Adapted | `ausight_ai/core/indicators.py` |
| `finsight_ai/core/cache.py`, `finsight_ai/core/models.py`, `finsight_ai/core/theme_engine.py` | Not mirrored as separate package modules | AuSight uses `data_collector.py` failover/caching, typed dataclasses across modules, and local CSS theme in `monitoring_system/static/css/dashboard.css` |
| `finsight_ai/models/model_manager.py`, `finsight_ai/models/sentiment_model.py` | Adapted | `ml_trainer.py` / `heterogeneous_ensemble.py` / `adaptive_retraining.py` and `news_analyzer.py` / `sentiment_providers.py` |
| `finsight_ai/sentiment_examples.py` | Not mirrored | Example script; sentiment behavior covered by `tests/test_sentiment*` |

### FinSight-AI supporting modules and scripts

| FinSight-AI module | AuSight AI disposition | AuSight AI counterpart / reason |
|---|---|---|
| `monitoring_system/component_integrations.py`, `monitoring_manager.py`, `start_monitoring.py`, `mobile_app_interface.py`, `demo.py` | Not mirrored | AuSight's `monitoring_system/monitoring_api.py` directly wires Flask + Socket.IO and dashboard assets; mobile UI is out of scope |
| `monitoring_system/check_db.py`, `check_file.py`, `query_report.py`, `verify_edits.py` | Not mirrored | Ad-hoc maintenance scripts; AuSight uses `scripts/` and pytest |
| `monitoring_system/rate_limiter.py` | Not mirrored | Local single-user dashboard; no rate limiter needed yet |
| `monitoring_system/dashboard.html` + `home.html` | Adapted | `monitoring_system/templates/dashboard.html` + `index.html` + local `static/css/dashboard.css` + `static/js/dashboard.js` (no CDN) |
| `error_handling/` package (`config_manager.py`, `exceptions`, `recovery`, `monitoring`, `utils`) | Not mirrored as a package | AuSight enforces fail-closed exception handling in `signal_integrity_gate.py`, `risk_manager.py`, `circuit_breakers.py`, `feed_health.py`, and structured logging in `logging_config.py` |
| `scripts/audit_dependencies.py`, `import_smoke.py` | Adapted | `scripts/dependency_audit.py`, `scripts/import_smoke.py` |
| `scripts/benchmark.py`, `scripts/check_secrets_scan.py`, `scripts/make_social_preview.py` | Not mirrored | AuSight uses `scripts/benchmark_pipeline.py`, `.dockerignore`/git hygiene, and local `docs/` artwork |
| `tests/` (FinSight suite) | New suite | AuSight `tests/` with 701 non-smoke + 3 smoke tests (domain-specific, paper-trading, property-based accounting, audit/feature regression, Playwright browser E2E) |
| `session_clock.py` | New (AuSight only) | 24/5 FX session clock (Asian/London/NY/Overlap, Friday blackout, Sunday open) |
| `economic_calendar.py` | New (AuSight only) | NFP/CPI/FOMC/ECB/BoE/BoJ events, Forex Factory RSS, 30-minute blackout windows |
| `trading_orchestrator.py` | Adapted | `trading_orchestrator.py` |
