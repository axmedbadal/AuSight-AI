"""Tests for SignalIntegrityGate (9 checks + FX blackouts), RiskManager, and CircuitBreakers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from circuit_breakers import CircuitBreakerManager
from economic_calendar import EconomicEvent
from risk_manager import MarketRiskCalculator, PositionSizer, RiskManager
from signal_integrity_gate import (
    CONFIDENCE_THRESHOLDS_BY_REGIME,
    MTF_RULES,
    REGIME_PERMISSIONS,
    SignalIntegrityGate,
)


def _passing_inputs(df: pd.DataFrame, now_utc: datetime | None = None):
    ts = now_utc or datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)  # Wed overlap, no NFP/FOMC
    frame = df.copy()
    frame["timestamp"] = pd.date_range(end=ts, periods=len(frame), freq="15min", tz="UTC")
    # Boost last bar tick volume >= 2.5x average
    frame.iloc[-1, frame.columns.get_loc("volume")] = float(frame["volume"].iloc[:-1].mean()) * 3.0
    sig = SimpleNamespace(direction="BUY", confidence=0.88, timestamp=ts)
    ctx = {
        "timeframe": "15m",
        "now_utc": ts,
        "regime": "TRENDING_UP",
        "lead_agent": "MomentumAgent",
        "stop_distance_pct": 0.01,
        "mtf_directions": {"1h": "BUY", "4h": "BUY", "1d": "BUY"},
        "meta_probability": 0.85,
        "independent_sources": 3,
        "data_age_seconds": 1.0,
    }
    return sig, frame, ctx


def test_gate_passes_when_all_9_checks_satisfied(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    sig, df, ctx = _passing_inputs(sample_ohlcv)
    res = gate.evaluate(sig, df, ctx)
    assert res.passed is True
    assert len(res.checks_passed) == 9
    assert res.checks_failed == []


def test_gate_fails_closed_on_exception(app_config: dict) -> None:
    gate = SignalIntegrityGate(app_config)
    # Passing invalid non-DataFrame triggers exception -> must fail closed, never raise
    res = gate.evaluate(SimpleNamespace(direction="BUY", confidence=0.99), "not_a_df", {})  # type: ignore[arg-type]
    assert res.passed is False


@pytest.mark.parametrize(
    "field_to_break,bad_val,expected_check",
    [
        ("meta_probability", 0.60, "meta_labeler"),
        ("independent_sources", 1, "independent_confirmation"),
        ("stop_distance_pct", 0.00001, "volatility_normalization"),
        ("data_age_seconds", 2000.0, "freshness"),
        ("mtf_directions", {"1h": "SELL", "4h": "NEUTRAL"}, "mtf_alignment"),
    ],
)
def test_gate_individual_check_rejections(
    field_to_break: str,
    bad_val: object,
    expected_check: str,
    app_config: dict,
    sample_ohlcv: pd.DataFrame,
) -> None:
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    sig, df, ctx = _passing_inputs(sample_ohlcv)
    ctx[field_to_break] = bad_val
    res = gate.evaluate(sig, df, ctx)
    assert res.passed is False
    assert expected_check in res.checks_failed


def test_gate_rejects_low_volume(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    sig, df, ctx = _passing_inputs(sample_ohlcv)
    df.iloc[-1, df.columns.get_loc("volume")] = 1.0  # << 2.0x avg
    res = gate.evaluate(sig, df, ctx)
    assert res.passed is False
    assert "volume" in res.checks_failed


# New tests for feed-aware gate behavior

def test_gate_skips_volume_on_constant_volume(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    """Gate should skip volume check on constant-volume (synthetic Yahoo) frames."""
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    sig, df, ctx = _passing_inputs(sample_ohlcv)
    # Set all volume values to the same constant (Yahoo padding behavior)
    df["volume"] = [100.0] * len(df)
    res = gate.evaluate(sig, df, ctx)
    # Should NOT have "volume" in failed_checks
    assert "volume" not in res.checks_failed
    # Should record it as skipped
    assert "volume (skipped: synthetic volume feed)" in res.skipped_checks
    # Should still be passed (or at least not failed due to volume)
    assert res.passed is True


def test_gate_fails_volume_on_real_below_threshold(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    """Gate should still FAIL volume check on real-volume frames below 2.0x."""
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    sig, df, ctx = _passing_inputs(sample_ohlcv)
    # Set volume to 1.0 which is below 2.0x average (avg will be ~3.0 with the boost in _passing_inputs)
    df.iloc[-1, df.columns.get_loc("volume")] = 1.0
    res = gate.evaluate(sig, df, ctx)
    assert res.passed is False
    assert "volume" in res.checks_failed


def test_freshness_passes_for_10min_old_15m_bar(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    """Freshness should pass for a 15m bar that is ~10 minutes old."""
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    sig, df, ctx = _passing_inputs(sample_ohlcv, now_utc=datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc))
    # Set data_age_seconds to ~600 seconds (10 minutes) for 15m timeframe
    # 15m -> max_stale_sec = max(60, 2*900) = 1800s, so 600s should pass
    ctx["data_age_seconds"] = 600.0
    res = gate.evaluate(sig, df, ctx)
    assert "freshness" in res.checks_passed
    assert res.passed is True


def test_freshness_fails_for_2hr_old_15m_bar(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    """Freshness should FAIL for a 15m bar that is ~2 hours old."""
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    sig, df, ctx = _passing_inputs(sample_ohlcv, now_utc=datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc))
    # Set data_age_seconds to ~7200 seconds (2 hours) for 15m timeframe
    # max_stale_sec = max(60, 2*900) = 1800s, so 7200s should fail
    ctx["data_age_seconds"] = 7200.0
    res = gate.evaluate(sig, df, ctx)
    assert "freshness" in res.checks_failed
    assert res.passed is False


@pytest.mark.parametrize("regime,threshold", list(CONFIDENCE_THRESHOLDS_BY_REGIME.items()))
def test_gate_confidence_calibration_thresholds(
    regime: str,
    threshold: float,
    app_config: dict,
    sample_ohlcv: pd.DataFrame,
) -> None:
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    sig, df, ctx = _passing_inputs(sample_ohlcv)
    ctx["regime"] = regime
    ctx["lead_agent"] = "SeasonalityAgent"
    sig.confidence = threshold - 0.05
    res = gate.evaluate(sig, df, ctx)
    assert "confidence_calibration" in res.checks_failed


def test_gate_blocks_scalper_outside_overlap(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    asian_dt = datetime(2026, 6, 10, 4, 0, tzinfo=timezone.utc)
    sig, df, ctx = _passing_inputs(sample_ohlcv, now_utc=asian_dt)
    ctx["regime"] = "VOLATILE"
    ctx["lead_agent"] = "ScalperAgent"
    sig.confidence = 0.90
    res = gate.evaluate(sig, df, ctx)
    assert res.passed is False
    assert "regime_consistency" in res.checks_failed


def test_gate_blocks_news_blackout_and_friday_close(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    ev_dt = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    gate.calendar.add_event(EconomicEvent("FOMC Rate Decision", "USD", "HIGH", ev_dt))
    sig, df, ctx = _passing_inputs(sample_ohlcv, now_utc=ev_dt)
    res = gate.evaluate(sig, df, ctx)
    assert res.passed is False
    assert "regime_consistency" in res.checks_failed

    gate.calendar.clear_events()
    fri_dt = datetime(2026, 6, 12, 20, 45, tzinfo=timezone.utc)
    sig2, df2, ctx2 = _passing_inputs(sample_ohlcv, now_utc=fri_dt)
    res2 = gate.evaluate(sig2, df2, ctx2)
    assert res2.passed is False
    assert "regime_consistency" in res2.checks_failed


@pytest.mark.parametrize("tf", list(MTF_RULES.keys()))
def test_mtf_rules_single_source_of_truth(tf: str) -> None:
    assert "confirm_tfs" in MTF_RULES[tf]
    assert "min_agreement" in MTF_RULES[tf]


@pytest.mark.parametrize("agent_name", list(REGIME_PERMISSIONS.keys()))
def test_regime_permissions_cover_all_15_agents(agent_name: str) -> None:
    assert len(REGIME_PERMISSIONS[agent_name]) >= 1


@pytest.mark.parametrize("symbol", ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"])
def test_risk_manager_approves_healthy_trade_and_computes_lots(symbol: str, app_config: dict) -> None:
    rm = RiskManager(app_config)
    rm.breakers.calendar.clear_events()
    px_map = {"XAU_USD": 2650.0, "EUR_USD": 1.085, "GBP_USD": 1.27, "USD_JPY": 152.0, "AUD_USD": 0.665}
    dt = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    rc = rm.evaluate_trade(symbol, "BUY", px_map[symbol], equity=100000.0, win_prob=0.62, now_utc=dt)
    assert rc.approved is True
    assert rc.recommended_size > 0
    assert rc.recommended_lots > 0
    assert rc.leverage_used <= 30.0
    assert rc.margin_required > 0


def test_risk_manager_rejects_excessive_drawdown_and_leverage(app_config: dict) -> None:
    rm = RiskManager(app_config)
    rm.breakers.calendar.clear_events()
    dt = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    rm.portfolio_monitor.peak_equity = 100000.0
    rc = rm.evaluate_trade("EUR_USD", "BUY", 1.085, equity=80000.0, now_utc=dt)  # 20% DD >= 15%
    assert rc.approved is False
    assert any("Drawdown" in v for v in rc.violations)


def test_risk_manager_weekend_var_surcharge() -> None:
    rets = np.linspace(-0.02, 0.02, 100)
    var_normal, _ = MarketRiskCalculator.historical_var_cvar(rets, weekend_gap_surcharge=0.0)
    var_fri, _ = MarketRiskCalculator.historical_var_cvar(rets, weekend_gap_surcharge=0.5)
    assert var_fri == pytest.approx(var_normal * 1.5)


def test_circuit_breakers_all_triggers(app_config: dict) -> None:
    cb = CircuitBreakerManager(app_config)
    cb.calendar.clear_events()
    t0 = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    assert cb.evaluate(daily_pnl_pct=-0.035, now_utc=t0).halted is True
    assert cb.evaluate(atr_zscore=2.5, now_utc=t0).halted is True
    assert cb.evaluate(now_utc=t0 + timedelta(hours=3)).halted is False

    for _ in range(5):
        cb.record_trade_outcome(False, now_utc=t0)
    assert "consecutive_losses" in cb.evaluate(now_utc=t0).active_breakers


def test_position_sizer_kelly_capped_at_025() -> None:
    assert PositionSizer.kelly_fraction(win_prob=0.99, win_loss_ratio=10.0, kelly_mult=0.5) == pytest.approx(0.25)
    assert PositionSizer.kelly_fraction(win_prob=0.20, win_loss_ratio=1.0, kelly_mult=0.5) == 0.0
