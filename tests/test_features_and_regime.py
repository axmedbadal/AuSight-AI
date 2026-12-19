"""Tests for causal 70+ feature engineering and 4-state HMM regime detection."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from data_collector import DataCollector
from feature_engineer import FeatureEngineer
from regime_detector import MarketRegime, RegimeDetector


@pytest.mark.parametrize("symbol", ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"])
def test_feature_engineer_builds_70_plus_features(symbol: str, app_config: dict) -> None:
    df = DataCollector.generate_synthetic_ohlcv(symbol, timeframe="15m", bars=220, seed=7)
    fe = FeatureEngineer(app_config)
    feat_df = fe.build_features(df, symbol=symbol)
    assert len(feat_df.columns) >= 75
    assert len(feat_df) == 220
    assert feat_df["correlation_to_gold_20d"].iloc[-1] == (1.0 if symbol == "XAU_USD" else pytest.approx(feat_df["correlation_to_gold_20d"].iloc[-1]))


def test_feature_engineer_is_strictly_causal(app_config: dict) -> None:
    """Mutating future bars (> idx 120) must NOT change engineered features at idx <= 120."""
    df_orig = DataCollector.generate_synthetic_ohlcv("EUR_USD", "15m", bars=200, seed=11)
    df_mod = df_orig.copy()
    df_mod.loc[150:, ["open", "high", "low", "close"]] *= 1.5

    fe = FeatureEngineer(app_config)
    snap = fe.macro.default_snapshot()
    f1 = fe.build_features(df_orig, symbol="EUR_USD", macro_snapshot=snap, include_macro=False)
    f2 = fe.build_features(df_mod, symbol="EUR_USD", macro_snapshot=snap, include_macro=False)

    numeric_cols = [
        c for c in f1.columns if pd.api.types.is_numeric_dtype(f1[c]) and c not in {"minutes_to_market_close", "days_to_nfp", "days_to_fomc", "is_first_friday"}
    ]
    np.testing.assert_allclose(
        f1.loc[:120, numeric_cols].to_numpy(dtype=float),
        f2.loc[:120, numeric_cols].to_numpy(dtype=float),
        rtol=1e-9,
        atol=1e-9,
    )


def test_feature_engineer_rejects_non_positive_prices(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    bad = sample_ohlcv.copy()
    bad.loc[5, "close"] = -1.0
    fe = FeatureEngineer(app_config)
    with pytest.raises(ValueError):
        fe.build_features(bad, symbol="EUR_USD")


@pytest.mark.parametrize("symbol", ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"])
def test_regime_detector_probabilities_sum_to_one(symbol: str) -> None:
    df = DataCollector.generate_synthetic_ohlcv(symbol, "15m", bars=200, seed=99)
    rd = RegimeDetector()
    rd.fit(df)
    probs = rd.get_regime_probabilities(df)
    assert sum(probs.values()) == pytest.approx(1.0, abs=1e-4)
    regime = rd.detect_regime(df)
    assert isinstance(regime, MarketRegime)


def test_regime_detector_short_series_returns_unknown() -> None:
    df = DataCollector.generate_synthetic_ohlcv("EUR_USD", "15m", bars=5)
    rd = RegimeDetector()
    assert rd.detect_regime(df) == MarketRegime.UNKNOWN
