"""Order executor facade (PAPER TRADING ONLY — delegates strictly to PaperTradingEngine)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from monitoring_system.execution_engine import PaperPosition, PaperTradingEngine
from risk_manager import RiskCheck, RiskManager


@dataclass
class ExecutionReceipt:
    """Audit receipt returned for every order request."""

    executed: bool
    reason: str
    position: PaperPosition | None = None
    risk_check: RiskCheck | None = None


class OrderExecutor:
    """Executes approved signals exclusively through ``PaperTradingEngine``."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        engine: PaperTradingEngine | None = None,
        risk_manager: RiskManager | None = None,
    ) -> None:
        self.config = config or {}
        self.engine = engine or PaperTradingEngine(self.config)
        self.risk_manager = risk_manager or RiskManager(self.config)

    def execute_signal(
        self,
        symbol: str,
        direction: str,
        entry_price: float,
        risk_check: RiskCheck,
        spread_pips: float | None = None,
        now_utc: datetime | None = None,
    ) -> ExecutionReceipt:
        """Open a simulated paper position if and only if ``risk_check.approved`` is True."""
        if not risk_check.approved or risk_check.recommended_size <= 0:
            reason = "; ".join(risk_check.violations) or "RiskCheck rejected trade"
            return ExecutionReceipt(executed=False, reason=reason, risk_check=risk_check)

        sl, tp, _ = self.risk_manager.stop_manager.compute_levels(symbol, direction, entry_price)
        pos = self.engine.open_order(
            symbol=symbol,
            direction=direction,
            units=risk_check.recommended_size,
            mid_price=entry_price,
            stop_loss=sl,
            take_profit=tp,
            spread_pips=spread_pips,
            now_utc=now_utc or datetime.now(timezone.utc),
        )
        return ExecutionReceipt(executed=True, reason="paper_fill", position=pos, risk_check=risk_check)
