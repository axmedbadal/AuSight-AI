"""Regression tests for the 2026-12-20 audit fixes (AUDIT_REPORT.md H1-H5, M1-M9)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from circuit_breakers import CircuitBreakerManager
from monitoring_system.execution_engine import PaperTradingEngine
from risk_manager import RiskLimits, RiskManager


def test_consecutive_loss_breaker_releases_after_cooldown(app_config: dict) -> None:
    cb = CircuitBreakerManager(app_config)
    cb.calendar.clear_events()
    t0 = datetime(2026, 6, 10, 10, 0, tzinfo=timezone.utc)
    for _ in range(5):
        cb.record_trade_outcome(False, t0)
    assert "consecutive_losses" in cb.evaluate(now_utc=t0 + timedelta(minutes=30)).active_breakers
    # 4h cooldown elapsed -> breaker must release and counter must reset
    status = cb.evaluate(now_utc=t0 + timedelta(hours=5))
    assert "consecutive_losses" not in status.active_breakers
    assert cb._consecutive_losses == 0


def test_daily_and_weekly_equity_baselines_roll_with_period(app_config: dict) -> None:
    rm = RiskManager(app_config)
    rm.breakers.calendar.clear_events()
    day1 = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    rm.portfolio_monitor.update_equity(100000.0, day1)
    rm.portfolio_monitor.update_equity(96000.0, day1 + timedelta(hours=1))
    assert rm.portfolio_monitor.daily_pnl_pct == pytest.approx(-0.04)

    # Next trading day (Thursday): baseline re-anchors at the new day's opening equity
    day2 = datetime(2026, 6, 11, 0, 5, tzinfo=timezone.utc)
    rm.portfolio_monitor.update_equity(96000.0, day2)
    assert rm.portfolio_monitor.daily_pnl_pct == pytest.approx(0.0)
    # Weekly baseline still remembers Monday's anchor
    assert rm.portfolio_monitor.weekly_pnl_pct == pytest.approx(-0.04)


def test_risk_manager_correlated_exposure_is_margin_consistent(app_config: dict) -> None:
    t0 = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    limits = RiskLimits(max_correlated_exposure=0.02)  # 2% margin cap
    rm = RiskManager(app_config, limits=limits)
    rm.breakers.calendar.clear_events()

    # Fresh book: new XAU trade margin = 50000 / 30 = 1667 -> 1.67% < 2% -> approved
    fresh = rm.evaluate_trade("XAU_USD", "BUY", 2650.0, equity=100000.0, win_prob=0.60, now_utc=t0)
    assert fresh.approved is True

    # Existing XAU position adds another 833 margin -> cluster margin 2.5% > 2% -> rejected
    loaded = rm.evaluate_trade(
        "XAU_USD",
        "BUY",
        2650.0,
        equity=100000.0,
        win_prob=0.60,
        open_positions_notional={"XAU_USD": 25000.0},
        now_utc=t0,
    )
    assert loaded.approved is False
    assert any("Correlated exposure" in v for v in loaded.violations)


def test_usd_jpy_pip_value_converts_with_price(app_config: dict) -> None:
    engine = PaperTradingEngine(app_config)
    pnl_jpy, pips = engine._compute_pnl_usd("USD_JPY", "BUY", 100000.0, 152.0, 152.01)
    assert pips == pytest.approx(1.0)
    assert pnl_jpy == pytest.approx(1000.0 / 152.0, rel=1e-6)  # ~6.58 USD, not the stale 9.09
    pnl_eur, _ = engine._compute_pnl_usd("EUR_USD", "BUY", 100000.0, 1.085, 1.0851)
    assert pnl_eur == pytest.approx(10.0, rel=1e-6)


def test_mark_to_market_honours_bar_low_for_stop_loss(app_config: dict) -> None:
    engine = PaperTradingEngine(app_config)
    t0 = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
    engine.open_order("EUR_USD", "BUY", 10000.0, 1.1000, stop_loss=1.0950, take_profit=1.1200, now_utc=t0)
    closed = engine.mark_to_market(
        {"EUR_USD": 1.1000},
        now_utc=t0 + timedelta(minutes=15),
        highs={"EUR_USD": 1.1010},
        lows={"EUR_USD": 1.0940},
    )
    assert len(closed) == 1
    assert closed[0].exit_reason == "stop_loss"


def test_orchestrator_persists_closed_trade_and_feeds_breaker(app_config: dict) -> None:
    from trading_orchestrator import TradingOrchestrator

    orch = TradingOrchestrator(app_config)
    t0 = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
    pos = orch.paper_engine.open_order(
        "XAU_USD", "BUY", 10.0, 2650.0, stop_loss=2600.0, take_profit=2800.0, now_utc=t0
    )
    orch.db.save_paper_trade(
        {
            "trade_id": pos.position_id,
            "symbol": pos.symbol,
            "direction": pos.direction,
            "units": pos.units,
            "lots": pos.lots,
            "entry_price": pos.entry_price,
            "opened_at_utc": pos.opened_at_utc.isoformat(),
            "commission": pos.commission_paid,
            "status": "OPEN",
        }
    )
    closed = orch.paper_engine.mark_to_market(
        {"XAU_USD": 2650.0},
        now_utc=t0 + timedelta(minutes=15),
        lows={"XAU_USD": 2590.0},
    )
    assert len(closed) == 1
    orch._handle_closed_trades(closed, t0 + timedelta(minutes=15))

    persisted = orch.db.get_paper_trades(10)
    assert len(persisted) == 1
    assert persisted[0]["status"] == "CLOSED"
    assert persisted[0]["exit_price"] is not None
    assert persisted[0]["exit_reason"] == "stop_loss"
    assert orch.risk_manager.breakers._consecutive_losses == 1
