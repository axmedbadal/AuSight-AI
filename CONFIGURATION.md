# Configuration Reference

AuSight AI reads [config.json](config.json) at startup and applies environment overrides from `.env` or process environment variables via `ausight_ai.core.config.load_config()`.

---

## 1. Environment Variable Overrides

| Variable | Overrides | Purpose |
|---|---|---|
| `DATABASE_URL` | `database.database_url` | PostgreSQL / TimescaleDB connection string |
| `DB_BACKEND` | `database.backend` | `sqlite` (default when `DATABASE_URL` empty) or `timescaledb` |
| `OANDA_API_KEY` | `oanda_api_key` | Read-only OANDA v20 practice API bearer token |
| `OANDA_ACCOUNT_ID` | `oanda_account_id` | OANDA practice account identifier |
| `TWELVEDATA_API_KEY` | `twelvedata_api_key` | Twelve Data fallback API key |
| `ALPHAVANTAGE_API_KEY` | `alphavantage_api_key` | Alpha Vantage FX fallback API key |
| `NEWSAPI_KEY` | `newsapi_key` | NewsAPI key (when `sentiment_providers.newsapi.enabled=true`) |
| `AUSIGHT_SECRET_KEY` | Flask `SECRET_KEY` | Session signing key (random 32-byte hex if unset) |
| `LOG_LEVEL` | `log_level` | Package logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

---

## 2. `config.json` Sections

### Universe & Timeframes
- `fx_universe`: `["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"]`
- `timeframes`: `["5m", "15m", "1h", "4h", "1d"]`
- `default_timeframe`: `"15m"`
- `mtf_alignment_required`: `true`, `mtf_min_agreement`: `2`
- `data_source_priority`: `["oanda", "twelvedata", "yahoo", "alpha_vantage"]`

### `pip_definitions`
Defines `pip_size`, `pip_value_usd_per_lot`, `lot_size`, and `default_spread_pips` per instrument:
- `XAU_USD`: pip `0.1`, lot `100` oz, value `$10.00`/lot/pip
- `EUR_USD`, `GBP_USD`, `AUD_USD`: pip `0.0001`, lot `100,000` units, value `$10.00`/lot/pip
- `USD_JPY`: pip `0.01`, lot `100,000` USD, value `$9.09`/lot/pip

### `sessions` & `economic_events`
- UTC session bounds: Asian (`00:00-09:00`), London (`08:00-17:00`), NY (`13:00-22:00`), Overlap (`13:00-17:00`), Friday close (`21:00`), Sunday open (`22:00`).
- `blackout_minutes_before` / `blackout_minutes_after`: `30` minutes around high-impact releases.

### `risk_management` & `circuit_breakers`
- `kelly_fraction`: `0.5`, `max_risk_per_trade_pct`: `0.02`, `leverage_cap`: `30`
- `stop_loss_pips` / `take_profit_pips` per symbol (e.g. `XAU_USD`: 200 SL / 400 TP; `EUR_USD`: 30 SL / 60 TP)
- `consecutive_losses_halt`: `5`, `daily_loss_halt_pct`: `0.03`, `weekend_gap_protection`: `true`

### `pair_strategy_boosts` & `agent_auto_disable`
- Instrument-specific agent multipliers and pairs-trading peer mappings.
- `agent_auto_disable`: disables any agent with `>= 30` signals and gate-pass rate `< 0.68`.

### `sentiment_providers`, `macro_indicators`, `win_definition`, `meta_labeler`
- RSS providers (`forex_factory_calendar`, `dailyfx_rss`, `fxstreet_rss`, `investing_rss`) and optional `newsapi`.
- Macro tickers: `DX-Y.NYB`, `^TNX`, `^VIX`, `^GSPC`.
- `meta_labeler.walk_forward_rounds`: `30`.
