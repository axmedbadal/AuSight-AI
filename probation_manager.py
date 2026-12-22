"""Probation manager for newly enabled or recently recovered agents/strategies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class ProbationRecord:
    """Tracks probationary paper-trade performance before full weight restoration."""

    name: str
    min_trades: int = 20
    min_win_rate: float = 0.50
    trades: int = 0
    wins: int = 0
    in_probation: bool = True

    @property
    def win_rate(self) -> float:
        return self.wins / self.trades if self.trades > 0 else 0.0


class ProbationManager:
    """Scales size/weight to 0.5x during probation and graduates after sustained WR."""

    def __init__(self, default_min_trades: int = 20, default_min_wr: float = 0.50) -> None:
        self.default_min_trades = default_min_trades
        self.default_min_wr = default_min_wr
        self._records: dict[str, ProbationRecord] = {}

    def enroll(self, name: str) -> ProbationRecord:
        rec = self._records.get(name)
        if rec is None:
            rec = ProbationRecord(
                name=name,
                min_trades=self.default_min_trades,
                min_win_rate=self.default_min_wr,
            )
            self._records[name] = rec
        return rec

    def record_trade(self, name: str, won: bool) -> ProbationRecord:
        rec = self.enroll(name)
        rec.trades += 1
        if won:
            rec.wins += 1
        if rec.trades >= rec.min_trades and rec.win_rate >= rec.min_win_rate:
            rec.in_probation = False
        return rec

    def weight_multiplier(self, name: str) -> float:
        rec = self._records.get(name)
        if rec is None or not rec.in_probation:
            return 1.0
        return 0.5

    def status(self, name: str) -> dict[str, Any]:
        """Return a JSON-serializable probation status snapshot for ``name``."""
        rec = self._records.get(name)
        if rec is None:
            return {
                "name": name,
                "enrolled": False,
                "in_probation": False,
                "weight_multiplier": 1.0,
                "trades": 0,
                "wins": 0,
                "win_rate": 0.0,
            }
        return {
            "name": rec.name,
            "enrolled": True,
            "in_probation": rec.in_probation,
            "weight_multiplier": self.weight_multiplier(name),
            "trades": rec.trades,
            "wins": rec.wins,
            "win_rate": round(rec.win_rate, 4),
        }

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {name: self.status(name) for name in sorted(self._records)}
