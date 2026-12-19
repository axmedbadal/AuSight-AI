"""Cross-instrument correlation matrix and correlated-cluster exposure tracker."""

from __future__ import annotations

import numpy as np
import pandas as pd

from ausight_ai.core.config import normalize_symbol

# Structural FX/Gold correlation clusters (Section 4 & 9)
DEFAULT_CORRELATION_GROUPS: dict[str, set[str]] = {
    "gold_commodity_haven": {"XAU_USD", "USD_JPY", "AUD_USD"},
    "usd_european": {"EUR_USD", "GBP_USD"},
}


class CorrelationManager:
    """Computes rolling return correlations and correlated exposure across FX/Gold."""

    def compute_correlation_matrix(self, price_frames: dict[str, pd.DataFrame], window: int = 40) -> pd.DataFrame:
        """Compute rolling Pearson correlation over log returns of aligned close prices."""
        returns: dict[str, pd.Series] = {}
        for sym, df in price_frames.items():
            if df is not None and len(df) >= 5:
                s = pd.to_numeric(df["close"], errors="coerce").tail(window)
                returns[normalize_symbol(sym)] = np.log(s / s.shift(1)).dropna().reset_index(drop=True)
        if not returns:
            return pd.DataFrame()
        ret_df = pd.DataFrame(returns).dropna()
        if ret_df.empty:
            return pd.DataFrame(np.eye(len(returns)), index=list(returns.keys()), columns=list(returns.keys()))
        return ret_df.corr()

    @staticmethod
    def correlated_peers(symbol: str, corr_matrix: pd.DataFrame | None = None, threshold: float = 0.6) -> set[str]:
        """Return instruments structurally or empirically correlated with ``symbol``."""
        norm = normalize_symbol(symbol)
        peers: set[str] = set()
        for members in DEFAULT_CORRELATION_GROUPS.values():
            if norm in members:
                peers.update(members)
        if corr_matrix is not None and not corr_matrix.empty and norm in corr_matrix.columns:
            col = corr_matrix[norm]
            for other, val in col.items():
                if abs(float(val)) >= threshold:
                    peers.add(str(other))
        peers.add(norm)
        return peers

    def cluster_exposure_pct(
        self,
        symbol: str,
        open_positions_notional: dict[str, float],
        equity: float,
        corr_matrix: pd.DataFrame | None = None,
    ) -> float:
        """Return fraction of ``equity`` exposed to ``symbol``'s correlated cluster."""
        if equity <= 0:
            return 1.0
        peers = self.correlated_peers(symbol, corr_matrix=corr_matrix)
        cluster_notional = sum(
            abs(val) for sym, val in open_positions_notional.items() if normalize_symbol(sym) in peers
        )
        return cluster_notional / equity
