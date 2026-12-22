# Troubleshooting Guide

## 1. OANDA Feed Fails or Returns 401 / 429

- **Cause:** Missing/expired practice token, wrong account ID, or rate limit.
- **Fix:** Verify `OANDA_API_KEY` and `OANDA_ACCOUNT_ID` in `.env` (optional — omit them to use free Yahoo Finance directly). Confirm `data_source_priority` in `config.json` includes `yahoo`. Check `GET /api/health` to inspect `FeedHealthMonitor` state (`DEGRADED` / `DOWN`).

## 2. All Signals Rejected by `SignalIntegrityGate`

- **Expected Behavior:** The gate is fail-closed and rejects 80-95% of raw signals by design.
- **Common rejection reasons:**
  - `Volume ratio < 2.0x`: Tick volume did not surge above 20-bar average.
  - `Meta-labeler prob ... < 0.75`: The gate is fail-closed when no model is loaded (`0.50` default). A synthetic smoke `models/meta_labeler.json` ships for path verification; retrain on real historical candles (`python main.py train --model-type meta`) before expecting calibrated passes.
  - `News event blackout` / `Friday close blackout`: High-impact economic release within +/-30 min or Friday >= 20:30 UTC.
  - `MTF alignment`: Higher timeframes disagree on direction.

## 3. SQLite `database is locked`

- **Fix:** `DatabaseManager` configures WAL mode and a `5000ms` busy timeout automatically. If multiple external processes write concurrently, switch to TimescaleDB via `DB_BACKEND=timescaledb` and `DATABASE_URL` in `.env`.

## 4. Slow CLI Startup

- **Check:** Heavy ML libraries (`torch`, `shap`) are lazily imported inside `cmd_train` in `main.py`. Avoid importing `ml_trainer` at module top level in CLI helpers.

## 5. `DRLAgent` or `AdaptiveGAAgent` Behavior

- `DRLAgent` now runs deterministic tabular Q-learning and `AdaptiveGAAgent` runs a deterministic genetic-algorithm optimizer over indicator-signal weights; both are wired and report `stub: false`.
- Neither agents performs network I/O; an internal exception returns `NEUTRAL, 0.0` with a logged traceback (fail-closed). Their out-of-sample edge is unvalidated — see `REMAINING_ISSUES.md`.

## 6. OANDA Pricing Stream Not Starting

- **Cause:** Missing `OANDA_API_KEY` / `OANDA_ACCOUNT_ID`, `streaming.enabled=false`, or network/auth failure.
- **Behavior:** `main.py monitor`/`trade` logs `[STREAM] unavailable ...; falling back to REST bars`; OHLCV candles continue via REST failover. The stream is read-only (no order endpoints) and only updates the tick cache.

## 7. Non-USD Account Currency / Static FX Rates

- **Configure:** Set `account_currency` and update `fx_rates_usd_per_unit` in `config.json`. Unknown currency codes fall back to `USD`.
- **Note:** Conversion uses the static table only; update it manually if rates drift materially.
