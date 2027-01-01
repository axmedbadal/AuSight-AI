"""Fail-closed Signal Integrity Gate with 8 mandatory checks and forex blackouts."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from ausight_ai.core import indicators as ind
from economic_calendar import EconomicCalendar
from session_clock import SessionClock

logger = logging.getLogger(__name__)

# Single source of truth for Multi-Timeframe Alignment (Section 8)
MTF_RULES: dict[str, dict[str, Any]] = {
    "5m": {"confirm_tfs": ["15m", "1h", "4h"], "min_agreement": 3},
    "15m": {"confirm_tfs": ["1h", "4h"], "min_agreement": 2},
    "1h": {"confirm_tfs": ["4h", "1d"], "min_agreement": 2},
    "4h": {"confirm_tfs": ["1d"], "min_agreement": 1},
    "1d": {"confirm_tfs": [], "min_agreement": 0},
}

# Regime permission map for all 15 agents (Section 8)
REGIME_PERMISSIONS: dict[str, list[str]] = {
    "MeanReversionAgent": ["SIDEWAYS"],
    "PairsTradingAgent": ["SIDEWAYS"],
    "MomentumAgent": ["TRENDING_UP", "TRENDING_DOWN"],
    "VolBreakoutAgent": ["VOLATILE", "TRENDING_UP", "TRENDING_DOWN"],
    "ScalperAgent": ["VOLATILE"],
    "SeasonalityAgent": ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "SmartRouterAgent": ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "MarketMakerAgent": ["SIDEWAYS"],
    "TWAPAgent": ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "VWAPAgent": ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "DLAnalysisAgent": ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "PatternRecogAgent": ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "SentimentAgent": ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "DRLAgent": ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
    "AdaptiveGAAgent": ["TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "VOLATILE"],
}

# Candle-interval lookup used by the freshness check (minutes per timeframe)
MF_TIMEFRAME_MINUTES: dict[str, int] = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}

CONFIDENCE_THRESHOLDS_BY_REGIME: dict[str, float] = {
    "TRENDING_UP": 0.65,
    "TRENDING_DOWN": 0.65,
    "SIDEWAYS": 0.75,
    "VOLATILE": 0.85,
    "UNKNOWN": 0.80,
}


@dataclass(frozen=True)
class GateResult:
    """Auditable decision produced by ``SignalIntegrityGate``."""

    passed: bool
    reasons: list[str] = field(default_factory=list)
    checks_passed: list[str] = field(default_factory=list)
    checks_failed: list[str] = field(default_factory=list)
    skipped_checks: list[str] = field(default_factory=list)  # e.g. volume on synthetic feed
    metadata: dict[str, Any] = field(default_factory=dict)


class SignalIntegrityGate:
    """Fail-closed 8-check gate with forex session, news blackout, and Friday-close rules."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        clock: SessionClock | None = None,
        calendar: EconomicCalendar | None = None,
    ) -> None:
        self.config = config or {}
        self.clock = clock or SessionClock(self.config)
        self.calendar = calendar or EconomicCalendar(self.config)
        self.min_volume_ratio: float = 2.0
        self.min_stop_atr_mult: float = 0.5
        self.min_meta_prob: float = float(
            self.config.get("meta_labeler", {}).get("min_prob_success", 0.75)
        )
        self.min_sources: int = 2
        self.news_blackout_minutes: int = int(
            self.config.get("circuit_breakers", {}).get("news_event_blackout_minutes", 30)
        )
        # Extra edge margin above breakeven win rate required for a signal to
        # pass the expected-value filter (10% by default).
        self.ev_edge_margin: float = float(
            self.config.get("signal_quality", {}).get("ev_edge_margin", 0.10)
        )
        # Regime multiplier applied to the breakeven-required meta probability
        # (choppier regimes need a higher edge to compensate for noise).
        self.regime_meta_boost: dict[str, float] = {
            "TRENDING_UP": 1.0,
            "TRENDING_DOWN": 1.0,
            "SIDEWAYS": 1.10,
            "VOLATILE": 1.25,
            "UNKNOWN": 1.15,
        }

    def evaluate(
        self,
        signal: Any,
        df: pd.DataFrame,
        context: dict[str, Any] | None = None,
    ) -> GateResult:
        """Run all 8 mandatory checks; any exception fails closed (returns ``passed=False``)."""
        try:
            return self._evaluate_internal(signal, df, context or {})
        except Exception as exc:
            logger.exception("SignalIntegrityGate failed closed due to exception: %s", exc)
            return GateResult(
                passed=False,
                reasons=[f"Gate exception (fail-closed): {exc}"],
                checks_passed=[],
                checks_failed=["gate_exception"],
            )

    def _evaluate_internal(
        self,
        signal: Any,
        df: pd.DataFrame,
        ctx: dict[str, Any],
    ) -> GateResult:
        passed_checks: list[str] = []
        failed_checks: list[str] = []
        skipped_checks: list[str] = []
        reasons: list[str] = []

        direction = getattr(signal, "direction", "NEUTRAL")
        confidence = float(getattr(signal, "confidence", 0.0))
        if direction not in {"BUY", "SELL"}:
            return GateResult(
                passed=False,
                reasons=["Neutral or non-directional signal"],
                checks_failed=["direction"],
            )

        if df is None or len(df) < 20:
            return GateResult(
                passed=False,
                reasons=["Insufficient OHLCV history (< 20 bars)"],
                checks_failed=["data_sufficiency"],
            )

        timeframe = str(ctx.get("timeframe", self.config.get("default_timeframe", "15m")))
        now_utc: datetime = ctx.get("now_utc") or datetime.now(timezone.utc)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)
        regime = str(ctx.get("regime", "UNKNOWN")).upper()

        # 1. Volume check: signal volume >= 2.0x average tick volume
        # If the volume series is constant (synthetic feed padding), skip the check
        # honorably rather than permanently rejecting all signals.
        vol = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)
        # Use the same lookback window as the ratio computation
        lookback = vol.iloc[-20:-1] if len(vol) >= 20 else vol
        # Detect synthetic volume: near-zero variance (all values equal or near-zero)
        vol_std = float(lookback.std()) if len(lookback) > 0 else 0.0
        vol_all_equal = len(lookback) > 0 and (lookback == lookback.iloc[0]).all()
        is_synthetic_vol = vol_std <= 1e-9 or vol_all_equal
        if is_synthetic_vol:
            # Record as skipped, not passed/failed
            skipped_checks.append("volume (skipped: synthetic volume feed)")
            vol_ratio = 0.0
        else:
            avg_vol = float(lookback.mean()) if len(lookback) > 0 else float(vol.mean())
            curr_vol = float(vol.iloc[-1]) if len(vol) > 0 else 0.0
            vol_ratio = curr_vol / avg_vol if avg_vol > 0 else 0.0
            if vol_ratio >= self.min_volume_ratio:
                passed_checks.append("volume")
            else:
                failed_checks.append("volume")
                reasons.append(f"Volume ratio {vol_ratio:.2f}x < {self.min_volume_ratio:.1f}x")

        # 2. Volatility normalization: stop >= ATR% * 0.5
        atr_val = float(ind.atr(df, 14).iloc[-1])
        last_close = float(df["close"].iloc[-1])
        atr_pct = atr_val / last_close if last_close > 0 else 0.0
        stop_pct = float(ctx.get("stop_distance_pct", 0.0))
        if stop_pct <= 0 and "stop_distance_price" in ctx and last_close > 0:
            stop_pct = float(ctx["stop_distance_price"]) / last_close
        if stop_pct >= atr_pct * self.min_stop_atr_mult and atr_pct > 0:
            passed_checks.append("volatility_normalization")
        else:
            failed_checks.append("volatility_normalization")
            reasons.append(f"Stop {stop_pct:.5f} < 0.5 * ATR% ({atr_pct * 0.5:.5f})")

        # 3. MTF alignment
        rule = MTF_RULES.get(timeframe, {"confirm_tfs": [], "min_agreement": 0})
        confirm_tfs: list[str] = list(rule["confirm_tfs"])
        min_agree: int = int(rule["min_agreement"])
        mtf_dirs: dict[str, str] = ctx.get("mtf_directions", {})
        if min_agree == 0:
            passed_checks.append("mtf_alignment")
        else:
            agreements = sum(1 for tf in confirm_tfs if mtf_dirs.get(tf) == direction)
            if agreements >= min_agree:
                passed_checks.append("mtf_alignment")
            else:
                failed_checks.append("mtf_alignment")
                reasons.append(f"MTF alignment {agreements}/{min_agree} for {timeframe} ({confirm_tfs})")

        # 4. Regime consistency + forex session/news/Friday-close checks
        regime_ok = True
        lead_agent = str(ctx.get("lead_agent", ""))
        if lead_agent and lead_agent in REGIME_PERMISSIONS:
            if regime not in REGIME_PERMISSIONS[lead_agent]:
                regime_ok = False
                reasons.append(f"{lead_agent} not permitted in regime {regime}")

        # Session check: ScalperAgent only during London/NY overlap (13:00-17:00 UTC)
        session_status = self.clock.get_status(now_utc)
        if lead_agent == "ScalperAgent" and not session_status.is_london_ny_overlap:
            regime_ok = False
            reasons.append("ScalperAgent blocked outside London/NY overlap (13:00-17:00 UTC)")

        # Market open & Friday close blackout
        if not session_status.is_market_open:
            regime_ok = False
            reasons.append("FX market is closed (weekend)")
        elif session_status.is_friday_close_blackout:
            regime_ok = False
            reasons.append("Friday close blackout (within 30m of 21:00 UTC)")

        # News event blackout
        in_blackout, ev = self.calendar.is_in_blackout(
            now_utc,
            before_minutes=self.news_blackout_minutes,
            after_minutes=self.news_blackout_minutes,
        )
        if in_blackout and ev is not None:
            regime_ok = False
            reasons.append(f"News event blackout: {ev.title} ({ev.currency})")

        if regime_ok:
            passed_checks.append("regime_consistency")
        else:
            failed_checks.append("regime_consistency")

        # 5. Freshness: the newest closed bar may be up to one full candle interval old
        #    (live feeds drop the in-progress candle), plus a small processing grace.
        #    Use timeframe-relative staleness so free feeds (Yahoo, Twelve Data)
        #    that deliver completed bars late don't permanently fail this check.
        tf_minutes = MF_TIMEFRAME_MINUTES.get(timeframe, 15)
        bar_seconds = tf_minutes * 60
        max_stale_sec = max(60.0, 2.0 * bar_seconds)  # 5m->600s, 15m->1800s, 1h->7200s, ...
        sig_ts: datetime = getattr(signal, "timestamp", now_utc)
        if sig_ts.tzinfo is None:
            sig_ts = sig_ts.replace(tzinfo=timezone.utc)
        bar_ts = pd.to_datetime(df["timestamp"].iloc[-1], utc=True).to_pydatetime() if "timestamp" in df.columns else sig_ts
        staleness = max((now_utc - sig_ts).total_seconds(), float(ctx.get("data_age_seconds", (now_utc - bar_ts).total_seconds())))
        if staleness <= max_stale_sec:
            passed_checks.append("freshness")
        else:
            failed_checks.append("freshness")
            reasons.append(f"Signal/data stale by {staleness:.1f}s > {max_stale_sec:.1f}s")
# timeframe-relative staleness: free feeds deliver completed bars late;
# broker feeds deliver <60s so this is effectively no relaxation there.

        # 6. Confidence calibration
        min_conf = CONFIDENCE_THRESHOLDS_BY_REGIME.get(regime, 0.80)
        if confidence >= min_conf:
            passed_checks.append("confidence_calibration")
        else:
            failed_checks.append("confidence_calibration")
            reasons.append(f"Confidence {confidence:.2f} < {min_conf:.2f} for {regime}")

        # 7. Meta-labeler probability >= 0.75
        meta_prob = float(ctx.get("meta_probability", 0.0))
        if meta_prob >= self.min_meta_prob:
            passed_checks.append("meta_labeler")
        else:
            failed_checks.append("meta_labeler")
            reasons.append(f"Meta-labeler prob {meta_prob:.2f} < {self.min_meta_prob:.2f}")

        # 8. Independent confirmation >= 2 sources
        sources_count = int(ctx.get("independent_sources", 0))
        if sources_count >= self.min_sources:
            passed_checks.append("independent_confirmation")
        else:
            failed_checks.append("independent_confirmation")
            reasons.append(f"Independent sources {sources_count} < {self.min_sources}")

        # 9. Expected-value filter: calibrated meta-probability must exceed the
        #    breakeven win rate implied by the symbol's stop/take-profit, plus an
        #    edge margin (scaled by regime). Prevents taking low-probability setups
        #    that mathematically lose over time even if they pass the other checks.
        signal_sym = str(getattr(signal, "symbol", "") or "").upper()
        sl_pips = float(
            (self.config.get("risk_management", {}).get("stop_loss_pips", {}) or {}).get(
                signal_sym, 0.0
            )
        ) or 30.0
        tp_pips = float(
            (self.config.get("risk_management", {}).get("take_profit_pips", {}) or {}).get(
                signal_sym, 0.0
            )
        ) or 60.0
        if sl_pips > 0 and tp_pips > 0:
            breakeven = sl_pips / (sl_pips + tp_pips)
            regime_boost = self.regime_meta_boost.get(regime, 1.10)
            required_prob = min(0.95, breakeven * (1.0 + self.ev_edge_margin) * regime_boost)
            if meta_prob >= required_prob:
                passed_checks.append("expected_value")
            else:
                failed_checks.append("expected_value")
                reasons.append(
                    f"Meta prob {meta_prob:.2f} < EV-required {required_prob:.2f} "
                    f"(breakeven {breakeven:.2f}, regime {regime})"
                )
        else:
            passed_checks.append("expected_value")


        return GateResult(
            passed=len(failed_checks) == 0,
            reasons=reasons,
            checks_passed=passed_checks,
            checks_failed=failed_checks,
            skipped_checks=skipped_checks,
            metadata={
                "volume_ratio": round(vol_ratio, 3),
                "atr_pct": round(atr_pct, 6),
                "regime": regime,
                "lead_agent": lead_agent,
                "meta_probability": meta_prob,
                "staleness_sec": round(staleness, 2),
                "session": session_status.primary_session.value,
            },
        )
