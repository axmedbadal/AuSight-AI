"""Post-gate alpha filters (spread sanity, session liquidity, herding penalty)."""

from __future__ import annotations

from dataclasses import dataclass

from council_v2 import CouncilSignal
from session_clock import SessionStatus


@dataclass(frozen=True)
class AlphaFilterResult:
    """Adjusted signal confidence after post-gate alpha filters."""

    accepted: bool
    adjusted_confidence: float
    adjustments: list[str]


class AlphaFilterPipeline:
    """Applies post-gate microstructure adjustments without bypassing gate decisions."""

    def apply(
        self,
        signal: CouncilSignal,
        session_status: SessionStatus,
        spread_pips: float,
        default_spread_pips: float,
    ) -> AlphaFilterResult:
        conf = signal.confidence
        notes: list[str] = []

        if not session_status.is_market_open:
            return AlphaFilterResult(False, 0.0, ["market_closed"])

        if spread_pips > default_spread_pips * 3.0:
            return AlphaFilterResult(False, 0.0, [f"spread_too_wide:{spread_pips:.2f}pips"])

        if session_status.is_london_ny_overlap:
            conf = min(1.0, conf * 1.05)
            notes.append("overlap_liquidity_boost(+5%)")
        elif session_status.liquidity_score < 0.6:
            conf *= 0.92
            notes.append("low_liquidity_discount(-8%)")

        if signal.diversity.herding:
            conf *= 0.90
            notes.append("herding_penalty(-10%)")

        return AlphaFilterResult(True, round(conf, 4), notes)
