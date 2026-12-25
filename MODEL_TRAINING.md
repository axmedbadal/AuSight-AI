# Model Training & ML Stack Guide

## 1. Sequence Architectures (`ml_trainer.py`)

Supported PyTorch architectures (`ModelConfig`):
- `lstm` (default): `seq_len=60, hidden=128, layers=2, dropout=0.2, lr=0.001, epochs=100, patience=10`
- `gru`: same defaults
- `bilstm`: bidirectional LSTM (`2 * hidden` features)
- `attention`: multi-head self-attention with residual LayerNorm

`ModelConfig` trains multi-horizon heads (`horizons=[1, 4, 24]`), `batch_size=32`, `val_split=0.2`, `ci=0.95` on CPU without GPU requirements.

```bash
python main.py train --symbol XAU_USD --model-type lstm --epochs 20
# Train on real keyless Yahoo Finance history instead of synthetic smoke bars:
python main.py train --symbol XAU_USD --model-type lstm --source yahoo --bars 1200 --epochs 8
```

### Uncertainty Estimates (`predict_with_uncertainty`)
After training or loading a model, call:

```python
out = trainer.predict_with_uncertainty(feature_df, n_samples=30, alpha=0.95, seed=42)
# keys: mean, std, lower, upper, confidence, n_samples, horizons, direction, mean_uncertainty
```

The method runs `n_samples` stochastic forward passes with dropout enabled while weights are frozen and gradients are disabled (Monte-Carlo dropout). Results are deterministic for a given seed, and `lower`/`upper` are two-sided `alpha` intervals (`mean +/- z * std`). This is an epistemic uncertainty estimate, not a calibrated financial risk model. `n_samples < 2` or invalid `alpha` raises `ValueError`; calling before training/loading raises `RuntimeError`.

---

## 2. Heterogeneous Stacked Ensemble (`heterogeneous_ensemble.py`)

| Layer | Learner | Role |
|---|---|---|
| Base | `LSTMBaseLearner` | Sequential price & indicator dynamics |
| Base | `XGBoostBaseLearner` | Tabular summary (`last`, `mean`, `std` of window) |
| Base | `TabNetBaseLearner` | Sparse attention feature selection (Ridge fallback on tiny batches) |
| Meta | `Ridge(alpha=1.0)` | Stacks out-of-fold predictions from anchored walk-forward CV |

---

## 3. Meta-Labeler (`meta_labeler.py`)

XGBoost classifier estimating `P(TP hit before SL within 24 candles)` across the 26 Forex-specific features (`FEATURE_NAMES`):
- Macro: `dxy_change_1d`, `dxy_change_5d`, `treasury_10y_yield`, `treasury_10y_change_1d`, `vix_level`, `vix_change_1d`, `sp500_change_1d`, `fed_funds_rate`, `rate_differential`
- Session/Calendar: `session_current`, `session_overlap`, `days_to_nfp`, `days_to_fomc`, `is_first_friday`, `minutes_to_market_close`
- Correlations: `correlation_to_dxy_20d`, `correlation_to_gold_20d`, `correlation_to_sp500_20d`, `gold_silver_ratio`
- Microstructure/Misc: `spread_bps`, `volume_anomaly`, `atr_pct`, `volatility_regime`, `time_since_last_major_move`, `hour_of_day`, `day_of_week`

Training / loading:
```bash
python main.py train --model-type meta --symbol XAU_USD --source yahoo --bars 1200
```
`MetaLabeler.save()` writes `<models_dir>/meta_labeler.json`; `MetaLabeler` auto-loads it at startup. `--source yahoo` fails closed if the public chart endpoint fails rather than silently training on synthetic bars; `--source synthetic` (default) is for offline smoke checks. If no model is present the gate's `meta_probability >= 0.75` check remains fail-closed.

### Shipped Artifacts (Real-Data Research Weights, Not Validated)
`models/` ships `meta_labeler.json`, `meta_labeler_meta.json`, `xau_usd_lstm.pt`, `xau_usd_lstm_meta.json`, and `models/README.md`. They were regenerated with `python scripts/retrain_models.py --model both --source yahoo --symbol XAU_USD --timeframe 1h --bars 1200 --epochs 8` on 1,200 real Yahoo Finance `GC=F` 1h bars (2026-10-09 to 2026-12-24). They are no longer synthetic smoke weights, but they are **not production-calibrated**: the meta-labeler walk-forward was flagged `unstable=True` (30 rounds, mean accuracy `0.547`, std `0.214`, min `0.115`), and the LSTM's low validation loss on a short sample does not demonstrate predictive edge. Provenance is embedded in the LSTM metadata JSON and recorded in `models/meta_labeler_meta.json` and `models/README.md`. Retrain and re-validate before any forward paper session.

### Reproducible Retraining & Agent Validation Scripts
- `scripts/retrain_models.py`: fetches Yahoo (or explicit synthetic) history, builds causal `FeatureEngineer` features with a live macro snapshot (falling back to recorded defaults if macro fetch fails), trains the XGBoost meta-labeler with walk-forward metrics sidecar and the PyTorch LSTM with embedded provenance.
- `scripts/validate_agents.py`: causal walk-forward validation of `DRLAgent` and `AdaptiveGAAgent` vs SMA/buy-and-hold/flat-cash baselines with turnover costs and `bars_per_year / stride` Sharpe annualization. Measured results are documented in `AGENT_VALIDATION.md` and show no robust edge.

---

## 4. Leakage Prevention Rules (Enforced)

1. Chronological splits only — never shuffle time series.
2. Fit `StandardScaler` strictly on the training fold before transforming validation/test data.
3. Apply `embargo_bars` between train and validation folds so multi-bar horizons cannot overlap.
4. Strictly causal indicators (backward-looking rolling/EWMA windows only).
5. Hold out final evaluation data from early-stopping and hyperparameter tuning.

---

## 5. Conformal Intervals & SHAP Explanations

- `conformal_prediction.py`: Finite-sample split conformal quantiles providing distribution-free `95%` intervals.
- `shap_explainer.py`: `TreeExplainer` for tree models with deterministic baseline-perturbation attribution fallback.
- `adaptive_retraining.py`: Flags retraining on win-rate decay, MAE drift, or elapsed schedule (`evaluation_interval_days = 7`). In `TradingOrchestrator` it enforces agent auto-disable thresholds and writes a `RETRAIN_REQUIRED` forensic alert when rolling closed-trade decay is detected.
- `probation_manager.py`: Enrolls supporting agents on their first closed trade, scales position size to 0.5x while on probation, and graduates them after 20 closed trades at >= 50% win rate. Probation fields are exposed in `/api/agents` and the dashboard Agents view.
