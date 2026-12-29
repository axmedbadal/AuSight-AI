"""Tests for agent P&L ledger, returns-based auto-disable, funding costs, and the equity kill-switch."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from adaptive_retraining import AdaptiveRetrainingMonitor
from backtester import BacktestConfig, Backtester, CustomStrategy
from data_collector import DataCollector
from db_layer import DatabaseManager
from risk_manager import PortfolioRiskMonitor, RiskManager


# ------------------------------------------------------------------ agent P&L ledger (db)
def test_agent_pnl_roundtrip_sqlite(app_config: dict) -> None:
    db = DatabaseManager(app_config)
    closed_ts = "2026-06-10T15:00:00+00:00"
    db.record_agent_pnl("MomentumAgent", "T1", "EUR_USD", "BUY", 12.5, True, closed_ts)
    db.record_agent_pnl("MomentumAgent", "T2", "EUR_USD", "SELL", -4.0, False, closed_ts)
    db.record_agent_pnl("MeanReversionAgent", "T3", "XAU_USD", "BUY", 30.0, True, closed_ts)
    rows = db.get_agent_pnl("MomentumAgent")
    assert len(rows) == 2
    assert {r["trade_id"] for r in rows} == {"T1", "T2"}
    assert sum(r["net_pnl"] for r in rows) == pytest.approx(8.5)
    all_rows = db.get_agent_pnl()
    assert len(all_rows) == 3
    db.record_agent_pnl("MomentumAgent", "T1", "EUR_USD", "BUY", 99.0, True, closed_ts)
    assert len(db.get_agent_pnl("MomentumAgent")) == 2
    assert [r for r in db.get_agent_pnl("MomentumAgent") if r["trade_id"] == "T1"][0]["net_pnl"] == pytest.approx(99.0)


def test_orchestrator_records_agent_pnl_on_closed_trade(app_config: dict) -> None:
    from trading_orchestrator import TradingOrchestrator

    orch = TradingOrchestrator(app_config)
    t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
    pos = orch.paper_engine.open_order("EUR_USD", "BUY", 10000.0, 1.10, stop_loss=1.09, take_profit=1.20, now_utc=t0)
    orch._position_supporters[pos.position_id] = ["MomentumAgent"]
    rec = orch.paper_engine.close_position(pos.position_id, 1.11, "manual", t0 + timedelta(minutes=5))
    orch._handle_closed_trades([rec], t0 + timedelta(minutes=5))
    rows = orch.db.get_agent_pnl("MomentumAgent")
    assert len(rows) == 1
    assert rows[0]["net_pnl"] == pytest.approx(rec.net_pnl, abs=1e-6)
    assert rows[0]["won"] is rec.won


# ------------------------------------------------------------------ returns-based auto-disable
def test_should_disable_agent_on_pnl_thresholds() -> None:
    mon = AdaptiveRetrainingMonitor({"agent_auto_disable": {"pnl_lookback_trades": 5, "pnl_disable_net": 0.0}})
    # Insufficient samples -> keep (fail-closed)
    assert mon.should_disable_agent_on_pnl([10.0, -20.0, 30.0]) is False
    # Exactly at lookback with negative cumulative -> disable
    assert mon.should_disable_agent_on_pnl([10.0, -20.0, 30.0, -25.0, -10.0]) is True
    # Exactly at lookback with positive cumulative -> keep
    assert mon.should_disable_agent_on_pnl([10.0, 20.0, 30.0, 5.0, 15.0]) is False
    # Disabled entirely when feature off
    off = AdaptiveRetrainingMonitor({"agent_auto_disable": {"enabled": False}})
    assert off.should_disable_agent_on_pnl([-5.0] * 40) is False


def test_enforce_agent_policy_disables_on_negative_pnl(app_config: dict) -> None:
    from trading_orchestrator import TradingOrchestrator

    app_config["agent_auto_disable"]["pnl_lookback_trades"] = 3
    orch = TradingOrchestrator(app_config)
    now = datetime(2026, 6, 10, 15, 0, tzinfo=timezone.utc)
    for i, pnl in enumerate([-50.0, -30.0, -20.0]):
        orch.db.record_agent_pnl("MomentumAgent", f"LOSS-{i}", "EUR_USD", "BUY", pnl, False, now.isoformat())
    perf = orch.signal_gen.council.performance["MomentumAgent"]
    perf.total_signals = 5  # below gate-pass sample threshold so only the P&L rule fires
    orch._enforce_agent_policy(now)
    assert perf.disabled is True
    assert "P&L" in perf.disabled_reason


# ------------------------------------------------------------------ funding / swap realism
def test_backtester_funding_cost_reduces_net_pnl(app_config: dict) -> None:
    df = DataCollector.generate_synthetic_ohlcv("XAU_USD", "15m", bars=400, seed=11)
    app_config["funding_costs"] = {}
    strat = CustomStrategy(lambda hist: "BUY")
    bt_off = Backtester(app_config, BacktestConfig(funding_enabled=False))
    bt_on = Backtester(
        app_config,
        BacktestConfig(funding_enabled=True, default_funding_long_bps_per_day=50.0),
    )
    res_off = bt_off.run(df, strat, symbol="XAU_USD")
    res_on = bt_on.run(df, strat, symbol="XAU_USD")
    assert res_off.trades and res_on.trades
    # First trade: identical sizing/gross, so net is reduced exactly by the funding cost.
    t_off, t_on = res_off.trades[0], res_on.trades[0]
    assert t_off["gross_pnl"] == pytest.approx(t_on["gross_pnl"])
    assert t_on["funding_cost"] > 0.0
    assert t_on["net_pnl"] == pytest.approx(t_off["net_pnl"] - t_on["funding_cost"], abs=1e-3)
    # Across the whole run, funding can only lower total net PnL.
    assert sum(t["net_pnl"] for t in res_on.trades) < sum(t["net_pnl"] for t in res_off.trades)


def test_backtester_funding_config_per_instrument(app_config: dict) -> None:
    app_config["funding_costs"] = {"XAU_USD": {"long_bps_per_day": 10.0, "short_bps_per_day": -5.0}}
    bt = Backtester(app_config, BacktestConfig(timeframe_minutes=1440))
    assert bt._funding_bps_per_day("XAU_USD", "BUY") == pytest.approx(10.0)
    assert bt._funding_bps_per_day("XAU_USD", "SELL") == pytest.approx(-5.0)
    assert bt._funding_bps_per_day("EUR_USD", "BUY") == pytest.approx(0.0)
    disabled = Backtester(
        app_config,
        BacktestConfig(funding_enabled=False, default_funding_long_bps_per_day=3.0),
    )
    assert disabled._funding_bps_per_day("XAU_USD", "BUY") == pytest.approx(0.0)


# ------------------------------------------------------------------ hard equity kill-switch
def test_portfolio_kill_switch_trips_and_halts() -> None:
    mon = PortfolioRiskMonitor(initial_equity=100000.0, hard_kill_dd_pct=0.15)
    mon.update_equity(120000.0)  # new peak = 120k
    assert mon.hard_kill_tripped is False
    mon.update_equity(103000.0)  # dd 14.2% -> below threshold
    assert mon.hard_kill_tripped is False
    mon.update_equity(101000.0)  # dd 15.8% -> trips
    assert mon.hard_kill_tripped is True
    mon.update_equity(119000.0)  # recovery must not re-arm
    assert mon.hard_kill_tripped is True


def test_risk_manager_rejects_after_kill_switch(app_config: dict) -> None:
    app_config["hard_kill_drawdown_pct"] = 0.10
    rm = RiskManager(app_config)
    now = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    rm.portfolio_monitor.update_equity(100000.0, now)
    rm.portfolio_monitor.update_equity(110000.0, now)  # new peak
    rm.portfolio_monitor.update_equity(98000.0, now + timedelta(minutes=30))  # dd 10.9% >= 10%
    rc = rm.evaluate_trade(
        "EUR_USD", "BUY", 1.10, equity=98000.0, win_prob=0.62, now_utc=now + timedelta(minutes=30)
    )
    assert rc.approved is False
    assert any("kill-switch" in v for v in rc.violations)

