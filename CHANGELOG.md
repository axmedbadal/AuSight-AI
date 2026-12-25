# Changelog

All notable changes to AuSight AI are documented in this file.

## [Unreleased] - 2026-12-25 (remaining gap-closure pass)

### Added
- `scripts/refresh_fx_rates.py` + `load_fx_rates_cache()`: optional keyless Yahoo Finance FX rate refresh into an atomic timestamped `data/fx_rates.json` overlay (inversion for JPY/CAD/CHF); `get_currency_converter()` uses the cache only while fresh and fails closed to static `fx_rates_usd_per_unit` defaults.
- `scripts/verify_oanda_practice.py`: read-only OANDA v20 practice verifier covering candles across `fx_universe` plus the first pricing-stream `PRICE` tick; fails closed without credentials.
- `scripts/verify_timescaledb.py`: live schema + async write/read roundtrip verifier for all repository tables with `--require-timescale`; never prints the database URL.
- `scripts/retrain_models.py` + `python main.py train --source {synthetic,yahoo}`: reproducible free-data model retraining with provenance embedded in `xau_usd_lstm_meta.json` and a new `models/meta_labeler_meta.json` sidecar including walk-forward metrics.
- `scripts/validate_agents.py` + `AGENT_VALIDATION.md`: causal walk-forward validation for `DRLAgent`/`AdaptiveGAAgent` vs SMA, buy-and-hold, and flat-cash baselines; measured results show no robust edge (documented honestly).
- `tests/test_gap_solutions.py` and expanded `tests/test_timescale_repo.py` coverage for the new scripts, FX cache overlay, OANDA verifier mocks, retraining provenance, agent validation, plain-PostgreSQL fallback, and asyncpg timestamp coercion.
- CI now installs Playwright Chromium and runs the browser E2E suite as a dedicated step, and runs `verify_timescaledb.py --require-timescale` against the live TimescaleDB service container.

### Fixed
- Sentiment feeds: replaced dead DailyFX RSS and the non-headline Forex Factory XML sentiment entry with verified keyless `fxstreet_rss`, `investing_rss`, and `marketwatch_rss` providers.
- Forex Factory XML calendar parser now combines sibling `<date>` and `<time>` tags (with date-only fallback), so real weekly calendar events are parsed instead of discarded.
- `TradingOrchestrator` now refreshes the shared `EconomicCalendar` from the Forex Factory feed when `economic_events.refresh_from_feed` is enabled and shares that calendar across `FeatureEngineer`, `SignalIntegrityGate`, and `RiskManager`/`CircuitBreakerManager`.
- `DatabaseManager.init_timescaledb()` now degrades gracefully to plain PostgreSQL tables (skipping `create_hypertable`) when the TimescaleDB extension is unavailable; asyncpg `timestamptz` parameters are coerced to aware UTC `datetime` objects (caught by the new live verifier).
- `validate_agents.py` annualizes Sharpe by decision periods (`bars_per_year / stride`) rather than raw bars.

### Changed
- Replaced the shipped synthetic smoke model artifacts with real-data retrained weights from 1,200 Yahoo Finance `XAU_USD` 1h bars; `models/README.md` documents provenance, measured walk-forward instability, and the absence of demonstrated predictive edge.
- Updated `README.md` implementation status, `REMAINING_ISSUES.md`, `CONFIGURATION.md`, `MODEL_TRAINING.md`, `DATABASE.md`, `INSTALLATION.md`, `RELEASE_NOTES.md`, `PROJECT_OVERVIEW.md`, `AUDIT_REPORT.md`, and `HANDOFF_PLAN.md`.

## [Unreleased] - 2026-12-24 (runtime wiring verification fixes)

### Fixed
- `main.py` bare invocation (`python main.py`) no longer crashes with `AttributeError: 'Namespace' object has no attribute 'symbol'`; the parser now provides complete defaults for implicit monitor mode.
- `SignalPreprocessor.clean_ohlcv` now preserves engineered feature columns instead of stripping the frame down to OHLCV, so `MetaLabeler` receives all 26 causal features plus the detected `volatility_regime` instead of an all-zero feature vector. Meta-labeler overrides in `extra_context` are also no longer evaluated eagerly.
- `DatabaseManager` now demotes to SQLite permanently after a TimescaleDB init/connection failure instead of retrying on every synchronous read/write call and spamming fallback warnings; Flask app startup uses the same one-time fallback.
- `config.json` now defaults `database.backend` to `"sqlite"`, matching documentation and the zero-key local default.

## [Unreleased] - 2026-12-23 (zero-key free-only cleanup)

### Changed
- Replaced the `yfinance` cookie/crumb client with direct requests to Yahoo Finance's public chart endpoint in `DataCollector` and `MacroSentimentCollector`; the free fallback now works without the crumb 429 handshake and the unused `yfinance` dependency was removed from `requirements.txt` and the dependency audit.
- Mapped `XAU_USD` Yahoo fallback to the liquid gold-futures proxy `GC=F`, since Yahoo's spot `XAUUSD=X` endpoint returns 404.
- Removed all optional key-based market-data and news providers; AuSight AI now runs strictly with free/keyless sources: optional OANDA v20 practice (free credentials) -> Yahoo Finance -> synthetic offline fallback for candles, and public RSS feeds for news.
- `data_source_priority` now defaults to `["oanda", "yahoo"]`; provider keys/config blocks were removed from `config.json`, `.env.example`, `docker-compose.yml`, `ausight_ai/core/config.py`, `data_collector.py`, `sentiment_providers.py`, tests, and documentation.
- Docs updated to present zero-key operation as the default path while keeping the README disclaimer unchanged.

## [Unreleased] - 2026-12-23 (remaining-items completion)

### Added
- `price_streamer.py`: read-only OANDA v20 practice pricing-stream consumer (newline-delimited HTTP, reconnect/backoff, thread-safe `StreamingPriceCache`, `PriceStreamRunner`, `create_stream_runner`), wired optionally into `TradingOrchestrator` and `main.py monitor`/`trade` (`config.json -> "streaming"`).
- `DRLAgent` (deterministic tabular Q-learning) and `AdaptiveGAAgent` (deterministic genetic algorithm over indicator-signal weights) replacing the MACD/RSI delegation stubs; both report `stub: false`.
- Multi-currency paper accounting: `CurrencyConverter`, `account_currency`, `fx_rates_usd_per_unit`, and `PipDefinition.pip_value_per_lot_at()` applied in `PaperTradingEngine`, `RiskManager`, and `Backtester`; `AccountSnapshot.account_currency` exposed via `/api/overview` and `/api/settings`.
- `MLTrainer.predict_with_uncertainty()` (Monte-Carlo dropout with deterministic seed, mean/std/lower/upper/direction per horizon) and synthetic smoke artifacts under `models/` with `models/README.md` model card; `.gitignore` unignores only those artifacts.
- Runtime wiring of `AdaptiveRetrainingMonitor` (auto-disable enforcement + retraining forensics alerts), `ProbationManager` (enrollment on first closed trade, 0.5x size scaling, graduation after 20 trades at >=50% WR), and `PairReportGenerator` (`/api/reports/pairs`, dashboard Reports view).
- Playwright browser E2E suite `tests/test_browser_e2e.py` (marker `browser`, skips cleanly without Playwright/Chromium) and feature tests `tests/test_remaining_features.py`, `tests/test_streaming.py`, `tests/test_timescale_repo.py`.
- `AUDIT_REPORT.md` documenting the independent audit findings and resolution status.

### Fixed
- `DatabaseManager` synchronous read/write helpers now route through async TimescaleDB repository methods when `backend == "timescaledb"` and fall back to SQLite with a warning on failure.
- `EconomicCalendar.refresh_from_forex_factory` now parses the Forex Factory `<weeklyevents><event>` XML via ElementTree fallback, tolerates alternate tags/timestamp formats, dedupes, replaces prior RSS events atomically, and rejects empty/oversized payloads.
- `SentimentProviderManager.fetch_rss` hardened against malformed entries, missing dates/titles, HTML summaries, and alternate content/link shapes.
- Documentation synced with actual behavior: `README.md`, `AuSight-AI-build-prompt.md` Sections 21/23, `REMAINING_ISSUES.md`, `HANDOFF_PLAN.md`, `CONFIGURATION.md`, `MODEL_TRAINING.md`, `DATABASE.md`, `ROADMAP.md`, `FINSIGHT_PARITY.md`, `PROJECT_OVERVIEW.md`, `API.md`, `TROUBLESHOOTING.md`, `RELEASE_NOTES.md`.

## [Unreleased] - 2026-12-20 (post-audit hardening)

### Fixed
- `CircuitBreakerManager`: consecutive-loss cooldown now releases and resets the loss counter once the 4h cooldown expires (previously the breaker stayed tripped forever).
- `SignalIntegrityGate` freshness now scales with the candle interval (`tf_minutes + 1 min` grace) instead of a fixed 60s, so real closed candles on 5m-1d timeframes are not rejected.
- `PortfolioRiskMonitor` now re-anchors the daily/weekly loss baselines on UTC day/week roll instead of measuring since-inception PnL.
- `TradingOrchestrator` now consumes `PaperTradingEngine.mark_to_market()` results: closed trades are persisted with `status='CLOSED'`, forensics logged, circuit-breaker outcomes and per-agent win/loss + dynamic committee weights updated, and `agent_performance` upserted.
- `HierarchicalConsensusManager`: committee confidence is the boost-weighted confidence of same-direction voters; NEUTRAL agents no longer dilute directional confidence (gate thresholds 0.65-0.85 are reachable again).
- `TradingOrchestrator` now builds higher-timeframe confirmation frames (`MTF_RULES`) automatically for live and synthetic-offline cycles, and passes `--bars` through to the collector.
- `SignalGenerator` derives `lead_agent` (highest-confidence agreeing agent) so gate regime-permission and Scalper-overlap checks actually run; gate metadata records it.
- `RiskManager` correlated-cluster exposure is now computed in margin terms for both existing and new positions (consistent with the total-margin exposure check).
- `USD_JPY` PnL/pip value now converts with the prevailing price (`pip_size * lot_size / price`), replacing the stale 9.09 assumption (paper engine + backtester).
- `PaperTradingEngine.mark_to_market()` honours bar high/low for SL/TP exits (new optional `highs`/`lows`) instead of only the mid price.
- `RegimeDetector` refits the HMM when the input series changes (length, last-bar date or last close) instead of reusing one model for every symbol.
- `SignalIntegrityGate` alpha-filter confidence is now enforced: `min_confidence` rejects trades whose alpha-adjusted confidence falls below the configured floor; adjusted confidence is recorded in signal metadata.
- RSS/calendar fetches (`EconomicCalendar.refresh_from_forex_factory`, `SentimentProviderManager.fetch_rss`) now use `requests` with the configured timeout instead of unbounded `feedparser.parse(url)`.
- `monitoring_api`: TimescaleDB schema is initialized at app startup when `backend=timescaledb`; dashboard `limit`/`bars` inputs are clamped; dead duplicate health monitor removed.
- `DataCollector.collect_ohlcv()` rejects empty DataFrames from a provider (records a failure and fails over) instead of marking the feed healthy with zero bars.
- `MetaLabeler.compute_triple_barrier_labels()` accepts optional `directions` so SELL/SHORT barriers are labeled with inverted TP/SL; `main.py train --model-type meta` uses a causal EMA-cross proxy so both sides are represented.
- `TradingOrchestrator` passes the computed `spread_pips` into the council context so `MarketMakerAgent` runs its real spread check.
- `docker-compose.yml` no longer requires a pre-existing `.env` file (environment variables are passed through with defaults).

### Added
- `MetaLabeler.save()` / auto-load from `models/meta_labeler.json`; `python main.py train --model-type meta` trains and saves the XGBoost meta-labeler so the gate's `meta_probability >= 0.75` check can pass.
- `TradingOrchestrator` optional live news sentiment (`config.json -> "news_sentiment_enabled": true`, 15-minute cache) feeding `SentimentAgent`.
- Audit regression tests: `tests/test_audit_fixes.py`, `tests/test_audit_wiring.py`.

## [1.0.0] - 2026-12-17

### Added
- Complete 5-instrument FX & Gold universe (`XAU_USD`, `EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`) with pip-aware accounting.
- 24/5 `SessionClock` (Asian/London/NY/Overlap, Friday close, Sunday open) and `EconomicCalendar` (NFP/CPI/FOMC/ECB/BoE/BoJ + Forex Factory RSS).
- Free/keyless multi-source `DataCollector` failover (`oanda` practice -> `yahoo`, with synthetic offline fallback) and `FeedHealthMonitor` (`DEGRADED` fail-safe default).
- `FeatureEngineer` (70+ causal indicators + macro features) and 4-state Gaussian HMM `RegimeDetector`.
- 15-agent `CouncilOrchestrator` across 4 committees (`Technical`, `ML`, `Execution`, `Sentiment`), hierarchical consensus, diversity tracking, and auto-disable.
- Fail-closed 8-check `SignalIntegrityGate`, 7-layer `CircuitBreakerManager`, and leverage-aware `RiskManager`.
- `PaperTradingEngine` (simulated fills + spread + ECN commission + adaptive slippage) with zero real-money path.
- `MetaLabeler` (26 FX features, 30-round walk-forward CV), `MLTrainer` (`LSTM`, `GRU`, `BiLSTM`, `Attention`), `HeterogeneousEnsemble` (LSTM + XGBoost + TabNet -> Ridge), `ConformalPredictor`, `ShapExplainer`, `AdaptiveRetrainingMonitor`.
- `Backtester` with 16 metrics, `DatabaseManager` (SQLite WAL + TimescaleDB), `main.py` CLI, zero-CDN Flask + Socket.IO dashboard, Docker Compose, and CI workflow.

### Fixed
- `DatabaseManager` now always initializes the local SQLite schema so synchronous read/write helpers work even when `DB_BACKEND=timescaledb` / `DATABASE_URL` environment overrides are set.
