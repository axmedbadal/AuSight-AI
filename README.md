# AuSight AI

![AuSight AI Banner](docs/banner.svg)

**A council of 15 AI agents debates every forex & gold signal.**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Paper Trading Only](https://img.shields.io/badge/Execution-Paper%20Only-orange.svg)](#disclaimer)

AuSight AI is an open-source, paper-trading research platform for **Gold (`XAU_USD`)** and **major FX pairs (`EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`)**. Modeled after a quantitative research desk, it separates signal generation (15 specialized agents across 4 committees), strict fail-closed validation (`SignalIntegrityGate`), pip-aware risk sizing (`RiskManager`), simulated ECN execution (`PaperTradingEngine`), and auditable forensics (`db_layer.py` + local Flask/Socket.IO dashboard).

> **No real-money execution path exists in this repository.** Market data is read-only from free keyless Yahoo Finance (primary), optional OANDA v20 practice, and synthetic offline fallbacks; no paid or key-based data providers are used. All fills are simulated locally.

For a plain-language tour of the system, architecture, safety boundaries, verification status, and current limitations, see **[ABOUT.md](ABOUT.md)**.

---

## Quick Start

```bash
git clone https://github.com/axmedbadal/AuSight-AI.git
cd AuSight-AI
python -m venv .venv
source .venv/bin/activate   # On Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env        # Optional: add free OANDA practice credentials (works with zero keys)
python main.py monitor
```

Open the local research dashboard (zero CDN dependencies) in a separate terminal:

```bash
python monitoring_system/monitoring_api.py
# Dashboard: http://localhost:5000/dashboard
# Landing:   http://localhost:5000/
```

---

## How It Works

1. **24/5 Market & Macro Collection (`data_collector.py`, `session_clock.py`, `economic_calendar.py`)**: Pulls OHLCV candles via free keyless Yahoo Finance primary (optional OANDA practice when prioritized; synthetic offline bars when live feeds are unavailable), monitors feed health (`DEGRADED` fail-safe default), tracks Asian/London/NY sessions, and enforces high-impact economic event blackouts (NFP, CPI, FOMC, ECB, BoE, BoJ).
2. **Feature Engineering & Regime Detection (`feature_engineer.py`, `regime_detector.py`)**: Validates OHLCV bars and computes 70+ causal technical, microstructure, session, and macro indicators (DXY, US 10Y, VIX, S&P 500, Gold-Silver ratio) plus a 4-state Gaussian HMM regime classifier.
3. **15-Agent Council (`council_v2.py`)**: Technical (6), ML (4), Execution (4), and Sentiment (1) agents form independent `(direction, confidence)` opinions aggregated hierarchically by committee weights.
4. **Fail-Closed Integrity Gate (`signal_integrity_gate.py`)**: Every signal must pass 8 mandatory checks (volume surge >= 2.0x, stop >= 0.5x ATR%, MTF alignment, regime & session permissions, freshness, regime-calibrated confidence, XGBoost meta-labeler >= 0.75, >= 2 independent sources) plus news and Friday-close blackouts.
5. **Risk & Paper Execution (`risk_manager.py`, `monitoring_system/execution_engine.py`)**: Computes fractional Kelly sizes in units/lots, enforces 30:1 leverage and correlated-cluster exposure limits, applies weekend gap VaR surcharges, and simulates fills with spread, commission, and adaptive slippage.
6. **Forensics & Dashboard (`db_layer.py`, `monitoring_system/monitoring_api.py`)**: Logs every accepted and rejected decision to SQLite (WAL) or TimescaleDB and surfaces 9 live views: Live, Trading, Forensics, Backtest, Intelligence, Agents, Validation, Reports, and Settings.

---

## Data feeds

- **Yahoo Finance is the primary market-data feed** and requires no API key (`data_source_priority` defaults to `["yahoo", "alpha_vantage"]`; optional OANDA v20 practice credentials can still be prioritized explicitly).
- **Gold (`XAU_USD`) volume is real**: Yahoo candles use the `GC=F` gold-futures proxy, so the gate's 2.0x volume-surge check is active for gold.
- **FX pairs (`EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`) carry synthetic constant volume** on Yahoo; the integrity gate honorably skips the volume check for them (`volume (skipped: synthetic volume feed)`) while the other 7 checks still apply. No external FX-volume feed is wired.

---

## CLI Modes

| Mode | Command | Description |
|---|---|---|
| `collect` | `python main.py collect` | Fetch historical candles for the 5-instrument universe |
| `analyze` | `python main.py analyze --symbol XAU_USD` | Single-symbol analysis and gate forensics |
| `monitor` | `python main.py monitor` | Real-time signal + paper-trade loop (default mode; optional OANDA practice pricing stream when credentials are set) |
| `trade` | `python main.py trade --test --dry-run` | Simulated paper-trade cycle (dry-run only) |
| `backtest` | `python main.py backtest --strategy sma` | Strategy backtest producing 16 FX performance metrics |
| `train` | `python main.py train --model-type lstm` | Train PyTorch models (`lstm`, `gru`, `bilstm`, `attention`); add `--source yahoo` for free real history |

---

## Configuration

AuSight AI is designed to run with **zero API keys** and no paid services. Out of the box it uses free Yahoo Finance market data, public RSS news feeds, a local SQLite database, local PyTorch/XGBoost/scikit-learn models, a local Flask/Socket.IO dashboard, and deterministic synthetic bars when live feeds are unreachable. Free OANDA practice credentials (`OANDA_API_KEY`, `OANDA_ACCOUNT_ID`) are optional and unlock the read-only practice candle feed and pricing stream when explicitly prioritized.

Runtime configuration lives in [config.json](config.json) and environment variable overrides in [.env.example](.env.example). Paper-account base currency is configurable via `account_currency` (default `USD`) with static `fx_rates_usd_per_unit` fail-safe defaults plus an optional freshness-checked keyless Yahoo FX cache refreshed by `python scripts/refresh_fx_rates.py`, and the optional OANDA pricing stream is controlled by the `streaming` block (requires `OANDA_API_KEY` and `OANDA_ACCOUNT_ID`). Free public RSS sentiment feeds (FXStreet, Investing.com, MarketWatch) are configured under `sentiment_providers`, and the shared economic calendar refreshes from the free Forex Factory weekly XML when `economic_events.refresh_from_feed` is enabled. See [CONFIGURATION.md](CONFIGURATION.md) for every field and override rule.

---

## Testing & Quality Checks

```bash
make compile     # python -m compileall -q .
make lint        # ruff check .
make test-fast   # unit & integration tests
make test        # full suite including ML tests (--timeout=180)
make test-smoke  # CLI and dashboard API smoke tests
```

---

## Soak operation

Run the long-running paper-only soak in its own terminal (it does not overload `main.py`):

```bash
# Windows (PowerShell) - from the repository root, with the venv active
python scripts/run_soak.py --interval-min 15 --db data/monitoring.db
```

The runner prints a startup banner (interval, universe, DB path, Python version, PID), skips cycles while the 24/5 FX/gold market is closed (`market closed, skipping`), fetches real bars with fail-closed data (`allow_synthetic_fallback=False`), logs feed failures to forensics and keeps going, and persists candles into SQLite by default (TimescaleDB via `database.backend` still works). Synthetic bars are never persisted into `candles`. Press `Ctrl+C` once to finish the current cycle and exit cleanly; restart the same command to resume from database state. Useful flags:

```bash
python scripts/run_soak.py --interval-min 15 --config config.json --db data/soak.db
python scripts/run_soak.py --dry-run --max-cycles 3              # plan only, no fetches/writes
python scripts/run_soak.py --interval-min 1 --max-cycles 3       # finite smoke run (1-4 min allowed only with finite max-cycles)
```

Unbounded runs require `--interval-min` in the 5-60 range (default 15). On Windows, schedule the runner with **Task Scheduler** (Program: `python`, Arguments: `scripts/run_soak.py --interval-min 15`, Start in: repository root) or keep it in a terminal.

Read the read-only daily health report at any time (zero DB writes):

```bash
python scripts/soak_report.py --db data/monitoring.db
python scripts/soak_report.py --db data/monitoring.db --weekly
```

The report prints coverage per symbol/timeframe (count, oldest/newest, staleness in bars, source mix), signal gate pass/reject rates with top rejection reasons and confidence stats, paper-trade P&L/win-rate/max-drawdown, system health (DB size, candle-write errors, feed/collection events, last 5 forensics events), and writes a markdown copy to `output/soak_report_YYYYMMDD.md`. Use `--weekly` for the 7-day completeness matrix (market-hours-aware via `SessionClock`), anomaly list (coverage <80%, pairs stale by >2 bars, market days with zero signals, synthetic rows in `candles`) and a one-line `SOAK HEALTHY` / `SOAK DEGRADED` verdict.

Healthy reference bands: gate pass rate **5-20%**, win rate **45-55%** once enough trades exist, profit factor **1.0-1.5**. P2 retraining is triggered when the soak has both **>= 2 weeks of candles** and **>= 30 accepted paper trades**, or when **4 weeks** have elapsed regardless.

---

## Contributing & Implementation Status

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

### Implementation status

> The **live** signal path uses the 15-agent `CouncilOrchestrator` across Technical, ML, Execution, and Sentiment committees, aggregated by `HierarchicalConsensusManager` and validated by the fail-closed 8-check `SignalIntegrityGate`. No separate 6-expert inline council exists in the repository. An optional read-only OANDA v20 practice pricing stream (`price_streamer.py`) is wired into `monitor`/`trade` as a tick cache, while OHLCV candles continue to use REST polling with failover; `python scripts/verify_oanda_practice.py` verifies live practice candles and a stream tick once credentials are supplied. `DRLAgent` is a deterministic tabular Q-learning policy and `AdaptiveGAAgent` is a deterministic genetic-algorithm optimizer over indicator-signal weights; causal baseline validation (`scripts/validate_agents.py`, results in `AGENT_VALIDATION.md`) shows no robust out-of-sample edge. `MLTrainer.predict_with_uncertainty()` provides Monte-Carlo-dropout uncertainty bands. The shipped `models/` artifacts were retrained on real Yahoo Finance `XAU_USD` 1h history (`models/README.md`), but remain uncalibrated research weights (walk-forward flagged unstable) with no demonstrated predictive edge. The economic calendar is refreshed from the free Forex Factory XML with fail-closed builtin fallback, news uses verified keyless RSS feeds (FXStreet/Investing.com/MarketWatch), FX conversion uses an optional freshness-checked keyless cache overlay (`scripts/refresh_fx_rates.py`), and plain-PostgreSQL/TimescaleDB persistence is verified by `scripts/verify_timescaledb.py` (plain PostgreSQL roundtrip live locally; TimescaleDB hypertables enforced in CI). Live OANDA practice connectivity remains unverified without operator credentials. Remaining caveats are tracked in `REMAINING_ISSUES.md` and are not claimed as complete.

---

## Disclaimer

> AuSight AI is a research and educational project. It does **not** place real orders: signals are executed by a paper-trading engine with simulated fills. Nothing in this repository is financial advice, and past simulated performance does not indicate future results. Forex and gold trading involves substantial leverage risk — simulated results do not reflect real-world slippage, order rejections, broker liquidation events, or margin calls.

---

## License

Released under the [MIT License](LICENSE).
