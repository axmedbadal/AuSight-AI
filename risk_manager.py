"""Forex & Gold Risk Manager: Kelly sizing, pip-aware stops, VaR/CVaR, leverage cap, and circuit breakers."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np

from ausight_ai.core.config import (
    CurrencyConverter,
    get_account_currency,
    get_currency_converter,
    get_pip_definition,
    normalize_symbol,
)
from circuit_breakers import CircuitBreakerManager
from correlation_manager import CorrelationManager
from portfolio_optimizer import PortfolioOptimizer
from session_clock import SessionClock

logger = logging.getLogger(__name__)


@dataclass
class RiskLimits:
    """Default portfolio & instrument risk bounds (Section 9)."""

    max_position_size: float = 0.05
    max_total_exposure: float = 0.80
    max_correlated_exposure: float = 0.30
    max_daily_loss: float = 0.02
    max_weekly_loss: float = 0.05
    max_drawdown: float = 0.15
    var_confidence: float = 0.95
    expected_shortfall_confidence: float = 0.95
    leverage_cap: float = 30.0
    kelly_fraction: float = 0.5


@dataclass
class RiskCheck:
    """Structured approval/rejection decision emitted by ``RiskManager``."""

    approved: bool
    recommended_size: float       # in units (or oz for XAU_USD)
    recommended_lots: float       # in lots (units / lot_size)
    risk_score: float             # 0-1, 1 = highest
    violations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    leverage_used: float = 0.0
    margin_required: float = 0.0


class PositionSizer:
    """Computes position sizes in units (and lots) using Kelly, fixed fractional, vol-adjusted, or risk parity."""

    @staticmethod
    def kelly_fraction(win_prob: float, win_loss_ratio: float, kelly_mult: float = 0.5) -> float:
        """Fractional Kelly ``(b*p - q)/b`` capped at 0.25."""
        p = max(0.0, min(1.0, win_prob))
        q = 1.0 - p
        b = max(1e-6, win_loss_ratio)
        raw = (b * p - q) / b
        if raw <= 0:
            return 0.0
        return min(0.25, raw * kelly_mult)

    @staticmethod
    def fixed_fractional_units(
        equity: float,
        risk_pct: float,
        entry_price: float,
        stop_distance_pct: float,
    ) -> float:
        """Return size in base units: ``risk_amount / (entry_price * stop_distance_pct)``."""
        if equity <= 0 or entry_price <= 0 or stop_distance_pct <= 0 or risk_pct <= 0:
            return 0.0
        risk_amount = equity * risk_pct
        return risk_amount / (entry_price * stop_distance_pct)

    @staticmethod
    def volatility_adjusted_units(
        equity: float,
        target_vol_pct: float,
        entry_price: float,
        annualized_vol: float,
    ) -> float:
        """Scale position size inversely with daily volatility ``annualized_vol / sqrt(252)``."""
        daily_vol = max(1e-6, annualized_vol / math.sqrt(252.0))
        if equity <= 0 or entry_price <= 0:
            return 0.0
        notional = (equity * target_vol_pct) / daily_vol
        return notional / entry_price

    @staticmethod
    def risk_parity_units(
        equity: float,
        cov_matrix: np.ndarray,
        symbols: list[str],
        prices: dict[str, float],
    ) -> dict[str, float]:
        weights = PortfolioOptimizer.risk_parity_weights(cov_matrix, symbols)
        return {
            sym: (equity * w) / max(prices.get(sym, 1.0), 1e-6)
            for sym, w in weights.items()
        }


class StopLossManager:
    """Computes pip-value aware stop-loss and take-profit prices."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or {}
        rm = self.config.get("risk_management", {})
        self.sl_pips: dict[str, float] = dict(
            rm.get("stop_loss_pips", {"XAU_USD": 200, "EUR_USD": 30, "GBP_USD": 40, "USD_JPY": 30, "AUD_USD": 30})
        )
        self.tp_pips: dict[str, float] = dict(
            rm.get("take_profit_pips", {"XAU_USD": 400, "EUR_USD": 60, "GBP_USD": 80, "USD_JPY": 60, "AUD_USD": 60})
        )

    def compute_levels(
        self,
        symbol: str,
        direction: str,
        entry_price: float,
        stop_pips_override: float | None = None,
        tp_pips_override: float | None = None,
    ) -> tuple[float, float, float]:
        """Return ``(stop_loss_price, take_profit_price, stop_distance_pct)``."""
        norm = normalize_symbol(symbol)
        pip_def = get_pip_definition(norm, self.config)
        sl_p = stop_pips_override if stop_pips_override is not None else float(self.sl_pips.get(norm, 30.0))
        tp_p = tp_pips_override if tp_pips_override is not None else float(self.tp_pips.get(norm, 60.0))

        sl_dist = pip_def.pips_to_price(sl_p)
        tp_dist = pip_def.pips_to_price(tp_p)

        if direction == "BUY":
            sl_price = entry_price - sl_dist
            tp_price = entry_price + tp_dist
        else:
            sl_price = entry_price + sl_dist
            tp_price = entry_price - tp_dist

        stop_pct = sl_dist / entry_price if entry_price > 0 else 0.0
        return sl_price, tp_price, stop_pct


class MarketRiskCalculator:
    """Computes historical/parametric VaR, CVaR (Expected Shortfall), and weekend gap surcharges."""

    @staticmethod
    def historical_var_cvar(
        returns: np.ndarray | list[float],
        confidence: float = 0.95,
        weekend_gap_surcharge: float = 0.0,
    ) -> tuple[float, float]:
        """Return ``(var_pct, cvar_pct)`` as positive loss fractions."""
        arr = np.asarray(returns, dtype=float)
        if len(arr) < 5:
            base_var = 0.015
            return base_var * (1.0 + weekend_gap_surcharge), base_var * 1.35 * (1.0 + weekend_gap_surcharge)

        alpha = 1.0 - confidence
        q = float(np.quantile(arr, alpha))
        var_pct = max(0.0, -q)
        tail = arr[arr <= q]
        cvar_pct = max(var_pct, float(-np.mean(tail)) if len(tail) else var_pct)
        mult = 1.0 + max(0.0, weekend_gap_surcharge)
        return var_pct * mult, cvar_pct * mult


class PortfolioRiskMonitor:
    """Monitors drawdown, daily/weekly loss, and total/correlated exposure."""

    def __init__(
        self,
        initial_equity: float = 100000.0,
        hard_kill_dd_pct: float | None = None,
    ) -> None:
        self.peak_equity = initial_equity
        self.current_equity = initial_equity
        self.daily_start_equity = initial_equity
        self.weekly_start_equity = initial_equity
        self._day_key: str | None = None
        self._week_key: str | None = None
        # Permanent kill-switch: once breached, halt forever (None disables it).
        self.hard_kill_dd_pct = float(hard_kill_dd_pct) if hard_kill_dd_pct is not None else None
        self.hard_kill_tripped = False

    def update_equity(self, equity: float, now_utc: datetime | None = None) -> None:
        """Update equity and re-anchor the daily/weekly loss baselines on period roll."""
        ts = SessionClock.ensure_utc(now_utc)
        day_key = ts.date().isoformat()
        iso = ts.isocalendar()
        week_key = f"{iso[0]}-W{iso[1]:02d}"
        if self._day_key is None or day_key != self._day_key:
            self.daily_start_equity = equity
            self._day_key = day_key
        if self._week_key is None or week_key != self._week_key:
            self.weekly_start_equity = equity
            self._week_key = week_key
        self.current_equity = equity
        self.peak_equity = max(self.peak_equity, equity)
        # Hard kill-switch: if drawdown from peak exceeds threshold, halt permanently.
        if self.hard_kill_dd_pct is not None and self.peak_equity > 0:
            dd = (self.peak_equity - equity) / self.peak_equity
            if dd >= self.hard_kill_dd_pct:
                self.hard_kill_tripped = True
                logger.warning(
                    "Equity drawdown kill-switch tripped: %.2f%% >= %.2f%%",
                    dd * 100.0,
                    self.hard_kill_dd_pct * 100.0,
                )

    @property
    def drawdown_pct(self) -> float:
        if self.peak_equity <= 0:
            return 0.0
        return max(0.0, (self.peak_equity - self.current_equity) / self.peak_equity)

    @property
    def daily_pnl_pct(self) -> float:
        if self.daily_start_equity <= 0:
            return 0.0
        return (self.current_equity - self.daily_start_equity) / self.daily_start_equity

    @property
    def weekly_pnl_pct(self) -> float:
        if self.weekly_start_equity <= 0:
            return 0.0
        return (self.current_equity - self.weekly_start_equity) / self.weekly_start_equity


class RiskManager:
    """Fail-closed risk engine enforcing leverage caps, exposure limits, VaR, and circuit breakers."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        limits: RiskLimits | None = None,
        breakers: CircuitBreakerManager | None = None,
        clock: SessionClock | None = None,
    ) -> None:
        self.config = config or {}
        self.account_currency: str = get_account_currency(self.config)
        self.converter: CurrencyConverter = get_currency_converter(self.config)
        self.account_currency = self.converter.account_currency
        rm_cfg = self.config.get("risk_management", {})
        self.limits = limits or RiskLimits(
            max_position_size=float(self.config.get("max_position_size", 0.05)),
            max_drawdown=float(self.config.get("max_drawdown", 0.15)),
            leverage_cap=float(rm_cfg.get("leverage_cap", 30.0)),
            kelly_fraction=float(rm_cfg.get("kelly_fraction", 0.5)),
        )
        self.clock = clock or SessionClock(self.config)
        self.breakers = breakers or CircuitBreakerManager(self.config, clock=self.clock)
        self.stop_manager = StopLossManager(self.config)
        self.corr_manager = CorrelationManager()
        initial_equity_usd = self.converter.account_to_usd(float(self.config.get("initial_capital", 100000.0)))
        kill_dd = self.config.get("hard_kill_drawdown_pct")
        self.portfolio_monitor = PortfolioRiskMonitor(
            initial_equity_usd,
            hard_kill_dd_pct=float(kill_dd) if kill_dd is not None else None,
        )

    def evaluate_trade(
        self,
        symbol: str,
        direction: str,
        entry_price: float,
        equity: float,
        win_prob: float = 0.55,
        win_loss_ratio: float = 2.0,
        open_positions_notional: dict[str, float] | None = None,
        returns_history: np.ndarray | list[float] | None = None,
        trailing_win_rate: float | None = None,
        trailing_trades: int = 0,
        atr_zscore: float = 0.0,
        now_utc: datetime | None = None,
    ) -> RiskCheck:
        """Evaluate trade sizing & limits; fail closed on any exception or violation."""
        try:
            return self._evaluate_internal(
                symbol=symbol,
                direction=direction,
                entry_price=entry_price,
                equity=equity,
                win_prob=win_prob,
                win_loss_ratio=win_loss_ratio,
                open_positions_notional=open_positions_notional or {},
                returns_history=returns_history,
                trailing_win_rate=trailing_win_rate,
                trailing_trades=trailing_trades,
                atr_zscore=atr_zscore,
                now_utc=now_utc,
            )
        except Exception as exc:
            logger.exception("RiskManager failed closed due to exception: %s", exc)
            return RiskCheck(
                approved=False,
                recommended_size=0.0,
                recommended_lots=0.0,
                risk_score=1.0,
                violations=[f"Risk evaluation exception (fail-closed): {exc}"],
            )

    def _evaluate_internal(
        self,
        symbol: str,
        direction: str,
        entry_price: float,
        equity: float,
        win_prob: float,
        win_loss_ratio: float,
        open_positions_notional: dict[str, float],
        returns_history: np.ndarray | list[float] | None,
        trailing_win_rate: float | None,
        trailing_trades: int,
        atr_zscore: float,
        now_utc: datetime | None,
    ) -> RiskCheck:
        ts = SessionClock.ensure_utc(now_utc)
        norm = normalize_symbol(symbol)
        pip_def = get_pip_definition(norm, self.config)
        if direction not in {"BUY", "SELL"}:
            violations = [f"Invalid trade direction: {direction}"]
        else:
            violations = []
        warnings: list[str] = []
        if entry_price <= 0 or equity <= 0:
            violations.append("Entry price and equity must be positive")
            return RiskCheck(False, 0.0, 0.0, 1.0, violations, warnings, 0.0, 0.0)

        # Exposure, sizing, and fx pip values are normalized to USD internally, then
        # margin_required is reported back in the configured account base currency.
        equity_usd = float(self.converter.account_to_usd(equity))
        self.portfolio_monitor.update_equity(equity_usd, ts)

        # Circuit breakers
        cb_status = self.breakers.evaluate(
            daily_pnl_pct=self.portfolio_monitor.daily_pnl_pct,
            trailing_win_rate=trailing_win_rate,
            trailing_trades=trailing_trades,
            atr_zscore=atr_zscore,
            now_utc=ts,
        )
        if cb_status.halted:
            violations.extend(cb_status.reasons)
        warnings.extend(cb_status.warnings)

        # Portfolio drawdown & weekly loss limits
        dd = self.portfolio_monitor.drawdown_pct
        if self.portfolio_monitor.hard_kill_tripped:
            violations.append(
                f"Hard equity kill-switch tripped (drawdown {dd:.2%} >= "
                f"{self.portfolio_monitor.hard_kill_dd_pct:.2%}); trading permanently halted"
            )
        if dd >= self.limits.max_drawdown:
            violations.append(f"Drawdown {dd:.2%} >= max {self.limits.max_drawdown:.2%}")
        if self.portfolio_monitor.weekly_pnl_pct <= -abs(self.limits.max_weekly_loss):
            violations.append(
                f"Weekly loss {self.portfolio_monitor.weekly_pnl_pct:.2%} <= -{self.limits.max_weekly_loss:.2%}"
            )

        # Stop distance & sizing (Kelly + Fixed Fractional risk-at-stop, capped by max_position_size & leverage)
        _, _, stop_pct = self.stop_manager.compute_levels(norm, direction, entry_price)
        kelly_f = PositionSizer.kelly_fraction(win_prob, win_loss_ratio, self.limits.kelly_fraction)
        risk_pct = min(
            float(self.config.get("risk_management", {}).get("max_risk_per_trade_pct", 0.02)),
            max(0.0025, kelly_f * 0.1),
        )
        raw_units = PositionSizer.fixed_fractional_units(equity_usd, risk_pct, entry_price, max(stop_pct, 1e-4))
        # Cap notional per instrument at max_position_size * equity * leverage_cap?
        # Keep margin/risk allocation bounded by max_position_size * leverage_cap while staying well under leverage cap
        max_notional_by_pos = equity_usd * self.limits.max_position_size * min(self.limits.leverage_cap, 10.0)
        raw_notional = raw_units * entry_price
        if raw_notional > max_notional_by_pos:
            raw_units = max_notional_by_pos / entry_price
            raw_notional = max_notional_by_pos

        # Check total exposure & correlated cluster exposure
        existing_total = sum(abs(v) for v in open_positions_notional.values())
        projected_total_notional = existing_total + raw_notional
        leverage_used = projected_total_notional / equity_usd
        margin_required = float(self.converter.usd_to_account(raw_notional / self.limits.leverage_cap))

        if leverage_used > self.limits.leverage_cap:
            violations.append(f"Leverage {leverage_used:.2f}x > cap {self.limits.leverage_cap:.1f}x")

        # Margin exposure checks (margin / equity)
        total_margin_ratio = (projected_total_notional / self.limits.leverage_cap) / equity_usd
        if total_margin_ratio > self.limits.max_total_exposure:
            violations.append(
                f"Total margin exposure {total_margin_ratio:.2%} > {self.limits.max_total_exposure:.0%}"
            )

        # Correlated-cluster exposure is measured in margin terms (notional / leverage cap),
        # consistent with the total-margin exposure check above.
        projected_map = {
            sym: abs(val) / self.limits.leverage_cap for sym, val in open_positions_notional.items()
        }
        projected_map[norm] = projected_map.get(norm, 0.0) + (raw_notional / self.limits.leverage_cap)
        corr_exp = self.corr_manager.cluster_exposure_pct(norm, projected_map, equity_usd)
        if corr_exp > self.limits.max_correlated_exposure:
            violations.append(
                f"Correlated exposure {corr_exp:.2%} > {self.limits.max_correlated_exposure:.0%}"
            )

        # VaR / CVaR with weekend gap surcharge on Fridays
        weekend_surcharge = 0.50 if ts.weekday() == 4 and ts.hour >= 17 else 0.0
        var_pct, cvar_pct = MarketRiskCalculator.historical_var_cvar(
            returns_history if returns_history is not None else [],
            confidence=self.limits.var_confidence,
            weekend_gap_surcharge=weekend_surcharge,
        )
        if weekend_surcharge > 0:
            warnings.append("weekend_gap_warning: Applied 50% VaR surcharge approaching Friday close")

        # Aggregate normalized risk score in [0, 1]
        risk_score = min(
            1.0,
            0.30 * (dd / max(self.limits.max_drawdown, 1e-4))
            + 0.30 * (leverage_used / max(self.limits.leverage_cap, 1.0))
            + 0.25 * (var_pct / 0.05)
            + 0.15 * (corr_exp / max(self.limits.max_correlated_exposure, 1e-4)),
        )
        if risk_score >= 0.7:
            violations.append(f"Composite risk_score {risk_score:.2f} >= 0.70")

        lots = pip_def.units_to_lots(raw_units)
        approved = len(violations) == 0 and risk_score < 0.7 and leverage_used <= self.limits.leverage_cap
        if not approved and raw_units > 0 and violations:
            # Keep recommended_size for diagnostics or zero if blocked? Keep computed size when approved, 0 when rejected
            rec_units = 0.0
            rec_lots = 0.0
        else:
            rec_units = round(raw_units, 2)
            rec_lots = round(lots, 4)

        return RiskCheck(
            approved=approved,
            recommended_size=rec_units,
            recommended_lots=rec_lots,
            risk_score=round(risk_score, 4),
            violations=violations,
            warnings=warnings,
            leverage_used=round(leverage_used, 4),
            margin_required=round(margin_required, 2),
        )
