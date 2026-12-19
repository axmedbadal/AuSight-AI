"""Tests for PaperTradingEngine, accounting invariants, DatabaseManager, and Backtester."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from backtester import BacktestConfig, Backtester, CustomStrategy, MACDStrategy, RSIStrategy, SMAStrategy
from db_layer import DatabaseManager
from monitoring_system.execution_engine import PaperTradingEngine
from pair_report_generator import PairReportGenerator
from report_writer import ReportWriter
from slippage_model import AdaptiveSlippageModel


@pytest.mark.parametrize("symbol", ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"])
def test_paper_engine_open_and_close_accounting_invariant(symbol: str, app_config: dict) -> None:
    engine = PaperTradingEngine(app_config)
    entry_map = {"XAU_USD": 2650.0, "EUR_USD": 1.085, "GBP_USD": 1.27, "USD_JPY": 152.0, "AUD_USD": 0.665}
    px = entry_map[symbol]
    pos = engine.open_order(
        symbol=symbol,
        direction="BUY",
        units=10000.0 if symbol != "XAU_USD" else 10.0,
        mid_price=px,
        stop_loss=px * 0.99,
        take_profit=px * 1.02,
    )
    assert pos.symbol == symbol
    assert len(engine.open_positions) == 1

    rec = engine.close_position(pos.position_id, mid_price=px * 1.02, exit_reason="manual")
    assert len(engine.open_positions) == 0
    assert len(engine.closed_trades) == 1
    assert rec.gross_pnl > 0
    # Equity invariant: cash_balance == initial_capital + net_pnl
    assert engine.cash_balance == pytest.approx(engine.initial_capital + rec.net_pnl, abs=0.05)


@pytest.mark.property
@pytest.mark.parametrize("seed", list(range(25)))
def test_property_pnl_and_cash_accounting_invariant(seed: int, app_config: dict) -> None:
    """Randomized sequence of paper trades must always satisfy cash_balance == initial + sum(net_pnl)."""
    rng = np.random.default_rng(seed)
    engine = PaperTradingEngine(app_config)
    symbols = ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"]
    base_px = {"XAU_USD": 2650.0, "EUR_USD": 1.085, "GBP_USD": 1.27, "USD_JPY": 152.0, "AUD_USD": 0.665}

    for _step in range(8):
        sym = symbols[int(rng.integers(0, len(symbols)))]
        direction = "BUY" if rng.random() > 0.5 else "SELL"
        px = base_px[sym] * (1.0 + rng.normal(0.0, 0.002))
        units = 10.0 if sym == "XAU_USD" else 10000.0
        pos = engine.open_order(sym, direction, units, px, px * 0.95, px * 1.05)
        exit_px = px * (1.0 + rng.normal(0.0, 0.003))
        engine.close_position(pos.position_id, exit_px, exit_reason="sim")

    total_net = sum(t.net_pnl for t in engine.closed_trades)
    assert engine.cash_balance == pytest.approx(engine.initial_capital + total_net, abs=0.25)
    assert engine.snapshot().open_positions_count == 0


def test_paper_engine_trailing_stop_and_tp_exit(app_config: dict) -> None:
    engine = PaperTradingEngine(app_config)
    t0 = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
    pos = engine.open_order("EUR_USD", "BUY", 10000.0, 1.1000, stop_loss=1.0950, take_profit=1.1200, now_utc=t0)
    # Move past trail_activation_pct (0.004 -> ~1.105)
    engine.mark_to_market({"EUR_USD": 1.1080}, now_utc=t0 + timedelta(minutes=15))
    assert pos.trailing_active is True
    # Trigger TP
    closed = engine.mark_to_market({"EUR_USD": 1.1210}, now_utc=t0 + timedelta(minutes=30))
    assert len(closed) == 1
    assert closed[0].exit_reason == "take_profit"


def test_slippage_model_caps_at_25_bps(app_config: dict) -> None:
    sm = AdaptiveSlippageModel(app_config)
    est = sm.estimate("XAU_USD", "BUY", 2650.0, notional_usd=500000.0, equity=10000.0)
    assert est.slippage_bps <= 25.0
    assert est.fill_price > 2650.0


def test_database_manager_sqlite_wal_and_forensics(app_config: dict) -> None:
    db = DatabaseManager(app_config)
    assert db.backend == "sqlite"
    sig_id = db.save_signal(
        {
            "symbol": "XAU_USD",
            "timeframe": "15m",
            "direction": "BUY",
            "confidence": 0.82,
            "agreement_pct": 0.73,
            "regime": "TRENDING_UP",
            "meta_probability": 0.80,
            "gate_passed": False,
            "gate_reasons": ["Volume ratio 1.1x < 2.0x"],
            "risk_approved": False,
            "risk_violations": ["Blocked by gate"],
        }
    )
    assert sig_id > 0
    db.log_forensics("XAU_USD", "signal_integrity_gate", "REJECTED", ["Volume ratio 1.1x < 2.0x"])
    signals = db.get_recent_signals(10)
    forensics = db.get_forensics(10)
    assert len(signals) == 1
    assert signals[0]["gate_passed"] is False
    assert forensics[0]["decision"] == "REJECTED"


def test_database_manager_prepares_sqlite_schema_with_timescaledb_config(app_config: dict) -> None:
    """Synchronous SQLite helpers must work even when TimescaleDB env overrides are present."""
    cfg = dict(app_config)
    cfg["database"] = dict(app_config["database"])
    cfg["database"]["backend"] = "timescaledb"
    cfg["database"]["database_url"] = "postgresql://user:pass@localhost:5432/ausight"
    db = DatabaseManager(cfg)
    assert db.backend == "timescaledb"
    db.log_forensics("XAU_USD", "signal_integrity_gate", "REJECTED", ["test"])
    assert len(db.get_forensics(5)) == 1


@pytest.mark.parametrize("strategy_cls", [SMAStrategy, RSIStrategy, MACDStrategy])
def test_backtester_produces_all_16_metrics(strategy_cls, app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    bt = Backtester(app_config, BacktestConfig())
    res = bt.run(sample_ohlcv, strategy_cls(), symbol="EUR_USD")
    metrics_dict = asdict(res.metrics)
    assert len(metrics_dict) == 16
    assert all(np.isfinite(v) for v in metrics_dict.values())


def test_backtester_zero_look_ahead_bias(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    """Mutating bars after idx 120 must not change trades opened/closed before idx 120."""
    df_a = sample_ohlcv.copy()
    df_b = sample_ohlcv.copy()
    df_b.loc[130:, ["open", "high", "low", "close"]] *= 2.0

    bt = Backtester(app_config)
    res_a = bt.run(df_a, RSIStrategy(oversold=45, overbought=55), symbol="EUR_USD")
    res_b = bt.run(df_b, RSIStrategy(oversold=45, overbought=55), symbol="EUR_USD")

    early_a = [t for t in res_a.trades if t["exit_idx"] < 125]
    early_b = [t for t in res_b.trades if t["exit_idx"] < 125]
    assert early_a == early_b


def test_report_writer_and_pair_report_generator(app_config: dict, universe_ohlcv: dict[str, pd.DataFrame]) -> None:
    bt = Backtester(app_config)
    res = bt.run(universe_ohlcv["XAU_USD"], CustomStrategy(lambda d: "BUY" if len(d) % 20 == 0 else "NEUTRAL"), "XAU_USD")
    writer = ReportWriter(app_config["output_dir"])
    j_path, m_path = writer.write_backtest_report([res])
    assert j_path.exists()
    assert m_path.exists()

    prg = PairReportGenerator()
    summary = prg.generate(universe_ohlcv, {"XAU_USD": res})
    assert "XAU_USD" in summary["instruments"]
    assert "correlation_matrix" in summary
