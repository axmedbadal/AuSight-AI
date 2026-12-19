# FinSight-AI Parity Matrix

This document maps every FinSight-AI module into AuSight AI, specifying which components were mirrored, adapted for Forex & Gold (24/5), or newly created.

---

## Newly Added Modules (Forex-Specific)

| Module | Purpose |
|---|---|
| `session_clock.py` | 24/5 FX session clock (Asian, London, NY, London/NY overlap, Friday close blackout, Sunday open) |
| `economic_calendar.py` | High-impact macro event tracker (NFP, CPI, FOMC, ECB, BoE, BoJ + Forex Factory RSS) and blackout windows |

---

## Adapted for Forex & Gold (24/5, Pips, Macro, Tick Volume)

| Module | Forex Adaptation |
|---|---|
| `config.json` & `ausight_ai/core/config.py` | Replaced crypto pairs with `fx_universe` (`XAU_USD`, `EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`), added `pip_definitions`, `sessions`, `economic_events`, `pair_strategy_boosts`, `leverage_cap: 30` |
| `data_collector.py` | Replaced crypto exchanges with OANDA v20 REST (practice) -> Twelve Data -> Yahoo Finance FX -> Alpha Vantage FX failover |
| `sentiment_providers.py` & `news_analyzer.py` | Replaced crypto feeds with DailyFX, FXStreet, Investing.com RSS, Forex Factory calendar, and FX keyword lexicon |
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
| `db_layer.py`, `migrate_to_postgres.py`, `migrate_to_timescaledb.py` | SQLite WAL default + TimescaleDB hypertables |
| `monitoring_system/monitoring_api.py` & static UI | Flask + Socket.IO 9-view zero-CDN dashboard |
| `main.py`, `trading_orchestrator.py`, `order_executor.py`, `report_writer.py`, `pair_report_generator.py`, `performance_profiler.py`, `feed_health.py`, `logging_config.py` | CLI modes, end-to-end orchestration, reporting, profiling, feed health, logging |
