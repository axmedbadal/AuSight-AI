# Release Notes — AuSight AI v1.0.0

**Release Date:** 2026-12-17  
**Mode:** Research & Paper Trading Only

## Highlights

- **Forex & Gold Native Microstructure:** Built specifically for 24/5 FX sessions, pip-value stops/PnL, London/NY overlap liquidity windows, Friday weekend-gap risk, and macro event blackouts.
- **15-Agent Council + Fail-Closed Integrity Gate:** Separates specialized opinion generation from strict 8-check validation and auditable rejection forensics.
- **Full ML & Uncertainty Pipeline:** Includes leakage-free chronological training for LSTM/GRU/BiLSTM/Attention, stacked LSTM+XGBoost+TabNet ensemble, XGBoost meta-labeling, 95% split conformal intervals, and SHAP attributions.
- **Zero-Key, Free-Only Data Stack:** Runs out of the box with no paid APIs or key-based data providers — free Yahoo Finance candles, public RSS news, local models, local SQLite, and a local zero-CDN dashboard, with optional free OANDA practice credentials and synthetic offline fallback.
- **Local Zero-CDN Dashboard:** 9 interactive views served locally via Flask + Socket.IO backed by SQLite WAL or TimescaleDB.

## Known Limitations

See [REMAINING_ISSUES.md](REMAINING_ISSUES.md) for explicit disclosure of remaining gaps: live OANDA practice connectivity requires operator credentials (`scripts/verify_oanda_practice.py` is ready to verify it), shipped `models/` artifacts were retrained on real Yahoo Finance history but remain uncalibrated research weights with no demonstrated edge (walk-forward flagged unstable), `DRLAgent`/`AdaptiveGAAgent` causal validation shows no robust out-of-sample edge ([AGENT_VALIDATION.md](AGENT_VALIDATION.md)), multi-currency FX rates use an optional freshness-checked keyless cache overlay with static fail-safe defaults, plain-PostgreSQL roundtrip was verified live locally while true TimescaleDB hypertables are verified by CI, and third-party free feeds can rate-limit or change.
