"""Dynamic committee weight adjustment based on recent committee hit rates."""

from __future__ import annotations

from dataclasses import dataclass

from hierarchical_consensus_manager import HierarchicalConsensusManager


@dataclass
class CommitteeStats:
    """Rolling accuracy tracker for a single committee."""

    correct: int = 0
    total: int = 0

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total > 0 else 0.5


class DynamicCommitteeWeights:
    """Adjusts committee weights smoothly around baseline weights using recent performance."""

    def __init__(self, base_weights: dict[str, float] | None = None) -> None:
        self.base_weights = dict(base_weights or HierarchicalConsensusManager.DEFAULT_COMMITTEE_WEIGHTS)
        self.stats: dict[str, CommitteeStats] = {k: CommitteeStats() for k in self.base_weights}

    def record_outcome(self, committee: str, won: bool) -> None:
        st = self.stats.setdefault(committee, CommitteeStats())
        st.total += 1
        if won:
            st.correct += 1

    def get_weights(self) -> dict[str, float]:
        """Return bounded dynamic weights in ``[0.5 * base, 1.5 * base]``."""
        out: dict[str, float] = {}
        for comm, base in self.base_weights.items():
            st = self.stats.get(comm)
            if st is None or st.total < 10:
                out[comm] = base
            else:
                multiplier = max(0.5, min(1.5, 0.5 + st.accuracy))
                out[comm] = round(base * multiplier, 4)
        return out
