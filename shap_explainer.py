"""SHAP per-prediction feature attribution explainer for Intelligence dashboard."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FeatureAttribution:
    """Single feature contribution toward a prediction."""

    feature: str
    value: float
    shap_value: float


@dataclass(frozen=True)
class ExplanationResult:
    """Full explanation payload for a prediction."""

    base_value: float
    prediction: float
    attributions: list[FeatureAttribution]
    method: str

    def top_features(self, n: int = 5) -> list[FeatureAttribution]:
        return sorted(self.attributions, key=lambda a: abs(a.shap_value), reverse=True)[:n]


class ShapExplainer:
    """Computes per-prediction SHAP attributions with deterministic sensitivity fallback."""

    def __init__(self, feature_names: list[str]) -> None:
        self.feature_names = list(feature_names)

    def explain(self, model: Any, X_sample: np.ndarray, background: np.ndarray | None = None) -> ExplanationResult:
        """Compute SHAP values for a single 1D/2D feature vector."""
        vec = np.asarray(X_sample, dtype=float).reshape(1, -1)
        if vec.shape[1] != len(self.feature_names):
            raise ValueError(
                f"Feature count mismatch: got {vec.shape[1]}, expected {len(self.feature_names)}"
            )

        # Try native shap.TreeExplainer for tree models (e.g. XGBoost)
        try:
            import shap

            explainer = shap.TreeExplainer(model)
            sv = explainer.shap_values(vec)
            if isinstance(sv, list):
                sv = sv[-1]
            sv_arr = np.asarray(sv, dtype=float).reshape(-1)
            base_val = explainer.expected_value
            if isinstance(base_val, (list, np.ndarray)):
                base_val = float(np.asarray(base_val).ravel()[-1])
            else:
                base_val = float(base_val)
            pred = self._predict_scalar(model, vec)
            attrs = [
                FeatureAttribution(name, float(vec[0, i]), float(sv_arr[i]))
                for i, name in enumerate(self.feature_names)
            ]
            return ExplanationResult(base_value=base_val, prediction=pred, attributions=attrs, method="shap_tree")
        except Exception as exc:
            logger.debug("TreeExplainer unavailable for model (%s); using permutation attribution", exc)

        # Deterministic perturbation attribution fallback (always works for any callable/estimator)
        bg = (
            np.mean(background, axis=0)
            if background is not None and len(background) > 0
            else np.zeros(vec.shape[1], dtype=float)
        )
        base_pred = self._predict_scalar(model, bg.reshape(1, -1))
        full_pred = self._predict_scalar(model, vec)
        attrs = []
        raw_diffs: list[float] = []
        for i in range(vec.shape[1]):
            perturbed = bg.copy()
            perturbed[i] = vec[0, i]
            p_val = self._predict_scalar(model, perturbed.reshape(1, -1))
            raw_diffs.append(p_val - base_pred)

        diff_sum = sum(raw_diffs)
        target_delta = full_pred - base_pred
        scale = (target_delta / diff_sum) if abs(diff_sum) > 1e-12 else 1.0

        for i, name in enumerate(self.feature_names):
            attrs.append(FeatureAttribution(name, float(vec[0, i]), float(raw_diffs[i] * scale)))

        return ExplanationResult(
            base_value=base_pred,
            prediction=full_pred,
            attributions=attrs,
            method="baseline_perturbation",
        )

    @staticmethod
    def _predict_scalar(model: Any, X: np.ndarray) -> float:
        if hasattr(model, "predict_proba"):
            proba = model.predict_proba(X)[0]
            return float(proba[-1])
        if hasattr(model, "predict"):
            return float(np.asarray(model.predict(X)).ravel()[0])
        if callable(model):
            return float(np.asarray(model(X)).ravel()[0])
        return 0.0
