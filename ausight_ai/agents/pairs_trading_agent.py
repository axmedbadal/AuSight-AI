"""Forex & Gold Pairs Trading Agent using cointegration / spread z-score."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ausight_ai.core.config import normalize_symbol

PAIR_MAP: dict[str, list[str]] = {
    "XAU_USD": ["USD_JPY", "AUD_USD"],   # gold <-> safe haven + commodity currency
    "EUR_USD": ["GBP_USD"],              # cable mean-reversion
    "GBP_USD": ["EUR_USD"],              # symmetric
    "USD_JPY": ["XAU_USD"],              # safe haven cluster
    "AUD_USD": ["XAU_USD"],              # commodity cluster
}


class PairsTradingAgent:
    """Generates mean-reversion signals from normalized log-spread z-score against peer pairs."""

    name = "PairsTradingAgent"
    committee = "ML"

    def __init__(self, z_entry: float = 1.75, lookback: int = 40) -> None:
        self.z_entry = z_entry
        self.lookback = lookback

    def evaluate(
        self,
        df: pd.DataFrame,
        context: dict[str, Any] | None = None,
    ) -> tuple[str, float, str]:
        """Return ``(direction, confidence, reason)`` using cross-instrument spread z-score."""
        ctx = context or {}
        symbol = normalize_symbol(str(ctx.get("symbol", "EUR_USD")))
        peer_frames: dict[str, pd.DataFrame] = ctx.get("peer_data", {})
        peers = PAIR_MAP.get(symbol, [])

        if df is None or len(df) < self.lookback or not peers:
            return "NEUTRAL", 0.0, "insufficient_bars_or_no_peers"

        best_z = 0.0
        best_peer = ""
        base_close = pd.to_numeric(df["close"], errors="coerce").tail(self.lookback).to_numpy(dtype=float)

        for peer in peers:
            peer_df = peer_frames.get(peer)
            if peer_df is None or len(peer_df) < self.lookback:
                continue
            peer_close = pd.to_numeric(peer_df["close"], errors="coerce").tail(self.lookback).to_numpy(dtype=float)
            if len(peer_close) != len(base_close) or np.any(base_close <= 0) or np.any(peer_close <= 0):
                continue

            # Normalize log prices and adjust sign for inverse safe-haven pair (XAU_USD vs USD_JPY)
            log_a = np.log(base_close) - np.log(base_close[0])
            log_b = np.log(peer_close) - np.log(peer_close[0])
            if {symbol, peer} == {"XAU_USD", "USD_JPY"}:
                log_b = -log_b

            spread = log_a - log_b
            std = float(np.std(spread))
            if std < 1e-8:
                continue
            z = float((spread[-1] - np.mean(spread)) / std)
            if abs(z) > abs(best_z):
                best_z = z
                best_peer = peer

        if not best_peer:
            # Fallback to single-series mean-reversion z-score when peer frames not supplied
            z_self = float((base_close[-1] - np.mean(base_close)) / max(float(np.std(base_close)), 1e-8))
            if z_self <= -self.z_entry:
                return "BUY", min(0.75, 0.45 + abs(z_self) * 0.1), f"self_z={z_self:.2f}"
            if z_self >= self.z_entry:
                return "SELL", min(0.75, 0.45 + abs(z_self) * 0.1), f"self_z={z_self:.2f}"
            return "NEUTRAL", 0.30, f"no_peer_data_self_z={z_self:.2f}"

        if best_z <= -self.z_entry:
            conf = min(0.90, 0.50 + (abs(best_z) - self.z_entry) * 0.15)
            return "BUY", float(conf), f"pair={best_peer} spread_z={best_z:.2f}"
        if best_z >= self.z_entry:
            conf = min(0.90, 0.50 + (abs(best_z) - self.z_entry) * 0.15)
            return "SELL", float(conf), f"pair={best_peer} spread_z={best_z:.2f}"
        return "NEUTRAL", 0.30, f"pair={best_peer} spread_z={best_z:.2f}"
