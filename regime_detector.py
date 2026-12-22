"""HMM-based market regime detector (TRENDING_UP, TRENDING_DOWN, SIDEWAYS, VOLATILE, UNKNOWN)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum

import numpy as np
import pandas as pd
from hmmlearn.hmm import GaussianHMM

logger = logging.getLogger(__name__)


class MarketRegime(str, Enum):
    """Canonical market regimes."""

    TRENDING_UP = "TRENDING_UP"
    TRENDING_DOWN = "TRENDING_DOWN"
    SIDEWAYS = "SIDEWAYS"
    VOLATILE = "VOLATILE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class RegimeResult:
    """Output of regime detection."""

    regime: MarketRegime
    probabilities: dict[str, float]
    confidence: float


class RegimeDetector:
    """4-state Gaussian HMM regime detector using log returns and 20-bar rolling volatility."""

    def __init__(self, n_states: int = 4, random_state: int = 42, vol_window: int = 20) -> None:
        self.n_states = n_states
        self.random_state = random_state
        self.vol_window = vol_window
        self._model: GaussianHMM | None = None
        self._state_map: dict[int, MarketRegime] = {}
        self._fit_key: tuple[int, str, float] | None = None

    @staticmethod
    def _data_key(df: pd.DataFrame) -> tuple[int, str, float]:
        """Identify the series a fitted HMM belongs to (length, last-bar date, last close)."""
        stamp = ""
        last_close = 0.0
        try:
            stamp = pd.to_datetime(df["timestamp"].iloc[-1], utc=True).strftime("%Y-%m-%d")
        except Exception:
            pass
        try:
            last_close = round(float(df["close"].iloc[-1]), 6)
        except Exception:
            pass
        return (len(df), stamp, last_close)

    def _prepare_observations(self, df: pd.DataFrame) -> np.ndarray:
        close = pd.to_numeric(df["close"], errors="coerce").dropna()
        log_ret = np.log(close / close.shift(1)).fillna(0.0)
        roll_vol = log_ret.rolling(self.vol_window, min_periods=2).std(ddof=0).fillna(log_ret.std() or 1e-4)
        obs = np.column_stack([log_ret.to_numpy(dtype=float), roll_vol.to_numpy(dtype=float)])
        return np.nan_to_num(obs, nan=0.0, posinf=0.0, neginf=0.0)

    def fit(self, df: pd.DataFrame) -> RegimeDetector:
        """Fit 4-state Gaussian HMM on historical close prices and map hidden states."""
        if df is None or len(df) < max(30, self.vol_window + 5):
            self._model = None
            self._state_map = {}
            self._fit_key = None
            return self

        obs = self._prepare_observations(df)
        # Add tiny jitter to avoid singular covariance on flat synthetic series
        rng = np.random.default_rng(self.random_state)
        obs_fit = obs + rng.normal(0.0, 1e-7, size=obs.shape)

        model = GaussianHMM(
            n_components=self.n_states,
            covariance_type="diag",
            n_iter=100,
            random_state=self.random_state,
        )
        try:
            model.fit(obs_fit)
        except Exception as exc:
            logger.warning("HMM fit failed; falling back to heuristic regime detection: %s", exc)
            self._model = None
            self._state_map = {}
            self._fit_key = None
            return self

        means = model.means_[:, 0]
        vols = model.means_[:, 1]
        remaining = set(range(self.n_states))
        state_map: dict[int, MarketRegime] = {}

        # Highest mean return -> TRENDING_UP
        up_state = max(remaining, key=lambda s: float(means[s]))
        state_map[up_state] = MarketRegime.TRENDING_UP
        remaining.remove(up_state)

        # Lowest mean return -> TRENDING_DOWN
        down_state = min(remaining, key=lambda s: float(means[s]))
        state_map[down_state] = MarketRegime.TRENDING_DOWN
        remaining.remove(down_state)

        # Remaining two states by volatility: lowest -> SIDEWAYS, highest -> VOLATILE
        if len(remaining) >= 2:
            side_state = min(remaining, key=lambda s: float(vols[s]))
            state_map[side_state] = MarketRegime.SIDEWAYS
            remaining.remove(side_state)
            vol_state = max(remaining, key=lambda s: float(vols[s]))
            state_map[vol_state] = MarketRegime.VOLATILE
            remaining.remove(vol_state)

        for rem in remaining:
            state_map[rem] = MarketRegime.UNKNOWN

        self._model = model
        self._state_map = state_map
        self._fit_key = self._data_key(df)
        return self

    def _heuristic_regime(self, df: pd.DataFrame) -> RegimeResult:
        if df is None or len(df) < 10:
            probs = {r.value: (1.0 if r == MarketRegime.UNKNOWN else 0.0) for r in MarketRegime}
            return RegimeResult(MarketRegime.UNKNOWN, probs, 0.0)

        obs = self._prepare_observations(df)
        recent_ret = float(np.mean(obs[-10:, 0]))
        recent_vol = float(np.mean(obs[-10:, 1]))
        hist_vol = float(np.median(obs[:, 1])) if len(obs) > 0 else recent_vol
        hist_vol = max(hist_vol, 1e-6)

        if recent_vol > 1.8 * hist_vol:
            regime = MarketRegime.VOLATILE
        elif recent_ret > 0.35 * hist_vol:
            regime = MarketRegime.TRENDING_UP
        elif recent_ret < -0.35 * hist_vol:
            regime = MarketRegime.TRENDING_DOWN
        else:
            regime = MarketRegime.SIDEWAYS

        probs = {r.value: (0.7 if r == regime else 0.075) for r in MarketRegime}
        return RegimeResult(regime=regime, probabilities=probs, confidence=0.7)

    def get_regime_probabilities(self, df: pd.DataFrame) -> dict[str, float]:
        """Return probability distribution over the 5 canonical ``MarketRegime`` values."""
        if df is None or len(df) < 10:
            return {r.value: (1.0 if r == MarketRegime.UNKNOWN else 0.0) for r in MarketRegime}

        if self._model is None or self._fit_key != self._data_key(df):
            self.fit(df)
        if self._model is None:
            return self._heuristic_regime(df).probabilities

        try:
            obs = self._prepare_observations(df)
            posteriors = self._model.predict_proba(obs)[-1]
            probs: dict[str, float] = {r.value: 0.0 for r in MarketRegime}
            for idx, p in enumerate(posteriors):
                mapped = self._state_map.get(idx, MarketRegime.UNKNOWN)
                probs[mapped.value] += float(p)
            total = sum(probs.values())
            if total > 0:
                probs = {k: v / total for k, v in probs.items()}
            return probs
        except Exception as exc:
            logger.warning("HMM posterior inference failed: %s", exc)
            return self._heuristic_regime(df).probabilities

    def detect_regime(self, df: pd.DataFrame) -> MarketRegime:
        """Detect the dominant market regime for the latest bar."""
        probs = self.get_regime_probabilities(df)
        best = max(probs.items(), key=lambda kv: kv[1])[0]
        return MarketRegime(best)

    def analyze(self, df: pd.DataFrame) -> RegimeResult:
        """Return full ``RegimeResult`` with regime, probabilities, and confidence."""
        probs = self.get_regime_probabilities(df)
        best_name, best_prob = max(probs.items(), key=lambda kv: kv[1])
        return RegimeResult(
            regime=MarketRegime(best_name),
            probabilities=probs,
            confidence=float(best_prob),
        )

    @staticmethod
    def regime_to_numeric(regime: MarketRegime | str) -> int:
        """Encode regime as integer feature for ML models."""
        mapping: dict[str, int] = {
            MarketRegime.TRENDING_UP.value: 1,
            MarketRegime.TRENDING_DOWN.value: -1,
            MarketRegime.SIDEWAYS.value: 0,
            MarketRegime.VOLATILE.value: 2,
            MarketRegime.UNKNOWN.value: -2,
        }
        val = regime.value if isinstance(regime, MarketRegime) else str(regime)
        return mapping.get(val, -2)
