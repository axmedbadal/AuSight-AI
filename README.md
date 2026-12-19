# AuSight AI

![AuSight AI Banner](docs/banner.svg)

**A council of 15 AI agents debates every forex & gold signal.**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Paper Trading Only](https://img.shields.io/badge/Execution-Paper%20Only-orange.svg)](#disclaimer)

AuSight AI is an open-source, paper-trading research platform for **Gold (`XAU_USD`)** and **major FX pairs (`EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`)**. Modeled after a quantitative research desk, it separates signal generation (15 specialized agents across 4 committees), strict fail-closed validation (`SignalIntegrityGate`), pip-aware risk sizing (`RiskManager`), simulated ECN execution (`PaperTradingEngine`), and auditable forensics (`db_layer.py` + local Flask/Socket.IO dashboard).

> **No real-money execution path exists in this repository.** Market data is read-only from an OANDA v20 practice account (with Twelve Data, Yahoo Finance, and Alpha Vantage fallbacks), and all fills are simulated locally.

---

## Quick Start

```bash
git clone https://github.com/axmedbadal/AuSight-AI.git
cd AuSight-AI
python -m venv .venv
source .venv/bin/activate   # On Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env        # Add OANDA_API_KEY and OANDA_ACCOUNT_ID (practice account)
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

1. **24/5 Market & Macro Collection (`data_collector.py`, `session_clock.py`, `economic_calendar.py`)**: Pulls OHLCV candles via OANDA -> Twelve Data -> Yahoo -> Alpha Vantage failover, monitors feed health (`DEGRADED` fail-safe default), tracks Asian/London/NY sessions, and enforces high-impact economic event blackouts (NFP, CPI, FOMC, ECB, BoE, BoJ).
2. **Feature Engineering & Regime Detection (`feature_engineer.py`, `regime_detector.py`)**: Validates OHLCV bars and computes 70+ causal technical, microstructure, session, and macro indicators (DXY, US 10Y, VIX, S&P 500, Gold-Silver ratio) plus a 4-state Gaussian HMM regime classifier.
3. **15-Agent Council (`council_v2.py`)**: Technical (6), ML (4), Execution (4), and Sentiment (1) agents form independent `(direction, confidence)` opinions aggregated hierarchically by committee weights.
4. **Fail-Closed Integrity Gate (`signal_integrity_gate.py`)**: Every signal must pass 8 mandatory checks (volume surge >= 2.0x, stop >= 0.5x ATR%, MTF alignment, regime & session permissions, freshness, regime-calibrated confidence, XGBoost meta-labeler >= 0.75, >= 2 independent sources) plus news and Friday-close blackouts.
5. **Risk & Paper Execution (`risk_manager.py`, `monitoring_system/execution_engine.py`)**: Computes fractional Kelly sizes in units/lots, enforces 30:1 leverage and correlated-cluster exposure limits, applies weekend gap VaR surcharges, and simulates fills with spread, commission, and adaptive slippage.
6. **Forensics & Dashboard (`db_layer.py`, `monitoring_system/monitoring_api.py`)**: Logs every accepted and rejected decision to SQLite (WAL) or TimescaleDB and surfaces 9 live views: Live, Trading, Forensics, Backtest, Intelligence, Agents, Validation, Reports, and Settings.

---

## CLI Modes

| Mode | Command | Description |
|---|---|---|
| `collect` | `python main.py collect` | Fetch historical candles for the 5-instrument universe |
| `analyze` | `python main.py analyze --symbol XAU_USD` | Single-symbol analysis and gate forensics |
| `monitor` | `python main.py monitor` | Real-time signal + paper-trade loop (default mode) |
| `trade` | `python main.py trade --test --dry-run` | Simulated paper-trade cycle (dry-run only) |
| `backtest` | `python main.py backtest --strategy sma` | Strategy backtest producing 16 FX performance metrics |
| `train` | `python main.py train --model-type lstm` | Train PyTorch models (`lstm`, `gru`, `bilstm`, `attention`) |

---

## Configuration

Runtime configuration lives in [config.json](config.json) and environment variable overrides in [.env.example](.env.example). See [CONFIGURATION.md](CONFIGURATION.md) for every field and override rule.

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

## Contributing & Implementation Status

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

### Implementation status

> The **design** is a 15-agent council with a signal integrity gate, meta-labelling, and hierarchical consensus. In the **live** signal path, a 6-expert inline council (trend, mean reversion, volatility, prediction, recommendation, analysis) produces consensus; the 15-agent `CouncilOrchestrator` is wired through `trading_orchestrator.py` but is not yet the default live path. Likewise, the WebSocket streamer is implemented but the runtime currently REST-polls, and the ML uncertainty heads are not yet trained. The DRLAgent and AdaptiveGAAgent are explicit stubs that delegate to MACD/RSI at reduced confidence — no actual DRL or GA models are loaded. These are tracked in `REMAINING_ISSUES.md` and are not claimed as complete.

---

## Disclaimer

> AuSight AI is a research and educational project. It does **not** place real orders: signals are executed by a paper-trading engine with simulated fills. Nothing in this repository is financial advice, and past simulated performance does not indicate future results. Forex and gold trading involves substantial leverage risk — simulated results do not reflect real-world slippage, order rejections, broker liquidation events, or margin calls.

---

## License

Released under the [MIT License](LICENSE).
