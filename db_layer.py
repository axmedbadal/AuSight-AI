"""Persistence layer: SQLite (WAL mode default) + optional TimescaleDB/PostgreSQL."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS candles (
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL,
    source TEXT DEFAULT 'unknown',
    PRIMARY KEY (symbol, timeframe, timestamp)
);

CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    direction TEXT NOT NULL,
    confidence REAL NOT NULL,
    agreement_pct REAL NOT NULL,
    regime TEXT NOT NULL,
    meta_probability REAL NOT NULL,
    gate_passed INTEGER NOT NULL,
    gate_reasons TEXT NOT NULL,
    risk_approved INTEGER NOT NULL,
    risk_violations TEXT NOT NULL,
    recommended_lots REAL DEFAULT 0.0,
    metadata TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS paper_trades (
    trade_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    units REAL NOT NULL,
    lots REAL NOT NULL,
    entry_price REAL NOT NULL,
    exit_price REAL,
    opened_at_utc TEXT NOT NULL,
    closed_at_utc TEXT,
    gross_pnl REAL DEFAULT 0.0,
    commission REAL DEFAULT 0.0,
    slippage_cost REAL DEFAULT 0.0,
    net_pnl REAL DEFAULT 0.0,
    pips REAL DEFAULT 0.0,
    exit_reason TEXT DEFAULT 'open',
    status TEXT DEFAULT 'OPEN'
);

CREATE TABLE IF NOT EXISTS agent_performance (
    agent_name TEXT PRIMARY KEY,
    total_signals INTEGER DEFAULT 0,
    passed_gate INTEGER DEFAULT 0,
    rejected_gate INTEGER DEFAULT 0,
    wins INTEGER DEFAULT 0,
    losses INTEGER DEFAULT 0,
    disabled INTEGER DEFAULT 0,
    disabled_at_utc TEXT,
    disabled_reason TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS macro_cache (
    fetched_at_utc TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS forensics_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    symbol TEXT NOT NULL,
    stage TEXT NOT NULL,
    decision TEXT NOT NULL,
    reasons TEXT NOT NULL,
    details TEXT DEFAULT '{}'
);
"""


class DatabaseManager:
    """Unified persistence manager supporting SQLite (WAL) default and asyncpg TimescaleDB."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or {}
        db_cfg = self.config.get("database", {})
        self.database_url: str = str(db_cfg.get("database_url", "") or "")
        requested_backend = str(db_cfg.get("backend", "sqlite")).lower()
        self.backend: str = (
            "timescaledb"
            if requested_backend in {"timescaledb", "postgres", "postgresql"} and self.database_url
            else "sqlite"
        )
        self.db_path = Path(str(db_cfg.get("db_path", "data/monitoring.db")))
        # Always prepare the local SQLite schema: it is the default backend and also
        # backs all synchronous read/write helpers when TimescaleDB is configured.
        self._init_sqlite()

    def _connect_sqlite(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    @contextmanager
    def _sqlite_tx(self) -> Iterator[sqlite3.Connection]:
        with closing(self._connect_sqlite()) as conn:
            with conn:
                yield conn

    def _init_sqlite(self) -> None:
        with closing(self._connect_sqlite()) as conn:
            conn.executescript(SQLITE_SCHEMA)
            conn.commit()

    async def init_timescaledb(self) -> None:
        """Create PostgreSQL/TimescaleDB schema and convert time-series tables into hypertables."""
        if not self.database_url:
            raise RuntimeError("DATABASE_URL must be set for TimescaleDB initialization")
        import asyncpg

        conn = await asyncpg.connect(self.database_url)
        try:
            await conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb;")
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS candles (
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    timestamp TIMESTAMPTZ NOT NULL,
                    open DOUBLE PRECISION NOT NULL,
                    high DOUBLE PRECISION NOT NULL,
                    low DOUBLE PRECISION NOT NULL,
                    close DOUBLE PRECISION NOT NULL,
                    volume DOUBLE PRECISION NOT NULL,
                    source TEXT DEFAULT 'unknown',
                    PRIMARY KEY (symbol, timeframe, timestamp)
                );
                """
            )
            await conn.execute(
                "SELECT create_hypertable('candles', 'timestamp', if_not_exists => TRUE);"
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS signals (
                    id BIGSERIAL,
                    timestamp TIMESTAMPTZ NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    confidence DOUBLE PRECISION NOT NULL,
                    agreement_pct DOUBLE PRECISION NOT NULL,
                    regime TEXT NOT NULL,
                    meta_probability DOUBLE PRECISION NOT NULL,
                    gate_passed BOOLEAN NOT NULL,
                    gate_reasons JSONB NOT NULL,
                    risk_approved BOOLEAN NOT NULL,
                    risk_violations JSONB NOT NULL,
                    recommended_lots DOUBLE PRECISION DEFAULT 0.0,
                    metadata JSONB DEFAULT '{}'::jsonb
                );
                """
            )
            await conn.execute(
                "SELECT create_hypertable('signals', 'timestamp', if_not_exists => TRUE);"
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS forensics_events (
                    id BIGSERIAL,
                    timestamp TIMESTAMPTZ NOT NULL,
                    symbol TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    reasons JSONB NOT NULL,
                    details JSONB DEFAULT '{}'::jsonb
                );
                """
            )
            await conn.execute(
                "SELECT create_hypertable('forensics_events', 'timestamp', if_not_exists => TRUE);"
            )
        finally:
            await conn.close()

    def save_signal(self, record: dict[str, Any]) -> int:
        """Persist signal decision (accept or reject) with full audit reasons."""
        ts = str(record.get("timestamp") or datetime.now(timezone.utc).isoformat())
        with self._sqlite_tx() as conn:
            cur = conn.execute(
                """
                INSERT INTO signals (
                    timestamp, symbol, timeframe, direction, confidence, agreement_pct,
                    regime, meta_probability, gate_passed, gate_reasons,
                    risk_approved, risk_violations, recommended_lots, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    record["symbol"],
                    record.get("timeframe", "15m"),
                    record["direction"],
                    float(record.get("confidence", 0.0)),
                    float(record.get("agreement_pct", 0.0)),
                    str(record.get("regime", "UNKNOWN")),
                    float(record.get("meta_probability", 0.0)),
                    1 if record.get("gate_passed") else 0,
                    json.dumps(record.get("gate_reasons", [])),
                    1 if record.get("risk_approved") else 0,
                    json.dumps(record.get("risk_violations", [])),
                    float(record.get("recommended_lots", 0.0)),
                    json.dumps(record.get("metadata", {})),
                ),
            )
            return int(cur.lastrowid or 0)

    def log_forensics(
        self,
        symbol: str,
        stage: str,
        decision: str,
        reasons: list[str],
        details: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> None:
        """Persist an auditable forensics event."""
        ts = timestamp or datetime.now(timezone.utc).isoformat()
        with self._sqlite_tx() as conn:
            conn.execute(
                """
                INSERT INTO forensics_events (timestamp, symbol, stage, decision, reasons, details)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (ts, symbol, stage, decision, json.dumps(reasons), json.dumps(details or {})),
            )

    def save_paper_trade(self, trade: dict[str, Any]) -> None:
        """Insert or update a simulated paper trade."""
        with self._sqlite_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO paper_trades (
                    trade_id, symbol, direction, units, lots, entry_price, exit_price,
                    opened_at_utc, closed_at_utc, gross_pnl, commission, slippage_cost,
                    net_pnl, pips, exit_reason, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trade["trade_id"],
                    trade["symbol"],
                    trade["direction"],
                    float(trade["units"]),
                    float(trade["lots"]),
                    float(trade["entry_price"]),
                    trade.get("exit_price"),
                    str(trade["opened_at_utc"]),
                    trade.get("closed_at_utc"),
                    float(trade.get("gross_pnl", 0.0)),
                    float(trade.get("commission", 0.0)),
                    float(trade.get("slippage_cost", 0.0)),
                    float(trade.get("net_pnl", 0.0)),
                    float(trade.get("pips", 0.0)),
                    str(trade.get("exit_reason", "open")),
                    str(trade.get("status", "OPEN")),
                ),
            )

    def upsert_agent_performance(self, perf: dict[str, Any]) -> None:
        with self._sqlite_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO agent_performance (
                    agent_name, total_signals, passed_gate, rejected_gate,
                    wins, losses, disabled, disabled_at_utc, disabled_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    perf["agent_name"],
                    int(perf.get("total_signals", 0)),
                    int(perf.get("passed_gate", 0)),
                    int(perf.get("rejected_gate", 0)),
                    int(perf.get("wins", 0)),
                    int(perf.get("losses", 0)),
                    1 if perf.get("disabled") else 0,
                    perf.get("disabled_at_utc"),
                    str(perf.get("disabled_reason", "")),
                ),
            )

    def get_recent_signals(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._sqlite_tx() as conn:
            rows = conn.execute("SELECT * FROM signals ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["gate_reasons"] = json.loads(d["gate_reasons"])
            d["risk_violations"] = json.loads(d["risk_violations"])
            d["metadata"] = json.loads(d["metadata"])
            d["gate_passed"] = bool(d["gate_passed"])
            d["risk_approved"] = bool(d["risk_approved"])
            out.append(d)
        return out

    def get_forensics(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._sqlite_tx() as conn:
            rows = conn.execute("SELECT * FROM forensics_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["reasons"] = json.loads(d["reasons"])
            d["details"] = json.loads(d["details"])
            out.append(d)
        return out

    def get_paper_trades(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._sqlite_tx() as conn:
            rows = conn.execute("SELECT * FROM paper_trades ORDER BY opened_at_utc DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_agent_performance(self) -> list[dict[str, Any]]:
        with self._sqlite_tx() as conn:
            rows = conn.execute("SELECT * FROM agent_performance ORDER BY agent_name ASC").fetchall()
        return [dict(r) for r in rows]

    def save_macro_cache(self, payload: dict[str, Any]) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        with self._sqlite_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO macro_cache (fetched_at_utc, payload) VALUES (?, ?)",
                (ts, json.dumps(payload)),
            )
