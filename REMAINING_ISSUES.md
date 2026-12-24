# Remaining Issues & Honest Gap Tracker

In accordance with AuSight AI's transparency policy, known gaps and stubs are tracked explicitly below rather than hidden.

---

## Open Items

1. **Live OANDA Practice Connectivity Not Yet Verified (DoD Item 2)**
   - The audit environment has no real OANDA practice credentials and no `.env` is present. `python main.py monitor --cycles 1 --sleep-cap 1 --symbol XAU_USD` exits 0 and completes the full pipeline, but only after the OANDA practice endpoint returns HTTP 401/520 and the collector falls back to synthetic offline bars. The local/offline pipeline is verified; live practice-feed connectivity (fresh candles for all 5 instruments and a live streaming tick) remains unverified until the operator supplies a practice account (`OANDA_API_KEY`, `OANDA_ACCOUNT_ID`). Re-verify then.
2. **Shipped Model Artifacts Are Synthetic Smoke Weights, Not Calibrated Production Models**
   - `models/meta_labeler.json`, `models/xau_usd_lstm.pt`, and `models/xau_usd_lstm_meta.json` are intentionally shipped so load/inference/uncertainty paths can be exercised in a fresh checkout (see `models/README.md`). They were trained on synthetic OHLCV bars; the meta-labeler walk-forward report was flagged `unstable=True`, and the LSTM was trained for only 2 epochs. Do not treat their outputs as calibrated probabilities or a trading edge. Retrain on collected historical candles before forward paper sessions.
3. **Static FX Conversion Table for Multi-Currency Accounts**
   - Paper-account base currency is configurable via `account_currency` (default `USD`) and `fx_rates_usd_per_unit` in `config.json`. Conversion is deterministic and offline using that static table; it is not refreshed from a live FX feed, so non-USD operators must maintain the rates manually.
4. **Live TimescaleDB Integration Tested Only with Mocks Locally**
   - Async repository methods and SQLite fallback routing are covered by unit tests (`tests/test_timescale_repo.py`) using mocked connections. A live TimescaleDB service is exercised by the CI Docker/Postgres service, not by the local audit environment.
5. **Out-of-Sample Edge of DRL/GA Agents Not Validated**
   - `DRLAgent` (deterministic tabular Q-learning) and `AdaptiveGAAgent` (deterministic genetic algorithm over indicator-signal weights) are implemented and wired, but their out-of-sample performance has not been validated against baselines on historical data.
6. **Browser End-to-End Tests Skip Without Playwright/Chromium**
   - `tests/test_browser_e2e.py` (marker `browser`) passes locally when Playwright + Chromium are installed and skips cleanly otherwise. A CI browser runner requires Playwright browser installation.
7. **Live News Sentiment Remains Opt-In**
   - `SentimentAgent` live RSS sentiment is implemented using free, keyless public feeds and disabled by default (`config.json -> "news_sentiment_enabled": true` enables it with a 15-minute cache) so offline/test runs never block on RSS feeds.

---

## Resolved in the 2026-12-24 Runtime Verification Pass

- **Bare CLI invocation fixed**: `python main.py` now runs the default monitor mode across the configured universe instead of crashing on missing parser namespace defaults.
- **Meta-labeler feature wiring fixed**: `SignalPreprocessor.clean_ohlcv` preserves all engineered feature columns and `SignalGenerator` injects the detected `volatility_regime`, so the meta-labeler receives the engineered 26-feature schema rather than an all-zero vector. Note that the shipped smoke model still outputs uncalibrated probabilities (residual caveat #2).
- **SQLite is the explicit default database** in `config.json`; when `DB_BACKEND=timescaledb` is set but initialization/connection fails, `DatabaseManager` now falls back to SQLite once and stops retrying on subsequent operations.

## Resolved in the 2026-12-23 Zero-Key Free-Only Cleanup

- **Removed all optional key-based providers**: the collector and sentiment stack now support only free/keyless sources — OANDA v20 practice (optional free credentials) -> Yahoo Finance -> synthetic offline fallback for candles, and public RSS feeds for news. Removed provider keys and config blocks were stripped from `config.json`, `.env.example`, `docker-compose.yml`, `ausight_ai/core/config.py`, `data_collector.py`, `sentiment_providers.py`, tests, and docs. Default `data_source_priority` is `["oanda", "yahoo"]`.
- **Zero-key live Yahoo Finance path verified**: `DataCollector` and `MacroSentimentCollector` now call Yahoo's public chart endpoint directly via `requests` (no `yfinance` cookie/crumb dependency). Verified live in this environment for all 5 instruments across `5m/15m/1h/4h/1d` plus macro tickers; `XAU_USD` uses Yahoo's `GC=F` gold-futures proxy because spot `XAUUSD=X` returns 404.

## Resolved in the 2026-12-23 Hardening Pass

- **README / build-brief implementation status synced with code**: the 15-agent `CouncilOrchestrator` is the actual (and only) live council path; there is no separate 6-expert inline council in the repository. `README.md` and `AuSight-AI-build-prompt.md` Sections 21 and 23 now describe the live path truthfully.
- **TimescaleDB read/write helpers routed**: `DatabaseManager` now has async repository methods for signals, forensics, paper trades, agent performance, and macro cache. Synchronous `save_*`/`get_*` helpers route through them when `backend == "timescaledb"` and fall back to SQLite with a warning on failure.
- **OANDA v20 practice pricing stream wired**: `price_streamer.py` implements a read-only newline-delimited HTTP pricing-stream consumer with reconnect/backoff and a thread-safe `StreamingPriceCache`. `TradingOrchestrator` accepts the cache, and `main.py monitor`/`trade` start the optional stream when credentials are configured. OHLCV candles are still fetched via REST with failover.
- **ML uncertainty API and smoke artifacts**: `MLTrainer.predict_with_uncertainty()` runs deterministic-seeded Monte-Carlo dropout passes and returns mean/std/lower/upper/direction per horizon. Synthetic smoke artifacts and a model card now ship under `models/` (with residual caveat #2 above).
- **`DRLAgent` and `AdaptiveGAAgent` implemented**: replaced the MACD/RSI delegation stubs with deterministic tabular Q-learning and a deterministic genetic-algorithm weight optimizer respectively. Both are live and report `"stub": false` in `/api/agents` (residual caveat #5 above).
- **Feed schema-drift hardening**: `EconomicCalendar.refresh_from_forex_factory` now parses feedparser entries first and falls back to ElementTree parsing for the Forex Factory `<weeklyevents><event>` XML, tolerating alternate tags/timestamp formats, deduping, replacing prior `forex_factory_rss` events atomically, and guarding empty/oversized payloads. `SentimentProviderManager.fetch_rss` tolerates malformed entries, missing dates/titles, HTML summaries, and alternate link/content shapes.
- **Multi-currency paper accounting**: `CurrencyConverter`, `account_currency`, and `fx_rates_usd_per_unit` were added in `ausight_ai/core/config.py`. `PaperTradingEngine`, `RiskManager`, and `Backtester` convert commissions, margin, notional, and PnL into the configured account currency; `AccountSnapshot.account_currency` is exposed through `/api/overview` and dashboard settings.
- **Runtime wiring of previously unused modules**: `AdaptiveRetrainingMonitor` enforces auto-disable and logs retraining alerts; `ProbationManager` enrolls supporting agents on first closed trade and scales position size to 0.5x until graduation (20 trades at >=50% WR); `PairReportGenerator` backs `/api/reports/pairs` and the dashboard Reports view.
- **Browser end-to-end Playwright suite**: added `tests/test_browser_e2e.py` covering 15-agent table population, 9-view tab switching, backtest execution, pair report rendering, analyze flow, and the zero-CDN/zero-JS-error assertions.
