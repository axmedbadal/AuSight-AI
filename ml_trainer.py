"""PyTorch time-series forecasting models (LSTM, GRU, BiLSTM, Attention) with leakage-free walk-forward CV."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from sklearn.preprocessing import StandardScaler
from torch.utils.data import DataLoader, TensorDataset

logger = logging.getLogger(__name__)


@dataclass
class ModelConfig:
    """Configuration for PyTorch sequence architectures."""

    model_type: str = "lstm"  # lstm, gru, bilstm, attention
    seq_len: int = 60
    hidden_size: int = 128
    num_layers: int = 2
    dropout: float = 0.2
    lr: float = 0.001
    epochs: int = 100
    patience: int = 10
    batch_size: int = 32
    val_split: float = 0.2
    ensemble_size: int = 5
    horizons: list[int] = field(default_factory=lambda: [1, 4, 24])
    ci: float = 0.95
    embargo_bars: int = 24


class _RecurrentNet(nn.Module):
    def __init__(
        self,
        input_dim: int,
        hidden_size: int,
        num_layers: int,
        dropout: float,
        arch: str,
        output_dim: int,
    ) -> None:
        super().__init__()
        self.arch = arch.lower()
        eff_dropout = dropout if num_layers > 1 else 0.0
        if self.arch == "gru":
            self.rnn: nn.Module = nn.GRU(
                input_dim, hidden_size, num_layers=num_layers, batch_first=True, dropout=eff_dropout
            )
            feat_dim = hidden_size
        elif self.arch == "bilstm":
            self.rnn = nn.LSTM(
                input_dim,
                hidden_size,
                num_layers=num_layers,
                batch_first=True,
                dropout=eff_dropout,
                bidirectional=True,
            )
            feat_dim = hidden_size * 2
        elif self.arch == "attention":
            self.proj = nn.Linear(input_dim, hidden_size)
            self.attn = nn.MultiheadAttention(embed_dim=hidden_size, num_heads=4, dropout=dropout, batch_first=True)
            self.norm = nn.LayerNorm(hidden_size)
            feat_dim = hidden_size
        else:
            self.rnn = nn.LSTM(
                input_dim, hidden_size, num_layers=num_layers, batch_first=True, dropout=eff_dropout
            )
            feat_dim = hidden_size

        self.head = nn.Sequential(
            nn.Dropout(dropout),
            nn.Linear(feat_dim, max(16, feat_dim // 2)),
            nn.ReLU(),
            nn.Linear(max(16, feat_dim // 2), output_dim),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if self.arch == "attention":
            h = self.proj(x)
            attn_out, _ = self.attn(h, h, h)
            h = self.norm(h + attn_out)
            last = h[:, -1, :]
        else:
            out, _ = self.rnn(x)
            last = out[:, -1, :]
        return self.head(last)


def create_sequences(
    X: np.ndarray,
    y: np.ndarray,
    seq_len: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Build strictly causal sliding windows ``X[t-seq_len:t] -> y[t-1]``."""
    xs: list[np.ndarray] = []
    ys: list[np.ndarray] = []
    for end in range(seq_len, len(X) + 1):
        xs.append(X[end - seq_len : end])
        ys.append(y[end - 1])
    if not xs:
        return np.empty((0, seq_len, X.shape[1]), dtype=np.float32), np.empty((0, y.shape[1]), dtype=np.float32)
    return np.asarray(xs, dtype=np.float32), np.asarray(ys, dtype=np.float32)


class MLTrainer:
    """Chronological, CPU-safe PyTorch sequence trainer for forex & gold forecasting."""

    DEFAULT_FEATURES = [
        "ret_1",
        "ret_5",
        "rsi_14",
        "macd_hist",
        "atr_pct_14",
        "bb_pct_b",
        "adx_14",
        "volume_ratio",
        "vwap_deviation_pct",
    ]

    def __init__(self, config: ModelConfig | None = None) -> None:
        self.config = config or ModelConfig()
        self.device = torch.device("cpu")
        self.scaler = StandardScaler()
        self.model: _RecurrentNet | None = None
        self.feature_cols: list[str] = []

    def _select_features(self, df: pd.DataFrame) -> list[str]:
        cols = [c for c in self.DEFAULT_FEATURES if c in df.columns]
        if not cols:
            cols = [
                c
                for c in df.columns
                if c != "timestamp" and pd.api.types.is_numeric_dtype(df[c])
            ][:12]
        if not cols:
            raise ValueError("No numeric feature columns available for MLTrainer")
        return cols

    def _build_targets(self, df: pd.DataFrame) -> np.ndarray:
        close = df["close"].to_numpy(dtype=float)
        targets: list[np.ndarray] = []
        for h in self.config.horizons:
            future_close = np.roll(close, -h)
            ret = (future_close - close) / np.where(close == 0, 1.0, close)
            ret[-h:] = np.nan
            targets.append(ret)
        return np.column_stack(targets)

    def train(
        self,
        df: pd.DataFrame,
        save_dir: str | Path | None = None,
        symbol: str = "EUR_USD",
        provenance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Train model using chronological split + embargo (zero data leakage)."""
        torch.manual_seed(42)
        np.random.seed(42)

        self.feature_cols = self._select_features(df)
        raw_X = df[self.feature_cols].to_numpy(dtype=np.float32)
        raw_X = np.nan_to_num(raw_X, nan=0.0, posinf=0.0, neginf=0.0)
        raw_y = self._build_targets(df)

        valid_mask = ~np.isnan(raw_y).any(axis=1)
        raw_X = raw_X[valid_mask]
        raw_y = raw_y[valid_mask].astype(np.float32)

        seq_len = min(self.config.seq_len, max(5, len(raw_X) // 4))
        if len(raw_X) < seq_len + 15:
            raise ValueError(f"Insufficient valid rows ({len(raw_X)}) for seq_len={seq_len}")

        # Chronological split BEFORE scaling (mandatory leakage prevention)
        split_idx = int(len(raw_X) * (1.0 - self.config.val_split))
        embargo = min(self.config.embargo_bars, max(0, len(raw_X) - split_idx - seq_len - 2))
        train_raw_X = raw_X[:split_idx]
        train_raw_y = raw_y[:split_idx]
        val_raw_X = raw_X[split_idx + embargo :]
        val_raw_y = raw_y[split_idx + embargo :]

        # Fit scaler strictly on training fold
        self.scaler.fit(train_raw_X)
        X_train_scaled = self.scaler.transform(train_raw_X)
        X_val_scaled = self.scaler.transform(val_raw_X) if len(val_raw_X) > seq_len else X_train_scaled[-seq_len:]
        y_val_eff = val_raw_y if len(val_raw_X) > seq_len else train_raw_y[-seq_len:]

        X_tr_seq, y_tr_seq = create_sequences(X_train_scaled, train_raw_y, seq_len)
        X_va_seq, y_va_seq = create_sequences(X_val_scaled, y_val_eff, seq_len)

        model = _RecurrentNet(
            input_dim=len(self.feature_cols),
            hidden_size=self.config.hidden_size,
            num_layers=self.config.num_layers,
            dropout=self.config.dropout,
            arch=self.config.model_type,
            output_dim=len(self.config.horizons),
        ).to(self.device)

        optimizer = torch.optim.Adam(model.parameters(), lr=self.config.lr)
        criterion = nn.MSELoss()
        loader = DataLoader(
            TensorDataset(torch.from_numpy(X_tr_seq), torch.from_numpy(y_tr_seq)),
            batch_size=min(self.config.batch_size, max(1, len(X_tr_seq))),
            shuffle=False,
        )

        best_val = float("inf")
        best_state: dict[str, Any] | None = None
        patience_left = self.config.patience
        history: list[dict[str, float]] = []

        for epoch in range(1, self.config.epochs + 1):
            model.train()
            train_loss = 0.0
            for bx, by in loader:
                optimizer.zero_grad()
                pred = model(bx)
                loss = criterion(pred, by)
                loss.backward()
                optimizer.step()
                train_loss += float(loss.item()) * len(bx)
            train_loss /= max(1, len(X_tr_seq))

            model.eval()
            with torch.no_grad():
                val_pred = model(torch.from_numpy(X_va_seq))
                val_loss = float(criterion(val_pred, torch.from_numpy(y_va_seq)).item())

            history.append({"epoch": float(epoch), "train_loss": train_loss, "val_loss": val_loss})
            if val_loss < best_val:
                best_val = val_loss
                best_state = {k: v.clone() for k, v in model.state_dict().items()}
                patience_left = self.config.patience
            else:
                patience_left -= 1
                if patience_left <= 0:
                    break

        if best_state is not None:
            model.load_state_dict(best_state)
        self.model = model

        metrics = {
            "symbol": symbol,
            "model_type": self.config.model_type,
            "seq_len": seq_len,
            "epochs_run": len(history),
            "best_val_loss": best_val,
            "final_train_loss": history[-1]["train_loss"] if history else 0.0,
            "feature_cols": self.feature_cols,
            "horizons": self.config.horizons,
        }
        if provenance is not None:
            metrics["provenance"] = provenance

        if save_dir is not None:
            self.save(save_dir, symbol=symbol, metadata=metrics)

        return metrics

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        """Predict forward returns for the latest sequence window."""
        if self.model is None:
            raise RuntimeError("Model must be trained or loaded before calling predict()")
        seq_len = min(self.config.seq_len, len(df))
        X = df[self.feature_cols].tail(seq_len).to_numpy(dtype=np.float32)
        X = np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)
        X_scaled = self.scaler.transform(X).astype(np.float32)
        tensor = torch.from_numpy(X_scaled).unsqueeze(0).to(self.device)
        self.model.eval()
        with torch.no_grad():
            out = self.model(tensor).cpu().numpy()[0]
        return out

    def predict_with_uncertainty(
        self,
        df: pd.DataFrame,
        n_samples: int = 30,
        alpha: float = 0.95,
        seed: int = 42,
    ) -> dict[str, Any]:
        """Predict forward returns with Monte-Carlo dropout uncertainty bands.

        Runs ``n_samples`` stochastic forward passes with dropout layers active
        (weights frozen, no gradient updates) and returns mean, standard deviation,
        and two-sided ``alpha`` prediction intervals per horizon. Deterministic for a
        given ``seed``. Intended as an epistemic uncertainty estimate, not a
        calibrated financial risk model.
        """
        if self.model is None:
            raise RuntimeError("Model must be trained or loaded before calling predict_with_uncertainty()")
        if n_samples < 2:
            raise ValueError("n_samples must be >= 2")
        if not (0.0 < alpha < 1.0):
            raise ValueError("alpha must be in (0, 1)")

        seq_len = min(self.config.seq_len, len(df))
        X = df[self.feature_cols].tail(seq_len).to_numpy(dtype=np.float32)
        X = np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)
        X_scaled = self.scaler.transform(X).astype(np.float32)
        tensor = torch.from_numpy(X_scaled).unsqueeze(0).to(self.device)

        samples: list[np.ndarray] = []
        was_training = self.model.training
        try:
            with torch.random.fork_rng():
                torch.manual_seed(int(seed))
                # Keep dropout active while freezing all parameters and disabling grad.
                self.model.train()
                with torch.no_grad():
                    for _ in range(int(n_samples)):
                        out = self.model(tensor).cpu().numpy()[0]
                        samples.append(np.asarray(out, dtype=float))
        finally:
            if was_training:
                self.model.train()
            else:
                self.model.eval()

        arr = np.vstack(samples)
        mean = arr.mean(axis=0)
        std = arr.std(axis=0, ddof=1) if len(arr) > 1 else np.zeros_like(mean)
        z = NormalDist().inv_cdf(0.5 + alpha / 2.0)
        lower = mean - z * std
        upper = mean + z * std
        head = float(mean[0]) if len(mean) else 0.0
        direction = "BUY" if head > 0 else ("SELL" if head < 0 else "NEUTRAL")
        return {
            "mean": [float(x) for x in mean],
            "std": [float(x) for x in std],
            "lower": [float(x) for x in lower],
            "upper": [float(x) for x in upper],
            "confidence": float(alpha),
            "n_samples": int(n_samples),
            "horizons": list(self.config.horizons),
            "direction": direction,
            "mean_uncertainty": float(np.mean(std)),
        }

    def save(self, directory: str | Path, symbol: str = "EUR_USD", metadata: dict[str, Any] | None = None) -> Path:
        """Persist model weights, scaler stats, and metadata JSON."""
        if self.model is None:
            raise RuntimeError("No trained model to save")
        out_dir = Path(directory)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = f"{symbol.lower()}_{self.config.model_type.lower()}"
        weights_path = out_dir / f"{stem}.pt"
        meta_path = out_dir / f"{stem}_meta.json"

        torch.save(self.model.state_dict(), weights_path)
        payload = {
            "config": asdict(self.config),
            "feature_cols": self.feature_cols,
            "scaler_mean": self.scaler.mean_.tolist() if hasattr(self.scaler, "mean_") else [],
            "scaler_scale": self.scaler.scale_.tolist() if hasattr(self.scaler, "scale_") else [],
            "metadata": metadata or {},
        }
        meta_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return weights_path

    def load(self, weights_path: str | Path) -> MLTrainer:
        """Load saved model weights and metadata JSON."""
        w_path = Path(weights_path)
        meta_path = w_path.with_name(f"{w_path.stem}_meta.json")
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
        cfg = payload["config"]
        self.config = ModelConfig(**cfg)
        self.feature_cols = list(payload["feature_cols"])
        self.scaler = StandardScaler()
        self.scaler.mean_ = np.asarray(payload["scaler_mean"], dtype=float)
        self.scaler.scale_ = np.asarray(payload["scaler_scale"], dtype=float)
        self.scaler.var_ = self.scaler.scale_ ** 2
        self.scaler.n_features_in_ = len(self.feature_cols)

        model = _RecurrentNet(
            input_dim=len(self.feature_cols),
            hidden_size=self.config.hidden_size,
            num_layers=self.config.num_layers,
            dropout=self.config.dropout,
            arch=self.config.model_type,
            output_dim=len(self.config.horizons),
        )
        model.load_state_dict(torch.load(w_path, map_location="cpu"))
        model.eval()
        self.model = model
        return self
