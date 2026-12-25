# AuSight AI — Complete Project Overview

> **One-file guide to everything AuSight AI is, does, and contains.**
>
> AuSight AI is an open-source, **paper-trading-only** research platform for **Gold (`XAU_USD`)** and major **forex pairs** (`EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`). It combines a 15-agent decision council, a strict fail-closed signal integrity gate, pip-aware risk management, simulated ECN execution, a full ML/uncertainty stack, a 16-metric backtester, persistent audit forensics, and a local zero-CDN Flask + Socket.IO dashboard.

---

## 1. What the Project Is

AuSight AI is modeled after a quantitative research desk. Instead of letting a single indicator or model trade directly, every signal travels through a staged pipeline where each stage can reject it, and every decision (accept or reject) is explained and persisted:

1. **Market data** is pulled from free/keyless read-only sources with failover (optional OANDA v20 practice API → free Yahoo Finance), plus deterministic synthetic/offline data for research and tests. No paid or key-based data providers are used.
2. **Forex market structure** is applied: 24/5 sessions, London/NY overlap, Friday close blackout, Sunday open, pip definitions per instrument, and high-impact economic event blackouts (NFP, CPI, FOMC, ECB, BoE, BoJ).
3. **Causal features** (70+ technical, microstructure, session, and macro indicators) are engineered from validated OHLCV bars.
4. A **4-state Gaussian HMM** classifies the market regime (`TRENDING_UP`, `TRENDING_DOWN`, `SIDEWAYS`, `VOLATILE`, `UNKNOWN`).
5. A **15-agent council across 4 committees** produces independent `(direction, confidence)` votes, aggregated hierarchically.
6. An **XGBoost meta-labeler** scores the probability that a signal will succeed.
7. A **fail-closed 8-check Signal Integrity Gate** validates every directional signal; exceptions always mean rejection.
8. **Alpha filters and pip-aware risk management** size positions in units/lots and enforce leverage/exposure limits with circuit breakers.
9. **PaperTradingEngine** simulates fills with spread, ECN commission, and adaptive slippage capped at 25 bps.
10. Every signal, rejection, trade, and agent outcome is **persisted for forensics** and surfaced through the **local dashboard**.

### Hard Non-Goals (Never Add)

- **No real-money execution.** There is no broker order-placement endpoint anywhere in the codebase. OANDA is used strictly read-only (candles/pricing).
- **No guaranteed profitability claims** and no hosted multi-tenant SaaS.
- **No distributed multi-host execution clusters.**

### Disclaimer

> AuSight AI is a research and educational project. It does **not** place real orders: signals are executed by a paper-trading engine with simulated fills. Nothing in this repository is financial advice, and past simulated performance does not indicate future results. Forex and gold trading involves substantial leverage risk — simulated results do not reflect real-world slippage, order rejections, broker liquidation events, or margin calls.

---

## 2. Supported Universe & Market Rules

| Property | Value |
|---|---|
| Instruments | `XAU_USD`, `EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD` |
| Timeframes | `5m`, `15m`, `1h`, `4h`, `1d` (default `15m`) |
| Gold pip | `0.1`, 100 oz lot, $10/pip/lot |
| JPY pair pip | `0.01`, 100,000 lot, $9.09/pip/lot |
| Major FX pip | `0.0001`, 100,000 lot, $10/pip/lot |
| Sessions (UTC) | Asian `00:00–09:00`, London `08:00–17:00`, NY `13:00–22:00`, Overlap `13:00–17:00` |
| Weekend | Friday close `21:00 UTC`; Sunday open `22:00 UTC` |
| Leverage cap | `30:1` |
| Event blackout | 30 minutes before/after NFP, CPI, FOMC, ECB, BoE, BoJ |

---

## 3. End-to-End Architecture

```
OANDA v20 REST (practice, optional) + Yahoo Finance (free, keyless) + synthetic offline fallback
        |
        v
data_collector.py  --->  feed_health.py  (fail-safe DEGRADED default)
        |
        +--> sentiment_providers.py --> news_analyzer.py (FXStreet/Investing/MarketWatch RSS)
        +--> macro_sentiment.py (DXY, US10Y, VIX, S&P 500, Gold-Silver ratio, Fed funds, rate diffs)
        +--> session_clock.py (24/5 sessions) + economic_calendar.py (Forex Factory weekly XML + NFP/CPI/FOMC blackouts)
        |
        v
feature_engineer.py  (OHLCV validation -> 70+ strictly causal indicators)
        |
        v
regime_detector.py   (4-state Gaussian HMM)
        |
        v
council_v2.CouncilOrchestrator  (15 agents, 4 committees -> hierarchical consensus)
        |
        v
signal_integrity_gate.py  (8 fail-closed checks + session/news/Friday blackouts)
        |-- rejected --> forensics_events + signals persisted
        v
alpha_filters.py -> risk_manager.RiskManager (Kelly sizing, VaR/CVaR, 30:1 cap, breakers)
        |
        v
order_executor.py -> monitoring_system/execution_engine.PaperTradingEngine
        |
        v
db_layer.py (SQLite WAL default / TimescaleDB optional)
        |
        +--> monitoring_system/monitoring_api.py (Flask + Socket.IO, zero-CDN UI)
        +--> report_writer.py / pair_report_generator.py
```

### Layered Design

| Layer | Modules | Responsibility |
|---|---|---|
| **Ingestion & Health** | `data_collector.py`, `feed_health.py`, `sentiment_providers.py`, `news_analyzer.py`, `macro_sentiment.py` | Provider failover, spread capture, RSS sentiment scoring, macro proxies |
| **FX Market Structure** | `session_clock.py`, `economic_calendar.py`, `ausight_ai/core/config.py` | Sessions, weekend/Friday close, event blackouts, pip definitions |
| **Features & ML** | `feature_engineer.py`, `regime_detector.py`, `meta_labeler.py`, `ml_trainer.py`, `heterogeneous_ensemble.py`, `conformal_prediction.py`, `shap_explainer.py`, `adaptive_retraining.py` | Causal indicators, HMM regime, meta-labeling, neural models, stacking, conformal bounds, SHAP |
| **Decision Council** | `council_v2.py`, `ausight_ai/agents/*`, `hierarchical_consensus_manager.py`, `dynamic_committee_weights.py`, `ensemble_diversity_tracker.py` | 15 agents, committee weighting, diversity/herding metrics, auto-disable |
| **Validation & Alpha** | `signal_integrity_gate.py`, `alpha_filters.py`, `signal_preprocessor.py`, `signal_generator.py`, `probation_manager.py` | 8-check gate, MTF rules, regime permissions, post-gate filters |
| **Risk & Paper Execution** | `risk_manager.py`, `circuit_breakers.py`, `correlation_manager.py`, `portfolio_optimizer.py`, `slippage_model.py`, `order_executor.py`, `monitoring_system/execution_engine.py` | Pip-aware SL/TP, Kelly sizing, cluster caps, VaR surcharge, simulated ECN fills |
| **Persistence & UI** | `db_layer.py`, `monitoring_system/*`, `backtester.py`, `main.py` | SQLite/TimescaleDB, 9-view dashboard, 16-metric backtester, CLI |

---

## 4. The 15-Agent Council

All agents extend `BaseCouncilAgent` and return `AgentVote(agent_name, direction, confidence, reason, metadata)`. Agents perform **zero network I/O**; any exception becomes `(NEUTRAL, 0.0)` with a logged traceback.

| Committee | Weight | Agents |
|---|---|---|
| **Technical** | 1.0 | `MomentumAgent`, `MeanReversionAgent`, `VolBreakoutAgent`, `ScalperAgent`, `PatternRecogAgent`, `SeasonalityAgent` |
| **ML** | 0.9 | `PairsTradingAgent`, `DLAnalysisAgent`, `DRLAgent` (deterministic tabular Q-learning), `AdaptiveGAAgent` (deterministic GA weight optimizer) |
| **Execution** | 0.8 | `SmartRouterAgent`, `MarketMakerAgent`, `TWAPAgent`, `VWAPAgent` |
| **Sentiment** | 0.6 | `SentimentAgent` |

- **Hierarchical consensus:** committee votes aggregate into a final `CouncilSignal` using `HierarchicalConsensusManager`, with dynamic committee weights and diversity/herding tracking.
- **Auto-disable:** after ≥30 signals, an agent whose gate-pass rate falls below `0.68` is disabled with a UTC timestamp and reason.
- **Pair boosts:** `pair_strategy_boosts` in `config.json` boosts specific agents per instrument.
- **Implementation caveats:** `DRLAgent` is a deterministic tabular Q-learning policy (not a deep neural network) and `AdaptiveGAAgent` is a deterministic genetic-algorithm optimizer over indicator-signal weights; both are wired and report `stub: false`. Causal walk-forward validation (`scripts/validate_agents.py`, results in `AGENT_VALIDATION.md`) shows no robust out-of-sample edge — results are sample-dependent and both underperformed baselines on a ~4-year daily gold sample.
- **Probation & retraining:** `AdaptiveRetrainingMonitor` enforces auto-disable and logs `RETRAIN_REQUIRED` forensic alerts; `ProbationManager` scales supporting agents to 0.5x size until they graduate (20 trades at >= 50% WR).

---

## 5. Signal Integrity Gate (8 Mandatory Fail-Closed Checks)

`SignalIntegrityGate.evaluate(signal, df, context) -> GateResult`:

1. **Volume:** current tick volume ≥ 2.0× the 20-bar average.
2. **Volatility normalization:** stop distance ≥ 0.5 × ATR%.
3. **MTF alignment:** confirming timeframes agree per `MTF_RULES`.
4. **Regime consistency:** agent allowed in current regime + session/news/Friday-close checks:
   - `ScalperAgent` only during London/NY overlap (`13:00–17:00 UTC`).
   - Market must be open (no weekend).
   - No Friday close blackout (≤30 min before `21:00 UTC`).
   - No high-impact news event blackout.
5. **Freshness:** signal/data age ≤ 5s on `5m`, ≤ 60s on higher timeframes.
6. **Confidence calibration:** regime-dependent confidence thresholds.
7. **Meta-labeler:** XGBoost success probability ≥ `0.75`.
8. **Independent confirmation:** ≥ 2 independent sources.

Any exception or missing/NaN data returns `passed=False`. Rejections are logged with reasons and metadata.

---

## 6. Risk Management & Circuit Breakers

- **`RiskManager`** returns `RiskCheck(approved, recommended_size, recommended_lots, risk_score, violations, warnings, leverage_used, margin_required)`.
- **Position sizing:** fractional Kelly with max risk per trade (default 2%), pip-aware stop/take-profit distances per instrument, units and lots output.
- **Portfolio safeguards:** 30:1 leverage cap, correlated-cluster exposure limits (`XAU_USD/USD_JPY/AUD_USD`, `EUR_USD/GBP_USD`), weekend gap VaR surcharge, market risk (VaR/CVaR), portfolio risk monitor.
- **`CircuitBreakerManager` (7 breakers):**
  1. Daily loss limit (default 2% → halt to next UTC day)
  2. Consecutive losses (default 5 → 4-hour cooldown)
  3. Trailing win rate below threshold with ≥20 trades (48-hour halt)
  4. ATR spike ≥ 2σ (2-hour cooldown)
  5. High-impact news blackout
  6. Weekend gap risk / Friday close
  7. Session-open volatility (first 5 minutes of London/NY)
- **Execution modeling:** spread, ECN commission (0.2 bps default), adaptive slippage capped at 25 bps, optional partial exits/trailing logic.

---

## 7. Machine Learning & Uncertainty Stack

| Module | What It Provides |
|---|---|
| `feature_engineer.py` | OHLCV validation + 70+ causal technical, microstructure, session, and macro indicators |
| `regime_detector.py` | 4-state Gaussian HMM (`TRENDING_UP`, `TRENDING_DOWN`, `SIDEWAYS`, `VOLATILE`, `UNKNOWN`) with degenerate-model rejection |
| `meta_labeler.py` | XGBoost meta-labeler with exact 26 `FEATURE_NAMES` (macro, session, correlation, microstructure) and walk-forward CV (30 rounds config) |
| `ml_trainer.py` | PyTorch `LSTM`, `GRU`, `BiLSTM`, `Attention`; `ModelConfig`; chronological walk-forward; CPU-safe |
| `heterogeneous_ensemble.py` | `LSTMBaseLearner`, `XGBoostBaseLearner`, `TabNetBaseLearner`, `Ridge` meta-learner |
| `conformal_prediction.py` | Split/walk-forward conformal intervals at 95% coverage |
| `shap_explainer.py` | TreeExplainer/KernelExplainer feature attributions |
| `adaptive_retraining.py` | Performance-decay detection, retraining trigger, agent auto-disable hook |

**Leakage prevention:** chronological splits only, scaler fit on train folds only, purge/embargo around overlapping horizons, strictly causal features.
**Uncertainty & shipped weights:** `MLTrainer.predict_with_uncertainty()` provides deterministic-seeded Monte-Carlo-dropout mean/std/lower/upper bands. `models/` ships artifacts (`meta_labeler.json`, `meta_labeler_meta.json`, `xau_usd_lstm.pt`, metadata, and `models/README.md`) retrained on 1,200 real Yahoo Finance `XAU_USD` 1h bars via `scripts/retrain_models.py` so inference paths work in a fresh checkout. They are **not** production-calibrated (the meta-labeler walk-forward was flagged `unstable=True`, mean accuracy `0.547`, std `0.214`) and have no demonstrated predictive edge. Retrain and re-validate before forward paper sessions.

---

## 8. Paper Trading, Persistence & Forensics

- **`PaperTradingEngine`** (`monitoring_system/execution_engine.py`) simulates all fills, tracks open/closed positions, mark-to-market equity, and snapshots. It never calls any live/practice order-submission endpoint.
- **`DatabaseManager`** (`db_layer.py`):
  - **SQLite WAL default** at `data/monitoring.db` (always schema-initialized).
  - **TimescaleDB/PostgreSQL optional** (`DB_BACKEND=timescaledb` + `DATABASE_URL`), with hypertable initialization when the extension is available, plain PostgreSQL table fallback when it is not, async repository methods routed by sync helpers (timestamps coerced to aware `datetime` for asyncpg), and SQLite fallback on failure. `scripts/verify_timescaledb.py` verifies live schema + write/read roundtrips.
  - Tables: `candles`, `signals`, `paper_trades`, `agent_performance`, `macro_cache`, `forensics_events`.
- **Backtester** (`backtester.py`): `SMAStrategy`, `RSIStrategy`, `MACDStrategy`, `CustomStrategy`, `AISignalStrategy`, `BacktestConfig`, `PerformanceMetrics` with 16 FX metrics (total return, win rate, profit factor, Sharpe, max drawdown, etc.). Includes tests for zero look-ahead bias.

---

## 9. Dashboard, API & CLI

### Local Dashboard (`monitoring_system/`)

- Flask + Socket.IO server (`monitoring_api.py`) on `http://localhost:5000`.
- Routes: `/` (landing) and `/dashboard`.
- **9 views:** Live, Trading, Forensics, Backtest, Intelligence, Agents, Validation, Reports, Settings.
- All HTML/CSS/JS assets are served locally from `monitoring_system/templates/` and `monitoring_system/static/` — **no CDN requests**.

### REST Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | Service/paper-only mode, DB backend, session status, feed health |
| `GET` | `/api/overview` | Paper account snapshot, session window, macro indicators, universe |
| `GET` | `/api/signals?limit=50` | Recent persisted signal decisions |
| `GET` | `/api/forensics?limit=100` | Auditable accept/reject timeline |
| `GET` | `/api/trades` | Open/closed paper positions and persisted trades |
| `GET` | `/api/agents` | 15 agents, committee, counts, gate pass rates, `stub: false`, disabled state, and probation weight multiplier |
| `GET` | `/api/reports/pairs` | Per-instrument summary plus cross-pair correlation/backtest report |
| `POST` | `/api/analyze/<symbol>?timeframe=15m` | Run one research/paper cycle and emit `signal_update` |
| `POST` | `/api/backtest` | Run SMA/RSI/MACD backtest (`symbol`, `strategy`, `bars`) |
| `GET` | `/api/backtest/results` | Recent backtest summaries |
| `GET` | `/api/settings` | Sanitized config view (secrets omitted) |

Socket.IO event: `signal_update` (server → client) with cycle summary.

### CLI (`main.py`)

| Mode | Command | Description |
|---|---|---|
| `collect` | `python main.py collect` | Fetch candles for the universe (offline synthetic fallback) |
| `analyze` | `python main.py analyze --symbol XAU_USD` | Single-symbol analysis + gate forensics |
| `monitor` | `python main.py monitor` | Signal + paper-trade loop (default mode; `--cycles`, `--sleep-cap`) |
| `trade` | `python main.py trade --test --dry-run` | Simulated paper-trade cycle only |
| `backtest` | `python main.py backtest --strategy sma` | Backtest with 16-metric report output |
| `train` | `python main.py train --model-type lstm` | Train `lstm`/`gru`/`bilstm`/`attention` lazily (`--source yahoo` for real free history) |

Heavy ML imports (`torch`, `ml_trainer`, etc.) are lazy so CLI startup stays fast.

---

## 10. Quick Start

```bash
git clone https://github.com/axmedbadal/AuSight-AI.git
cd AuSight-AI
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env               # optional: add free OANDA practice credentials (works keyless)
python main.py monitor

# separate terminal for the local dashboard
python monitoring_system/monitoring_api.py
# open http://localhost:5000/dashboard
```

**Environment overrides:** `OANDA_API_KEY`, `OANDA_ACCOUNT_ID`, `DATABASE_URL`, `DB_BACKEND`, `AUSIGHT_SECRET_KEY`, `LOG_LEVEL`. All other data/news sources are free and keyless. Runtime settings live in `config.json` (see `CONFIGURATION.md`).

---

## 11. Repository Structure

```
AuSight-AI/
├── main.py                     CLI entry point
├── trading_orchestrator.py     End-to-end pipeline wiring
├── config.json                 Runtime configuration
├── ausight_ai/                 Core package (config, indicators, agents)
├── monitoring_system/
│   ├── monitoring_api.py       Flask + Socket.IO dashboard/API
│   ├── execution_engine.py     PaperTradingEngine
│   ├── templates/              Local HTML templates
│   └── static/                 Local CSS/JS assets
├── data_collector.py           Multi-source market data + failover
├── feed_health.py              Fail-safe feed monitor
├── session_clock.py            24/5 FX session logic
├── economic_calendar.py        Macro schedule + blackout checks
├── sentiment_providers.py      RSS/news providers
├── news_analyzer.py            Forex sentiment scoring
├── macro_sentiment.py          Macro indicators
├── feature_engineer.py         70+ causal indicators
├── regime_detector.py          4-state Gaussian HMM
├── meta_labeler.py             XGBoost meta-labeler (26 features)
├── ml_trainer.py               PyTorch model training
├── heterogeneous_ensemble.py   Stacked ensemble
├── conformal_prediction.py     95% conformal intervals
├── shap_explainer.py           Feature attributions
├── adaptive_retraining.py      Decay detection/retraining
├── council_v2.py               15-agent council orchestrator
├── hierarchical_consensus_manager.py, dynamic_committee_weights.py, ensemble_diversity_tracker.py
├── signal_integrity_gate.py    Fail-closed 8-check gate
├── alpha_filters.py, signal_preprocessor.py, signal_generator.py, probation_manager.py
├── correlation_manager.py, portfolio_optimizer.py
├── circuit_breakers.py         7-layer circuit breakers
├── risk_manager.py             Pip-aware risk & sizing
├── slippage_model.py, order_executor.py
├── db_layer.py                 SQLite WAL / TimescaleDB persistence
├── migrate_to_postgres.py, migrate_to_timescaledb.py
├── backtester.py               16-metric backtester
├── pair_report_generator.py, performance_profiler.py, report_writer.py
├── scripts/                    dependency_audit.py, import_smoke.py, benchmark_pipeline.py, refresh_fx_rates.py, verify_oanda_practice.py, verify_timescaledb.py, retrain_models.py, validate_agents.py
├── tests/                      Pytest suite (unit, integration, ML, property, smoke)
├── docs/                       Banner artwork
├── data/, logs/, output/       Local runtime artifacts
├── Dockerfile, docker-compose.yml, Makefile, .github/workflows/ci.yml
└── *.md                        Full documentation set (below)
```

---

## 12. Testing & Quality Gates

```bash
python -m compileall -q .     # compile check
ruff check .                  # lint
mypy ausight_ai session_clock.py economic_calendar.py risk_manager.py signal_integrity_gate.py feed_health.py
make test-fast                # unit + integration (excludes smoke and slow ML)
make test                     # full non-smoke suite (includes ML, ~2.5 min CPU)
make test-smoke               # CLI + dashboard API smoke tests
make audit                    # dependency audit
```

**Latest verification status:**

- `compileall`: pass
- `ruff`: clean
- `mypy`: clean across 12 typed source files
- Non-smoke tests: **701 passing** (700 non-browser + 1 Playwright browser E2E locally with Chromium; unit, integration, property, matrix, ML stack, streaming, Timescale/plain-PG routing, remaining features, gap-solution scripts)
- Smoke tests: **3 passing** (CLI help, CLI analyze + trade dry-run, dashboard routes/no-CDN)
- Live checks: keyless FX cache refresh (7 rates), real-data model retrain (1,200 XAU_USD 1h bars), DRL/GA causal validation (`AGENT_VALIDATION.md`), plain-PostgreSQL persistence roundtrip (`scripts/verify_timescaledb.py` against a temporary local PG 12.2 database; `--require-timescale` correctly fails without the extension)
- Dashboard assets: 100% local; no real-money order endpoints
- CI workflow (`.github/workflows/ci.yml`): lint, compile, typecheck, dependency audit, Playwright Chromium install + browser E2E, tests, smoke tests, live TimescaleDB verifier with `--require-timescale`, Docker build

---

## 13. Honest Implementation Status & Known Limitations

- **Live council wiring:** The 15-agent `CouncilOrchestrator` across 4 committees is the actual default live path through `trading_orchestrator.py`; no separate 6-expert inline council exists.
- **Runtime data mode:** An optional read-only OANDA v20 practice pricing stream (`price_streamer.py`) is wired into `main.py monitor`/`trade` and `TradingOrchestrator` as a tick cache when credentials are present; OHLCV candles still use REST polling (`DataCollector.collect_ohlcv`) with failover. `scripts/verify_oanda_practice.py` verifies practice candles + a stream tick once operator credentials exist; live OANDA practice connectivity remains unverified in this environment without credentials.
- **Shipped model weights:** `models/` ships artifacts retrained on 1,200 real Yahoo Finance `XAU_USD` 1h bars (`meta_labeler.json`, `meta_labeler_meta.json`, `xau_usd_lstm.pt` + metadata, model card). They verify load/inference/uncertainty paths but are not production-calibrated (meta walk-forward flagged `unstable=True`) and have no demonstrated edge; retrain and re-validate before forward paper sessions.
- **DRL/GA caveat:** `DRLAgent` is a deterministic tabular Q-learning policy and `AdaptiveGAAgent` is a deterministic GA weight optimizer; causal validation (`AGENT_VALIDATION.md`) shows no robust out-of-sample edge.
- **Feed resilience:** Forex Factory weekly XML parsing (including split `<date>`/`<time>` tags) and sentiment RSS parsing tolerate schema drift, empty/oversized payloads, and malformed entries; parsers fall back to deterministic schedules/empty lists on failure. Providers are the verified keyless `fxstreet_rss`, `investing_rss`, and `marketwatch_rss`; Forex Factory returned HTTP 429 on repeated checks, so fail-closed fallback remains important.
- **Account base currency:** `account_currency` (default `USD`) with static `fx_rates_usd_per_unit` fail-safe defaults is supported in `PaperTradingEngine`, `RiskManager`, and `Backtester`; `scripts/refresh_fx_rates.py` optionally writes a freshness-checked keyless Yahoo cache overlay (`fx_rates_cache_file`).
- **Browser E2E:** `tests/test_browser_e2e.py` (marker `browser`) passes locally with Playwright + Chromium; CI installs Chromium and runs it as a dedicated step.
- **Docker/CI:** Docker Compose and CI configs are present; full green status on remote GitHub runners depends on repository push and registry availability. Plain-PostgreSQL fallback + roundtrip was verified live locally; TimescaleDB extension/hypertables are enforced by CI (`verify_timescaledb.py --require-timescale`).

See `REMAINING_ISSUES.md` for the full prioritized gap tracker.

---

## 14. Roadmap

**Verified & implemented:** 5-instrument FX/Gold universe with pip-aware accounting; multi-source failover data + fail-safe feed health; 24/5 sessions and live-refreshable economic calendar; 70+ causal indicators + HMM regime; 15-agent council as the live path; fail-closed gate, 7 breakers, leverage-aware risk; paper engine; ML stack with MC-dropout uncertainty API; 16-metric backtester; SQLite/TimescaleDB persistence with async routing/fallback and live verifier; optional OANDA practice pricing stream + read-only connectivity verifier; configurable multi-currency paper accounting with optional freshness-checked FX cache; reproducible real-data model retraining; DRL/GA causal validation script; CLI; zero-CDN dashboard; Playwright browser E2E suite in local verification and CI.

**Current priorities:**

1. Complete a 3-month continuous forward paper-testing soak against OANDA v20 practice data (requires operator credentials; run `scripts/verify_oanda_practice.py` first).
2. Calibrate and validate `MetaLabeler`/LSTM on longer histories and out-of-sample folds; shipped real-data weights are uncalibrated with no demonstrated edge.
3. Improve or reconsider `DRLAgent`/`AdaptiveGAAgent` given no robust out-of-sample edge; keep them as single council votes only.
4. Extend validation across more symbols/regimes and monitor third-party free feed reliability; consider scheduled refresh of `data/fx_rates.json`.

**Planned research:** expand free calendar parsing coverage; periodic live-feed health checks; forward paper-trading analytics and calibration monitoring.

---

## 15. Documentation Index

| Document | Purpose |
|---|---|
| `README.md` | Overview, quick start, status, disclaimer |
| `ABOUT.md` | Plain-language system overview, workflow, principles, and limitations |
| `PROJECT_OVERVIEW.md` | This complete single-file guide |
| `ARCHITECTURE.md` | Pipeline, layers, council/gate design, process model |
| `INSTALLATION.md` | Setup, dependencies, Docker, verification |
| `CONFIGURATION.md` | Every `config.json` section and env var |
| `DATABASE.md` | SQLite/TimescaleDB schema, migration, backups |
| `BACKTESTING.md` | Strategies, pip-aware cost model, metrics, bias checklist |
| `RISK_MANAGEMENT.md` | Sizing, VaR/CVaR, stops, breakers, leverage |
| `MODEL_TRAINING.md` | Architectures, walk-forward, leakage prevention, ensemble |
| `API.md` | REST + Socket.IO reference |
| `TROUBLESHOOTING.md` | Common failures and fixes |
| `ROADMAP.md` | Verified vs current vs planned work |
| `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md` | Community & security policies |
| `CHANGELOG.md`, `RELEASE_NOTES.md` | Change history |
| `REMAINING_ISSUES.md` | Honest prioritized gap tracker |
| `AGENT_VALIDATION.md` | DRL/GA causal validation method and measured baseline results |
| `FINSIGHT_PARITY.md` | Module parity matrix vs FinSight-AI |
| `HANDOFF_PLAN.md` | Engineering blueprint + live verification tracker |

---

## 16. Tech Stack & License

- **Language:** Python 3.10+ (`from __future__ import annotations`, typed dataclasses)
- **Data:** NumPy, pandas, SciPy, statsmodels, requests, aiohttp, feedparser, VADER (Yahoo Finance via its public chart endpoint)
- **ML:** scikit-learn, XGBoost, PyTorch, hmmlearn, pytorch-tabnet, SHAP
- **Web:** Flask, Flask-SocketIO, flask-cors, simple-websocket (local assets only)
- **Persistence:** sqlite3 (WAL) + asyncpg for optional TimescaleDB/PostgreSQL
- **Dev/QA:** pytest, pytest-asyncio/mock/timeout/cov, hypothesis, ruff, mypy, Playwright, pip-audit
- **License:** MIT — see `LICENSE`.
