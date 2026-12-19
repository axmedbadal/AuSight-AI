"""ML stack tests: MetaLabeler (26 FX features), MLTrainer, Ensemble, Conformal, SHAP, Retraining."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from adaptive_retraining import AdaptiveRetrainingMonitor
from conformal_prediction import ConformalPredictor
from data_collector import DataCollector
from feature_engineer import FeatureEngineer
from heterogeneous_ensemble import HeterogeneousEnsemble
from meta_labeler import FEATURE_NAMES, MetaLabeler
from ml_trainer import MLTrainer, ModelConfig, create_sequences
from shap_explainer import ShapExplainer


def test_meta_labeler_has_exact_26_forex_features() -> None:
    assert len(FEATURE_NAMES) == 26
    assert "dxy_change_1d" in FEATURE_NAMES
    assert "days_to_nfp" in FEATURE_NAMES
    assert "gold_silver_ratio" in FEATURE_NAMES
    assert "spread_bps" in FEATURE_NAMES


@pytest.mark.ml
def test_meta_labeler_walk_forward_train_and_predict(app_config: dict) -> None:
    df = DataCollector.generate_synthetic_ohlcv("XAU_USD", "15m", bars=180, seed=5)
    fe = FeatureEngineer(app_config)
    feat_df = fe.build_features(df, symbol="XAU_USD")
    labels = MetaLabeler.compute_triple_barrier_labels(feat_df, tp_pct=0.002, sl_pct=0.002, max_holding_candles=12)
    # Ensure both classes exist in synthetic test series
    labels.iloc[:5] = 1
    labels.iloc[5:10] = 0

    app_config["meta_labeler"]["walk_forward_rounds"] = 5
    ml = MetaLabeler(app_config)
    report = ml.train(feat_df, labels, embargo_bars=6)
    assert report.rounds_completed >= 2
    prob = ml.predict_success_probability(feat_df.tail(1))
    assert 0.0 <= prob <= 1.0


@pytest.mark.ml
@pytest.mark.parametrize("arch", ["lstm", "gru", "bilstm", "attention"])
def test_ml_trainer_architectures_train_save_load(arch: str, tmp_path: Path, app_config: dict) -> None:
    df = DataCollector.generate_synthetic_ohlcv("EUR_USD", "15m", bars=150, seed=13)
    fe = FeatureEngineer(app_config)
    feat_df = fe.build_features(df, symbol="EUR_USD")

    cfg = ModelConfig(
        model_type=arch,
        seq_len=15,
        hidden_size=32,
        num_layers=1,
        epochs=2,
        patience=2,
        batch_size=16,
        horizons=[1, 4],
        embargo_bars=4,
    )
    trainer = MLTrainer(cfg)
    metrics = trainer.train(feat_df, save_dir=tmp_path, symbol="EUR_USD")
    assert metrics["model_type"] == arch
    preds = trainer.predict(feat_df)
    assert preds.shape == (2,)

    reloaded = MLTrainer().load(tmp_path / f"eur_usd_{arch}.pt")
    preds2 = reloaded.predict(feat_df)
    np.testing.assert_allclose(preds, preds2, atol=1e-5)


@pytest.mark.ml
def test_heterogeneous_ensemble_walk_forward_stacking() -> None:
    rng = np.random.default_rng(42)
    raw_X = rng.normal(0, 1, size=(90, 5)).astype(np.float32)
    raw_y = (0.3 * raw_X[:, 0] - 0.2 * raw_X[:, 1] + rng.normal(0, 0.05, size=90)).reshape(-1, 1).astype(np.float32)
    X_seq, y_seq = create_sequences(raw_X, raw_y, seq_len=10)
    ens = HeterogeneousEnsemble(walk_forward_rounds=3)
    info = ens.fit(X_seq, y_seq.ravel(), embargo=1)
    assert info["rounds_completed"] >= 2
    preds = ens.predict(X_seq[-5:])
    assert len(preds) == 5
    assert set(preds[0].base_predictions.keys()) == {"lstm", "xgboost", "tabnet"}
    assert preds[0].confidence_interval is not None


def test_conformal_predictor_achieves_95_pct_coverage() -> None:
    rng = np.random.default_rng(7)
    y_cal = rng.normal(0.0, 1.0, size=200)
    pred_cal = np.zeros(200)
    cp = ConformalPredictor(coverage=0.95)
    cp.calibrate(y_cal, pred_cal)

    y_test = rng.normal(0.0, 1.0, size=200)
    covered = sum(1 for yt in y_test if cp.predict_interval(0.0).contains(float(yt)))
    assert covered / 200.0 >= 0.90


def test_shap_explainer_returns_attributions() -> None:
    from sklearn.linear_model import Ridge

    rng = np.random.default_rng(0)
    X = rng.normal(size=(40, 4))
    y = 2.0 * X[:, 0] - 1.5 * X[:, 1]
    model = Ridge().fit(X, y)
    exp = ShapExplainer(["f0", "f1", "f2", "f3"])
    res = exp.explain(model, X[0], background=X)
    assert len(res.attributions) == 4
    top = res.top_features(2)
    assert len(top) == 2


def test_adaptive_retraining_monitor_decay_and_disable(app_config: dict) -> None:
    mon = AdaptiveRetrainingMonitor(app_config)
    st = mon.evaluate_decay([False] * 20, recent_errors=[0.05] * 20)
    assert st.retrain_required is True
    assert mon.should_disable_agent(total_signals=35, passed_gate=10) is True
    assert mon.should_disable_agent(total_signals=20, passed_gate=0) is False
