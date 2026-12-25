# AuSight AI Architecture

## 1. End-to-End Pipeline

```
OANDA v20 REST (practice, optional) + Yahoo Finance FX (free, keyless) + synthetic offline fallback
        |
        v
data_collector.py  --->  feed_health.py (DEGRADED default, fail-safe)
        |
        +--> sentiment_providers.py --> news_analyzer.py (FXStreet/Investing/MarketWatch RSS)
        +--> macro_sentiment.py (DXY, US10Y, VIX, S&P 500, Gold-Silver ratio)
        +--> session_clock.py (24/5 UTC sessions) & economic_calendar.py (Forex Factory weekly XML + NFP/CPI/FOMC)
        |
        v
feature_engineer.py (OHLCV validation -> 70+ causal indicators + macro/session features)
        |
        v
regime_detector.py (4-state Gaussian HMM: TRENDING_UP/DOWN, SIDEWAYS, VOLATILE, UNKNOWN)
        |
        v
council_v2.CouncilOrchestrator (15 agents, 4 committees -> hierarchical consensus)
        |
        v
signal_integrity_gate.SignalIntegrityGate (8 mandatory checks + FX blackouts; fail-closed)
        |   +-- rejected -> forensics_events & signals tables
        v
alpha_filters.py -> risk_manager.RiskManager (units/lots, Kelly, VaR/CVaR, 30:1 cap, breakers)
        |
        v
order_executor.py -> monitoring_system/execution_engine.PaperTradingEngine (simulated fills)
        |
        v
db_layer.py (SQLite WAL default / TimescaleDB optional)
        |
        +--> monitoring_system/monitoring_api.py (Flask + Socket.IO, zero-CDN UI)
        +--> report_writer.py / pair_report_generator.py
```

---

## 2. Layered Design

| Layer | Modules | Responsibility |
|---|---|---|
| **Ingestion & Health** | `data_collector.py`, `feed_health.py`, `sentiment_providers.py`, `news_analyzer.py`, `macro_sentiment.py` | Provider priority failover, spread capture, RSS news scoring, macro yield/dollar proxies |
| **FX Market Structure** | `session_clock.py`, `economic_calendar.py`, `ausight_ai/core/config.py` | 24/5 session tracking, weekend close detection, NFP/CPI/FOMC/central-bank blackouts, pip definitions |
| **Features & ML** | `feature_engineer.py`, `regime_detector.py`, `meta_labeler.py`, `ml_trainer.py`, `heterogeneous_ensemble.py`, `conformal_prediction.py`, `shap_explainer.py`, `adaptive_retraining.py` | Strictly causal indicators, HMM regime inference, XGBoost meta-labeling, PyTorch/TabNet/Ridge stacking, 95% conformal bounds, SHAP attributions |
| **Decision Council** | `council_v2.py`, `ausight_ai/agents/*`, `hierarchical_consensus_manager.py`, `dynamic_committee_weights.py`, `ensemble_diversity_tracker.py` | 15 isolated agents, committee weighting (Technical 1.0, ML 0.9, Execution 0.8, Sentiment 0.6), entropy/herding tracking, auto-disable |
| **Validation & Alpha** | `signal_integrity_gate.py`, `alpha_filters.py`, `signal_preprocessor.py`, `signal_generator.py`, `probation_manager.py` | Fail-closed 8-check gate, MTF rules, regime permissions, liquidity & herding adjustments |
| **Risk & Paper Execution** | `risk_manager.py`, `circuit_breakers.py`, `correlation_manager.py`, `portfolio_optimizer.py`, `slippage_model.py`, `order_executor.py`, `monitoring_system/execution_engine.py` | Pip-aware SL/TP, fractional Kelly, cluster caps, weekend VaR surcharge, simulated ECN fills |
| **Persistence & UI** | `db_layer.py`, `monitoring_system/monitoring_api.py`, `monitoring_system/static/*`, `monitoring_system/templates/*`, `backtester.py`, `main.py` | SQLite WAL / TimescaleDB hypertables, 9-view dashboard, 16-metric backtester, CLI |

---

## 3. Council & Integrity Gate Design

- **Isolation:** Agents perform zero network I/O inside `evaluate()`. Any raised exception yields `(NEUTRAL, 0.0)` and records the traceback.
- **Auto-Disable:** After `>= 30` signals, any agent whose gate-pass rate falls below `0.68` is automatically disabled with a UTC timestamp.
- **Fail-Closed Gate:** `SignalIntegrityGate.evaluate()` wraps all 8 checks in a fail-closed boundary: missing frames, NaN inputs, stale bars (`> 5s` on 5m or `> 60s` on higher TFs), news blackouts, Friday close proximity (`<= 30m` before 21:00 UTC), or unexpected exceptions always return `passed=False`.

---

## 4. Process Model & Non-Goals

- **Process Model:** Single-host CLI (`main.py`) and local Flask + Socket.IO web server (`monitoring_system/monitoring_api.py`) sharing SQLite WAL or TimescaleDB. Heavy ML libraries (`torch`, `ml_trainer`) are imported lazily only in training mode.
- **Hard Non-Goals:**
  - Real-money order placement or live broker execution keys.
  - Multi-host distributed execution clusters.
  - Guaranteed profitability or hosted multi-tenant SaaS.
