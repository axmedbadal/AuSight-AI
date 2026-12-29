"""Adaptive retraining monitor: detects performance decay and triggers model refresh."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class RetrainingStatus:
    """Assessment of whether models/agents need retraining or disabling."""

    retrain_required: bool
    reasons: list[str] = field(default_factory=list)
    rolling_win_rate: float = 0.0
    rolling_brier_or_mae: float = 0.0
    checked_at_utc: datetime = datetime.now(timezone.utc)


class AdaptiveRetrainingMonitor:
    """Monitors live paper-trade & signal decay and manages agent auto-disable thresholds."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or {}
        auto_cfg = self.config.get("agent_auto_disable", {})
        self.auto_disable_enabled: bool = bool(auto_cfg.get("enabled", True))
        self.evaluation_interval_days: int = int(auto_cfg.get("evaluation_interval_days", 7))
        self.min_wr_threshold: float = float(auto_cfg.get("min_wr_threshold", 0.68))
        self.min_samples: int = 30
        # Returns-based auto-disable: disable an agent whose settled net P&L over the
        # most recent ``pnl_lookback_trades`` attributed trades falls below ``pnl_disable_net``.
        self.pnl_lookback_trades: int = int(auto_cfg.get("pnl_lookback_trades", 30))
        self.pnl_disable_net: float = float(auto_cfg.get("pnl_disable_net", 0.0))
        self.last_retrain_utc: datetime | None = None

    def evaluate_decay(
        self,
        recent_outcomes: list[bool],
        recent_errors: list[float] | None = None,
        max_mae: float = 0.025,
        min_trade_wr: float = 0.42,
        now_utc: datetime | None = None,
    ) -> RetrainingStatus:
        """Check whether win rate decay or forecast error drift requires retraining."""
        ts = now_utc or datetime.now(timezone.utc)
        reasons: list[str] = []
        wr = sum(1 for x in recent_outcomes if x) / len(recent_outcomes) if recent_outcomes else 1.0
        mae = sum(abs(e) for e in recent_errors) / len(recent_errors) if recent_errors else 0.0

        if len(recent_outcomes) >= 20 and wr < min_trade_wr:
            reasons.append(f"Rolling win rate {wr:.2%} below {min_trade_wr:.2%}")
        if recent_errors and len(recent_errors) >= 20 and mae > max_mae:
            reasons.append(f"Rolling MAE {mae:.4f} exceeds {max_mae:.4f}")
        if self.last_retrain_utc is not None:
            days = (ts - self.last_retrain_utc).total_seconds() / 86400.0
            if days >= self.evaluation_interval_days:
                reasons.append(f"{days:.1f} days since last scheduled retrain")

        return RetrainingStatus(
            retrain_required=bool(reasons),
            reasons=reasons,
            rolling_win_rate=wr,
            rolling_brier_or_mae=mae,
            checked_at_utc=ts,
        )

    def should_disable_agent(self, total_signals: int, passed_gate: int) -> bool:
        """Return True if an agent has >=30 signals and gate-pass rate < threshold (0.68)."""
        if not self.auto_disable_enabled:
            return False
        if total_signals < self.min_samples:
            return False
        rate = passed_gate / total_signals
        return rate < self.min_wr_threshold

    def should_disable_agent_on_pnl(self, net_pnl_series: list[float]) -> bool:
        """Disable an agent whose cumulative attributed net P&L over the lookback is negative.

        Requires ``pnl_lookback_trades`` settled attributions (guards against disabling on
        a handful of trades) and ``pnl_disable_net <= 0`` only when that cumulative sum is
        strictly negative. Mirrors the fail-closed philosophy: no attribution data -> keep.
        """
        if not self.auto_disable_enabled:
            return False
        series = [float(x) for x in net_pnl_series if x is not None]
        if len(series) < self.pnl_lookback_trades:
            return False
        lookback = series[-self.pnl_lookback_trades :]
        return sum(lookback) < self.pnl_disable_net

    def mark_retrained(self, now_utc: datetime | None = None) -> None:
        self.last_retrain_utc = now_utc or datetime.now(timezone.utc)
