"""Risk-parity / inverse-volatility portfolio allocation optimizer."""

from __future__ import annotations

import numpy as np
from scipy.optimize import minimize


class PortfolioOptimizer:
    """Computes risk-parity or inverse-volatility weights across the FX/Gold universe."""

    @staticmethod
    def inverse_volatility_weights(volatilities: dict[str, float]) -> dict[str, float]:
        """Allocate weights inversely proportional to volatility, summing to 1.0."""
        if not volatilities:
            return {}
        inv = {k: 1.0 / max(float(v), 1e-6) for k, v in volatilities.items()}
        total = sum(inv.values())
        return {k: val / total for k, val in inv.items()}

    @staticmethod
    def risk_parity_weights(cov_matrix: np.ndarray, symbols: list[str]) -> dict[str, float]:
        """SLSQP risk-parity optimization matching equal risk contributions."""
        n = len(symbols)
        if n == 0:
            return {}
        if n == 1:
            return {symbols[0]: 1.0}

        cov = np.asarray(cov_matrix, dtype=float)
        cov = cov + np.eye(n) * 1e-9

        def objective(w: np.ndarray) -> float:
            port_var = float(w @ cov @ w)
            if port_var <= 0:
                return 0.0
            mrc = cov @ w
            rc = w * mrc
            target = port_var / n
            return float(np.sum((rc - target) ** 2))

        w0 = np.ones(n, dtype=float) / n
        bounds = [(0.02, 1.0) for _ in range(n)]
        constraints = {"type": "eq", "fun": lambda w: np.sum(w) - 1.0}
        res = minimize(objective, w0, method="SLSQP", bounds=bounds, constraints=constraints)
        weights = res.x if res.success else w0
        weights = np.clip(weights, 0.0, 1.0)
        weights /= np.sum(weights)
        return {sym: round(float(w), 6) for sym, w in zip(symbols, weights, strict=True)}
