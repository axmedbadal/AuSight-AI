"""Adaptive slippage model for forex spreads and order size market impact."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ausight_ai.core.config import get_pip_definition, normalize_symbol


@dataclass(frozen=True)
class SlippageEstimate:
    """Slippage and spread breakdown in basis points and price delta."""

    slippage_bps: float
    spread_bps: float
    total_cost_bps: float
    fill_price: float


class AdaptiveSlippageModel:
    """Adaptive FX slippage: ``base_bps + impact_factor * portfolio_pct``, capped at 25 bps."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or {}
        self.base_bps: float = float(self.config.get("base_bps", 1.0))
        self.impact_factor: float = float(self.config.get("impact_factor_bps_per_percent", 5.0))
        self.max_slippage_bps: float = 25.0

    def estimate(
        self,
        symbol: str,
        direction: str,
        mid_price: float,
        notional_usd: float,
        equity: float,
        spread_pips: float | None = None,
        volatility_mult: float = 1.0,
    ) -> SlippageEstimate:
        norm = normalize_symbol(symbol)
        pip_def = get_pip_definition(norm, self.config)
        eff_spread_pips = spread_pips if spread_pips is not None else pip_def.default_spread_pips
        spread_price = pip_def.pips_to_price(eff_spread_pips)
        spread_bps = (spread_price / mid_price) * 10000.0 if mid_price > 0 else 1.0

        port_pct = (abs(notional_usd) / max(equity, 1.0)) * 100.0
        raw_slip_bps = (self.base_bps + self.impact_factor * port_pct) * max(1.0, volatility_mult)
        slip_bps = min(self.max_slippage_bps, raw_slip_bps)

        half_spread_bps = spread_bps * 0.5
        total_bps = slip_bps + half_spread_bps
        delta_pct = total_bps / 10000.0
        fill_price = mid_price * (1.0 + delta_pct) if direction == "BUY" else mid_price * (1.0 - delta_pct)

        return SlippageEstimate(
            slippage_bps=round(slip_bps, 4),
            spread_bps=round(spread_bps, 4),
            total_cost_bps=round(total_bps, 4),
            fill_price=float(fill_price),
        )
