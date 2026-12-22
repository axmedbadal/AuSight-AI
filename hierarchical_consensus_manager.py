"""Hierarchical committee consensus aggregation for the 15-agent council."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CommitteeVote:
    """Aggregated vote for a single committee."""

    committee: str
    weight: float
    direction: str  # BUY, SELL, NEUTRAL
    confidence: float
    buy_score: float
    sell_score: float
    active_agents: int


class HierarchicalConsensusManager:
    """Aggregates individual agent votes into committee votes, then overall consensus."""

    DEFAULT_COMMITTEE_WEIGHTS: dict[str, float] = {
        "Technical": 1.0,
        "ML": 0.9,
        "Execution": 0.8,
        "Sentiment": 0.6,
    }

    def __init__(self, committee_weights: dict[str, float] | None = None) -> None:
        self.committee_weights = dict(committee_weights or self.DEFAULT_COMMITTEE_WEIGHTS)

    @staticmethod
    def _weighted_confidence(votes: list[dict[str, Any]]) -> float:
        """Boost-weighted mean confidence of same-direction voters (0.0 when nobody voted that way).

        NEUTRAL agents express no directional opinion, so they must not dilute the confidence of
        the agents that did vote; breadth is tracked separately via ``agreement_pct`` and the
        gate's independent-committee check.
        """
        weight_sum = sum(max(0.0, float(v.get("boost", 1.0))) for v in votes)
        if weight_sum <= 0.0:
            return 0.0
        score = sum(float(v["confidence"]) * max(0.0, float(v.get("boost", 1.0))) for v in votes) / weight_sum
        return min(1.0, score)

    def aggregate(
        self,
        votes: list[dict[str, Any]],
        weights_override: dict[str, float] | None = None,
    ) -> tuple[str, float, float, dict[str, CommitteeVote]]:
        """Aggregate agent votes hierarchically by committee.

        Returns ``(direction, confidence, agreement_pct, committee_votes)``.
        """
        eff_weights = weights_override or self.committee_weights
        by_committee: dict[str, list[dict[str, Any]]] = {}
        for v in votes:
            by_committee.setdefault(str(v["committee"]), []).append(v)

        committee_results: dict[str, CommitteeVote] = {}
        total_buy = 0.0
        total_sell = 0.0
        total_weight = 0.0

        for comm, comm_votes in by_committee.items():
            w = float(eff_weights.get(comm, 1.0))
            buy_votes = [v for v in comm_votes if v["direction"] == "BUY"]
            sell_votes = [v for v in comm_votes if v["direction"] == "SELL"]
            norm_buy = self._weighted_confidence(buy_votes)
            norm_sell = self._weighted_confidence(sell_votes)

            if norm_buy > norm_sell and norm_buy > 0.05:
                c_dir = "BUY"
                c_conf = min(1.0, norm_buy)
            elif norm_sell > norm_buy and norm_sell > 0.05:
                c_dir = "SELL"
                c_conf = min(1.0, norm_sell)
            else:
                c_dir = "NEUTRAL"
                c_conf = 0.0

            committee_results[comm] = CommitteeVote(
                committee=comm,
                weight=w,
                direction=c_dir,
                confidence=c_conf,
                buy_score=norm_buy,
                sell_score=norm_sell,
                active_agents=len(comm_votes),
            )
            total_buy += w * norm_buy
            total_sell += w * norm_sell
            total_weight += w

        if total_weight <= 0:
            return "NEUTRAL", 0.0, 0.0, committee_results

        net_buy = total_buy / total_weight
        net_sell = total_sell / total_weight
        margin = abs(net_buy - net_sell)

        if net_buy > net_sell and margin > 0.04:
            direction = "BUY"
            confidence = min(1.0, net_buy + margin * 0.25)
        elif net_sell > net_buy and margin > 0.04:
            direction = "SELL"
            confidence = min(1.0, net_sell + margin * 0.25)
        else:
            direction = "NEUTRAL"
            confidence = 0.0

        non_neutral = [v for v in votes if v["direction"] in {"BUY", "SELL"}]
        if direction in {"BUY", "SELL"} and votes:
            agreeing = sum(1 for v in votes if v["direction"] == direction)
            agreement_pct = agreeing / len(votes)
        elif non_neutral:
            agreement_pct = 0.0
        else:
            agreement_pct = 1.0

        return direction, float(confidence), float(agreement_pct), committee_results
