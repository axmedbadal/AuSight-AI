"""Circuit breakers for daily loss, consecutive losses, ATR spikes, news blackouts, and weekend gap."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from economic_calendar import EconomicCalendar
from session_clock import SessionClock


@dataclass
class BreakerStatus:
    """Evaluated state of all circuit breakers."""

    halted: bool
    active_breakers: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    resume_at_utc: datetime | None = None


class CircuitBreakerManager:
    """7-layer forex & gold circuit breaker engine (fail-closed)."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        clock: SessionClock | None = None,
        calendar: EconomicCalendar | None = None,
    ) -> None:
        self.config = config or {}
        cb_cfg = self.config.get("circuit_breakers", {})
        self.consecutive_losses_halt: int = int(cb_cfg.get("consecutive_losses_halt", 5))
        self.daily_loss_halt_pct: float = float(cb_cfg.get("daily_loss_halt_pct", 0.02))
        self.news_blackout_minutes: int = int(cb_cfg.get("news_event_blackout_minutes", 30))
        self.weekend_gap_protection: bool = bool(cb_cfg.get("weekend_gap_protection", True))
        self.min_trailing_wr: float = float(cb_cfg.get("min_trailing_win_rate", 0.30))

        self.clock = clock or SessionClock(self.config)
        self.calendar = calendar or EconomicCalendar(self.config)

        self._consecutive_losses: int = 0
        self._cooldown_until: dict[str, datetime] = {}

    def record_trade_outcome(self, won: bool, now_utc: datetime | None = None) -> None:
        ts = now_utc or datetime.now(timezone.utc)
        if won:
            self._consecutive_losses = 0
        else:
            self._consecutive_losses += 1
            if self._consecutive_losses >= self.consecutive_losses_halt:
                self._cooldown_until["consecutive_losses"] = ts + timedelta(hours=4)

    def evaluate(
        self,
        daily_pnl_pct: float = 0.0,
        trailing_win_rate: float | None = None,
        trailing_trades: int = 0,
        atr_zscore: float = 0.0,
        now_utc: datetime | None = None,
    ) -> BreakerStatus:
        """Evaluate all 7 breakers; returns ``halted=True`` if any entry-blocking breaker triggers."""
        ts = SessionClock.ensure_utc(now_utc)
        active: list[str] = []
        reasons: list[str] = []
        warnings: list[str] = []
        resume_times: list[datetime] = []

        # 1. Daily loss limit (2% default -> resume next UTC trading day)
        if daily_pnl_pct <= -abs(self.daily_loss_halt_pct):
            active.append("daily_loss")
            reasons.append(f"Daily loss {daily_pnl_pct:.2%} <= -{self.daily_loss_halt_pct:.2%}")
            next_day = datetime(ts.year, ts.month, ts.day, tzinfo=timezone.utc) + timedelta(days=1)
            resume_times.append(next_day)

        # 2. Consecutive losses (5 -> 4 hours, counter resets once cooldown expires)
        consec_until = self._cooldown_until.get("consecutive_losses")
        if consec_until is not None and ts >= consec_until:
            self._cooldown_until.pop("consecutive_losses", None)
            self._consecutive_losses = 0
            consec_until = None
        if self._consecutive_losses >= self.consecutive_losses_halt or (consec_until and ts < consec_until):
            active.append("consecutive_losses")
            reasons.append(f"Consecutive losses={self._consecutive_losses} >= {self.consecutive_losses_halt}")
            if consec_until:
                resume_times.append(consec_until)

        # 3. Trailing win rate (48h cooldown if triggered with >=20 trades)
        wr_until = self._cooldown_until.get("trailing_win_rate")
        if trailing_trades >= 20 and trailing_win_rate is not None and trailing_win_rate < self.min_trailing_wr:
            self._cooldown_until["trailing_win_rate"] = ts + timedelta(hours=48)
            wr_until = self._cooldown_until["trailing_win_rate"]
        if wr_until and ts < wr_until:
            active.append("trailing_win_rate")
            reasons.append(f"Trailing win rate below {self.min_trailing_wr:.0%} (48h halt)")
            resume_times.append(wr_until)

        # 4. ATR spike (2-sigma -> 2 hours)
        atr_until = self._cooldown_until.get("atr_spike")
        if atr_zscore >= 2.0:
            self._cooldown_until["atr_spike"] = ts + timedelta(hours=2)
            atr_until = self._cooldown_until["atr_spike"]
        if atr_until and ts < atr_until:
            active.append("atr_spike")
            reasons.append(f"ATR volatility spike ({atr_zscore:.2f} sigma >= 2.0)")
            resume_times.append(atr_until)

        # 5. News event blackout (30m before/after)
        in_news, ev = self.calendar.is_in_blackout(
            ts,
            before_minutes=self.news_blackout_minutes,
            after_minutes=self.news_blackout_minutes,
        )
        if in_news and ev is not None:
            active.append("news_event_blackout")
            reasons.append(f"High-impact event blackout: {ev.title} ({ev.currency})")
            resume_times.append(ev.timestamp_utc + timedelta(minutes=self.news_blackout_minutes))

        # 6. Weekend gap risk (Friday 20:30 UTC -> Sunday 17:00 ET / 22:00 UTC)
        status = self.clock.get_status(ts)
        if self.weekend_gap_protection and (not status.is_market_open or status.is_friday_close_blackout):
            active.append("weekend_gap_risk")
            reasons.append("weekend_gap_warning: FX market closed or within 30m of Friday close")
            warnings.append("weekend_gap_warning")

        # 7. Session open volatility (first 5 min of London/NY open)
        if status.is_session_open_volatility:
            active.append("session_open_volatility")
            reasons.append("First 5 minutes of London/NY session open")

        return BreakerStatus(
            halted=bool(active),
            active_breakers=active,
            reasons=reasons,
            warnings=warnings,
            resume_at_utc=max(resume_times) if resume_times else None,
        )
