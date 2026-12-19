# Remaining Issues & Honest Gap Tracker

In accordance with AuSight AI's transparency policy, known gaps and stubs are tracked explicitly below rather than hidden.

---

## High Priority

1. **6-Expert Inline vs. 15-Agent Council Live Path Alignment**
   - `CouncilOrchestrator` (15 agents across 4 committees) is implemented in `council_v2.py` and wired through `trading_orchestrator.py`. Any future lightweight live runner must keep `CouncilOrchestrator` as the single source of truth rather than drifting to a 6-expert inline path.
2. **WebSocket Real-Time Streamer Not Wired as Primary Runtime**
   - The runtime currently polls market data via REST (`DataCollector.collect_ohlcv`) and pushes dashboard updates over Socket.IO (`monitoring_system/monitoring_api.py`). An OANDA v20 HTTP streaming pricing consumer is not yet wired into the live loop.
3. **ML Uncertainty Heads & Meta-Labeler Pre-Trained Weights**
   - `MLTrainer`, `HeterogeneousEnsemble`, `ConformalPredictor`, and `MetaLabeler` are fully implemented and tested, but pre-trained model weights are not shipped in `models/` (since `models/*.pt` is git-ignored). Operators must run `python main.py train` and calibrate `MetaLabeler` on historical data before live paper sessions.

---

## Medium Priority

4. **`DRLAgent` Is an Explicit Stub**
   - `council_v2.DRLAgent` delegates to MACD at `0.5x` reduced confidence and logs a warning. No reinforcement learning policy network is loaded.
5. **`AdaptiveGAAgent` Is an Explicit Stub**
   - `council_v2.AdaptiveGAAgent` delegates to RSI/MACD with regime gating and logs a warning. No genetic algorithm optimizer is loaded.
6. **Forex Factory / RSS Feed Schema Drift Resilience**
   - `EconomicCalendar.refresh_from_forex_factory` and `SentimentProviderManager` gracefully fall back to deterministic monthly schedules and empty lists on network failure, but upstream XML tag changes require periodic verification.

---

## Low Priority

7. **Multi-Currency Account Base Conversion**
   - `pip_definitions` currently assumes USD-denominated paper account equity (`pip_value_usd_per_lot`). Supporting EUR/GBP/JPY account base currencies is planned.
8. **Browser End-to-End Playwright Suite**
   - Playwright browser tests automatically skip if Chromium is not installed in the test environment.
