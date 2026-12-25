"""Reproducibly retrain shipped ML artifacts on free keyless historical data.

Fetches real history from Yahoo Finance's public chart endpoint (or deterministic
synthetic bars for offline smoke checks), builds the causal feature frame, trains
the XGBoost meta-labeler and PyTorch LSTM, and records data provenance plus
walk-forward/validation metadata next to the artifacts.

Usage:
    python scripts/retrain_models.py --model both --source yahoo --symbol XAU_USD \
        --timeframe 1h --bars 1200 --epochs 8
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def fetch_training_data(
    config: dict[str, Any],
    symbol: str,
    timeframe: str,
    bars: int,
    source: str = "yahoo",
    session: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Return ``(ohlcv_df, provenance)`` with no silent synthetic fallback for Yahoo."""
    from data_collector import DataCollector

    src = source.lower()
    if src == "synthetic":
        df = DataCollector.generate_synthetic_ohlcv(symbol, timeframe=timeframe, bars=max(bars, 320))
        provenance = {
            "source": "synthetic",
            "generator": "DataCollector.generate_synthetic_ohlcv",
            "symbol": symbol,
            "timeframe": timeframe,
            "bars": int(len(df)),
            "start_utc": df["timestamp"].iloc[0].isoformat(),
            "end_utc": df["timestamp"].iloc[-1].isoformat(),
            "synthetic_warning": "Synthetic GBM-style bars; not real market history.",
        }
        return df, provenance
    if src == "yahoo":
        cfg = dict(config)
        cfg["data_source_priority"] = ["yahoo"]
        collector = DataCollector(cfg, session=session) if session is not None else DataCollector(cfg)
        res = collector.collect_ohlcv(symbol, timeframe=timeframe, count=bars)
        if res.source != "yahoo":
            raise RuntimeError(f"Expected yahoo source, got {res.source}")
        df = res.data
        provenance = {
            "source": "yahoo",
            "feed": "Yahoo Finance public chart endpoint (keyless)",
            "symbol": symbol,
            "timeframe": timeframe,
            "bars": int(len(df)),
            "start_utc": df["timestamp"].iloc[0].isoformat(),
            "end_utc": df["timestamp"].iloc[-1].isoformat(),
            "synthetic_warning": None,
        }
        return df, provenance
    raise ValueError(f"Unsupported training source: {source}")


def build_feature_frame(
    config: dict[str, Any],
    df: Any,
    symbol: str,
) -> tuple[Any, dict[str, Any]]:
    """Build causal features and return ``(feature_df, macro_snapshot_dict)``."""
    from feature_engineer import FeatureEngineer

    fe = FeatureEngineer(config)
    macro_source = "live"
    try:
        snap = fe.macro.get_snapshot(offline_fallback=False)
    except Exception as exc:  # noqa: BLE001 - live macro feed may be unavailable; record fallback
        snap = fe.macro.default_snapshot()
        macro_source = f"default_fallback ({type(exc).__name__}: {str(exc)[:160]})"
    feat = fe.build_features(df, symbol=symbol, macro_snapshot=snap, spread_bps=2.0)
    macro_info = {
        "source": macro_source,
        "dxy_change_1d": snap.dxy_change_1d,
        "dxy_change_5d": snap.dxy_change_5d,
        "treasury_10y_yield": snap.treasury_10y_yield,
        "treasury_10y_change_1d": snap.treasury_10y_change_1d,
        "vix_level": snap.vix_level,
        "vix_change_1d": snap.vix_change_1d,
        "sp500_change_1d": snap.sp500_change_1d,
        "fed_funds_rate": snap.fed_funds_rate,
        "gold_silver_ratio": snap.gold_silver_ratio,
        "fetched_at_utc": snap.fetched_at_utc.isoformat(),
    }
    return feat, macro_info


def train_meta_model(
    config: dict[str, Any],
    feat_df: Any,
    symbol: str,
    provenance: dict[str, Any],
    models_dir: Path,
) -> dict[str, Any]:
    """Train the XGBoost meta-labeler and write model + provenance sidecar."""
    from ausight_ai.core.config import get_pip_definition
    from meta_labeler import FEATURE_NAMES, MetaLabeler

    pip_def = get_pip_definition(symbol, config)
    rm = config.get("risk_management", {})
    sl_pips = float(rm.get("stop_loss_pips", {}).get(symbol, 30.0))
    tp_pips = float(rm.get("take_profit_pips", {}).get(symbol, 60.0))
    last_close = float(feat_df["close"].iloc[-1])
    max_hold = int(config.get("win_definition", {}).get("max_holding_candles", 24))
    directions = (
        feat_df["ema_cross_5_20"].map(lambda v: "SELL" if float(v) < 0.0 else "BUY")
        if "ema_cross_5_20" in feat_df.columns
        else None
    )
    labels = MetaLabeler.compute_triple_barrier_labels(
        feat_df,
        tp_pct=(tp_pips * pip_def.pip_size) / last_close if last_close > 0 else 0.004,
        sl_pct=(sl_pips * pip_def.pip_size) / last_close if last_close > 0 else 0.002,
        max_holding_candles=max_hold,
        directions=directions,
    )
    ml_cfg = dict(config)
    ml_cfg["models_dir"] = str(models_dir)
    ml = MetaLabeler(ml_cfg)
    report = ml.train(feat_df, labels)
    saved = ml.save(models_dir / "meta_labeler.json") if ml.model is not None else None
    positive_rate = float(labels.mean()) if len(labels) else 0.0
    meta_payload: dict[str, Any] = {
        "symbol": symbol,
        "model": "xgboost_meta_labeler",
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
        "provenance": provenance,
        "feature_schema": FEATURE_NAMES,
        "label_definition": {
            "tp_pct": (tp_pips * pip_def.pip_size) / last_close if last_close > 0 else 0.004,
            "sl_pct": (sl_pips * pip_def.pip_size) / last_close if last_close > 0 else 0.002,
            "max_holding_candles": max_hold,
            "direction_proxy": "ema_cross_5_20 sign (causal)",
            "positive_rate": positive_rate,
        },
        "walk_forward": {
            "scheme": "anchored expanding walk-forward with embargo",
            "rounds_completed": report.rounds_completed,
            "mean_win_rate": report.mean_win_rate,
            "std_win_rate": report.std_win_rate,
            "min_win_rate": report.min_win_rate,
            "flagged_unstable": report.flagged_unstable,
            "reasons": report.reasons,
        },
        "saved_path": str(saved) if saved else None,
    }
    sidecar = models_dir / "meta_labeler_meta.json"
    sidecar.write_text(json.dumps(meta_payload, indent=2), encoding="utf-8")
    return meta_payload


def train_sequence_model(
    config: dict[str, Any],
    feat_df: Any,
    symbol: str,
    provenance: dict[str, Any],
    models_dir: Path,
    epochs: int = 8,
) -> dict[str, Any]:
    """Train the PyTorch sequence model and embed provenance in metadata JSON."""
    from ml_trainer import MLTrainer, ModelConfig

    m_cfg = ModelConfig(
        model_type="lstm",
        seq_len=min(int(config.get("sequence_length", 60)), 30),
        epochs=max(1, int(epochs)),
        patience=5,
        hidden_size=64,
        num_layers=1,
    )
    trainer = MLTrainer(m_cfg)
    metrics = trainer.train(
        feat_df,
        save_dir=models_dir,
        symbol=symbol,
        provenance=provenance,
    )
    return {
        "symbol": symbol,
        "model": "pytorch_lstm",
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
        "provenance": provenance,
        "metrics": metrics,
        "weights_path": str(models_dir / f"{symbol.lower()}_lstm.pt"),
        "meta_path": str(models_dir / f"{symbol.lower()}_lstm_meta.json"),
    }


def run_retrain(
    config_path: str = "config.json",
    model: str = "both",
    source: str = "yahoo",
    symbol: str = "XAU_USD",
    timeframe: str = "1h",
    bars: int = 1200,
    epochs: int = 8,
    models_dir: str = "",
) -> dict[str, Any]:
    """End-to-end retrain entry point used by the CLI and tests."""
    from ausight_ai.core.config import load_config, normalize_symbol

    cfg = load_config(config_path)
    sym = normalize_symbol(symbol)
    target_dir = Path(models_dir or cfg.get("models_dir", "models"))
    target_dir.mkdir(parents=True, exist_ok=True)
    df, data_prov = fetch_training_data(cfg, sym, timeframe, bars, source=source)
    feat_df, macro_info = build_feature_frame(cfg, df, sym)
    provenance = {
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        **data_prov,
        "rows_with_features": int(len(feat_df)),
        "macro_snapshot": macro_info,
        "pipeline": "FeatureEngineer causal 70+ features; chronological split with embargo",
    }
    result: dict[str, Any] = {"provenance": provenance}
    if model in {"meta", "both"}:
        result["meta"] = train_meta_model(cfg, feat_df, sym, provenance, target_dir)
    if model in {"lstm", "both"}:
        result["lstm"] = train_sequence_model(cfg, feat_df, sym, provenance, target_dir, epochs=epochs)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Retrain AuSight AI models on free historical data")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--model", choices=["meta", "lstm", "both"], default="both")
    parser.add_argument("--source", choices=["yahoo", "synthetic"], default="yahoo")
    parser.add_argument("--symbol", default="XAU_USD")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--bars", type=int, default=1200)
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--models-dir", default="")
    args = parser.parse_args(argv)
    try:
        result = run_retrain(
            config_path=args.config,
            model=args.model,
            source=args.source,
            symbol=args.symbol,
            timeframe=args.timeframe,
            bars=args.bars,
            epochs=args.epochs,
            models_dir=args.models_dir,
        )
    except Exception as exc:  # noqa: BLE001 - CLI failure path
        print(f"[RETRAIN] failed: {type(exc).__name__}: {exc}")
        return 1
    prov = result["provenance"]
    print(
        f"[RETRAIN] source={prov['source']} symbol={prov['symbol']} timeframe={prov['timeframe']} "
        f"bars={prov['bars']} range={prov['start_utc']}..{prov['end_utc']}"
    )
    if "meta" in result:
        wf = result["meta"]["walk_forward"]
        print(
            f"[RETRAIN] meta-labeler rounds={wf['rounds_completed']} mean_wr={wf['mean_win_rate']:.3f} "
            f"std={wf['std_win_rate']:.3f} min={wf['min_win_rate']:.3f} unstable={wf['flagged_unstable']}"
        )
    if "lstm" in result:
        m = result["lstm"]["metrics"]
        print(
            f"[RETRAIN] lstm epochs={m['epochs_run']} best_val_loss={m['best_val_loss']:.6f} "
            f"seq_len={m['seq_len']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
