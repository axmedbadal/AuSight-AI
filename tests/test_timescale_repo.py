"""Tests for the TimescaleDB async repository and sync-helper routing with SQLite fallback."""

from __future__ import annotations

import asyncio
import json
import sys
import types
from datetime import datetime, timezone
from typing import Any

import pytest

from db_layer import DatabaseManager


class _FakePGConn:
    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state

    async def execute(self, sql: str, *args: Any) -> str:
        self.state["executed"].append((sql, args))
        if self.state.get("fail_extension") and "CREATE EXTENSION" in sql:
            raise RuntimeError("extension timescaledb is not available")
        return "OK"

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        self.state["executed"].append((sql, args))
        return self.state.get("fetchrow_result")

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.state["executed"].append((sql, args))
        if "FROM signals" in sql:
            return self.state.get("signal_rows", [])
        if "FROM forensics_events" in sql:
            return self.state.get("forensics_rows", [])
        if "FROM paper_trades" in sql:
            return self.state.get("trade_rows", [])
        if "FROM agent_performance" in sql:
            return self.state.get("agent_rows", [])
        return []

    async def close(self) -> None:
        self.state["closed"] += 1


def _install_fake_asyncpg(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"executed": [], "connects": 0, "closed": 0, "fail": False}

    module = types.ModuleType("asyncpg")

    async def connect(url: str) -> _FakePGConn:
        state["connects"] += 1
        if state["fail"]:
            raise OSError("timescaledb unavailable")
        state["url"] = url
        return _FakePGConn(state)

    module.connect = connect  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "asyncpg", module)
    return state


def _pg_config(app_config: dict[str, Any]) -> dict[str, Any]:
    app_config["database"]["backend"] = "timescaledb"
    app_config["database"]["database_url"] = "postgresql://user:pass@localhost:5432/ausight"
    return app_config


def test_init_timescaledb_creates_all_tables(monkeypatch: pytest.MonkeyPatch, app_config: dict[str, Any]) -> None:
    state = _install_fake_asyncpg(monkeypatch)
    db = DatabaseManager(_pg_config(app_config))
    assert db.backend == "timescaledb"
    asyncio.run(db.init_timescaledb())
    sql_text = "\n".join(sql for sql, _ in state["executed"])
    for table in ("candles", "signals", "forensics_events", "paper_trades", "agent_performance", "macro_cache"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql_text
    assert "create_hypertable('signals'" in sql_text
    assert db.timescale_extension_enabled is True
    assert state["closed"] >= 1


def test_init_timescaledb_plain_postgres_fallback_without_extension(
    monkeypatch: pytest.MonkeyPatch, app_config: dict[str, Any]
) -> None:
    state = _install_fake_asyncpg(monkeypatch)
    state["fail_extension"] = True
    db = DatabaseManager(_pg_config(app_config))
    asyncio.run(db.init_timescaledb())
    sql_text = "\n".join(sql for sql, _ in state["executed"])
    for table in ("candles", "signals", "forensics_events", "paper_trades", "agent_performance", "macro_cache"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql_text
    assert "create_hypertable" not in sql_text
    assert db.timescale_extension_enabled is False
    assert db.backend == "timescaledb"
    assert state["closed"] >= 1


def test_async_repository_writes_and_reads(monkeypatch: pytest.MonkeyPatch, app_config: dict[str, Any]) -> None:
    state = _install_fake_asyncpg(monkeypatch)
    db = DatabaseManager(_pg_config(app_config))
    state["fetchrow_result"] = {"id": 77}
    record = {
        "timestamp": "2026-06-10T14:30:00+00:00",
        "symbol": "EUR_USD",
        "timeframe": "15m",
        "direction": "BUY",
        "confidence": 0.8,
        "agreement_pct": 0.7,
        "regime": "TRENDING_UP",
        "meta_probability": 0.9,
        "gate_passed": True,
        "gate_reasons": [],
        "risk_approved": True,
        "risk_violations": [],
        "recommended_lots": 0.1,
        "metadata": {"lead_agent": "MomentumAgent"},
    }
    assert asyncio.run(db.async_save_signal(record)) == 77
    asyncio.run(db.async_log_forensics("EUR_USD", "gate", "REJECTED", ["reason"], {"x": 1}))
    asyncio.run(db.async_save_paper_trade({"trade_id": "T1", "symbol": "EUR_USD", "direction": "BUY", "units": 1000.0, "lots": 0.01, "entry_price": 1.1, "opened_at_utc": "2026-06-10T14:30:00+00:00"}))
    asyncio.run(db.async_upsert_agent_performance({"agent_name": "A1", "total_signals": 3, "wins": 2, "losses": 1, "disabled": False}))
    asyncio.run(db.async_save_macro_cache({"dxy_level": 104.2}))
    executed_sql = [sql for sql, _ in state["executed"]]
    assert any("INSERT INTO signals" in s for s in executed_sql)
    assert any("INSERT INTO forensics_events" in s for s in executed_sql)
    assert any("INSERT INTO paper_trades" in s and "ON CONFLICT" in s for s in executed_sql)
    assert any("INSERT INTO agent_performance" in s for s in executed_sql)
    assert any("INSERT INTO macro_cache" in s for s in executed_sql)
    # asyncpg requires real datetime objects (not ISO strings) for timestamptz params.
    def _params(marker: str, clause: str = "INSERT") -> tuple[Any, ...]:
        for sql, args in state["executed"]:
            if clause in sql and marker in sql:
                return args
        raise AssertionError(f"no {clause} for {marker}")

    assert isinstance(_params("INSERT INTO signals")[0], datetime)
    assert isinstance(_params("INSERT INTO forensics_events")[0], datetime)
    trade_args = _params("INSERT INTO paper_trades")
    assert isinstance(trade_args[7], datetime) and trade_args[8] is None
    assert _params("INSERT INTO agent_performance")[7] is None
    assert isinstance(_params("INSERT INTO macro_cache")[0], datetime)

    ts = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    state["signal_rows"] = [
        {
            "id": 1,
            "timestamp": ts,
            "symbol": "EUR_USD",
            "timeframe": "15m",
            "direction": "BUY",
            "confidence": 0.8,
            "agreement_pct": 0.7,
            "regime": "TRENDING_UP",
            "meta_probability": 0.9,
            "gate_passed": True,
            "gate_reasons": json.dumps([]),
            "risk_approved": True,
            "risk_violations": json.dumps([]),
            "recommended_lots": 0.1,
            "metadata": json.dumps({"lead_agent": "MomentumAgent"}),
        }
    ]
    state["forensics_rows"] = [
        {"id": 2, "timestamp": ts, "symbol": "EUR_USD", "stage": "gate", "decision": "REJECTED",
         "reasons": json.dumps(["reason"]), "details": json.dumps({"x": 1})}
    ]
    state["trade_rows"] = [
        {"trade_id": "T1", "symbol": "EUR_USD", "direction": "BUY", "units": 1000.0, "lots": 0.01,
         "entry_price": 1.1, "exit_price": None, "opened_at_utc": ts, "closed_at_utc": None,
         "gross_pnl": 0.0, "commission": 0.0, "slippage_cost": 0.0, "net_pnl": 0.0, "pips": 0.0,
         "exit_reason": "open", "status": "OPEN"}
    ]
    state["agent_rows"] = [
        {"agent_name": "A1", "total_signals": 3, "passed_gate": 2, "rejected_gate": 1, "wins": 2,
         "losses": 1, "disabled": 0, "disabled_at_utc": None, "disabled_reason": ""}
    ]

    signals = asyncio.run(db.async_get_recent_signals(5))
    assert signals[0]["metadata"] == {"lead_agent": "MomentumAgent"}
    assert signals[0]["gate_passed"] is True
    assert signals[0]["timestamp"] == ts.isoformat()

    forensics = asyncio.run(db.async_get_forensics(5))
    assert forensics[0]["reasons"] == ["reason"]
    assert forensics[0]["details"] == {"x": 1}

    trades = asyncio.run(db.async_get_paper_trades(5))
    assert trades[0]["trade_id"] == "T1"
    assert trades[0]["opened_at_utc"] == ts.isoformat()

    agents = asyncio.run(db.async_get_agent_performance())
    assert agents[0]["disabled"] is False


def test_sync_helpers_route_to_timescaledb_and_fall_back_to_sqlite(
    monkeypatch: pytest.MonkeyPatch, app_config: dict[str, Any]
) -> None:
    state = _install_fake_asyncpg(monkeypatch)
    db = DatabaseManager(_pg_config(app_config))
    state["fetchrow_result"] = {"id": 9}
    record = {
        "symbol": "XAU_USD",
        "direction": "BUY",
        "confidence": 0.75,
        "agreement_pct": 0.6,
        "regime": "TRENDING_UP",
        "meta_probability": 0.8,
        "gate_passed": True,
        "gate_reasons": [],
        "risk_approved": True,
        "risk_violations": [],
    }
    assert db.save_signal(record) == 9
    assert any("INSERT INTO signals" in sql for sql, _ in state["executed"])
    db.log_forensics("XAU_USD", "gate", "REJECTED", ["x"])
    db.save_paper_trade(
        {
            "trade_id": "T2",
            "symbol": "XAU_USD",
            "direction": "BUY",
            "units": 10.0,
            "lots": 0.1,
            "entry_price": 2650.0,
            "opened_at_utc": "2026-06-10T14:30:00+00:00",
        }
    )
    db.upsert_agent_performance({"agent_name": "A2"})
    db.save_macro_cache({"dxy": 1.0})

    # Outage fallback: TimescaleDB connect fails -> writes still land in local SQLite
    state["fail"] = True
    fallback_id = db.save_signal(record)
    assert fallback_id >= 1
    assert db.backend == "sqlite"  # demoted once; no repeated reconnect attempts
    connects_after_failure = state["connects"]
    recent = db.get_recent_signals(10)
    assert len(recent) == 1 and recent[0]["symbol"] == "XAU_USD"
    db.log_forensics("XAU_USD", "gate", "REJECTED", ["fallback"])
    assert len(db.get_forensics(10)) == 1
    assert state["connects"] == connects_after_failure
