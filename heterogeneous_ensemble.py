"""Heterogeneous stacked ensemble: LSTM + XGBoost + TabNet -> Ridge meta-learner."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np
import torch
import torch.nn as nn
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler
from xgboost import XGBRegressor

logger = logging.getLogger(__name__)


@dataclass
class EnsemblePrediction:
    """Prediction output from the heterogeneous stacked ensemble."""

    point_estimate: float
    base_predictions: dict[str, float]
    confidence_interval: tuple[float, float] | None = None


class _SmallLSTM(nn.Module):
    def __init__(self, input_dim: int, hidden: int = 32) -> None:
        super().__init__()
        self.lstm = nn.LSTM(input_dim, hidden, batch_first=True)
        self.fc = nn.Linear(hidden, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out, _ = self.lstm(x)
        return self.fc(out[:, -1, :]).squeeze(-1)


class LSTMBaseLearner:
    """Sequential PyTorch LSTM base learner."""

    def __init__(self, hidden: int = 32, epochs: int = 12, lr: float = 0.005) -> None:
        self.hidden = hidden
        self.epochs = epochs
        self.lr = lr
        self.scaler = StandardScaler()
        self.model: _SmallLSTM | None = None

    def fit(self, X_seq: np.ndarray, y: np.ndarray) -> LSTMBaseLearner:
        torch.manual_seed(42)
        n, t, d = X_seq.shape
        flat = X_seq.reshape(-1, d)
        self.scaler.fit(flat)
        scaled = self.scaler.transform(flat).reshape(n, t, d).astype(np.float32)

        model = _SmallLSTM(d, self.hidden)
        opt = torch.optim.Adam(model.parameters(), lr=self.lr)
        loss_fn = nn.MSELoss()
        xt = torch.from_numpy(scaled)
        yt = torch.from_numpy(y.astype(np.float32))
        model.train()
        for _ in range(self.epochs):
            opt.zero_grad()
            loss = loss_fn(model(xt), yt)
            loss.backward()
            opt.step()
        model.eval()
        self.model = model
        return self

    def predict(self, X_seq: np.ndarray) -> np.ndarray:
        if self.model is None:
            return np.zeros(len(X_seq), dtype=float)
        n, t, d = X_seq.shape
        scaled = self.scaler.transform(X_seq.reshape(-1, d)).reshape(n, t, d).astype(np.float32)
        with torch.no_grad():
            return self.model(torch.from_numpy(scaled)).numpy().astype(float)


class XGBoostBaseLearner:
    """Tabular XGBoost base learner on (last + mean + std) of sequence window."""

    def __init__(self, n_estimators: int = 60, max_depth: int = 4) -> None:
        self.n_estimators = n_estimators
        self.max_depth = max_depth
        self.model: XGBRegressor | None = None

    @staticmethod
    def _featurize(X_seq: np.ndarray) -> np.ndarray:
        last = X_seq[:, -1, :]
        mean = np.mean(X_seq, axis=1)
        std = np.std(X_seq, axis=1)
        return np.hstack([last, mean, std])

    def fit(self, X_seq: np.ndarray, y: np.ndarray) -> XGBoostBaseLearner:
        feats = self._featurize(X_seq)
        model = XGBRegressor(
            n_estimators=self.n_estimators,
            max_depth=self.max_depth,
            learning_rate=0.08,
            subsample=0.8,
            random_state=42,
            n_jobs=1,
        )
        model.fit(feats, y)
        self.model = model
        return self

    def predict(self, X_seq: np.ndarray) -> np.ndarray:
        if self.model is None:
            return np.zeros(len(X_seq), dtype=float)
        return self.model.predict(self._featurize(X_seq)).astype(float)


class TabNetBaseLearner:
    """Sparse attention TabNet base learner with graceful Ridge fallback if needed."""

    def __init__(self, max_epochs: int = 15) -> None:
        self.max_epochs = max_epochs
        self.scaler = StandardScaler()
        self.model: Any = None
        self._fallback: Ridge | None = None

    @staticmethod
    def _featurize(X_seq: np.ndarray) -> np.ndarray:
        return np.hstack([X_seq[:, -1, :], np.mean(X_seq, axis=1)])

    def fit(self, X_seq: np.ndarray, y: np.ndarray) -> TabNetBaseLearner:
        feats = self.scaler.fit_transform(self._featurize(X_seq))
        try:
            from pytorch_tabnet.tab_model import TabNetRegressor

            if len(feats) < 16:
                raise ValueError("Sample size too small for TabNet batching")
            tab = TabNetRegressor(verbose=0, seed=42)
            tab.fit(
                feats,
                y.reshape(-1, 1),
                max_epochs=self.max_epochs,
                batch_size=min(32, max(8, len(feats) // 2)),
                virtual_batch_size=min(16, max(4, len(feats) // 4)),
            )
            self.model = tab
            self._fallback = None
        except Exception as exc:
            logger.warning("TabNet training fell back to Ridge: %s", exc)
            ridge = Ridge(alpha=1.0)
            ridge.fit(feats, y)
            self._fallback = ridge
            self.model = None
        return self

    def predict(self, X_seq: np.ndarray) -> np.ndarray:
        feats = self.scaler.transform(self._featurize(X_seq))
        if self.model is not None:
            return np.asarray(self.model.predict(feats), dtype=float).ravel()
        if self._fallback is not None:
            return self._fallback.predict(feats).astype(float)
        return np.zeros(len(X_seq), dtype=float)


class HeterogeneousEnsemble:
    """Stacked ensemble with anchored walk-forward OOF meta-learning and conformal residuals."""

    def __init__(self, walk_forward_rounds: int = 30, alpha: float = 1.0) -> None:
        self.walk_forward_rounds = walk_forward_rounds
        self.alpha = alpha
        self.lstm = LSTMBaseLearner()
        self.xgb = XGBoostBaseLearner()
        self.tabnet = TabNetBaseLearner()
        self.meta: Ridge | None = None
        self.oof_residuals: np.ndarray = np.array([], dtype=float)

    def fit(self, X_seq: np.ndarray, y: np.ndarray, embargo: int = 1) -> dict[str, Any]:
        """Run anchored expanding walk-forward CV, stack OOF predictions, refit base learners."""
        n = len(y)
        if n < 30:
            raise ValueError(f"Need at least 30 sequences to fit HeterogeneousEnsemble, got {n}")

        rounds = min(self.walk_forward_rounds, max(2, (n - 15) // 4))
        min_train = max(16, n // 3)
        step = max(1, (n - min_train) // rounds)

        oof_preds: list[np.ndarray] = []
        oof_targets: list[np.ndarray] = []

        for r in range(rounds):
            tr_end = min_train + r * step
            va_start = tr_end + min(embargo, max(0, (n - tr_end) // 4))
            va_end = min(n, va_start + step)
            if va_end <= va_start:
                break
            X_tr, y_tr = X_seq[:tr_end], y[:tr_end]
            X_va, y_va = X_seq[va_start:va_end], y[va_start:va_end]

            b1 = LSTMBaseLearner(epochs=6).fit(X_tr, y_tr)
            b2 = XGBoostBaseLearner(n_estimators=40).fit(X_tr, y_tr)
            b3 = TabNetBaseLearner(max_epochs=8).fit(X_tr, y_tr)

            p_va = np.column_stack([b1.predict(X_va), b2.predict(X_va), b3.predict(X_va)])
            oof_preds.append(p_va)
            oof_targets.append(y_va)

        if oof_preds:
            Z = np.vstack(oof_preds)
            y_oof = np.concatenate(oof_targets)
            meta = Ridge(alpha=self.alpha)
            meta.fit(Z, y_oof)
            self.meta = meta
            meta_oof = meta.predict(Z)
            self.oof_residuals = np.abs(y_oof - meta_oof)
        else:
            self.meta = None
            self.oof_residuals = np.array([0.01], dtype=float)

        # Refit base learners on full training data
        self.lstm.fit(X_seq, y)
        self.xgb.fit(X_seq, y)
        self.tabnet.fit(X_seq, y)

        return {
            "rounds_completed": len(oof_preds),
            "oof_samples": int(len(self.oof_residuals)),
            "oof_mae": float(np.mean(self.oof_residuals)) if len(self.oof_residuals) else 0.0,
        }

    def predict(self, X_seq: np.ndarray) -> list[EnsemblePrediction]:
        """Predict stacked return estimates for each sequence in ``X_seq``."""
        p_lstm = self.lstm.predict(X_seq)
        p_xgb = self.xgb.predict(X_seq)
        p_tab = self.tabnet.predict(X_seq)
        stacked = np.column_stack([p_lstm, p_xgb, p_tab])

        if self.meta is not None:
            final = self.meta.predict(stacked)
        else:
            final = np.mean(stacked, axis=1)

        q95 = float(np.quantile(self.oof_residuals, 0.95)) if len(self.oof_residuals) else 0.01
        results: list[EnsemblePrediction] = []
        for i in range(len(X_seq)):
            est = float(final[i])
            results.append(
                EnsemblePrediction(
                    point_estimate=est,
                    base_predictions={
                        "lstm": float(p_lstm[i]),
                        "xgboost": float(p_xgb[i]),
                        "tabnet": float(p_tab[i]),
                    },
                    confidence_interval=(est - q95, est + q95),
                )
            )
        return results
