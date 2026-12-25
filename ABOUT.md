# About AuSight AI

AuSight AI is an open-source, **paper-trading-only** research platform for **Gold (`XAU_USD`)** and major **forex pairs (`EUR_USD`, `GBP_USD`, `USD_JPY`, `AUD_USD`)**. It is modeled after a quantitative research desk: 15 specialized AI agents debate each market signal, a fail-closed integrity gate validates it, risk management sizes it in pips/lots, a simulated ECN engine fills it on paper, and every decision is logged for audit and shown in a local zero-CDN dashboard.

> **No real-money execution path exists in this repository.** There is no broker order-placement code. Live market data is read-only, and all fills are simulated locally.

---

## Core Principles

1. **Paper trading only** — signals are executed exclusively by the simulated `PaperTradingEngine`; simulated spread, commission, and slippage are accounted for in the configured account currency.
2. **Zero-key / free-only by default** — works out of the box with free keyless Yahoo Finance candles, public RSS news feeds, local ML models, SQLite, and a local Flask/Socket.IO dashboard. Free OANDA v20 **practice** credentials (`OANDA_API_KEY`, `OANDA_ACCOUNT_ID`) are optional and read-only; no paid or key-based providers are supported.
3. **Fail-closed everywhere** — `SignalIntegrityGate`, `RiskManager`, `CircuitBreakerManager`, and `FeedHealthMonitor` reject or degrade safely on missing, stale, or malformed data and on unexpected exceptions.
4. **Forex-native market structure** — 24/5 sessions (Asian/London/NY/Overlap, Friday close, Sunday open), pip-aware stops/PnL, weekend gap risk, and high-impact economic event blackouts.
5. **Auditable research** — every accepted and rejected signal, paper trade, and breaker decision is persisted to SQLite (WAL) or optional PostgreSQL/TimescaleDB with rejection forensics.
6. **Honest status** — models, agents, feeds, and verification limits are documented openly in [REMAINING_ISSUES.md](REMAINING_ISSUES.md), [models/README.md](models/README.md), and [AGENT_VALIDATION.md](AGENT_VALIDATION.md).

---

## How a Signal Moves Through the System

```
Read-only market data (optional OANDA practice -> free Yahoo Finance -> synthetic offline fallback)
        |
        v
DataCollector + FeedHealthMonitor + Sentiment/Macro/Calendar/Session context
        |
        v
FeatureEngineer (70+ strictly causal indicators) -> RegimeDetector (4-state Gaussian HMM)
        |
        v
CouncilOrchestrator (15 agents, 4 committees) -> HierarchicalConsensusManager
        |
        v
SignalGenerator -> MetaLabeler (XGBoost probability) -> SignalIntegrityGate (8 fail-closed checks)
        |                                                          |
        | rejected -> Forensics + signals database                v accepted
        |                                              RiskManager (Kelly sizing, pip stops,
        |                                              30:1 leverage cap, cluster exposure,
        |                                              VaR/CVaR, 7 circuit breakers)
        |                                                          |
        |                                                          v
        |                                              OrderExecutor -> PaperTradingEngine
        |                                              (simulated spread/commission/slippage)
        |                                                          |
        v                                                          v
SQLite WAL / optional PostgreSQL+TimescaleDB  --->  Flask + Socket.IO zero-CDN dashboard
```

---

## The 15-Agent Council

| Committee | Weight | Agents |
|---|---:|---|
| **Technical** | 1.0 | `MomentumAgent`, `MeanReversionAgent`, `VolBreakoutAgent`, `ScalperAgent`, `PatternRecogAgent`, `SeasonalityAgent` |
| **ML** | 0.9 | `PairsTradingAgent`, `DLAnalysisAgent`, `DRLAgent`, `AdaptiveGAAgent` |
| **Execution** | 0.8 | `SmartRouterAgent`, `MarketMakerAgent`, `TWAPAgent`, `VWAPAgent` |
| **Sentiment** | 0.6 | `SentimentAgent` |

- Agents perform **zero network I/O** during evaluation; an exception yields a neutral vote and logs a traceback.
- Agents with a sustained low gate-pass rate can be auto-disabled.
- `DRLAgent` is a deterministic tabular Q-learning policy and `AdaptiveGAAgent` is a deterministic genetic-algorithm weight optimizer. Causal validation shows **no robust out-of-sample edge**; they remain single council votes only.

---

## Fail-Closed Integrity Gate

`SignalIntegrityGate` applies 8 mandatory checks plus blackouts:

- Volume surge (`>= 2.0x` 20-bar average)
- Stop distance (`>= 0.5x ATR%`)
- Multi-timeframe alignment
- Regime and session permissions (including Scalper overlap rule)
- Data freshness / candle completeness
- Regime-calibrated confidence threshold
- XGBoost meta-labeler probability (`>= 0.75`; fail-closed when absent)
- At least 2 independent directional sources
- High-impact news blackout (`+/-30 min`) and Friday-close window

---

## Data, News & Economic Calendar

- **Candles:** optional read-only OANDA v20 practice REST -> free keyless Yahoo Finance public chart endpoint (Gold uses `GC=F` proxy) -> deterministic synthetic offline fallback. `FeedHealthMonitor` defaults to `DEGRADED` until fresh data arrives.
- **Macro:** DXY (`DX-Y.NYB`), US 10Y (`^TNX`), VIX (`^VIX`), S&P 500 (`^GSPC`), Gold/Silver ratio, Fed funds and rate differentials.
- **News sentiment:** verified keyless public RSS providers `fxstreet_rss`, `investing_rss`, `marketwatch_rss`; live RSS sentiment is opt-in (`news_sentiment_enabled: false` by default).
- **Economic calendar:** Forex Factory weekly XML parser (combines split `<date>`/`<time>` tags) shared across features, gate, and risk/breakers; refreshes when `economic_events.refresh_from_feed` is true and fails closed to a builtin high-impact schedule when feeds fail or rate-limit.
- **FX conversion:** `fx_rates_usd_per_unit` static fail-safe defaults plus an optional freshness-checked keyless Yahoo cache overlay written by `python scripts/refresh_fx_rates.py`.

---

## Machine Learning Stack

- **`MetaLabeler`** — XGBoost binary meta-labeler with the exact 26-feature FX schema and walk-forward validation.
- **`MLTrainer`** — PyTorch sequence models (`lstm`, `gru`, `bilstm`, `attention`) with chronological splits, leakage prevention, and Monte-Carlo-dropout uncertainty via `predict_with_uncertainty()`.
- **`HeterogeneousEnsemble`**, **`ConformalPredictor`**, **`ShapExplainer`** — stacking, distribution-free intervals, and feature attributions.
- **`AdaptiveRetrainingMonitor`** and **`ProbationManager`** — performance-decay alerts/auto-disable and probation sizing for newly contributing agents.
- **Shipped artifacts** under `models/` were retrained on 1,200 real Yahoo Finance `XAU_USD` 1h bars, but remain **uncalibrated research weights** with no demonstrated predictive edge (meta walk-forward flagged `unstable=True`). Retrain and re-validate before forward paper sessions.

---

## Paper Execution, Risk & Persistence

- **Risk:** pip-aware SL/TP, fractional Kelly sizing, 30:1 leverage cap, correlated-cluster exposure limits, weekend gap VaR surcharge, and 7 circuit breakers.
- **Execution:** simulated ECN fills with spread, commission, slippage, mark-to-market, SL/TP handling.
- **Storage:** SQLite WAL by default; optional PostgreSQL/TimescaleDB with async repository routing, plain-PostgreSQL fallback when the extension is unavailable, and SQLite fallback on connection failure.
- **Dashboard:** local Flask + Socket.IO app with 9 views — Live, Trading, Forensics, Backtest, Intelligence, Agents, Validation, Reports, Settings — and 100% local static assets (no CDN).

---

## CLI

| Mode | Command | Purpose |
|---|---|---|
| `collect` | `python main.py collect` | Fetch historical candles for the 5-instrument universe |
| `analyze` | `python main.py analyze --symbol XAU_USD` | Single-symbol analysis and gate forensics |
| `monitor` | `python main.py monitor` | Signal + paper-trade loop (default mode; optional read-only OANDA stream when credentials exist) |
| `trade` | `python main.py trade --test --dry-run` | Simulated paper-trade cycle |
| `backtest` | `python main.py backtest --strategy sma` | Backtest with 16 FX performance metrics |
| `train` | `python main.py train --model-type lstm --source yahoo` | Train/retrain models on free history |

Useful scripts:

- `python scripts/refresh_fx_rates.py` — refresh optional keyless Yahoo FX cache overlay
- `python scripts/verify_oanda_practice.py` — read-only OANDA practice candles + stream check (requires credentials)
- `python scripts/verify_timescaledb.py --require-timescale` — live database schema/roundtrip verifier
- `python scripts/retrain_models.py --model both --source yahoo --symbol XAU_USD --timeframe 1h --bars 1200 --epochs 8` — reproducible retraining
- `python scripts/validate_agents.py --source yahoo --symbol XAU_USD` — causal DRL/GA baseline validation

---

## Verification Snapshot (2026-12-25)

- `python -m compileall -q .` — pass
- `ruff check .` — clean
- `mypy` on core project set (12 files) — clean
- `python scripts/import_smoke.py` — 44 modules imported cleanly
- `python scripts/dependency_audit.py` — 16 runtime modules verified
- Pytest: **704 tests passing** — 700 non-smoke/non-browser + 1 Playwright Chromium browser E2E + 3 smoke
- Live checks completed: keyless FX cache refresh (7 rates), real-data model retrain, DRL/GA causal validation, plain-PostgreSQL persistence roundtrip
- CI enforces Playwright Chromium E2E and a live TimescaleDB extension roundtrip (`--require-timescale`)

---

## Current Limitations (Honest Status)

- **Live OANDA practice connectivity** is not verified in the development environment because no real credentials are present; `scripts/verify_oanda_practice.py` is ready and fails closed without them.
- **True TimescaleDB hypertables** run in CI; local live verification covered the plain-PostgreSQL fallback and roundtrip.
- **Shipped model weights** are real-data research artifacts, not production-calibrated models; meta-labeler walk-forward is unstable and no predictive edge is demonstrated.
- **DRL/GA agents** have no robust demonstrated out-of-sample edge.
- **Third-party free feeds** can change or rate-limit (Forex Factory has returned HTTP 429); fail-closed fallbacks remain active.

---

## Documentation Map

- [README.md](README.md) — overview, quick start, disclaimer
- [PROJECT_OVERVIEW.md](PROJECT_OVERVIEW.md) — complete system guide
- [ARCHITECTURE.md](ARCHITECTURE.md) — pipeline and layers
- [CONFIGURATION.md](CONFIGURATION.md) — every config field and env override
- [DATABASE.md](DATABASE.md) — SQLite/PostgreSQL/TimescaleDB details
- [MODEL_TRAINING.md](MODEL_TRAINING.md) — ML stack, retraining, provenance
- [AGENT_VALIDATION.md](AGENT_VALIDATION.md) — DRL/GA validation results
- [RISK_MANAGEMENT.md](RISK_MANAGEMENT.md), [BACKTESTING.md](BACKTESTING.md), [API.md](API.md), [TROUBLESHOOTING.md](TROUBLESHOOTING.md)
- [REMAINING_ISSUES.md](REMAINING_ISSUES.md) — open items and resolved gap log
- [AUDIT_REPORT.md](AUDIT_REPORT.md) — independent audit and follow-up status
- [CHANGELOG.md](CHANGELOG.md), [ROADMAP.md](ROADMAP.md), [HANDOFF_PLAN.md](HANDOFF_PLAN.md)

---

## Disclaimer

AuSight AI is a research and educational project. It does **not** place real orders: signals are executed by a paper-trading engine with simulated fills. Nothing in this repository is financial advice, and past simulated performance does not indicate future results. Forex and gold trading involves substantial leverage risk — simulated results do not reflect real-world slippage, order rejections, broker liquidation events, or margin calls.

See [README.md](README.md#disclaimer) for the canonical disclaimer block.
