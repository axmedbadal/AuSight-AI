"""Forex & Gold Seasonality Agent: EOM rebalancing, overlap bias, Friday squaring, quarter-end USD."""

from __future__ import annotations

import calendar
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from ausight_ai.core.config import normalize_symbol

# Weekday bias per instrument (0=Mon .. 4=Fri): positive = bullish bias, negative = bearish bias
WEEKLY_SEASONAL_BIAS: dict[str, dict[int, float]] = {
    "XAU_USD": {0: 0.08, 1: 0.12, 2: 0.05, 3: 0.15, 4: 0.18},   # Gold often bid into weekend risk
    "EUR_USD": {0: -0.05, 1: 0.10, 2: 0.05, 3: 0.08, 4: -0.08},
    "GBP_USD": {0: -0.06, 1: 0.12, 2: 0.08, 3: 0.05, 4: -0.10},
    "USD_JPY": {0: 0.10, 1: 0.08, 2: -0.05, 3: 0.06, 4: -0.12},  # Friday carry unwind
    "AUD_USD": {0: 0.06, 1: 0.10, 2: 0.08, 3: 0.04, 4: -0.06},
}


class SeasonalityAgent:
    """Evaluates calendar, session overlap, Friday-close squaring, EOM, and quarter-end FX flows."""

    name = "SeasonalityAgent"
    committee = "Technical"

    def evaluate(
        self,
        df: pd.DataFrame,
        context: dict[str, Any] | None = None,
    ) -> tuple[str, float, str]:
        """Return ``(direction, confidence, reason)`` based on FX seasonality."""
        ctx = context or {}
        symbol = normalize_symbol(str(ctx.get("symbol", "EUR_USD")))
        now_utc: datetime = ctx.get("timestamp_utc") or self._extract_last_timestamp(df)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)

        wd = now_utc.weekday()
        hour = now_utc.hour
        score = WEEKLY_SEASONAL_BIAS.get(symbol, {}).get(wd, 0.0)
        notes: list[str] = [f"weekday_bias={score:+.2f}"]

        # London/NY overlap (13:00-17:00 UTC) amplifies trend/flow continuation
        if 13 <= hour < 17:
            score *= 1.35
            notes.append("london_ny_overlap")

        # End-of-month rebalancing (last 2 business days of month)
        last_day = calendar.monthrange(now_utc.year, now_utc.month)[1]
        is_eom = now_utc.day >= last_day - 2
        if is_eom:
            # Institutional EOM USD demand / gold rebalancing
            if symbol.startswith("USD_"):
                score += 0.22
            elif symbol.endswith("_USD"):
                score -= 0.18 if symbol != "XAU_USD" else 0.12
            notes.append("eom_rebalance")

        # Quarter-end USD funding demand (Mar, Jun, Sep, Dec last 3 days)
        if now_utc.month in (3, 6, 9, 12) and now_utc.day >= last_day - 3:
            if symbol.startswith("USD_"):
                score += 0.25
            else:
                score -= 0.20
            notes.append("quarter_end_usd_demand")

        # Friday-close position squaring (18:00-21:00 UTC): bias against recent short-term move
        if wd == 4 and 18 <= hour < 21 and df is not None and len(df) >= 12:
            recent_ret = float((df["close"].iloc[-1] - df["close"].iloc[-12]) / df["close"].iloc[-12])
            if abs(recent_ret) > 0.002:
                score += -0.28 if recent_ret > 0 else 0.28
                notes.append("friday_close_squaring")

        if score >= 0.18:
            conf = min(0.85, 0.45 + abs(score))
            return "BUY", float(conf), "; ".join(notes)
        if score <= -0.18:
            conf = min(0.85, 0.45 + abs(score))
            return "SELL", float(conf), "; ".join(notes)
        return "NEUTRAL", 0.35, "; ".join(notes)

    @staticmethod
    def _extract_last_timestamp(df: pd.DataFrame) -> datetime:
        if df is not None and not df.empty and "timestamp" in df.columns:
            ts = pd.to_datetime(df["timestamp"].iloc[-1], utc=True)
            dt: datetime = ts.to_pydatetime()
            return dt
        return datetime.now(timezone.utc)
