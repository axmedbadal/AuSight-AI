"""Paper-Trading Execution Engine (SIMULATED FILLS ONLY — NO REAL-MONEY PATH)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ausight_ai.core.config import (
    CurrencyConverter,
    get_account_currency,
    get_currency_converter,
    get_pip_definition,
    normalize_symbol,
)
from slippage_model import AdaptiveSlippageModel


@dataclass
class PaperPosition:
    """Open simulated FX/Gold position."""

    position_id: str
    symbol: str
    direction: str  # BUY or SELL
    units: float
    lots: float
    entry_price: float
    stop_loss: float
    take_profit: float
    opened_at_utc: datetime
    commission_paid: float
    slippage_bps: float
    spread_bps: float
    trailing_active: bool = False
    peak_favorable_price: float = 0.0
    unrealized_pnl: float = 0.0


@dataclass
class PaperTradeRecord:
    """Closed simulated trade record with full cost attribution."""

    trade_id: str
    symbol: str
    direction: str
    units: float
    lots: float
    entry_price: float
    exit_price: float
    opened_at_utc: datetime
    closed_at_utc: datetime
    gross_pnl: float
    commission: float
    slippage_cost: float
    net_pnl: float
    pips: float
    exit_reason: str
    won: bool


@dataclass
class AccountSnapshot:
    """Current paper-account equity, margin, and PnL summary."""

    cash_balance: float
    equity: float
    unrealized_pnl: float
    realized_pnl: float
    margin_used: float
    free_margin: float
    open_positions_count: int
    total_trades: int
    win_rate: float
    account_currency: str = "USD"


class PaperTradingEngine:
    """Simulates realistic FX/Gold paper fills with spread, commission, and adaptive slippage.

    Hard architectural invariant: there is NO broker order-submission method or live API.
    """

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or {}
        self.account_currency: str = get_account_currency(self.config)
        self.converter: CurrencyConverter = get_currency_converter(self.config)
        self.account_currency = self.converter.account_currency
        self.initial_capital: float = float(self.config.get("initial_capital", 100000.0))
        self.cash_balance: float = self.initial_capital
        self.commission_bps: float = float(self.config.get("commission_bps", 0.2))
        self.leverage_cap: float = float(self.config.get("risk_management", {}).get("leverage_cap", 30.0))
        self.trail_activation_pct: float = float(self.config.get("trail_activation_pct", 0.004))
        self.trail_distance_pct: float = float(self.config.get("trail_distance_pct", 0.007))
        self.max_hold_minutes: int = int(self.config.get("max_hold_minutes", 240))

        self.slippage_model = AdaptiveSlippageModel(self.config)
        self.open_positions: dict[str, PaperPosition] = {}
        self.closed_trades: list[PaperTradeRecord] = []
        self.last_prices: dict[str, float] = {}
        self.equity_curve: list[tuple[datetime, float]] = [(datetime.now(timezone.utc), self.initial_capital)]

    @staticmethod
    def _notional_usd(symbol: str, units: float, price: float) -> float:
        norm = normalize_symbol(symbol)
        if norm.startswith("USD_"):
            return float(units)
        return float(units * price)

    def _compute_pnl_in(
        self,
        symbol: str,
        direction: str,
        units: float,
        entry: float,
        exit_p: float,
        account_currency: str,
        converter: CurrencyConverter | None,
    ) -> tuple[float, float]:
        norm = normalize_symbol(symbol)
        pip_def = get_pip_definition(norm, self.config)
        lots = pip_def.units_to_lots(units)
        signed_diff = (exit_p - entry) if direction == "BUY" else (entry - exit_p)
        signed_pips = signed_diff / pip_def.pip_size
        pip_value = pip_def.pip_value_per_lot_at(entry, account_currency=account_currency, converter=converter)
        return float(signed_pips * pip_value * lots), float(signed_pips)

    def _compute_pnl_account(self, symbol: str, direction: str, units: float, entry: float, exit_p: float) -> tuple[float, float]:
        """Compute pip-aware PnL in the configured account base currency and signed pips."""
        return self._compute_pnl_in(
            symbol, direction, units, entry, exit_p, self.account_currency, self.converter
        )

    def _compute_pnl_usd(self, symbol: str, direction: str, units: float, entry: float, exit_p: float) -> tuple[float, float]:
        """Compute pip-aware USD PnL and signed pips (pip value converted at the entry rate)."""
        return self._compute_pnl_in(symbol, direction, units, entry, exit_p, "USD", None)

    def _usd_to_account(self, amount_usd: float) -> float:
        return float(self.converter.usd_to_account(amount_usd))

    def open_order(
        self,
        symbol: str,
        direction: str,
        units: float,
        mid_price: float,
        stop_loss: float,
        take_profit: float,
        spread_pips: float | None = None,
        now_utc: datetime | None = None,
    ) -> PaperPosition:
        """Simulate opening a paper position with spread, slippage, and ECN commission."""
        if direction not in {"BUY", "SELL"}:
            raise ValueError(f"Unsupported direction: {direction}")
        if units <= 0 or mid_price <= 0:
            raise ValueError("units and mid_price must be strictly positive")

        ts = now_utc or datetime.now(timezone.utc)
        norm = normalize_symbol(symbol)
        pip_def = get_pip_definition(norm, self.config)
        notional = self._usd_to_account(self._notional_usd(norm, units, mid_price))
        equity = self.get_equity()
        slip = self.slippage_model.estimate(
            symbol=norm,
            direction=direction,
            mid_price=mid_price,
            notional_usd=notional,
            equity=equity,
            spread_pips=spread_pips,
        )
        commission = notional * (self.commission_bps / 10000.0)
        self.cash_balance -= commission
        self.last_prices[norm] = mid_price

        pos = PaperPosition(
            position_id=f"PAPER-{uuid.uuid4().hex[:10].upper()}",
            symbol=norm,
            direction=direction,
            units=float(units),
            lots=round(pip_def.units_to_lots(units), 4),
            entry_price=slip.fill_price,
            stop_loss=float(stop_loss),
            take_profit=float(take_profit),
            opened_at_utc=ts,
            commission_paid=round(commission, 4),
            slippage_bps=slip.slippage_bps,
            spread_bps=slip.spread_bps,
            peak_favorable_price=slip.fill_price,
        )
        self.open_positions[pos.position_id] = pos
        return pos

    def close_position(
        self,
        position_id: str,
        mid_price: float,
        exit_reason: str = "manual",
        now_utc: datetime | None = None,
    ) -> PaperTradeRecord:
        """Close an open paper position and credit realized net PnL."""
        pos = self.open_positions.pop(position_id)
        ts = now_utc or datetime.now(timezone.utc)
        exit_dir = "SELL" if pos.direction == "BUY" else "BUY"
        notional = self._usd_to_account(self._notional_usd(pos.symbol, pos.units, mid_price))
        slip = self.slippage_model.estimate(
            symbol=pos.symbol,
            direction=exit_dir,
            mid_price=mid_price,
            notional_usd=notional,
            equity=max(self.cash_balance, 1.0),
        )
        exit_commission = notional * (self.commission_bps / 10000.0)
        gross_pnl, pips = self._compute_pnl_account(pos.symbol, pos.direction, pos.units, pos.entry_price, slip.fill_price)
        slippage_cost = notional * ((pos.slippage_bps + slip.slippage_bps) / 10000.0)
        net_pnl = gross_pnl - exit_commission
        self.cash_balance += net_pnl
        self.last_prices[pos.symbol] = mid_price

        rec = PaperTradeRecord(
            trade_id=pos.position_id,
            symbol=pos.symbol,
            direction=pos.direction,
            units=pos.units,
            lots=pos.lots,
            entry_price=pos.entry_price,
            exit_price=slip.fill_price,
            opened_at_utc=pos.opened_at_utc,
            closed_at_utc=ts,
            gross_pnl=round(gross_pnl, 4),
            commission=round(pos.commission_paid + exit_commission, 4),
            slippage_cost=round(slippage_cost, 4),
            net_pnl=round(net_pnl - pos.commission_paid, 4),
            pips=round(pips, 2),
            exit_reason=exit_reason,
            won=(gross_pnl - pos.commission_paid - exit_commission) > 0.0,
        )
        self.closed_trades.append(rec)
        self.equity_curve.append((ts, self.get_equity()))
        return rec

    def mark_to_market(
        self,
        prices: dict[str, float],
        now_utc: datetime | None = None,
        highs: dict[str, float] | None = None,
        lows: dict[str, float] | None = None,
    ) -> list[PaperTradeRecord]:
        """Update unrealized PnL and auto-trigger SL, TP, trailing stop, or max-hold exits.

        Optional ``highs``/``lows`` supply the bar extremes so wick-triggered stops are honoured;
        when omitted, the mid price is used for both extremes.
        """
        ts = now_utc or datetime.now(timezone.utc)
        closed_now: list[PaperTradeRecord] = []
        high_map = {normalize_symbol(k): float(v) for k, v in (highs or {}).items()}
        low_map = {normalize_symbol(k): float(v) for k, v in (lows or {}).items()}
        for sym, price in prices.items():
            self.last_prices[normalize_symbol(sym)] = float(price)

        for pos_id in list(self.open_positions.keys()):
            pos = self.open_positions[pos_id]
            px = self.last_prices.get(pos.symbol)
            if px is None:
                continue
            bar_high = max(px, high_map.get(pos.symbol, px))
            bar_low = min(px, low_map.get(pos.symbol, px))

            pnl, _ = self._compute_pnl_account(pos.symbol, pos.direction, pos.units, pos.entry_price, px)
            pos.unrealized_pnl = pnl

            # Update trailing stop
            if pos.direction == "BUY":
                if px > pos.peak_favorable_price:
                    pos.peak_favorable_price = px
                gain_pct = (pos.peak_favorable_price - pos.entry_price) / pos.entry_price
                if gain_pct >= self.trail_activation_pct:
                    pos.trailing_active = True
                    pos.stop_loss = max(pos.stop_loss, pos.peak_favorable_price * (1.0 - self.trail_distance_pct))
                if bar_low <= pos.stop_loss:
                    closed_now.append(self.close_position(pos_id, pos.stop_loss, "stop_loss", ts))
                    continue
                if bar_high >= pos.take_profit:
                    closed_now.append(self.close_position(pos_id, pos.take_profit, "take_profit", ts))
                    continue
            else:
                if px < pos.peak_favorable_price or pos.peak_favorable_price == 0.0:
                    pos.peak_favorable_price = px
                gain_pct = (pos.entry_price - pos.peak_favorable_price) / pos.entry_price
                if gain_pct >= self.trail_activation_pct:
                    pos.trailing_active = True
                    pos.stop_loss = min(pos.stop_loss, pos.peak_favorable_price * (1.0 + self.trail_distance_pct))
                if bar_high >= pos.stop_loss:
                    closed_now.append(self.close_position(pos_id, pos.stop_loss, "stop_loss", ts))
                    continue
                if bar_low <= pos.take_profit:
                    closed_now.append(self.close_position(pos_id, pos.take_profit, "take_profit", ts))
                    continue

            held_minutes = (ts - pos.opened_at_utc).total_seconds() / 60.0
            if held_minutes >= self.max_hold_minutes:
                closed_now.append(self.close_position(pos_id, px, "max_hold_expired", ts))

        return closed_now

    def get_open_notional_map(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for pos in self.open_positions.values():
            px = self.last_prices.get(pos.symbol, pos.entry_price)
            out[pos.symbol] = out.get(pos.symbol, 0.0) + self._notional_usd(pos.symbol, pos.units, px)
        return out

    def get_equity(self) -> float:
        unrealized = sum(p.unrealized_pnl for p in self.open_positions.values())
        return float(self.cash_balance + unrealized)

    def snapshot(self) -> AccountSnapshot:
        unrealized = sum(p.unrealized_pnl for p in self.open_positions.values())
        realized = sum(t.net_pnl for t in self.closed_trades)
        equity = self.cash_balance + unrealized
        margin_used = sum(
            self._usd_to_account(v) for v in self.get_open_notional_map().values()
        ) / max(self.leverage_cap, 1.0)
        wins = sum(1 for t in self.closed_trades if t.won)
        wr = wins / len(self.closed_trades) if self.closed_trades else 0.0
        return AccountSnapshot(
            cash_balance=round(self.cash_balance, 2),
            equity=round(equity, 2),
            unrealized_pnl=round(unrealized, 2),
            realized_pnl=round(realized, 2),
            margin_used=round(margin_used, 2),
            free_margin=round(max(0.0, equity - margin_used), 2),
            open_positions_count=len(self.open_positions),
            total_trades=len(self.closed_trades),
            win_rate=round(wr, 4),
            account_currency=self.account_currency,
        )
