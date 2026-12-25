# Troubleshooting Guide

## 1. OANDA Feed Fails or Returns 401 / 429

- **Cause:** Missing/expired practice token, wrong account ID, or rate limit.
- **Fix:** Verify `OANDA_API_KEY` and `OANDA_ACCOUNT_ID` in `.env` (optional — omit them to use free Yahoo Finance directly). Confirm `data_source_priority` in `config.json` includes `yahoo`. Check `GET /api/health` to inspect `FeedHealthMonitor` state (`DEGRADED` / `DOWN`).

## 2. All Signals Rejected by `SignalIntegrityGate`

- **Expected Behavior:** The gate is fail-closed and rejects 80-95% of raw signals by design.
- **Common rejection reasons:**
  - `Volume ratio < 2.0x`: Tick volume did not surge above 20-bar average.
  - `Meta-labeler prob ... < 0.75`: The gate is fail-closed when no model is loaded (`0.50` default). Shipped `models/meta_labeler.json` was retrained on real Yahoo Finance history but is uncalibrated (walk-forward flagged `unstable=True`, see `models/README.md`); retrain and re-validate on sufficient history (`python scripts/retrain_models.py --model both --source yahoo --symbol XAU_USD`) before expecting calibrated passes.
  - `News event blackout` / `Friday close blackout`: High-impact economic release within +/-30 min or Friday >= 20:30 UTC.
  - `MTF alignment`: Higher timeframes disagree on direction.

## 3. SQLite `database is locked`

- **Fix:** `DatabaseManager` configures WAL mode and a `5000ms` busy timeout automatically. If multiple external processes write concurrently, switch to TimescaleDB via `DB_BACKEND=timescaledb` and `DATABASE_URL` in `.env`.

## 4. Slow CLI Startup

- **Check:** Heavy ML libraries (`torch`, `shap`) are lazily imported inside `cmd_train` in `main.py`. Avoid importing `ml_trainer` at module top level in CLI helpers.

## 5. `DRLAgent` or `AdaptiveGAAgent` Behavior

- `DRLAgent` now runs deterministic tabular Q-learning and `AdaptiveGAAgent` runs a deterministic genetic-algorithm optimizer over indicator-signal weights; both are wired and report `stub: false`.
- Neither agent performs network I/O; an internal exception returns `NEUTRAL, 0.0` with a logged traceback (fail-closed). Causal walk-forward validation (`scripts/validate_agents.py`, results in `AGENT_VALIDATION.md`) shows no robust out-of-sample edge — see `REMAINING_ISSUES.md`.

## 6. OANDA Pricing Stream Not Starting

- **Cause:** Missing `OANDA_API_KEY` / `OANDA_ACCOUNT_ID`, `streaming.enabled=false`, or network/auth failure.
- **Behavior:** `main.py monitor`/`trade` logs `[STREAM] unavailable ...; falling back to REST bars`; OHLCV candles continue via REST failover. The stream is read-only (no order endpoints) and only updates the tick cache.

## 7. Non-USD Account Currency / FX Rates

- **Configure:** Set `account_currency` in `config.json` (unknown/malformed codes fall back to `USD`).
- **FX rates:** `fx_rates_usd_per_unit` provides static fail-safe defaults. Run `python scripts/refresh_fx_rates.py` to fetch keyless Yahoo Finance rates into `data/fx_rates.json` (gitignored); `get_currency_converter()` applies that overlay only while it is valid and newer than `fx_rates_cache_max_age_hours` (default 24h), otherwise it fails closed to the static table. Update static defaults manually if you run offline for long periods.
