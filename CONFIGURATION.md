# Configuration Reference

AuSight AI reads [config.json](config.json) at startup and applies environment overrides from `.env` or process environment variables via `ausight_ai.core.config.load_config()`.

---

## 1. Environment Variable Overrides

| Variable | Overrides | Purpose |
|---|---|---|
| `DATABASE_URL` | `database.database_url` | PostgreSQL / TimescaleDB connection string |
| `DB_BACKEND` | `database.backend` | `sqlite` (default when `DATABASE_URL` empty) or `timescaledb` |
| `OANDA_API_KEY` | `oanda_api_key` | Optional free OANDA v20 practice API bearer token (read-only) |
| `OANDA_ACCOUNT_ID` | `oanda_account_id` | Optional OANDA practice account identifier |
| `AUSIGHT_SECRET_KEY` | Flask `SECRET_KEY` | Session signing key (random 32-byte hex if unset) |
| `LOG_LEVEL` | `log_level` | Package logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

Useful free-data maintenance commands: `python scripts/refresh_fx_rates.py` refreshes the optional FX conversion cache; `python scripts/verify_oanda_practice.py` verifies read-only practice candles + stream tick when credentials exist; `python scripts/verify_timescaledb.py --require-timescale` verifies live database persistence; `python scripts/validate_agents.py --source yahoo --symbol XAU_USD` runs causal DRL/GA benchmark comparisons (see `AGENT_VALIDATION.md`).

All other data sources are free and keyless: Yahoo Finance fallback candles, public RSS news feeds, and deterministic synthetic offline bars. No paid or key-based provider variables are supported.

---

## 2. `config.json` Sections

### Universe & Timeframes
- `fx_universe`: `["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"]`
- `timeframes`: `["5m", "15m", "1h", "4h", "1d"]`
- `default_timeframe`: `"15m"`
- `mtf_alignment_required`: `true`, `mtf_min_agreement`: `2`
- `data_source_priority`: `["oanda", "yahoo"]` — OANDA practice candles first (when credentials are set), then free Yahoo Finance; callers may fall back to deterministic synthetic bars offline.

### `pip_definitions`
Defines `pip_size`, `pip_value_usd_per_lot`, `lot_size`, and `default_spread_pips` per instrument:
- `XAU_USD`: pip `0.1`, lot `100` oz, value `$10.00`/lot/pip
- `EUR_USD`, `GBP_USD`, `AUD_USD`: pip `0.0001`, lot `100,000` units, value `$10.00`/lot/pip
- `USD_JPY`: pip `0.01`, lot `100,000` USD. Pip value is converted to USD at the prevailing rate (`pip_size * lot_size / price`, ~`$6.58` at 152.00); the static `pip_value_usd_per_lot` is only a fallback.

### `min_confidence` & `news_sentiment_enabled`
- `min_confidence` (default `0.5`): floor for the alpha-filter adjusted confidence; a gate-passing signal whose adjusted confidence drops below this value is rejected.
- `news_sentiment_enabled` (default `false`): when `true`, `TradingOrchestrator` calls `NewsAnalyzer.analyze_symbol()` (free RSS feeds, 15-minute cache) to populate `sentiment_score` for `SentimentAgent`.

### `account_currency`, `fx_rates_usd_per_unit`, `fx_rates_cache_file` & `initial_capital`
- `account_currency` (default `"USD"`): base currency for paper-account equity, commissions, margin, and PnL. Supported codes come from the FX rates map; an unknown or malformed code falls back to `USD`.
- `fx_rates_usd_per_unit`: static map of one unit of each currency in USD (e.g. `EUR: 1.10`) and the deterministic offline fail-safe used by `CurrencyConverter` in `PaperTradingEngine`, `RiskManager`, and `Backtester`.
- `fx_rates_cache_file` (default `"data/fx_rates.json"`): optional keyless overlay written by `python scripts/refresh_fx_rates.py` (Yahoo Finance public chart endpoint, with JPY/CAD/CHF inverted). The cache is applied only if valid and newer than `fx_rates_cache_max_age_hours` (default `24`); missing, stale, or malformed files are ignored and static defaults remain in effect. The cache file is gitignored.
- `initial_capital` (default `100000.0`): starting paper equity expressed in `account_currency`.

### `streaming`
- Optional read-only OANDA v20 practice pricing stream (`price_streamer.py`) used by `python main.py monitor` and `python main.py trade --test --dry-run`. Requires `OANDA_API_KEY` and `OANDA_ACCOUNT_ID`; when credentials are absent or `streaming.enabled` is `false`, no stream starts and OHLCV candles continue to come from REST polling.
- `enabled` (`true`), `reconnect_seconds` (`2.0`), `max_reconnect_seconds` (`30.0`), `timeout_seconds` (`30.0`), `max_tick_age_seconds` (`60.0`). The stream is read-only (no order endpoints); it updates a thread-safe tick cache consumed by `TradingOrchestrator`.

### `sessions` & `economic_events`
- UTC session bounds: Asian (`00:00-09:00`), London (`08:00-17:00`), NY (`13:00-22:00`), Overlap (`13:00-17:00`), Friday close (`21:00`), Sunday open (`22:00`).
- `blackout_minutes_before` / `blackout_minutes_after`: `30` minutes around high-impact releases.
- `refresh_from_feed` (default `true` in `config.json`, disabled by the test fixture): when true, `TradingOrchestrator` refreshes one shared `EconomicCalendar` from the free Forex Factory weekly XML at startup (bounded by `feed_timeout_seconds`, default `10`) and shares it across features, integrity gate, and risk circuit breakers. Feed failures/rate-limits fail closed to the builtin high-impact schedule. Tests opt out for deterministic offline runs.

### `risk_management` & `circuit_breakers`
- `kelly_fraction`: `0.5`, `max_risk_per_trade_pct`: `0.02`, `leverage_cap`: `30`
- `stop_loss_pips` / `take_profit_pips` per symbol (e.g. `XAU_USD`: 200 SL / 400 TP; `EUR_USD`: 30 SL / 60 TP)
- `consecutive_losses_halt`: `5`, `daily_loss_halt_pct`: `0.03`, `weekend_gap_protection`: `true`

### `pair_strategy_boosts` & `agent_auto_disable`
- Instrument-specific agent multipliers and pairs-trading peer mappings.
- `agent_auto_disable`: disables any agent with `>= 30` signals and gate-pass rate `< 0.68`; the orchestrator enforces this threshold, persists disabled state, and logs a `RETRAIN_REQUIRED` forensic alert when `AdaptiveRetrainingMonitor` detects rolling paper-trade decay.
- `ProbationManager` scales supporting agents to 0.5x position size after their first closed trade and graduates them after 20 closing trades at >= 50% win rate (visible in `/api/agents` and the dashboard Agents view).

### `sentiment_providers`, `macro_indicators`, `win_definition`, `meta_labeler`
- Free keyless RSS providers (`fxstreet_rss` priority 1, `investing_rss` priority 2, `marketwatch_rss` priority 3); all are keyless. The Forex Factory weekly XML is consumed separately by `EconomicCalendar` rather than the headline scraper.
- Macro tickers: `DX-Y.NYB`, `^TNX`, `^VIX`, `^GSPC`.
- `meta_labeler.walk_forward_rounds`: `30`. Train/save with `python main.py train --model-type meta --source yahoo` (or `--source synthetic` for smoke checks); the model is written to `<models_dir>/meta_labeler.json`, provenance/walk-forward metrics to `models/meta_labeler_meta.json`, and auto-loaded by `MetaLabeler` at startup. `python scripts/retrain_models.py --model both --source yahoo` retrains both the meta-labeler and LSTM. See `MODEL_TRAINING.md` and `models/README.md`.
