# Model Artifacts (Retrained on Free Historical Data)

These artifacts exist so the load, inference, uncertainty, and gate code paths can be exercised end-to-end in a fresh checkout. **They are research weights trained on real Yahoo Finance history, but they are not production-calibrated trading models and have no demonstrated predictive edge.**

| File | What it is | How it was produced |
|---|---|---|
| `meta_labeler.json` + `meta_labeler_meta.json` | XGBoost binary meta-labeler (26-feature forex schema) estimating P(TP before SL) | `python scripts/retrain_models.py --model both --source yahoo --symbol XAU_USD --timeframe 1h --bars 1200 --epochs 8` |
| `xau_usd_lstm.pt` + `xau_usd_lstm_meta.json` | PyTorch LSTM sequence model (horizons `[1, 4, 24]`) with scaler stats, metadata, and provenance | same command |

## Training provenance (2026-12-24)

- **Data source:** Yahoo Finance public chart endpoint (keyless), `XAU_USD` mapped to `GC=F` gold-futures proxy, `1h` bars, 1,200 bars covering `2026-10-09T19:00:00Z` to `2026-12-24T18:00:00Z`. No synthetic bars were used.
- **Features:** `FeatureEngineer` causal 70+ feature pipeline; a live macro snapshot (DXY, US10Y, VIX, S&P 500, gold/silver ratio) was captured into the provenance metadata.
- **Meta-labeler labels:** triple-barrier labels with 24-bar max holding, TP/SL from `config.json` pip settings, and `ema_cross_5_20` sign as a causal direction proxy (positive rate `33.6%`).
- **Meta-labeler walk-forward (30 anchored expanding rounds with embargo):** mean accuracy `0.547`, std `0.214`, min `0.115`, `flagged_unstable=True` (below the 0.72 accuracy and 0.05 std thresholds). Treat its probabilities as uncalibrated research output, not a validated edge.
- **LSTM:** `seq_len=30`, `hidden_size=64`, 1 layer, 8 epochs, chronological 80/20 train/val split; best validation loss `5.82e-5`, final train loss `1.76e-4` on scaled multi-horizon returns. Low validation loss on a short sample does not imply tradable out-of-sample edge (see `AGENT_VALIDATION.md`).

## Limitations & regeneration

- Do not treat model outputs as calibrated probabilities or a trading edge; the fail-closed gate thresholds remain mandatory.
- Re-run `python scripts/retrain_models.py --model both --source yahoo --symbol XAU_USD --timeframe 1h --bars 1200 --epochs 8` (or `python main.py train --model-type meta --source yahoo --symbol XAU_USD --bars 1200`) to regenerate on current history. `scripts/retrain_models.py` fails closed on Yahoo fetch errors rather than silently substituting synthetic bars.
- Before any forward paper-trading session, re-validate walk-forward metrics, calibration, and gate behavior on data not used for fitting.
- Paper trading only: these files are inference weights only and contain no broker/live-execution code or credentials.
