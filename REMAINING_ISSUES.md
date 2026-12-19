# Remaining Issues & Honest Gap Tracker

In accordance with AuSight AI's transparency policy, known gaps and stubs are tracked explicitly below rather than hidden.

---

## High Priority

1. **Live OANDA Practice Connectivity Not Yet Verified (DoD Item 2)**
   - The DoD audit environment has no real OANDA practice credentials and no `.env` was read. `python main.py monitor --cycles 1 --sleep-cap 1 --symbol XAU_USD` exited 0 and completed the full pipeline, but only after the OANDA practice endpoint returned HTTP 401/520 and the collector fell back to synthetic offline bars. The local/offline pipeline is verified; live practice-feed connectivity (fresh candles for all 5 instruments) remains unverified until the user supplies a practice account in Task 1.1. It will be re-verified then.
2. **README Implementation-Status Block vs. Actual Live Path**
   - The build brief mandates the Section 21 "Implementation status" block verbatim in `README.md`, which states that a 6-expert inline council is the live path and the 15-agent `CouncilOrchestrator` is not yet default. Code audit of `signal_generator.py`, `trading_orchestrator.py`, and `council_v2.py` shows `CouncilOrchestrator` (15 agents) is actually instantiated and used by the live pipeline, and no separate 6-expert inline council implementation exists in the repository. The README block was intentionally left verbatim so the mandate is not violated. Follow-up: either implement the 6-expert inline path or update the brief + README together; do not claim the 6-expert path is implemented in code.
3. **TimescaleDB Schema Initialization Is Manual**
   - `docker-compose.yml` starts TimescaleDB and sets `DB_BACKEND=timescaledb` with a `DATABASE_URL` for the app, and the stack comes up healthy. However, `create_app()`/`DatabaseManager.__init__()` do not call `init_timescaledb()`; schema creation is only invoked by `migrate_to_timescaledb.py`. Synchronous helpers therefore use the always-initialized local SQLite file even when `backend` reports `timescaledb`. Follow-up: wire an awaited `init_timescaledb()` startup/migration step or document a mandatory migration step before serving production TimescaleDB traffic.
4. **WebSocket Real-Time Streamer Not Wired as Primary Runtime**
   - The runtime currently polls market data via REST (`DataCollector.collect_ohlcv`) and pushes dashboard updates over Socket.IO (`monitoring_system/monitoring_api.py`). An OANDA v20 HTTP streaming pricing consumer is not yet wired into the live loop.
5. **ML Uncertainty Heads & Meta-Labeler Pre-Trained Weights**
   - `MLTrainer`, `HeterogeneousEnsemble`, `ConformalPredictor`, and `MetaLabeler` are fully implemented and tested, but pre-trained model weights are not shipped in `models/` (since `models/*.pt` is git-ignored). The audit's DoD-item-5 smoke training (`python main.py train --model-type lstm --bars 320 --epochs 2`) produced local `models/xau_usd_lstm.pt` and `models/xau_usd_lstm_meta.json`, which only proves the train/save path; production ML heads and meta-labeler calibration still must be trained on collected historical data before live paper sessions.

---

## Medium Priority

6. **`DRLAgent` Is an Explicit Stub**
   - `council_v2.DRLAgent` delegates to MACD at `0.5x` reduced confidence and logs a warning. No reinforcement learning policy network is loaded.
7. **`AdaptiveGAAgent` Is an Explicit Stub**
   - `council_v2.AdaptiveGAAgent` delegates to RSI/MACD with regime gating and logs a warning. No genetic algorithm optimizer is loaded.
8. **Forex Factory / RSS Feed Schema Drift Resilience**
   - `EconomicCalendar.refresh_from_forex_factory` and `SentimentProviderManager` gracefully fall back to deterministic monthly schedules and empty lists on network failure, but upstream XML tag changes require periodic verification.

---

## Low Priority

9. **Multi-Currency Account Base Conversion**
   - `pip_definitions` currently assumes USD-denominated paper account equity (`pip_value_usd_per_lot`). Supporting EUR/GBP/JPY account base currencies is planned.
10. **Browser End-to-End Playwright Suite**
    - Playwright browser tests automatically skip if Chromium is not installed in the test environment.
