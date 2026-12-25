# BUILD BRIEF — AuSight AI

## A Multi-Agent Forex & Gold Paper-Trading Research Platform

### Build Brief for AI Engineering Agent

---

## 0. How to Use This Prompt

You are a senior Python engineer and quantitative systems architect. Your task is to build **AuSight AI** — a complete, production-grade, open-source research platform for forex and gold (XAUUSD) — from scratch, following this specification exactly.

This platform is the **forex/gold equivalent of FinSight-AI** (github.com/axmedbadal/FinSight-AI), a crypto research platform built around a council of 15 AI agents. AuSight AI replicates that architecture but retargets it to forex and gold: different instruments, different data feeds, different market microstructure, but the same research-desk philosophy, the same fail-closed signal integrity gate, and the same audit-every-decision standard.

Read this entire brief before writing any code. Where this brief is silent, mirror the FinSight-AI architecture exactly. Where this brief contradicts FinSight-AI, this brief wins (because forex != crypto).

Deliver: a complete GitHub-ready repository, MIT-licensed, with working CLI, dashboard, tests, Docker, and documentation. **No real-money execution path is permitted. Paper trading only.**

---

## 1. Project Identity

| Field | Value |
|---|---|
| Name | **AuSight AI** |
| Etymology | Au = chemical symbol for gold; Sight = vision. Parallels FinSight's naming pattern. |
| Tagline | "A council of 15 AI agents debates every forex & gold signal." |
| License | MIT |
| Python | 3.10+ |
| Primary framework | Flask + Socket.IO |
| Database | TimescaleDB (with SQLite fallback) |
| Containerization | Docker, docker compose |
| Code style | ruff |
| Typing | mypy (strict config; CI-gated progressively) |

Alternative names if you prefer: **AurumSight AI**, **FXSight AI**, **PrismFX AI**, **MetalDesk AI**. Default is AuSight AI unless the user overrides.

---

## 2. Philosophy

Most forex trading bots are a single indicator and a hard-coded risk rule. AuSight AI is built like a **small research desk**:

1. **Specialised agents form independent opinions** — 15 agents across 4 committees.
2. **They disagree** — disagreement is recorded, not suppressed.
3. **A weighted consensus survives a mandatory integrity gate** — only then is a trade considered.
4. **A risk engine sizes the position** — fractional Kelly with hard exposure limits.
5. **A paper engine simulates fills** — spread, commission, slippage modelled realistically.
6. **Every decision is auditable** — accept and reject reasons are persisted to the dashboard's Forensics view.

**Hard non-goals (do not implement):**
- Real-money order execution or exchange/broker API keys with trade permission.
- Distributed multi-host execution.
- Guaranteed profitability.
- A hosted SaaS version in this repository.

---

## 3. End-to-End Pipeline (Mandatory Architecture)

```
OANDA v20 REST (practice, optional) + Yahoo Finance FX fallback (free, keyless) + Forex news & sentiment (free RSS)
        |
        v
data_collector.py --> news_analyzer.py / sentiment_providers.py
        |
        v
feature_engineer.py   (OHLCV validation -> 70+ indicator groups + macro features -> feature frame)
        |
        v
council_v2.CouncilOrchestrator   (15 agents, 4 committees)
        |   weighted hierarchical consensus
        v
signal_integrity_gate.SignalIntegrityGate   (8 mandatory checks)
        |   +-- rejected -> rejection log (auditable forensics)
        v
risk_manager.RiskManager   (position sizing in units/lots, VaR/CVaR, drawdown, circuit breakers)
        |
        v
order_executor.py / PaperTradingEngine   (simulated fills + spread + commission + slippage)
        |
        v
db_layer.py   (SQLite default, TimescaleDB/Postgres optional)
        |
        +--> monitoring_system/monitoring_api.py   (REST + Socket.IO dashboard)
        +--> report_writer.py
```

---

## 4. Trading Universe

Five instruments — gold spot plus four major forex pairs chosen for rich cross-correlations:

| Instrument | OANDA symbol | Yahoo ticker | Why included |
|---|---|---|---|
| **XAUUSD** (Gold spot) | `XAU_USD` | `GC=F` (gold futures proxy) | Headline instrument; safe haven, USD-inverse, commodity |
| **EUR/USD** | `EUR_USD` | `EURUSD=X` | Most liquid pair (~28% of FX volume); USD-inverse like gold |
| **GBP/USD** (Cable) | `GBP_USD` | `GBPUSD=X` | ~9% of volume; risk-on; high beta to USD sentiment |
| **USD/JPY** | `USD_JPY` | `JPY=X` | ~13% of volume; safe haven (risk-off flows JPY bid, like gold) |
| **AUD/USD** | `AUD_USD` | `AUDUSD=X` | Commodity currency; Australia is a major gold producer -> structurally correlated with XAUUSD |

This universe gives natural pairs-trading opportunities:
- XAUUSD <-> USD/JPY (both safe havens; positively correlated in risk-off)
- XAUUSD <-> AUD/USD (gold-mining nation; commodity correlation)
- EUR/USD <-> GBP/USD (both USD-opposed; high correlation, mean-reverting)
- EUR/USD <-> USD/JPY (risk-on / risk-off opposites)

**Timeframes:** `5m, 15m, 1h, 4h, 1d` (default `15m`).

---

## 5. Market Hours & Session Awareness

Forex is **24/5**, not 24/7 like crypto. This is a first-class architectural concern.

### Sessions (all times UTC)

| Session | Window | Notes |
|---|---|---|
| Asian (Tokyo) | 00:00 - 09:00 | Lowest volatility; JPY pairs most active |
| London | 08:00 - 17:00 | Highest standalone volume |
| New York | 13:00 - 22:00 | Overlaps London 13:00-17:00 -> peak liquidity |
| **London/NY overlap** | 13:00 - 17:00 | Flag this window; highest-liquidity 4 hours of the day |

### Weekend gap risk

- Market closes **Friday 17:00 ET** (typically 21:00 or 22:00 UTC depending on DST).
- Market reopens **Sunday 17:00 ET** (Sunday evening UTC).
- Positions open at Friday close face **gap risk** on Sunday open. The risk engine must:
  - Reject new entries within 30 minutes of Friday close.
  - Apply a gap-risk surcharge to VaR for positions held over the weekend.
  - Log a `weekend_gap_warning` on the dashboard.

### Economic event awareness

Maintain an in-memory economic calendar with these high-impact events (fetch from free Forex Factory RSS if available; otherwise hard-code a monthly NFP/FOMC schedule):

- **NFP** (Non-Farm Payrolls) — first Friday of each month, 13:30 UTC
- **CPI** (US Consumer Price Index) — monthly, mid-month, 13:30 UTC
- **FOMC** rate decision + press conference — 8 times/year, 18:00-19:00 UTC
- **ECB** rate decision — monthly
- **BoE** rate decision — monthly
- **BoJ** rate decision — 8 times/year

For 30 minutes before and 30 minutes after each high-impact event, the **circuit breaker halts new entries** (configurable).

---

## 6. Data Sources

Strictly no crypto exchanges. Priority order:

1. **OANDA v20 REST API** (primary, optional free practice account) — covers all 5 instruments, real-time, free with a practice account. Use the `instruments/{instrument}/candles` endpoint.
2. **Yahoo Finance** (free, keyless fallback) — public chart endpoint tickers: `GC=F` (gold futures proxy for XAU_USD), `EURUSD=X, GBPUSD=X, JPY=X, AUDUSD=X`. Delayed up to 15 min, but always available.
3. **Synthetic offline fallback** — deterministic synthetic OHLCV bars for tests and offline runs when live feeds are unreachable.

Strictly free/keyless data sources only; no paid or key-based data providers.

**Required:**
- A `data_source_priority` list in `config.json` (same pattern as FinSight), defaulting to `["oanda", "yahoo"]`.
- Graceful failover: if OANDA credentials are missing or OANDA 429s/times out, fall to Yahoo Finance; offline callers may fall back to synthetic bars.
- `feed_health.py` — feed health monitor that defaults to `DEGRADED` until fresh data arrives (fail-safe).

**Sentiment & news providers** (free/keyless RSS feeds, multi-provider with failover, same pattern as FinSight):
- Forex Factory weekly XML economic calendar (parsed by `EconomicCalendar`, high-impact events)
- FXStreet news RSS (`fxstreet_rss`, priority 1)
- Investing.com news RSS (`investing_rss`, priority 2)
- MarketWatch news RSS (`marketwatch_rss`, priority 3)

**Macro indicators** (fetch daily, cache in DB):
- **DXY** (US Dollar Index) — Yahoo: `DX-Y.NYB`
- **US 10Y Treasury yield** — Yahoo: `^TNX`
- **VIX** — Yahoo: `^VIX`
- **S&P 500** — Yahoo: `^GSPC` (risk-on/off proxy)
- **Gold-Silver ratio** — compute from XAUUSD and XAGUSD if XAGUSD available; else hard-code sensible default
- **Fed funds rate** — hard-code current rate; update quarterly

---

## 7. Council of 15 Agents

Same structure as FinSight-AI. Each agent returns `(direction, confidence)` where direction in `{BUY, SELL, NEUTRAL}` and confidence in `[0, 1]`. Agents have no network side effects during evaluation and can be disabled independently. A failing agent contributes a neutral vote and logs the traceback.

### Committees and weights

| Committee | Weight | Agents |
|---|---:|---|
| Technical | 1.0 | Momentum, MeanReversion, VolBreakout, Scalper, PatternRecog, Seasonality |
| ML | 0.9 | PairsTrading, DLAnalysis, DRL, AdaptiveGA |
| Execution | 0.8 | SmartRouter, MarketMaker, TWAP, VWAP |
| Sentiment | 0.6 | Sentiment |

### Agent specifications (adapt FinSight's logic to forex)

| Agent | Logic |
|---|---|
| MomentumAgent | RSI + MACD + RSI divergence override (unchanged from FinSight) |
| MeanReversionAgent | Bollinger Bands first, RSI fallback (unchanged) |
| VolBreakoutAgent | ATR-based breakout (unchanged; ATR adapts naturally to forex pip ranges) |
| ScalperAgent | 3-bar micro-trend (unchanged; works in 5m/15m session windows) |
| PatternRecogAgent | Bollinger + RSI confirmation (unchanged) |
| SeasonalityAgent | **Forex-specific seasonality**: end-of-month rebalancing flows, London/NY overlap bias, Friday-close position squaring, quarter-end USD demand. Use a `WEEKLY_SEASONAL_BIAS` table per instrument. |
| SmartRouterAgent | Volume ratio trigger (volume in forex is tick-volume from OANDA — handle accordingly) |
| MarketMakerAgent | Spread-based activation (forex spreads in pips, not bps) |
| TWAPAgent | Delegates to Momentum (unchanged) |
| VWAPAgent | Deviation from session VWAP — **must reset VWAP at session open** (forex VWAP is session-scoped, not cumulative like crypto) |
| PairsTradingAgent | Cointegration signals on the pair-map below (forex has rich pairs structure) |
| DLAnalysisAgent | RSI + MACD agreement boost (unchanged) |
| SentimentAgent | Forex news sentiment: free keyless FXStreet/Investing.com/MarketWatch RSS feeds (opt-in live fetch, `news_sentiment_enabled: false` default); threshold +/-0.3 |
| DRLAgent | Implemented deterministic tabular Q-learning policy over causal price/return states (not a deep neural network); emits directional edge with confidence. Disclose limitations in README / REMAINING_ISSUES. |
| AdaptiveGAAgent | Implemented deterministic genetic-algorithm optimizer over indicator-signal weights with tournament selection, crossover, and mutation; emits the fittest genome's signal. Disclose limitations in README / REMAINING_ISSUES. |

### Pairs trading map (forex-optimised)

```python
PAIR_MAP = {
    "XAU_USD": ["USD_JPY", "AUD_USD"],   # gold <-> safe haven + commodity currency
    "EUR_USD": ["GBP_USD"],              # cable mean-reversion
    "GBP_USD": ["EUR_USD"],              # symmetric
    "USD_JPY": ["XAU_USD"],              # safe haven cluster
    "AUD_USD": ["XAU_USD"],              # commodity cluster
}
```

### Agent auto-disable

Track `AgentPerformance` per agent (total signals, passed gate, rejected gate, win rate). After >=30 signals, if gate-pass rate < 0.68, auto-disable with timestamp. Configurable in `config.json`:
```json
"agent_auto_disable": { "enabled": true, "evaluation_interval_days": 7, "min_wr_threshold": 0.68 }
```

### Council output — `CouncilSignal`

Same dataclass as FinSight: symbol, direction, confidence, agreement_pct, committee_votes, passed_gate_count, total_agents, rejected_agents, timestamp, diversity (entropy, agreement_pct, herding, direction_counts).

---

## 8. Signal Integrity Gate (8 mandatory checks, fail-closed)

Identical structure to FinSight-AI. The gate is **fail-closed**: any exception rejects the signal rather than allowing it through.

| # | Check | Default threshold |
|---|---|---|
| 1 | Volume | signal volume >= 2.0x average tick volume |
| 2 | Volatility normalization | stop >= ATR% x 0.5 |
| 3 | MTF alignment | per-TF rules (5m needs 3/3 confirmations; 15m needs 2/2; 1h needs 2/2; 4h needs 1/1; 1d needs 0) |
| 4 | Regime consistency | per-agent regime permission map (unchanged from FinSight) |
| 5 | Freshness | <= 60s stale (<= 5s for 5m TF) |
| 6 | Confidence calibration | 0.65 trend / 0.75 sideways / 0.85 volatile / 0.80 unknown |
| 7 | Meta-labeler probability | >= 0.75 |
| 8 | Independent confirmation | >= 2 sources |

**Forex-specific additions to the gate** (add as sub-checks inside Regime Consistency):
- **Session check** — ScalperAgent only permitted during London/NY overlap (13:00-17:00 UTC).
- **News event blackout** — all agents blocked 30 min before/after high-impact events (configurable).
- **Friday close blackout** — no new entries 30 min before Friday 21:00 UTC.

### Multi-timeframe alignment rules (single source of truth)

```python
MTF_RULES = {
    "5m":  {"confirm_tfs": ["15m", "1h", "4h"], "min_agreement": 3},
    "15m": {"confirm_tfs": ["1h", "4h"],        "min_agreement": 2},
    "1h":  {"confirm_tfs": ["4h", "1d"],        "min_agreement": 2},
    "4h":  {"confirm_tfs": ["1d"],              "min_agreement": 1},
    "1d":  {"confirm_tfs": [],                  "min_agreement": 0},
}
```

### Regime permissions

```python
REGIME_PERMISSIONS = {
    "MeanReversionAgent":  ["SIDEWAYS"],
    "PairsTradingAgent":   ["SIDEWAYS"],
    "MomentumAgent":       ["TRENDING_UP", "TRENDING_DOWN"],
    "VolBreakoutAgent":    ["VOLATILE", "TRENDING_UP", "TRENDING_DOWN"],
    "ScalperAgent":        ["VOLATILE"],
    "SeasonalityAgent":    ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "SmartRouterAgent":    ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "MarketMakerAgent":    ["SIDEWAYS"],
    "TWAPAgent":           ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "VWAPAgent":           ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "DLAnalysisAgent":     ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "PatternRecogAgent":   ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "SentimentAgent":      ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "DRLAgent":            ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "AdaptiveGAAgent":     ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
}
```

---

## 9. Risk Manager

Mirror FinSight's `risk_manager.py` (PositionSizer, StopLossManager, MarketRiskCalculator, PortfolioRiskMonitor, RiskManager) with these forex adaptations:

### Position sizing

| Method | Adaptation |
|---|---|
| Kelly | Same formula `(bp - q)/b`, capped at 0.25, `kelly_fraction=0.5` |
| Fixed fractional | Risk amount / (entry_price x stop_distance_pct) |
| Volatility-adjusted | Same; daily_vol = annualized_vol / sqrt(252) |
| Risk parity | Same SLSQP optimization |

**Output size in units, not dollars.** Convert to lots at execution time:
- Standard lot = 100,000 units (EUR_USD, GBP_USD, AUD_USD)
- USD_JPY: 1 lot = 100,000 USD (quote currency is JPY)
- XAU_USD: 1 lot = 100 oz

### Pip-value aware stops

- Pip = 0.0001 for EUR_USD, GBP_USD, AUD_USD
- Pip = 0.01 for USD_JPY (JPY pairs)
- Pip = 0.1 for XAU_USD (gold is quoted to 2 decimals typically; pip = $0.10 per oz)
- Stop-loss defaults: 30 pips forex, 200 pips gold ($2.00) — configurable per instrument in `config.json`

### Risk limits (`RiskLimits` defaults)

```
max_position_size:        5%    of portfolio per instrument
max_total_exposure:       80%
max_correlated_exposure:  30%   (e.g., XAUUSD + USD/JPY + AUD/USD are correlated)
max_daily_loss:           2%
max_weekly_loss:          5%
max_drawdown:            15%
var_confidence:          95%
expected_shortfall_confidence: 95%
leverage_cap:             30:1  (retail forex ceiling; configurable)
```

### Circuit breakers (mirror FinSight, add forex-specific)

| Breaker | Trigger | Resume |
|---|---|---|
| Daily loss | 2% in a day | Next trading day |
| Consecutive losses | 5 in a row | After 4 hours |
| Trailing win rate | Below threshold | After 48 hours |
| ATR spike | 2-sigma volatility spike | After 2 hours |
| **News event blackout** | High-impact event imminent | 30 min after event |
| **Weekend gap risk** | Friday 20:30 UTC | Sunday 17:00 ET reopen |
| **Session open volatility** | First 5 min of London/NY open | 5 min after open |

### RiskCheck output

```python
@dataclass
class RiskCheck:
    approved: bool
    recommended_size: float       # in units
    recommended_lots: float       # in lots (units / lot_size)
    risk_score: float             # 0-1, 1 = highest
    violations: list[str]
    warnings: list[str]
    leverage_used: float          # ratio
    margin_required: float        # in account currency
```

Approved only if `len(violations) == 0 and risk_score < 0.7 and leverage_used <= leverage_cap`. Every rejected signal is logged to the monitoring database with a reason.

---

## 10. ML Stack

Mirror FinSight exactly.

### Architectures (`ml_trainer.py`)

| Arch | Default config |
|---|---|
| LSTM | seq_len=60, hidden=128, layers=2, dropout=0.2, lr=0.001, epochs=100, patience=10 |
| GRU | Same defaults |
| BiLSTM | Same defaults |
| Attention | Multi-head self-attention |

`ModelConfig`: batch=32, val_split=0.2, ensemble_size=5, horizons=[1,4,24], CI=0.95. CPU-only supported.

### Heterogeneous ensemble (`heterogeneous_ensemble.py`)

| Layer | Learner | Role |
|---|---|---|
| Base | LSTMBaseLearner (PyTorch) | Sequential patterns |
| Base | XGBoostBaseLearner | Tabular features (last + mean + std of window) |
| Base | TabNetBaseLearner | Sparse attention + feature selection |
| Meta | Ridge regression (alpha=1.0) | Stacks OOF predictions; uniform fallback if sklearn missing |

Train pipeline: walk-forward CV (30 rounds, anchored expanding) -> OOF predictions -> Ridge meta-learner -> refit base learners on full data -> compute conformal residuals.

### Leakage prevention (mandatory)

- Chronological splits only; never `train_test_split(shuffle=True)` on time series.
- Fit scalers on training fold only.
- Purge/embargo samples overlapping the prediction horizon.
- No features computed with future bars (no centered windows, no future returns, no revised data).
- Evaluate on data never used for early stopping or hyperparameter choice.

### Conformal prediction (`conformal_prediction.py`)

Distribution-free intervals at 95%.

### SHAP explainer (`shap_explainer.py`)

Per-prediction feature attributions; surface in dashboard Intelligence view.

### Adaptive retraining (`adaptive_retraining.py`)

Performance-decay monitoring triggers retraining; auto-disables underperforming agents.

---

## 11. Meta-labeler (FOREX-SPECIFIC feature set)

XGBoost classifier estimating signal success probability (win = TP hit before SL within 24 candles). Default `min_prob_success = 0.75`. Retrained weekly via walk-forward (30 rounds); disable agents if any window shows WR < 72% or std > 5%.

Walk-forward model: `XGBClassifier(n_estimators=100, max_depth=4, learning_rate=0.1, subsample=0.8)`.
Final model: `XGBClassifier(n_estimators=200, max_depth=5, learning_rate=0.08, subsample=0.8, colsample_bytree=0.8)`.

### Required feature names (replace FinSight's crypto features with these)

```python
FEATURE_NAMES = [
    # Macro / cross-asset
    "dxy_change_1d",              # US Dollar Index daily change
    "dxy_change_5d",
    "treasury_10y_yield",
    "treasury_10y_change_1d",
    "vix_level",
    "vix_change_1d",
    "sp500_change_1d",            # risk-on/off proxy
    "fed_funds_rate",
    "rate_differential",          # e.g., US-EU, US-JP, US-AU
    # Session / timing
    "session_current",            # categorical: asian/london/ny/overlap/closed
    "session_overlap",            # binary: London/NY overlap window
    "days_to_nfp",
    "days_to_fomc",
    "is_first_friday",            # NFP day
    "minutes_to_market_close",    # Friday close proximity
    # Correlations
    "correlation_to_dxy_20d",
    "correlation_to_gold_20d",    # for forex pairs; for XAUUSD itself, set to 1.0
    "correlation_to_sp500_20d",
    "gold_silver_ratio",
    # Microstructure
    "spread_bps",
    "volume_anomaly",             # vs 20-bar avg tick volume
    "atr_pct",                    # ATR / price
    "volatility_regime",          # from regime_detector
    # Misc
    "time_since_last_major_move",
    "hour_of_day",
    "day_of_week",
]
```

---

## 12. Regime Detection

Same HMM-based detector as FinSight (`regime_detector.py`):
- 4 hidden states, Gaussian emissions
- 2 features: log returns + 20-bar rolling volatility
- Map states to regimes by mean return (highest -> TRENDING_UP, lowest -> TRENDING_DOWN) and volatility (low -> SIDEWAYS, high -> VOLATILE); unmapped -> UNKNOWN
- Expose `detect_regime()` and `get_regime_probabilities()`

Regimes: `TRENDING_UP, TRENDING_DOWN, SIDEWAYS, VOLATILE, UNKNOWN`.

---

## 13. Per-Pair Strategy Boosts (config.json)

```json
"pair_strategy_boosts": {
    "XAU_USD": {
        "MomentumAgent": 1.4,
        "PairsTradingAgent": { "enabled": true, "pairs": ["USD_JPY", "AUD_USD"] }
    },
    "EUR_USD": {
        "MeanReversionAgent": 1.3,
        "SeasonalityAgent": 1.2,
        "PairsTradingAgent": { "enabled": true, "pair": "GBP_USD" }
    },
    "GBP_USD": {
        "VolBreakoutAgent": 1.3,
        "PairsTradingAgent": { "enabled": true, "pair": "EUR_USD" }
    },
    "USD_JPY": {
        "MomentumAgent": 1.2,
        "PairsTradingAgent": { "enabled": true, "pair": "XAU_USD" }
    },
    "AUD_USD": {
        "SeasonalityAgent": 1.4,
        "PairsTradingAgent": { "enabled": true, "pair": "XAU_USD" }
    }
}
```

---

## 14. File Structure (mirror FinSight-AI)

```
AuSight-AI/
+- main.py                       # CLI entry point -- modes: collect, analyze, monitor, trade, backtest, train
+- config.json                   # settings: universe, timeframes, risk, agents
+- council_v2.py                 # 15-agent council and hierarchical consensus
+- signal_integrity_gate.py      # mandatory gate every signal must pass
+- meta_labeler.py               # XGBoost meta-labeling of raw signals
+- ml_trainer.py                 # LSTM / GRU / BiLSTM / attention training
+- heterogeneous_ensemble.py     # stacked LSTM + XGBoost + TabNet ensemble
+- risk_manager.py               # VaR/CVaR limits and Kelly sizing (forex-aware)
+- order_executor.py             # paper-trading execution
+- backtester.py                 # strategy backtests
+- adaptive_retraining.py        # performance-decay monitoring and retraining
+- db_layer.py                   # TimescaleDB with SQLite fallback
+- data_collector.py             # OANDA practice + Yahoo FX (free/keyless)
+- feature_engineer.py           # 70+ indicators + macro features
+- regime_detector.py            # HMM-based market regime detection
+- conformal_prediction.py       # distribution-free confidence intervals
+- shap_explainer.py             # per-prediction feature attributions
+- circuit_breakers.py           # daily loss, consecutive losses, news events, weekend gap
+- correlation_manager.py        # cross-instrument correlation tracking
+- portfolio_optimizer.py        # risk parity / inverse-vol allocation
+- news_analyzer.py              # forex news sentiment
+- sentiment_providers.py        # FXStreet, Investing.com, MarketWatch RSS
+- macro_sentiment.py            # DXY, Treasury, VIX, S&P 500 macro features
+- economic_calendar.py          # NFP, CPI, FOMC, central bank event tracking
+- session_clock.py              # Asian/London/NY session awareness (NEW for forex)
+- alpha_filters.py              # post-gate alpha adjustments
+- hierarchical_consensus_manager.py
+- dynamic_committee_weights.py
+- ensemble_diversity_tracker.py
+- feed_health.py
+- slippage_model.py             # adaptive slippage for forex spreads
+- signal_preprocessor.py
+- signal_generator.py
+- pair_report_generator.py
+- probation_manager.py
+- performance_profiler.py
+- logging_config.py
+- migrate_to_postgres.py
+- migrate_to_timescaledb.py
+- requirements.txt
+- requirements-dev.txt
+- Dockerfile
+- docker-compose.yml
+- Makefile
+- pyproject.toml
+- mypy.ini
+- pytest.ini
+- .env.example
+- .github/workflows/ci.yml
+- monitoring_system/
|   +- monitoring_api.py         # Flask + Socket.IO
|   +- execution_engine.py       # PaperTradingEngine
|   +- static/                   # dashboard HTML/JS/CSS (no CDN)
|   +- templates/
+- ausight_ai/                   # agent package
|   +- __init__.py
|   +- core/
|   |   +- indicators.py
|   |   +- config.py
|   +- agents/
|       +- seasonality_agent.py
|       +- pairs_trading_agent.py
+- scripts/                      # dependency audit, import smoke, benchmarks
+- tests/                        # pytest suite, 600+ tests
+- docs/                         # banner and artwork
```

---

## 15. Configuration (`config.json`)

Mirror FinSight's structure exactly, with these changes:

```json
{
  "oanda_api_key": "",
  "oanda_account_id": "",
  "data_dir": "data",
  "logs_dir": "logs",
  "models_dir": "models",
  "output_dir": "output",
  "log_level": "INFO",
  "max_concurrent_requests": 5,
  "retry_attempts": 3,
  "database": {
    "backend": "timescaledb",
    "database_url": "",
    "db_path": "data/monitoring.db",
    "pool_min_size": 5,
    "pool_max_size": 20
  },
  "fx_universe": ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"],
  "timeframes": ["5m", "15m", "1h", "4h", "1d"],
  "default_timeframe": "15m",
  "mtf_alignment_required": true,
  "mtf_min_agreement": 2,
  "signal_timeframe": "5m",
  "min_confidence": 0.5,
  "data_source_priority": ["oanda", "yahoo"],
  "pip_definitions": {
    "XAU_USD": { "pip_size": 0.1,   "pip_value_usd_per_lot": 10.0,  "lot_size": 100 },
    "EUR_USD": { "pip_size": 0.0001,"pip_value_usd_per_lot": 10.0,  "lot_size": 100000 },
    "GBP_USD": { "pip_size": 0.0001,"pip_value_usd_per_lot": 10.0,  "lot_size": 100000 },
    "USD_JPY": { "pip_size": 0.01,  "pip_value_usd_per_lot": 9.09,  "lot_size": 100000 },
    "AUD_USD": { "pip_size": 0.0001,"pip_value_usd_per_lot": 10.0,  "lot_size": 100000 }
  },
  "sessions": {
    "asian_start_utc": "00:00", "asian_end_utc": "09:00",
    "london_start_utc": "08:00", "london_end_utc": "17:00",
    "ny_start_utc": "13:00", "ny_end_utc": "22:00",
    "overlap_start_utc": "13:00", "overlap_end_utc": "17:00",
    "friday_close_utc": "21:00",
    "sunday_open_utc": "22:00"
  },
  "economic_events": {
    "blackout_minutes_before": 30,
    "blackout_minutes_after": 30,
    "high_impact_sources": ["forex_factory"]
  },
  "risk_management": {
    "kelly_fraction": 0.5,
    "max_risk_per_trade_pct": 0.02,
    "stop_loss_pips": { "XAU_USD": 200, "EUR_USD": 30, "GBP_USD": 40, "USD_JPY": 30, "AUD_USD": 30 },
    "take_profit_pips": { "XAU_USD": 400, "EUR_USD": 60, "GBP_USD": 80, "USD_JPY": 60, "AUD_USD": 60 },
    "leverage_cap": 30
  },
  "circuit_breakers": {
    "consecutive_losses_halt": 5,
    "daily_loss_halt_pct": 0.03,
    "news_event_blackout_minutes": 30,
    "weekend_gap_protection": true
  },
  "agent_auto_disable": { "enabled": true, "evaluation_interval_days": 7, "min_wr_threshold": 0.68 },
  "pair_strategy_boosts": {
    "XAU_USD": { "MomentumAgent": 1.4, "PairsTradingAgent": { "enabled": true, "pairs": ["USD_JPY", "AUD_USD"] } },
    "EUR_USD": { "MeanReversionAgent": 1.3, "SeasonalityAgent": 1.2, "PairsTradingAgent": { "enabled": true, "pair": "GBP_USD" } },
    "GBP_USD": { "VolBreakoutAgent": 1.3, "PairsTradingAgent": { "enabled": true, "pair": "EUR_USD" } },
    "USD_JPY": { "MomentumAgent": 1.2, "PairsTradingAgent": { "enabled": true, "pair": "XAU_USD" } },
    "AUD_USD": { "SeasonalityAgent": 1.4, "PairsTradingAgent": { "enabled": true, "pair": "XAU_USD" } }
  },
  "sentiment_providers": {
    "fxstreet_rss":           { "enabled": true, "priority": 1, "timeout": 15 },
    "investing_rss":          { "enabled": true, "priority": 2, "timeout": 15 },
    "marketwatch_rss":        { "enabled": true, "priority": 3, "timeout": 15 }
  },
  "macro_indicators": {
    "dxy_ticker": "DX-Y.NYB",
    "treasury_10y_ticker": "^TNX",
    "vix_ticker": "^VIX",
    "sp500_ticker": "^GSPC",
    "refresh_interval_minutes": 60
  },
  "win_definition": {
    "max_holding_candles": 24,
    "expired_trades_count_as": "loss",
    "include_fees": true,
    "include_slippage": true,
    "include_partial_fills": true
  },
  "meta_labeler": { "walk_forward_rounds": 30 },
  "model_type": "lstm",
  "sequence_length": 60,
  "prediction_horizon": 24,
  "initial_capital": 100000.0,
  "max_position_size": 0.05,
  "max_drawdown": 0.15,
  "var_threshold": 0.05,
  "monitoring_interval": 30,
  "batch_size": 32,
  "cache_enabled": true,
  "use_calibrated_confidence": true,
  "base_bps": 1.0,
  "impact_factor_bps_per_percent": 5.0,
  "commission_bps": 0.2,
  "trail_activation_pct": 0.004,
  "trail_distance_pct": 0.007,
  "max_hold_minutes": 240
}
```

Environment variables that override config:
- `DATABASE_URL` — PostgreSQL/TimescaleDB connection string
- `DB_BACKEND` — `sqlite` or `timescaledb`
- `OANDA_API_KEY`, `OANDA_ACCOUNT_ID` — optional free practice credentials for the primary data feed
- `AUSIGHT_SECRET_KEY` — Flask session signing key (random per process if unset)
- `LOG_LEVEL` — logging verbosity of the `ausight_ai` package

No other API keys are used; fallback market data (Yahoo Finance), news (public RSS), and offline synthetic bars are free and keyless.

`.env` is git-ignored and never tracked. `.env.example` documents every variable.

---

## 16. CLI Modes (mirror FinSight)

| Mode | Command | Purpose |
|---|---|---|
| collect | `python main.py collect` | Fetch historical candles for the configured universe |
| analyze | `python main.py analyze` | Single-symbol analysis and signal generation |
| monitor | `python main.py monitor` | Real-time signal + paper-trade loop (default mode) |
| trade | `python main.py trade --test --dry-run` | Trade simulation (test/dry-run only) |
| backtest | `python main.py backtest` | Strategy backtests over historical data |
| train | `python main.py train --model-type lstm` | Train ML models (lstm, gru, bilstm, attention) |

Dashboard: `python monitoring_system/monitoring_api.py` -> http://localhost:5000/dashboard
Landing: http://localhost:5000/

Dashboard views: Live, Trading, Forensics, Backtest, Intelligence, Agents, Validation, Reports, Settings. Static HTML/JS/CSS served locally from `monitoring_system/static/` — **no CDN dependency**.

---

## 17. Persistence

`db_layer.DatabaseManager` selects backend at startup:
- **SQLite** (default) — WAL mode, 5s busy timeout, file at `data/monitoring.db`
- **TimescaleDB** — via asyncpg; time-series tables become hypertables
- Dashboard uses synchronous wrapper over same backend
- Provide `migrate_to_postgres.py` and `migrate_to_timescaledb.py` scripts

---

## 18. Backtester

Mirror FinSight's `backtester.py`.

**Built-in strategies:** SMAStrategy, RSIStrategy, MACDStrategy, CustomStrategy, AISignalStrategy (delegates to the AI signal stack).

**BacktestConfig defaults:**
- Commission: 0.02% (forex ECN typical)
- Spread: 0.5-2 pips per instrument (configurable in `pip_definitions`)
- Adaptive slippage: `base_bps=1, impact_factor=5 bps per 1% of portfolio`, capped at 25 bps

**Performance metrics (16):** total return, annualized return, win rate, profit factor, avg winning trade, avg losing trade, expectancy, max drawdown, Sharpe, Sortino, Calmar, recovery factor, avg holding period, trade frequency, fee impact, slippage impact.

**Bias checklist (mandatory documentation in BACKTESTING.md):**
- Signals generated on close, filled on next bar (no look-ahead)
- Features computed only from data available at decision time
- Chronological splits, not random
- Parameters chosen on in-sample, checked out-of-sample
- Fees and slippage enabled
- Universe is the one you would actually trade (no survivorship)
- Sample covers more than one market regime (include trending, sideways, volatile periods)

---

## 19. Testing & CI

Mirror FinSight's discipline:

- **600+ automated tests** (pytest)
- `make test` (full), `make test-fast` (unit+integration), `make test-smoke` (dashboard API + startup)
- Lint: `ruff check .`
- Compile check: `python -m compileall .`
- Type: mypy (progressive strict adoption)
- CI (`.github/workflows/ci.yml`) runs on every push and PR: lint, compile, tests against TimescaleDB service container, API smoke tests, dependency audit on Python 3.10 and 3.11, Docker build
- Smoke tests (`tests/test_*_smoke.py`) spawn CLI subprocesses and may touch network — exclude from default run; run separately via `make test-smoke`
- ML tests use `--timeout=180`
- Browser tests skip automatically if Chromium/Playwright unavailable
- Property-based tests for PnL and position accounting invariants (use Hypothesis)
- Integration tests that run the full council -> gate -> risk -> paper path with a mocked OANDA feed end to end

---

## 20. Documentation Deliverables (mandatory)

Every document must be complete, no placeholders:

| Document | What it covers |
|---|---|
| `README.md` | Project overview, badges, quick start, how it works, modes, dashboard, configuration, testing, contributing, license, **honest implementation status**, disclaimer |
| `ARCHITECTURE.md` | End-to-end data flow, layered view, council design, gate design, persistence, process model, non-goals |
| `INSTALLATION.md` | Setup, dependencies (including OANDA practice account), Docker, verification |
| `CONFIGURATION.md` | Every `config.json` section + environment variables |
| `DATABASE.md` | SQLite/TimescaleDB, migration, backups, retention |
| `BACKTESTING.md` | Strategies, cost model (pips!), metrics, bias checklist, walk-forward |
| `RISK_MANAGEMENT.md` | Sizing, VaR/CVaR, stops, circuit breakers, leverage, pip values per instrument |
| `MODEL_TRAINING.md` | Architectures, walk-forward, leakage prevention, ensemble, conformal |
| `API.md` | Dashboard REST + Socket.IO reference |
| `TROUBLESHOOTING.md` | Common failures and fixes |
| `ROADMAP.md` | Verified work vs current priorities vs planned work |
| `SECURITY.md` | Vulnerability reporting (private) |
| `CONTRIBUTING.md` | Setup + checks to run before a PR |
| `CODE_OF_CONDUCT.md` | Community standards |
| `CHANGELOG.md` / `RELEASE_NOTES.md` | Change history |
| `REMAINING_ISSUES.md` | Honest gap tracker (high/medium/low priority) |
| `FINSIGHT_PARITY.md` | **NEW**: explicit list of which FinSight modules were mirrored verbatim, which adapted, and which are new (`session_clock.py`, `economic_calendar.py`) |

---

## 21. Honest Implementation Status (mandatory in README)

Mirror FinSight's honesty pattern. The README's Contributing section must include a clearly-labelled **"Implementation status"** block kept in sync with this brief and the actual code (updated 2026-12-25):

> The **live** signal path uses the 15-agent `CouncilOrchestrator` across Technical, ML, Execution, and Sentiment committees, aggregated by `HierarchicalConsensusManager` and validated by the fail-closed 8-check `SignalIntegrityGate`. No separate 6-expert inline council exists in the repository. An optional read-only OANDA v20 practice pricing stream (`price_streamer.py`) is wired into `monitor`/`trade` as a tick cache, while OHLCV candles continue to use REST polling with failover; `python scripts/verify_oanda_practice.py` verifies live practice candles and a stream tick once credentials are supplied. `DRLAgent` is a deterministic tabular Q-learning policy and `AdaptiveGAAgent` is a deterministic genetic-algorithm optimizer over indicator-signal weights; causal baseline validation (`scripts/validate_agents.py`, results in `AGENT_VALIDATION.md`) shows no robust out-of-sample edge. `MLTrainer.predict_with_uncertainty()` provides Monte-Carlo-dropout uncertainty bands. The shipped `models/` artifacts were retrained on real Yahoo Finance `XAU_USD` 1h history (`models/README.md`), but remain uncalibrated research weights (walk-forward flagged unstable) with no demonstrated predictive edge. The economic calendar is refreshed from the free Forex Factory XML with fail-closed builtin fallback, news uses verified keyless RSS feeds (FXStreet/Investing.com/MarketWatch), FX conversion uses an optional freshness-checked keyless cache overlay (`scripts/refresh_fx_rates.py`), and plain-PostgreSQL/TimescaleDB persistence is verified by `scripts/verify_timescaledb.py` (plain PostgreSQL roundtrip live locally; TimescaleDB hypertables enforced in CI). Live OANDA practice connectivity remains unverified without operator credentials. Remaining caveats are tracked in `REMAINING_ISSUES.md` and are not claimed as complete.

Plus a disclaimer block:

> AuSight AI is a research and educational project. It does **not** place real orders: signals are executed by a paper-trading engine with simulated fills. Nothing in this repository is financial advice, and past simulated performance does not indicate future results. Forex and gold trading involves substantial leverage risk — simulated results do not reflect real-world slippage, order rejections, broker liquidation events, or margin calls.

---

## 22. Quality Bar (non-negotiable)

- **Fail-closed** on every gate, every check, every risk evaluation. Exceptions reject, never approve.
- **Walk-forward validation** for all ML models. Never shuffle time series.
- **Leakage prevention** checklist enforced in code review.
- **Audit trail** for every decision — accept reasons and reject reasons persisted to the database.
- **Typed dataclasses** throughout (`@dataclass`, `from __future__ import annotations`).
- **No CDN dependencies** in the dashboard — all static assets served locally from `monitoring_system/static/`.
- **Lazy ML imports** — `main.py` imports `ml_trainer` lazily so CLI startup stays fast.
- **No secrets in the repo.** `.env` is git-ignored, never tracked. `config.json` uses placeholder strings.
- **MIT licensed.** Include `LICENSE` file.
- **600+ tests.** CI green on lint, compile, tests (against TimescaleDB service container), API smoke, Docker build.
- **Pip-aware accounting.** Position sizing, PnL, and stops must use `pip_definitions` from `config.json` per instrument.
- **Leverage-aware risk.** RiskCheck must compute `leverage_used` and `margin_required` and reject if leverage exceeds cap.

---

## 23. Definition of Done

The project is complete when ALL of the following are true:

- [ ] Repository builds: `pip install -r requirements.txt -r requirements-dev.txt` succeeds on Python 3.10 and 3.11.
- [ ] `python main.py monitor` runs end-to-end against a practice OANDA account, generates signals, passes them through the gate, sizes them, paper-executes them, and persists to SQLite.
- [ ] Dashboard at `http://localhost:5000/dashboard` shows live signals, paper trades, forensics (rejection reasons), agent status, and backtest results.
- [ ] `python main.py backtest` produces a `PerformanceMetrics` report with all 16 metrics for each of the 5 instruments.
- [ ] `python main.py train --model-type lstm` trains and saves a model to `models/` with metadata.
- [ ] `make test` passes with 600+ tests green.
- [ ] `ruff check .` is clean.
- [ ] `docker compose up -d --build` brings up TimescaleDB + AuSight AI together.
- [ ] CI workflow is green on push and PR.
- [ ] All documentation files exist and contain no `TODO`, `XXX`, `TBD`, placeholder text, or unfilled `[]` markers.
- [ ] `REMAINING_ISSUES.md` honestly documents remaining gaps (live OANDA practice verification pending operator credentials, retrained-but-uncalibrated model weights with unstable walk-forward, DRL/GA validation showing no robust edge, TimescaleDB extension enforced by CI with plain-PostgreSQL fallback verified locally, optional keyless FX cache overlay with static fail-safe defaults) and the resolved items.
- [ ] README contains the disclaimer block and the synced implementation status block from Section 21.
- [ ] `FINSIGHT_PARITY.md` lists every FinSight module mirrored, adapted, or newly added.
- [ ] No real-money execution path exists anywhere in the codebase.

---

## 24. Demo Mode Testing Protocol (mandatory workflow)

AuSight AI is paper-trading only by design — there is no real-money execution path in the codebase. But "paper trading" can mean two different things, and the system supports the correct combination.

### Two layers of simulation

| Layer | What it is | Source |
|---|---|---|
| **Market data** | Live, real-time prices from OANDA practice account | OANDA v20 REST API with practice credentials |
| **Order execution** | Simulated fills inside AuSight AI's PaperTradingEngine | `monitoring_system/execution_engine.py` |

The system uses **real market data** (live prices, real spreads, real tick volume from OANDA practice) but executes trades **inside its own paper engine** (modeled commission + adaptive slippage). This is the right combination: you see what the market is actually doing, but every fill is simulated and accounted for in the dashboard.

**Do NOT add broker-side order placement.** That is a hard non-goal. Even if the user requests it later, refuse and point to this section.

### Setup for demo testing

1. Create a free **OANDA practice account** at oanda.com (5 minutes, no credit card, no funding).
2. Get your API key and account ID from the OANDA developer portal (practice account section).
3. Put credentials in `.env`:
   ```
   OANDA_API_KEY=your-practice-key-here
   OANDA_ACCOUNT_ID=001-001-12345678-001
   DATABASE_URL=
   ```
4. Confirm `config.json` `data_source_priority` has `oanda` first.
5. Run `python main.py monitor` — the system pulls live practice-account data and paper-trades against it.
6. Open `http://localhost:5000/dashboard` to watch signals, paper trades, and forensics in real time.

### Testing timeline (minimum before considering any real deployment)

| Phase | Duration | Goal |
|---|---|---|
| **1. Data collection** | 1 week | Verify all 5 instruments stream cleanly from OANDA. Check `feed_health` log for gaps. |
| **2. ML training** | 2-3 days | Train LSTM/GRU/BiLSTM/attention per instrument on at least 1 year of historical data. Verify walk-forward metrics are stable (std < 0.05). |
| **3. Backtesting** | 1 week | Run backtests across trending/sideways/volatile regimes. Calibrate `pair_strategy_boosts` and `stop_loss_pips` based on results. |
| **4. Forward paper testing** | **Minimum 3 months** | Run `python main.py monitor` continuously. Track live signal generation, gate pass rate, paper PnL, drawdown. |
| **5. Review and iterate** | Ongoing | Monthly review of forensics, agent performance, regime accuracy. Retrain via `adaptive_retraining.py`. |

**Total minimum before any real consideration: ~4 months.** Professional quants typically paper-trade a strategy for 6-12 months before allocating real capital. Rushing this is how accounts get blown up.

### Metrics to track during forward paper testing

The dashboard must surface these clearly. Track weekly and monthly:

| Metric | Healthy range | Red flag |
|---|---|---|
| Gate pass rate | 5-20% of generated signals | <2% (too strict) or >40% (too loose) |
| Paper win rate | 45-55% | <40% or >65% (suspicious — likely overfit) |
| Profit factor | 1.0-1.5 | <0.9 (losing) or >2.0 (overfit) |
| Max drawdown | <10% | >15% (risk limits breached) |
| Sharpe ratio | 0.5-1.5 | <0 (negative) |
| Trade frequency | 5-30 trades/instrument/week | <1 (too few) or >100 (overtrading) |
| Slippage impact | <20% of gross PnL | >40% (cost model wrong) |
| Weekend gap events | 0 positions held over weekend | Any open position at Friday close |
| News event blackout hits | All high-impact events blocked | Any signal generated during blackout |

### What success in paper mode looks like (and doesn't)

**Success in paper mode means:**
- The system runs unattended for weeks without crashing
- The dashboard accurately reflects what's happening
- The integrity gate rejects most signals (fail-closed design works)
- Paper PnL is within backtest expectations (no live/paper divergence)
- Audit trail explains every accept and reject
- You understand WHY each signal was generated or rejected
- Agent auto-disable triggers correctly on underperformers

**Success in paper mode does NOT mean:**
- The system is profitable (it might be, might not — both are normal outcomes)
- The same signals will work in real trading
- You should now trade real money

### The paper-to-real gap (read this twice)

Even if paper trading shows 6 months of profitability, real-money execution introduces:

| Factor | Paper mode | Real mode |
|---|---|---|
| Slippage | Modeled (adaptive, capped at 25 bps) | Often worse, especially during news/volatility |
| Spread | OANDA practice spread | Real broker spread widens during events |
| Order rejection | Never happens | Happens — requotes, margin checks, latency |
| Latency | Sub-second (local) | Variable, depends on broker + network |
| Position size impact | None (modeled) | Real orders move the market on large size |
| Weekend gap | Modeled | Real broker may gap wider on Sunday open |
| Margin calls | None | Real — can liquidate your account |
| Psychology | None | Real losses hurt — affects your decisions |
| Broker behavior | N/A | B-book brokers may trade against you, requote, delay fills |
| Regulatory | None | Real consumer protection / broker licensing applies |

**Realistic expectation: paper results overestimate real results by 20-40% on average.** A paper profit factor of 1.3 may be 1.0-1.1 in real trading. A paper Sharpe of 1.2 may be 0.7-0.9 in real trading. A paper max drawdown of 8% may be 12-15% in real trading.

### If (and only if) paper results are consistently positive

AuSight AI does not support real execution and never will (by design — it is a research platform, not a trading bot). To move to real trading, you would need to:

1. **Fork the repository** (do not modify the original — keep the research platform intact).
2. Add a broker execution adapter (OANDA live API, Interactive Brokers TWS, FXCM, etc.).
3. Add real authentication, rate limiting, position reconciliation.
4. Add margin and liquidation handling.
5. Run side-by-side paper + real for another 3 months minimum, comparing fills.
6. Accept all regulatory and financial responsibility for real losses.

**None of this is in scope for the AuSight AI build brief.** The brief's hard non-goal is real-money execution. If the building agent tries to add it, refuse and point back to this section.

---

## 25. Final Instructions to the Building Agent

1. **Read this entire brief twice.** Do not start coding until you understand the philosophy, the pipeline, and the quality bar.
2. **Scaffold first.** Create the directory structure, empty modules with docstrings, `requirements.txt`, `config.json`, `Dockerfile`, `docker-compose.yml`, `Makefile`, `pyproject.toml`, `pytest.ini`. Commit this skeleton.
3. **Build bottom-up:** `data_collector` -> `feature_engineer` -> `regime_detector` -> `meta_labeler` -> `council_v2` -> `signal_integrity_gate` -> `risk_manager` -> `order_executor` -> `db_layer` -> `monitoring_api`. Each module gets its own commit and its own tests.
4. **Wire the pipeline** in `main.py` only after every component has passing unit tests.
5. **Write the README and ARCHITECTURE.md last**, once the implementation is stable, so the docs match the code.
6. **Be honest in `REMAINING_ISSUES.md`.** State what is verified in the live path and what remains unverified (for example, live OANDA connectivity or calibrated model weights); do not overstate stubs or smoke artifacts as production-ready.
7. **Run `make test` before every commit.** CI must be green.
8. **If you find yourself wanting to add real-money execution, stop.** That is a hard non-goal.
9. **Forex != crypto.** Every place where FinSight had a crypto-specific concept (funding rate, liquidation heat, Binance, 24/7 trading, perpetuals), replace it with the forex equivalent from this brief (sessions, economic calendar, OANDA, 24/5 trading, pip values, leverage).

When you are done, the user should be able to:
```bash
git clone https://github.com/<user>/AuSight-AI.git
cd AuSight-AI
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env   # add OANDA practice account credentials
python main.py monitor
# open http://localhost:5000/dashboard
```

...and see a working 15-agent forex/gold research platform with a live dashboard, paper trading, forensics, backtests, and a complete test suite.

---

**End of build brief. Build AuSight AI.**
