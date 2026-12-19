"""Distribution-free split conformal prediction intervals (default 95% coverage)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ConformalInterval:
    """Conformal prediction interval around a point forecast."""

    point: float
    lower: float
    upper: float
    alpha: float
    quantile_radius: float

    @property
    def width(self) -> float:
        return self.upper - self.lower

    def contains(self, value: float) -> bool:
        return self.lower <= value <= self.upper


class ConformalPredictor:
    """Computes distribution-free prediction intervals via finite-sample conformal quantiles."""

    def __init__(self, coverage: float = 0.95) -> None:
        if not 0.0 < coverage < 1.0:
            raise ValueError(f"coverage must be in (0, 1), got {coverage}")
        self.coverage = coverage
        self.alpha = 1.0 - coverage
        self._residuals: np.ndarray = np.array([], dtype=float)
        self._quantile: float = 0.0

    def calibrate(self, y_true: np.ndarray, y_pred: np.ndarray) -> float:
        """Calibrate nonconformity scores ``|y_true - y_pred|`` on a held-out calibration set."""
        yt = np.asarray(y_true, dtype=float).ravel()
        yp = np.asarray(y_pred, dtype=float).ravel()
        if len(yt) != len(yp) or len(yt) == 0:
            raise ValueError("Calibration targets and predictions must be non-empty and equal length")

        residuals = np.abs(yt - yp)
        self._residuals = np.sort(residuals)
        n = len(residuals)
        # Finite-sample conformal quantile: ceil((n + 1) * (1 - alpha)) / n
        level = min(1.0, float(np.ceil((n + 1) * (1.0 - self.alpha))) / n)
        self._quantile = float(np.quantile(self._residuals, level, method="higher"))
        return self._quantile

    def predict_interval(self, point_estimate: float) -> ConformalInterval:
        """Wrap a scalar point prediction in a calibrated conformal interval."""
        radius = self._quantile
        return ConformalInterval(
            point=float(point_estimate),
            lower=float(point_estimate - radius),
            upper=float(point_estimate + radius),
            alpha=self.alpha,
            quantile_radius=radius,
        )

    def predict_intervals(self, point_estimates: np.ndarray) -> list[ConformalInterval]:
        """Wrap an array of predictions in calibrated conformal intervals."""
        return [self.predict_interval(float(p)) for p in np.asarray(point_estimates, dtype=float).ravel()]
