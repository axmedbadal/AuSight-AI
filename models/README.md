# Shipped Smoke-Trained Model Artifacts

These artifacts exist so the load, inference, and uncertainty code paths can be verified end-to-end in a fresh checkout. **They are synthetic smoke weights, not production-calibrated trading models.**

| File | What it is | How it was produced |
|---|---|---|
| `meta_labeler.json` | XGBoost binary meta-labeler (26-feature forex schema) estimating P(TP before SL) | `python main.py train --model-type meta --symbol XAU_USD --bars 600` |
| `xau_usd_lstm.pt` + `xau_usd_lstm_meta.json` | PyTorch LSTM sequence model (horizons `[1, 4, 24]`) with scaler stats and metadata | `python main.py train --model-type lstm --symbol XAU_USD --bars 320 --epochs 2` |

Important limitations:

- Training data came from `DataCollector.generate_synthetic_ohlcv` (synthetic GBM-style bars), **not** collected historical OANDA candles.
- The meta-labeler walk-forward report was flagged `unstable=True` on this synthetic sample; do not treat its probabilities as calibrated.
- The LSTM was trained for 2 epochs as a smoke check; its forecasts have no demonstrated predictive edge.
- Before any live paper-trading session, retrain both models on real historical data (`python main.py collect`, then `python main.py train ...`) and re-validate walk-forward metrics, calibration, and gate behavior.
- Paper trading only: these files are inference weights only and contain no broker/live-execution code or credentials.
