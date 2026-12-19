# Troubleshooting Guide

## 1. OANDA Feed Fails or Returns 401 / 429

- **Cause:** Missing/expired practice token, wrong account ID, or rate limit.
- **Fix:** Verify `OANDA_API_KEY` and `OANDA_ACCOUNT_ID` in `.env`. Confirm `data_source_priority` in `config.json` has fallback sources (`twelvedata`, `yahoo`, `alpha_vantage`). Check `GET /api/health` to inspect `FeedHealthMonitor` state (`DEGRADED` / `DOWN`).

## 2. All Signals Rejected by `SignalIntegrityGate`

- **Expected Behavior:** The gate is fail-closed and rejects 80-95% of raw signals by design.
- **Common rejection reasons:**
  - `Volume ratio < 2.0x`: Tick volume did not surge above 20-bar average.
  - `Meta-labeler prob 0.50 < 0.75`: Train `MetaLabeler` or supply historical training candles before expecting live passes.
  - `News event blackout` / `Friday close blackout`: High-impact economic release within +/-30 min or Friday >= 20:30 UTC.
  - `MTF alignment`: Higher timeframes disagree on direction.

## 3. SQLite `database is locked`

- **Fix:** `DatabaseManager` configures WAL mode and a `5000ms` busy timeout automatically. If multiple external processes write concurrently, switch to TimescaleDB via `DB_BACKEND=timescaledb` and `DATABASE_URL` in `.env`.

## 4. Slow CLI Startup

- **Check:** Heavy ML libraries (`torch`, `shap`) are lazily imported inside `cmd_train` in `main.py`. Avoid importing `ml_trainer` at module top level in CLI helpers.

## 5. `DRLAgent` or `AdaptiveGAAgent` Warnings in Logs

- **Expected:** Both agents are explicit stubs delegating to MACD/RSI at reduced confidence. See `REMAINING_ISSUES.md`.
