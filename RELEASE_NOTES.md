# Release Notes — AuSight AI v1.0.0

**Release Date:** 2026-12-17  
**Mode:** Research & Paper Trading Only

## Highlights

- **Forex & Gold Native Microstructure:** Built specifically for 24/5 FX sessions, pip-value stops/PnL, London/NY overlap liquidity windows, Friday weekend-gap risk, and macro event blackouts.
- **15-Agent Council + Fail-Closed Integrity Gate:** Separates specialized opinion generation from strict 8-check validation and auditable rejection forensics.
- **Full ML & Uncertainty Pipeline:** Includes leakage-free chronological training for LSTM/GRU/BiLSTM/Attention, stacked LSTM+XGBoost+TabNet ensemble, XGBoost meta-labeling, 95% split conformal intervals, and SHAP attributions.
- **Local Zero-CDN Dashboard:** 9 interactive views served locally via Flask + Socket.IO backed by SQLite WAL or TimescaleDB.

## Known Limitations

See [REMAINING_ISSUES.md](REMAINING_ISSUES.md) for explicit disclosure of stubbed agents (`DRLAgent`, `AdaptiveGAAgent`), streaming status, and untrained uncertainty heads.
