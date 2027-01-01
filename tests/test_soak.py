"""Tests for P1 soak infrastructure: candle persistence, runner, and read-only reports."""

from __future__ import annotations

import copy
import sqlite3
import sys
import threading
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from data_collector import CollectionResult, DataCollector
from db_layer import DatabaseManager
from scripts import run_soak, soak_report
from session_clock import SessionClock
from trading_orchestrator import TradingOrchestrator


def _candle_frame(symbol: str = "XAU_USD", bars: int = 8) -> pd.DataFrame:
    return DataCollector.generate_synthetic_ohlcv(
        symbol,
        "15m",
        bars=bars,
        seed=7,
        end_time_utc=datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc),
    )


def _signal(timestamp: datetime, symbol: str, gate_passed: bool, confidence: float) -> dict[str, Any]:
    return {
        "timestamp": timestamp.isoformat(),
        "symbol": symbol,
        "timeframe": "15m",
        "direction": "BUY",
        "confidence": confidence,
        "agreement_pct": 0.7,
        "regime": "TRENDING_UP",
        "meta_probability": 0.8,
        "gate_passed": gate_passed,
        "gate_reasons": [] if gate_passed else ["volume_surge"],
        "risk_approved": gate_passed,
        "risk_violations": [],
        "recommended_lots": 0.1 if gate_passed else 0.0,
        "metadata": {},
    }


def _closed_trade(trade_id: str, symbol: str, closed_at: datetime, net_pnl: float) -> dict[str, Any]:
    return {
        "trade_id": trade_id,
        "symbol": symbol,
        "direction": "BUY",
        "units": 1000.0,
        "lots": 0.01,
        "entry_price": 1.10,
        "exit_price": 1.11,
        "opened_at_utc": closed_at.isoformat(),
        "closed_at_utc": closed_at.isoformat(),
        "gross_pnl": net_pnl,
        "commission": 0.0,
        "slippage_cost": 0.0,
        "net_pnl": net_pnl,
        "pips": 10.0,
        "exit_reason": "tp",
        "status": "CLOSED",
    }


class _StaticCollector:
    """Offline collector stub returning a fixed real-source frame."""

    def __init__(self, df: pd.DataFrame, source: str = "yahoo") -> None:
        self.df = df
        self.source = source

    def collect_ohlcv(self, symbol: str, timeframe: str = "15m", count: int = 300) -> CollectionResult:
        return CollectionResult(
            symbol=symbol,
            timeframe=timeframe,
            source=self.source,
            data=self.df.copy(),
            spread_bps=1.0,
            fetched_at_utc=datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc),
        )


class _FailingCollector:
    """Offline collector stub that simulates all live providers failing."""

    def collect_ohlcv(self, symbol: str, timeframe: str = "15m", count: int = 300) -> CollectionResult:
        raise RuntimeError("all live feeds unavailable")


def test_save_candles_upserts_and_dedupes(app_config: dict[str, Any]) -> None:
    db = DatabaseManager(app_config)
    df = _candle_frame("XAU_USD", bars=10)

    assert db.save_candles("XAU_USD", "15m", df, "yahoo") == 10
    assert db.count_candles("XAU_USD", "15m") == 10
    assert db.count_candles("XAU_USD", "1h") == 0

    assert db.save_candles("XAU_USD", "15m", df, "yahoo") == 10
    assert db.count_candles("XAU_USD", "15m") == 10

    updated = df.copy()
    updated["close"] = updated["close"] + 0.25
    assert db.save_candles("XAU_USD", "15m", updated, "yahoo") == 10
    assert db.count_candles("XAU_USD", "15m") == 10

    with sqlite3.connect(app_config["database"]["db_path"]) as conn:
        distinct_ts = conn.execute(
            "SELECT COUNT(DISTINCT timestamp) FROM candles WHERE symbol = ? AND timeframe = ?",
            ("XAU_USD", "15m"),
        ).fetchone()[0]
        source_count = conn.execute(
            "SELECT COUNT(*) FROM candles WHERE source = 'yahoo'"
        ).fetchone()[0]
        latest_close = conn.execute(
            "SELECT close FROM candles WHERE timestamp = (SELECT MAX(timestamp) FROM candles)"
        ).fetchone()[0]

    assert distinct_ts == 10
    assert source_count == 10
    assert latest_close == pytest.approx(float(updated["close"].iloc[-1]))
    assert db.save_candles("XAU_USD", "15m", pd.DataFrame(), "yahoo") == 0


def test_timescaledb_candle_upsert_uses_batch_executemany(
    app_config: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: dict[str, Any] = {"closed": 0}

    class _FakeConn:
        async def executemany(self, sql: str, rows: list[tuple[Any, ...]]) -> None:
            calls["sql"] = sql
            calls["rows"] = rows

        async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any]:
            calls["count_sql"] = sql
            calls["count_args"] = args
            return {"n": len(calls.get("rows", []))}

        async def close(self) -> None:
            calls["closed"] += 1

    fake_asyncpg = types.ModuleType("asyncpg")

    async def _connect(url: str) -> _FakeConn:
        calls["url"] = url
        return _FakeConn()

    fake_asyncpg.connect = _connect  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "asyncpg", fake_asyncpg)

    cfg = copy.deepcopy(app_config)
    cfg["database"]["backend"] = "timescaledb"
    cfg["database"]["database_url"] = "postgresql://user:pass@localhost:5432/ausight"
    db = DatabaseManager(cfg)
    df = _candle_frame("XAU_USD", bars=4)

    assert db.save_candles("XAU_USD", "15m", df, "yahoo") == 4
    assert "ON CONFLICT (symbol, timeframe, timestamp) DO UPDATE" in calls["sql"]
    assert len(calls["rows"]) == 4
    assert isinstance(calls["rows"][0][2], datetime)
    assert db.count_candles("XAU_USD", "15m") == 4
    assert calls["count_args"] == ("XAU_USD", "15m")
    assert calls["closed"] >= 2


def test_orchestrator_cycle_completes_when_candle_persistence_fails(
    app_config: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    df = _candle_frame("EUR_USD", bars=180)
    # Ensure enough movement for feature engineering but no reliance on live network.
    now = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    df["timestamp"] = pd.date_range(end=now, periods=len(df), freq="15min", tz="UTC")
    orch = TradingOrchestrator(app_config, collector=_StaticCollector(df))
    orch.gate.calendar.clear_events()
    orch.risk_manager.breakers.calendar.clear_events()

    def _boom(*args: Any, **kwargs: Any) -> int:
        raise RuntimeError("simulated sqlite write failure")

    monkeypatch.setattr(orch.db, "save_candles", _boom)
    outcome = orch.run_symbol_cycle(
        symbol="EUR_USD",
        timeframe="15m",
        mtf_frames={"1h": df.copy(), "4h": df.copy(), "1d": df.copy()},
        extra_context={"now_utc": now, "meta_probability": 0.6, "independent_sources": 2},
    )

    assert outcome.data_source == "yahoo"
    assert outcome.bundle.gate_result is not None
    signals = orch.db.get_recent_signals(5)
    assert len(signals) == 1
    assert signals[0]["symbol"] == "EUR_USD"
    forensics = orch.db.get_forensics(10)
    assert any(
        event["stage"] == "candle_persistence" and event["decision"] == "ERROR"
        for event in forensics
    )


def test_orchestrator_never_persists_synthetic_candles(app_config: dict[str, Any]) -> None:
    now = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    orch = TradingOrchestrator(app_config, collector=_FailingCollector())
    orch.gate.calendar.clear_events()
    orch.risk_manager.breakers.calendar.clear_events()

    outcome = orch.run_symbol_cycle(
        symbol="EUR_USD",
        timeframe="15m",
        allow_synthetic_fallback=True,
        bars=180,
        extra_context={"now_utc": now, "meta_probability": 0.6, "independent_sources": 2},
    )

    assert outcome.data_source == "synthetic"
    assert orch.db.count_candles("EUR_USD", "15m") == 0


def test_soak_report_seeded_db_is_read_only_and_writes_markdown(
    app_config: dict[str, Any], tmp_path: Path
) -> None:
    db = DatabaseManager(app_config)
    now = datetime(2026, 6, 10, 15, 0, tzinfo=timezone.utc)
    range_df = _candle_frame("XAU_USD", bars=24)
    db.save_candles("XAU_USD", "15m", range_df, "yahoo")
    synthetic_df = _candle_frame("EUR_USD", bars=1)
    db.save_candles("EUR_USD", "15m", synthetic_df, "synthetic")

    db.save_signal(_signal(now, "XAU_USD", True, 0.84))
    db.save_signal(_signal(now, "XAU_USD", False, 0.63))
    db.save_signal(_signal(now, "XAU_USD", False, 0.58))
    db.log_forensics(
        "XAU_USD",
        "signal_integrity_gate",
        "REJECTED",
        ["volume_surge", "confidence_band"],
        timestamp=now.isoformat(),
    )
    db.log_forensics(
        "XAU_USD",
        "soak_collection",
        "SKIPPED",
        ["Collection failed"],
        timestamp=now.isoformat(),
    )
    db.save_paper_trade(_closed_trade("T1", "XAU_USD", now, 100.0))
    db.save_paper_trade(_closed_trade("T2", "XAU_USD", now, -50.0))
    db.save_paper_trade(_closed_trade("T3", "EUR_USD", now, -25.0))
    db.save_paper_trade(
        {
            "trade_id": "T4",
            "symbol": "XAU_USD",
            "direction": "SELL",
            "units": 1000.0,
            "lots": 0.01,
            "entry_price": 1.10,
            "opened_at_utc": now.isoformat(),
            "status": "OPEN",
        }
    )

    db_path = Path(app_config["database"]["db_path"])
    before = db_path.read_bytes()
    report = soak_report.build_report(db_path, app_config, now_utc=now, weekly=True)
    assert db_path.read_bytes() == before

    xau = next(row for row in report["coverage"] if row["symbol"] == "XAU_USD")
    eur = next(row for row in report["coverage"] if row["symbol"] == "EUR_USD")
    assert xau["count"] == 24
    assert xau["sources"] == {"yahoo": 24}
    assert xau["staleness_bars"] == pytest.approx(2.0)
    assert eur["sources"] == {"synthetic": 1}

    signals = report["signals"]
    assert signals["total"] == 3
    assert signals["passed"] == 1
    assert signals["rejected"] == 2
    assert signals["pass_rate"] == pytest.approx(100.0 / 3.0)
    assert signals["confidence"]["accepted"]["median"] == pytest.approx(0.84)
    assert signals["confidence"]["rejected"]["min"] == pytest.approx(0.58)
    assert dict(signals["rejection_reasons"])["volume_surge"] == 1

    trades = report["paper_trades"]
    assert trades["total"] == 4
    assert trades["closed"] == 3
    assert trades["open"] == 1
    assert trades["win_rate"] == pytest.approx(100.0 / 3.0)
    assert trades["cumulative_pnl"] == pytest.approx(25.0)
    assert trades["max_drawdown"] == pytest.approx(75.0)
    assert trades["by_symbol"] == {"EUR_USD": 1, "XAU_USD": 3}

    health = report["system_health"]
    assert health["feed_health_events"] == 1
    assert len(health["last_forensics"]) == 2

    weekly = report["weekly"]
    assert weekly is not None
    assert len(weekly["matrix"]) >= 5
    assert all(row["expected"] > 0 for row in weekly["matrix"])
    assert any("synthetic" in item for item in weekly["anomalies"])
    assert weekly["verdict"].startswith("SOAK DEGRADED")

    console = soak_report.render_console(report)
    assert "Gate pass rate healthy band: 5-20%" in console
    assert "SOAK DEGRADED" in console
    assert "Weekly integrity drill" in console or "WEEKLY INTEGRITY DRILL" in console

    out_path = soak_report.write_markdown(report, tmp_path / "reports")
    assert out_path.name == "soak_report_20260610.md"
    md = out_path.read_text(encoding="utf-8")
    assert "## 5. Weekly integrity drill" in md
    assert "**Verdict:** SOAK DEGRADED" in md


def test_run_soak_skips_when_market_closed(app_config: dict[str, Any]) -> None:
    cfg = copy.deepcopy(app_config)
    lines: list[str] = []
    called = False

    def _factory(config: dict[str, Any]) -> Any:
        nonlocal called
        called = True
        raise AssertionError("orchestrator must not be built on closed market")

    args = run_soak.build_parser().parse_args(["--interval-min", "15", "--max-cycles", "1"])
    rc = run_soak.run_soak(
        args,
        cfg,
        stop_event=threading.Event(),
        clock=SessionClock(cfg),
        orchestrator_factory=_factory,
        now_fn=lambda: datetime(2026, 6, 6, 12, 0, tzinfo=timezone.utc),  # Saturday
        sleep_fn=lambda _seconds: None,
        print_fn=lines.append,
    )

    assert rc == 0
    assert called is False
    output = "\n".join(lines)
    assert "market closed, skipping" in output
    assert f"db: {cfg['database']['db_path']}" in output
    assert "interval: 15 min" in output
    assert "python:" in output and "pid:" in output


def test_run_soak_logs_collection_failure_and_continues(app_config: dict[str, Any]) -> None:
    cfg = copy.deepcopy(app_config)
    cfg["fx_universe"] = ["EUR_USD"]
    lines: list[str] = []
    db = DatabaseManager(cfg)

    class _FailingOrchestrator:
        def __init__(self) -> None:
            self.db = db

        def run_symbol_cycle(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("Yahoo HTTP 503")

    args = run_soak.build_parser().parse_args(["--interval-min", "15", "--max-cycles", "1"])
    rc = run_soak.run_soak(
        args,
        cfg,
        stop_event=threading.Event(),
        clock=SessionClock(cfg),
        orchestrator_factory=lambda _cfg: _FailingOrchestrator(),
        now_fn=lambda: datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc),
        sleep_fn=lambda _seconds: None,
        print_fn=lines.append,
    )

    assert rc == 0
    output = "\n".join(lines)
    assert "collection failed" in output
    assert "stopped cleanly after 1 cycle(s)" in output
    events = db.get_forensics(5)
    assert events[0]["stage"] == "soak_collection"
    assert events[0]["decision"] == "SKIPPED"


def test_run_soak_interval_validation() -> None:
    with pytest.raises(ValueError, match="unbounded"):
        run_soak.validate_interval(1, 0)
    with pytest.raises(ValueError, match="1-60"):
        run_soak.validate_interval(61, 1)
    run_soak.validate_interval(1, 3)
    run_soak.validate_interval(15, 0)
