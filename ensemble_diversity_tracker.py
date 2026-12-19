"""Tracks council vote entropy, agreement percentage, and herding risk."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class DiversityMetrics:
    """Council vote diversity metrics attached to ``CouncilSignal``."""

    entropy: float
    agreement_pct: float
    herding: bool
    direction_counts: dict[str, int]


class EnsembleDiversityTracker:
    """Computes Shannon entropy and herding flags over agent vote directions."""

    def __init__(self, herding_threshold: float = 0.90) -> None:
        self.herding_threshold = herding_threshold

    def compute(self, directions: list[str]) -> DiversityMetrics:
        counts: dict[str, int] = {"BUY": 0, "SELL": 0, "NEUTRAL": 0}
        for d in directions:
            key = d if d in counts else "NEUTRAL"
            counts[key] += 1

        total = len(directions)
        if total == 0:
            return DiversityMetrics(entropy=0.0, agreement_pct=0.0, herding=False, direction_counts=counts)

        entropy = 0.0
        for c in counts.values():
            if c > 0:
                p = c / total
                entropy -= p * math.log2(p)

        dominant_non_neutral = max(counts["BUY"], counts["SELL"])
        agreement_pct = max(counts.values()) / total
        herding = (dominant_non_neutral / total) >= self.herding_threshold
        return DiversityMetrics(
            entropy=round(entropy, 4),
            agreement_pct=round(agreement_pct, 4),
            herding=herding,
            direction_counts=counts,
        )
