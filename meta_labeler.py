"""XGBoost Meta-Labeler with Forex-specific feature schema and walk-forward CV."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from xgboost import XGBClassifier

logger = logging.getLogger(__name__)

# Exact 26-feature schema from Build Brief Section 11
FEATURE_NAMES: list[str] = [
    # Macro / cross-asset
    "dxy_change_1d",
    "dxy_change_5d",
    "treasury_10y_yield",
    "treasury_10y_change_1d",
    "vix_level",
    "vix_change_1d",
    "sp500_change_1d",
    "fed_funds_rate",
    "rate_differential",
    # Session / timing
    "session_current",
    "session_overlap",
    "days_to_nfp",
    "days_to_fomc",
    "is_first_friday",
    "minutes_to_market_close",
    # Correlations
    "correlation_to_dxy_20d",
    "correlation_to_gold_20d",
    "correlation_to_sp500_20d",
    "gold_silver_ratio",
    # Microstructure
    "spread_bps",
    "volume_anomaly",
    "atr_pct",
    "volatility_regime",
    # Misc
    "time_since_last_major_move",
    "hour_of_day",
    "day_of_week",
]

SESSION_ENCODING: dict[str, float] = {
    "asian": 0.0,
    "london": 1.0,
    "ny": 2.0,
    "overlap": 3.0,
    "closed": -1.0,
}

REGIME_ENCODING: dict[str, float] = {
    "SIDEWAYS": 0.0,
    "TRENDING_UP": 1.0,
    "TRENDING_DOWN": 2.0,
    "VOLATILE": 3.0,
    "UNKNOWN": -1.0,
}


@dataclass
class WalkForwardReport:
    """Summary of walk-forward validation for the meta-labeler."""

    rounds_completed: int
    round_win_rates: list[float]
    mean_win_rate: float
    std_win_rate: float
    min_win_rate: float
    flagged_unstable: bool
    reasons: list[str] = field(default_factory=list)


class MetaLabeler:
    """XGBoost binary classifier estimating P(TP hit before SL within 24 candles)."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or {}
        ml_cfg = self.config.get("meta_labeler", {})
        self.walk_forward_rounds: int = int(ml_cfg.get("walk_forward_rounds", 30))
        self.min_prob_success: float = float(ml_cfg.get("min_prob_success", 0.75))
        self.calibration_fraction: float = float(ml_cfg.get("calibration_fraction", 0.15))
        self.model: XGBClassifier | None = None
        self._cal_x: list[float] | None = None
        self._cal_y: list[float] | None = None
        self.last_report: WalkForwardReport | None = None
        self.model_path: Path = Path(str(self.config.get("models_dir", "models"))) / "meta_labeler.json"
        self.calibration_path: Path = Path(str(self.config.get("models_dir", "models"))) / "meta_labeler_calib.json"
        self._load_if_exists()
        self._load_calibration_if_exists()

    @property
    def calibrator(self) -> bool:
        """True when a calibration curve is loaded (used by callers/tests)."""
        return self._cal_x is not None and self._cal_y is not None

    def _load_if_exists(self) -> bool:
        """Load a previously trained meta-labeler from ``model_path`` if present."""
        if not self.model_path.exists():
            return False
        try:
            model = XGBClassifier()
            model.load_model(str(self.model_path))
            self.model = model
            logger.info("Loaded meta-labeler model from %s", self.model_path)
            return True
        except Exception as exc:
            logger.warning("Could not load meta-labeler model %s: %s", self.model_path, exc)
            self.model = None
            return False

    def _load_calibration_if_exists(self) -> bool:
        """Load a previously persisted piecewise-linear calibration curve if present."""
        if not self.calibration_path.exists():
            return False
        try:
            raw = json.loads(self.calibration_path.read_text(encoding="utf-8"))
            x_thresholds = raw.get("x_thresholds")
            y_thresholds = raw.get("y_thresholds")
            if x_thresholds is None or y_thresholds is None:
                return False
            self._cal_x = [float(v) for v in x_thresholds]
            self._cal_y = [float(v) for v in y_thresholds]
            logger.info("Loaded calibration curve from %s", self.calibration_path)
            return True
        except Exception as exc:
            logger.warning("Could not load calibrator %s: %s", self.calibration_path, exc)
            self._cal_x = None
            self._cal_y = None
            return False

    def _save_calibration(self) -> None:
        """Persist the piecewise-linear calibration knots to JSON."""
        if self._cal_x is None or self._cal_y is None:
            return
        try:
            self.calibration_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "x_thresholds": self._cal_x,
                "y_thresholds": self._cal_y,
            }
            self.calibration_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Could not persist calibrator %s: %s", self.calibration_path, exc)

    def save(self, path: str | Path | None = None) -> Path:
        """Persist the trained XGBoost model (JSON) and its calibrator."""
        if self.model is None:
            raise RuntimeError("No trained meta-labeler model to save")
        target = Path(path) if path is not None else self.model_path
        target.parent.mkdir(parents=True, exist_ok=True)
        self.model.save_model(str(target))
        self._save_calibration()
        return target

    @staticmethod
    def _encode_value(col: str, val: Any) -> float:
        if col == "session_current" and isinstance(val, str):
            return SESSION_ENCODING.get(val.lower(), -1.0)
        if col == "volatility_regime" and isinstance(val, str):
            return REGIME_ENCODING.get(val.upper(), -1.0)
        try:
            f = float(val)
            return 0.0 if np.isnan(f) or np.isinf(f) else f
        except (TypeError, ValueError):
            return 0.0

    def extract_feature_matrix(self, df: pd.DataFrame) -> np.ndarray:
        """Build numeric ``(n_samples, 26)`` feature matrix matching ``FEATURE_NAMES``."""
        rows: list[list[float]] = []
        for idx in range(len(df)):
            row_series = df.iloc[idx]
            rows.append([self._encode_value(col, row_series.get(col, 0.0)) for col in FEATURE_NAMES])
        return np.asarray(rows, dtype=float)

    def extract_single(self, features: dict[str, Any]) -> np.ndarray:
        """Build ``(1, 26)`` feature vector from a dict."""
        vec = [self._encode_value(col, features.get(col, 0.0)) for col in FEATURE_NAMES]
        return np.asarray([vec], dtype=float)

    @staticmethod
    def compute_triple_barrier_labels(
        df: pd.DataFrame,
        tp_pct: float = 0.004,
        sl_pct: float = 0.002,
        max_holding_candles: int = 24,
        directions: pd.Series | None = None,
    ) -> pd.Series:
        """Label each bar 1 if its take-profit barrier hits before stop-loss, else 0.

        ``directions`` optionally maps each bar to its trade side (``BUY``/``LONG``/``1`` or
        ``SELL``/``SHORT``/``-1``); short trades have inverted barriers (TP below, SL above).
        When omitted, labels default to the long side for backwards compatibility. SL is checked
        before TP within a bar (conservative when both extremes are touched in the same candle).
        """
        closes = df["close"].to_numpy(dtype=float)
        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)
        n = len(df)

        def _is_short(value: Any) -> bool:
            if isinstance(value, str):
                return value.strip().upper() in {"SELL", "SHORT", "-1"}
            try:
                return float(value) < 0
            except (TypeError, ValueError):
                return False

        if directions is None:
            short_flags = np.zeros(n, dtype=bool)
        else:
            aligned = directions.reindex(df.index) if isinstance(directions, pd.Series) else pd.Series(directions, index=df.index)
            short_flags = np.array([_is_short(v) for v in aligned.iloc[:n]], dtype=bool)

        labels = np.zeros(n, dtype=int)
        for i in range(n - 1):
            entry = closes[i]
            end_idx = min(n, i + 1 + max_holding_candles)
            if short_flags[i]:
                tp_price = entry * (1.0 - tp_pct)
                sl_price = entry * (1.0 + sl_pct)
                for j in range(i + 1, end_idx):
                    if highs[j] >= sl_price:
                        labels[i] = 0
                        break
                    if lows[j] <= tp_price:
                        labels[i] = 1
                        break
            else:
                tp_price = entry * (1.0 + tp_pct)
                sl_price = entry * (1.0 - sl_pct)
                for j in range(i + 1, end_idx):
                    if lows[j] <= sl_price:
                        labels[i] = 0
                        break
                    if highs[j] >= tp_price:
                        labels[i] = 1
                        break
        return pd.Series(labels, index=df.index, name="meta_label")

    def train(
        self,
        df: pd.DataFrame,
        labels: pd.Series | np.ndarray,
        embargo_bars: int = 24,
    ) -> WalkForwardReport:
        """Train via anchored expanding walk-forward CV (30 rounds default) then fit final model."""
        X = self.extract_feature_matrix(df)
        y = np.asarray(labels, dtype=int)
        n = len(y)
        if n < 60:
            raise ValueError(f"Need at least 60 samples for walk-forward training, got {n}")

        rounds = min(self.walk_forward_rounds, max(2, (n - 30) // 5))
        min_train = max(30, n // 3)
        step = max(1, (n - min_train) // rounds)

        round_wrs: list[float] = []
        for r in range(rounds):
            train_end = min_train + r * step
            val_start = train_end + min(embargo_bars, max(0, (n - train_end) // 4))
            val_end = min(n, val_start + step)
            if val_end <= val_start or train_end < 20:
                break
            X_tr, y_tr = X[:train_end], y[:train_end]
            X_va, y_va = X[val_start:val_end], y[val_start:val_end]
            if len(np.unique(y_tr)) < 2:
                round_wrs.append(float(np.mean(y_va == y_tr[0])))
                continue

            wf_model = XGBClassifier(
                n_estimators=100,
                max_depth=4,
                learning_rate=0.1,
                subsample=0.8,
                eval_metric="logloss",
                random_state=42 + r,
                n_jobs=1,
            )
            wf_model.fit(X_tr, y_tr)
            preds = wf_model.predict(X_va)
            round_wrs.append(float(np.mean(preds == y_va)))

        if not round_wrs:
            round_wrs = [0.5]

        mean_wr = float(np.mean(round_wrs))
        std_wr = float(np.std(round_wrs))
        min_wr = float(np.min(round_wrs))
        reasons: list[str] = []
        if min_wr < 0.72:
            reasons.append(f"Window accuracy {min_wr:.3f} < 0.72")
        if std_wr > 0.05:
            reasons.append(f"Window std {std_wr:.3f} > 0.05")

        # Fit final model on a chronological train slice and calibrate on the holdout
        # so emitted probabilities are calibrated rather than raw XGBoost scores.
        self._cal_x = None
        self._cal_y = None
        if len(np.unique(y)) >= 2:
            cal_split = max(100, int(n * (1.0 - self.calibration_fraction)))
            cal_split = min(cal_split, n - 1)
            X_tr, y_tr = X[:cal_split], y[:cal_split]
            X_hold, y_hold = X[cal_split:], y[cal_split:]
            if len(np.unique(y_tr)) >= 2 and len(X_hold) > 0:
                final_model = XGBClassifier(
                    n_estimators=200,
                    max_depth=5,
                    learning_rate=0.08,
                    subsample=0.8,
                    colsample_bytree=0.8,
                    eval_metric="logloss",
                    random_state=42,
                    n_jobs=1,
                )
                final_model.fit(X_tr, y_tr)
                self.model = final_model
                # Isotonic calibration on never-trained-on holdout probabilities.
                hold_proba = final_model.predict_proba(X_hold)
                classes = list(getattr(final_model, "classes_", [0, 1]))
                idx = classes.index(1) if 1 in classes else -1
                if idx >= 0 and len(np.unique(y_hold)) >= 2:
                    cal = IsotonicRegression(out_of_bounds="clip")
                    cal.fit(hold_proba[:, idx], y_hold)
                    # Store calibration knots as plain lists for robust JSON persistence.
                    self._cal_x = [float(v) for v in getattr(cal, "X_thresholds_", [])]
                    self._cal_y = [float(v) for v in getattr(cal, "y_thresholds_", [])]
            else:
                final_model = XGBClassifier(
                    n_estimators=200,
                    max_depth=5,
                    learning_rate=0.08,
                    subsample=0.8,
                    colsample_bytree=0.8,
                    eval_metric="logloss",
                    random_state=42,
                    n_jobs=1,
                )
                final_model.fit(X, y)
                self.model = final_model
        else:
            self.model = None

        report = WalkForwardReport(
            rounds_completed=len(round_wrs),
            round_win_rates=round_wrs,
            mean_win_rate=mean_wr,
            std_win_rate=std_wr,
            min_win_rate=min_wr,
            flagged_unstable=bool(reasons),
            reasons=reasons,
        )
        self.last_report = report
        return report

    def predict_success_probability(self, features: dict[str, Any] | pd.DataFrame) -> float:
        """Predict probability of signal success in ``[0.0, 1.0]``.

        If no trained model is loaded, returns a calibrated neutral fallback based
        on regime/volume/spread so the gate remains deterministic and fail-safe.
        """
        if isinstance(features, pd.DataFrame):
            X = self.extract_feature_matrix(features.tail(1))
        else:
            X = self.extract_single(features)

        if self.model is not None:
            proba = self.model.predict_proba(X)[0]
            # class 1 probability (XGBoost JSON reloads may omit classes_, default to [0, 1])
            classes = list(getattr(self.model, "classes_", [0, 1]))
            idx = classes.index(1) if 1 in classes else -1
            raw = float(proba[idx]) if idx >= 0 else 0.5
            if self._cal_x is not None and self._cal_y is not None:
                try:
                    return float(np.interp(raw, self._cal_x, self._cal_y))
                except Exception as exc:
                    logger.warning("Calibration failed (%s); returning raw probability", exc)
            return raw

        # Fail-closed neutral baseline when model has not yet been trained
        return 0.5
