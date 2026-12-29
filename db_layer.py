"""Persistence layer: SQLite (WAL mode default) + optional TimescaleDB/PostgreSQL."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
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

CREATE TABLE IF NOT EXISTS agent_pnl (
    agent_name TEXT NOT NULL,
    trade_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    net_pnl REAL NOT NULL DEFAULT 0.0,
    won INTEGER NOT NULL DEFAULT 0,
    closed_at_utc TEXT NOT NULL,
    PRIMARY KEY (agent_name, trade_id)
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
    """Unified persistence manager supporting SQLite (WAL) and asyncpg TimescaleDB.

    When ``backend == "timescaledb"`` the synchronous read/write helpers transparently run
    the async PostgreSQL repository methods and fall back to local SQLite only if the
    TimescaleDB connection fails (so persistence never silently stops during an outage).
    """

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
        self.timescale_extension_enabled: bool = False
        # Always prepare the local SQLite schema: it is the default backend and the
        # outage fallback when TimescaleDB is configured.
        self._init_sqlite()

    def fallback_to_sqlite(self, reason: str) -> None:
        """Permanently demote this manager to local SQLite after a TimescaleDB failure.

        This avoids repeatedly retrying an unreachable/misconfigured PostgreSQL server
        on every synchronous read/write call.
        """
        if self.backend != "sqlite":
            logger.warning("TimescaleDB unavailable (%s); using local SQLite", reason)
            self.backend = "sqlite"

    def _demote_from_timescale(self, operation: str, exc: Exception) -> None:
        """Log one fallback warning and stop routing subsequent sync calls to TimescaleDB."""
        if self.backend != "sqlite":
            logger.warning(
                "TimescaleDB %s failed (%s); falling back to SQLite for subsequent operations",
                operation,
                exc,
            )
            self.backend = "sqlite"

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
            self._migrate_sqlite_candles(conn)
            conn.commit()

    @staticmethod
    def _migrate_sqlite_candles(conn: sqlite3.Connection) -> None:
        """Check-then-add missing candle columns for SQLite files created by older builds."""
        existing = {str(row[1]) for row in conn.execute("PRAGMA table_info(candles)").fetchall()}
        if not existing:
            return
        additions = {
            "open": "REAL DEFAULT 0.0",
            "high": "REAL DEFAULT 0.0",
            "low": "REAL DEFAULT 0.0",
            "close": "REAL DEFAULT 0.0",
            "volume": "REAL DEFAULT 0.0",
            "source": "TEXT DEFAULT 'unknown'",
        }
        for column, decl in additions.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE candles ADD COLUMN {column} {decl}")

    # ------------------------------------------------------------------ TimescaleDB schema
    async def init_timescaledb(self) -> None:
        """Create PostgreSQL/TimescaleDB schema and convert time-series tables into hypertables."""
        if not self.database_url:
            raise RuntimeError("DATABASE_URL must be set for TimescaleDB initialization")
        import asyncpg

        conn = await asyncpg.connect(self.database_url)
        try:
            timescale_ready = True
            try:
                await conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb;")
            except Exception as exc:  # noqa: BLE001 - plain PostgreSQL lacks the extension/privileges
                timescale_ready = False
                logger.warning(
                    "TimescaleDB extension unavailable (%s); creating plain PostgreSQL tables without hypertables",
                    exc,
                )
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
            if timescale_ready:
                await conn.execute("SELECT create_hypertable('candles', 'timestamp', if_not_exists => TRUE);")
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
            if timescale_ready:
                await conn.execute("SELECT create_hypertable('signals', 'timestamp', if_not_exists => TRUE);")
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
            if timescale_ready:
                await conn.execute(
                    "SELECT create_hypertable('forensics_events', 'timestamp', if_not_exists => TRUE);"
                )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_trades (
                    trade_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    units DOUBLE PRECISION NOT NULL,
                    lots DOUBLE PRECISION NOT NULL,
                    entry_price DOUBLE PRECISION NOT NULL,
                    exit_price DOUBLE PRECISION,
                    opened_at_utc TIMESTAMPTZ NOT NULL,
                    closed_at_utc TIMESTAMPTZ,
                    gross_pnl DOUBLE PRECISION DEFAULT 0.0,
                    commission DOUBLE PRECISION DEFAULT 0.0,
                    slippage_cost DOUBLE PRECISION DEFAULT 0.0,
                    net_pnl DOUBLE PRECISION DEFAULT 0.0,
                    pips DOUBLE PRECISION DEFAULT 0.0,
                    exit_reason TEXT DEFAULT 'open',
                    status TEXT DEFAULT 'OPEN'
                );
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_performance (
                    agent_name TEXT PRIMARY KEY,
                    total_signals INTEGER DEFAULT 0,
                    passed_gate INTEGER DEFAULT 0,
                    rejected_gate INTEGER DEFAULT 0,
                    wins INTEGER DEFAULT 0,
                    losses INTEGER DEFAULT 0,
                    disabled BOOLEAN DEFAULT FALSE,
                    disabled_at_utc TIMESTAMPTZ,
                    disabled_reason TEXT DEFAULT ''
                );
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS macro_cache (
                    fetched_at_utc TIMESTAMPTZ PRIMARY KEY,
                    payload JSONB NOT NULL
                );
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_pnl (
                    agent_name TEXT NOT NULL,
                    trade_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    net_pnl DOUBLE PRECISION NOT NULL DEFAULT 0.0,
                    won BOOLEAN NOT NULL DEFAULT FALSE,
                    closed_at_utc TIMESTAMPTZ NOT NULL,
                    PRIMARY KEY (agent_name, trade_id)
                );
                """
            )
            self.timescale_extension_enabled = timescale_ready
        finally:
            await conn.close()

    # ------------------------------------------------------------------ async TimescaleDB repo
    async def _pg_connection(self) -> Any:
        if not self.database_url:
            raise RuntimeError("DATABASE_URL must be set for TimescaleDB access")
        import asyncpg

        return await asyncpg.connect(self.database_url)

    @staticmethod
    def _decode_json(value: Any, default: Any) -> Any:
        if value is None:
            return default
        if isinstance(value, (dict, list)):
            return value
        if isinstance(value, (bytes, bytearray)):
            value = value.decode("utf-8", errors="replace")
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _iso(value: Any) -> Any:
        if isinstance(value, datetime):
            return value.astimezone(timezone.utc).isoformat()
        return value

    @staticmethod
    def _as_utc_datetime(value: Any) -> datetime | None:
        """Coerce ISO strings/datetimes into aware UTC datetimes for asyncpg timestamptz params."""
        if value is None:
            return None
        if isinstance(value, datetime):
            dt = value
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        else:
            raise TypeError(f"Unsupported timestamp value: {type(value).__name__}")
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    @staticmethod
    def _normalize_candle_ts(value: Any) -> datetime:
        if isinstance(value, datetime):
            dt = value
        elif hasattr(value, "to_pydatetime"):
            dt = value.to_pydatetime()
        elif isinstance(value, str):
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        else:
            dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    @classmethod
    def _candle_records(
        cls,
        symbol: str,
        timeframe: str,
        df: Any,
        source: str,
        *,
        for_pg: bool,
    ) -> list[tuple[Any, ...]]:
        if df is None or len(df) == 0:
            return []
        required = ["timestamp", "open", "high", "low", "close", "volume"]
        missing = [col for col in required if col not in df.columns]
        if missing:
            raise ValueError(f"Candle frame missing required columns: {missing}")
        src = str(source or "unknown")
        rows: list[tuple[Any, ...]] = []
        for ts_val, o, h, low, c, vol in df[required].itertuples(index=False, name=None):
            dt = cls._normalize_candle_ts(ts_val)
            ts: Any = dt if for_pg else dt.isoformat()
            rows.append((symbol, timeframe, ts, float(o), float(h), float(low), float(c), float(vol), src))
        return rows

    async def async_save_candles(self, symbol: str, timeframe: str, df: Any, source: str = "unknown") -> int:
        """Upsert OHLCV candles for ``symbol``/``timeframe`` keyed by timestamp."""
        rows = self._candle_records(symbol, timeframe, df, source, for_pg=True)
        if not rows:
            return 0
        conn = await self._pg_connection()
        try:
            await conn.executemany(
                """
                INSERT INTO candles (
                    symbol, timeframe, timestamp, open, high, low, close, volume, source
                ) VALUES ($1, $2, $3::timestamptz, $4, $5, $6, $7, $8, $9)
                ON CONFLICT (symbol, timeframe, timestamp) DO UPDATE SET
                    open = EXCLUDED.open,
                    high = EXCLUDED.high,
                    low = EXCLUDED.low,
                    close = EXCLUDED.close,
                    volume = EXCLUDED.volume,
                    source = EXCLUDED.source
                """,
                rows,
            )
        finally:
            await conn.close()
        return len(rows)

    async def async_count_candles(self, symbol: str, timeframe: str) -> int:
        conn = await self._pg_connection()
        try:
            row = await conn.fetchrow(
                "SELECT COUNT(*) AS n FROM candles WHERE symbol = $1 AND timeframe = $2",
                symbol,
                timeframe,
            )
        finally:
            await conn.close()
        return int(row["n"]) if row and row["n"] is not None else 0

    async def async_save_signal(self, record: dict[str, Any]) -> int:
        ts = self._as_utc_datetime(record.get("timestamp")) or datetime.now(timezone.utc)
        conn = await self._pg_connection()
        try:
            row = await conn.fetchrow(
                """
                INSERT INTO signals (
                    timestamp, symbol, timeframe, direction, confidence, agreement_pct,
                    regime, meta_probability, gate_passed, gate_reasons,
                    risk_approved, risk_violations, recommended_lots, metadata
                ) VALUES (
                    $1::timestamptz, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb,
                    $11, $12::jsonb, $13, $14::jsonb
                ) RETURNING id
                """,
                ts,
                record["symbol"],
                record.get("timeframe", "15m"),
                record["direction"],
                float(record.get("confidence", 0.0)),
                float(record.get("agreement_pct", 0.0)),
                str(record.get("regime", "UNKNOWN")),
                float(record.get("meta_probability", 0.0)),
                bool(record.get("gate_passed")),
                json.dumps(record.get("gate_reasons", [])),
                bool(record.get("risk_approved")),
                json.dumps(record.get("risk_violations", [])),
                float(record.get("recommended_lots", 0.0)),
                json.dumps(record.get("metadata", {})),
            )
            return int(row["id"]) if row and row.get("id") is not None else 0
        finally:
            await conn.close()

    async def async_log_forensics(
        self,
        symbol: str,
        stage: str,
        decision: str,
        reasons: list[str],
        details: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> None:
        ts = self._as_utc_datetime(timestamp) or datetime.now(timezone.utc)
        conn = await self._pg_connection()
        try:
            await conn.execute(
                """
                INSERT INTO forensics_events (timestamp, symbol, stage, decision, reasons, details)
                VALUES ($1::timestamptz, $2, $3, $4, $5::jsonb, $6::jsonb)
                """,
                ts,
                symbol,
                stage,
                decision,
                json.dumps(reasons),
                json.dumps(details or {}),
            )
        finally:
            await conn.close()

    async def async_save_paper_trade(self, trade: dict[str, Any]) -> None:
        opened_at = self._as_utc_datetime(trade["opened_at_utc"])
        closed_at = self._as_utc_datetime(trade.get("closed_at_utc"))
        conn = await self._pg_connection()
        try:
            await conn.execute(
                """
                INSERT INTO paper_trades (
                    trade_id, symbol, direction, units, lots, entry_price, exit_price,
                    opened_at_utc, closed_at_utc, gross_pnl, commission, slippage_cost,
                    net_pnl, pips, exit_reason, status
                ) VALUES (
                    $1, $2, $3, $4, $5, $6, $7, $8::timestamptz, $9::timestamptz, $10, $11, $12,
                    $13, $14, $15, $16
                )
                ON CONFLICT (trade_id) DO UPDATE SET
                    symbol = EXCLUDED.symbol,
                    direction = EXCLUDED.direction,
                    units = EXCLUDED.units,
                    lots = EXCLUDED.lots,
                    entry_price = EXCLUDED.entry_price,
                    exit_price = EXCLUDED.exit_price,
                    opened_at_utc = EXCLUDED.opened_at_utc,
                    closed_at_utc = EXCLUDED.closed_at_utc,
                    gross_pnl = EXCLUDED.gross_pnl,
                    commission = EXCLUDED.commission,
                    slippage_cost = EXCLUDED.slippage_cost,
                    net_pnl = EXCLUDED.net_pnl,
                    pips = EXCLUDED.pips,
                    exit_reason = EXCLUDED.exit_reason,
                    status = EXCLUDED.status
                """,
                trade["trade_id"],
                trade["symbol"],
                trade["direction"],
                float(trade["units"]),
                float(trade["lots"]),
                float(trade["entry_price"]),
                trade.get("exit_price"),
                opened_at,
                closed_at,
                float(trade.get("gross_pnl", 0.0)),
                float(trade.get("commission", 0.0)),
                float(trade.get("slippage_cost", 0.0)),
                float(trade.get("net_pnl", 0.0)),
                float(trade.get("pips", 0.0)),
                str(trade.get("exit_reason", "open")),
                str(trade.get("status", "OPEN")),
            )
        finally:
            await conn.close()

    async def async_upsert_agent_performance(self, perf: dict[str, Any]) -> None:
        disabled_at = self._as_utc_datetime(perf.get("disabled_at_utc"))
        conn = await self._pg_connection()
        try:
            await conn.execute(
                """
                INSERT INTO agent_performance (
                    agent_name, total_signals, passed_gate, rejected_gate,
                    wins, losses, disabled, disabled_at_utc, disabled_reason
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8::timestamptz, $9)
                ON CONFLICT (agent_name) DO UPDATE SET
                    total_signals = EXCLUDED.total_signals,
                    passed_gate = EXCLUDED.passed_gate,
                    rejected_gate = EXCLUDED.rejected_gate,
                    wins = EXCLUDED.wins,
                    losses = EXCLUDED.losses,
                    disabled = EXCLUDED.disabled,
                    disabled_at_utc = EXCLUDED.disabled_at_utc,
                    disabled_reason = EXCLUDED.disabled_reason
                """,
                perf["agent_name"],
                int(perf.get("total_signals", 0)),
                int(perf.get("passed_gate", 0)),
                int(perf.get("rejected_gate", 0)),
                int(perf.get("wins", 0)),
                int(perf.get("losses", 0)),
                bool(perf.get("disabled")),
                disabled_at,
                str(perf.get("disabled_reason", "")),
            )
        finally:
            await conn.close()

    async def async_record_agent_pnl(
        self,
        agent_name: str,
        trade_id: str,
        symbol: str,
        direction: str,
        net_pnl: float,
        won: bool,
        closed_at_utc: str,
    ) -> None:
        closed_at = self._as_utc_datetime(closed_at_utc) or datetime.now(timezone.utc)
        conn = await self._pg_connection()
        try:
            await conn.execute(
                """
                INSERT INTO agent_pnl (
                    agent_name, trade_id, symbol, direction, net_pnl, won, closed_at_utc
                ) VALUES ($1, $2, $3, $4, $5, $6, $7::timestamptz)
                ON CONFLICT (agent_name, trade_id) DO UPDATE SET
                    symbol = EXCLUDED.symbol,
                    direction = EXCLUDED.direction,
                    net_pnl = EXCLUDED.net_pnl,
                    won = EXCLUDED.won,
                    closed_at_utc = EXCLUDED.closed_at_utc
                """,
                str(agent_name),
                str(trade_id),
                str(symbol),
                str(direction),
                float(net_pnl),
                1 if won else 0,
                closed_at,
            )
        finally:
            await conn.close()

    async def async_get_agent_pnl(self, agent_name: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        conn = await self._pg_connection()
        try:
            if agent_name:
                rows = await conn.fetch(
                    "SELECT * FROM agent_pnl WHERE agent_name = $1 ORDER BY closed_at_utc DESC LIMIT $2",
                    agent_name,
                    int(limit),
                )
            else:
                rows = await conn.fetch("SELECT * FROM agent_pnl ORDER BY closed_at_utc DESC LIMIT $1", int(limit))
        finally:
            await conn.close()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["closed_at_utc"] = self._iso(d.get("closed_at_utc"))
            d["won"] = bool(d.get("won"))
            out.append(d)
        return out

    async def async_save_macro_cache(self, payload: dict[str, Any]) -> None:
        ts = datetime.now(timezone.utc)
        conn = await self._pg_connection()
        try:
            await conn.execute(
                """
                INSERT INTO macro_cache (fetched_at_utc, payload) VALUES ($1::timestamptz, $2::jsonb)
                ON CONFLICT (fetched_at_utc) DO UPDATE SET payload = EXCLUDED.payload
                """,
                ts,
                json.dumps(payload),
            )
        finally:
            await conn.close()

    async def async_get_candles(
        self, symbol: str, timeframe: str, limit: int = 200
    ) -> list[dict[str, Any]]:
        conn = await self._pg_connection()
        try:
            rows = await conn.fetch(
                """
                SELECT symbol, timeframe, timestamp, open, high, low, close, volume, source
                FROM candles
                WHERE symbol = $1 AND timeframe = $2
                ORDER BY timestamp DESC
                LIMIT $3
                """,
                symbol,
                timeframe,
                int(limit),
            )
        finally:
            await conn.close()
        out: list[dict[str, Any]] = []
        for row in reversed(rows):
            item = dict(row)
            item["timestamp"] = self._iso(item.get("timestamp"))
            for field in ("open", "high", "low", "close", "volume"):
                item[field] = float(item[field]) if item.get(field) is not None else 0.0
            out.append(item)
        return out

    async def async_get_recent_signals(self, limit: int = 50) -> list[dict[str, Any]]:
        conn = await self._pg_connection()
        try:
            rows = await conn.fetch("SELECT * FROM signals ORDER BY id DESC LIMIT $1", limit)
        finally:
            await conn.close()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["timestamp"] = self._iso(d.get("timestamp"))
            d["gate_reasons"] = self._decode_json(d.get("gate_reasons"), [])
            d["risk_violations"] = self._decode_json(d.get("risk_violations"), [])
            d["metadata"] = self._decode_json(d.get("metadata"), {})
            d["gate_passed"] = bool(d["gate_passed"])
            d["risk_approved"] = bool(d["risk_approved"])
            out.append(d)
        return out

    async def async_get_forensics(self, limit: int = 100) -> list[dict[str, Any]]:
        conn = await self._pg_connection()
        try:
            rows = await conn.fetch("SELECT * FROM forensics_events ORDER BY id DESC LIMIT $1", limit)
        finally:
            await conn.close()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["timestamp"] = self._iso(d.get("timestamp"))
            d["reasons"] = self._decode_json(d.get("reasons"), [])
            d["details"] = self._decode_json(d.get("details"), {})
            out.append(d)
        return out

    async def async_get_paper_trades(self, limit: int = 100) -> list[dict[str, Any]]:
        conn = await self._pg_connection()
        try:
            rows = await conn.fetch("SELECT * FROM paper_trades ORDER BY opened_at_utc DESC LIMIT $1", limit)
        finally:
            await conn.close()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["opened_at_utc"] = self._iso(d.get("opened_at_utc"))
            d["closed_at_utc"] = self._iso(d.get("closed_at_utc"))
            out.append(d)
        return out

    async def async_get_agent_performance(self) -> list[dict[str, Any]]:
        conn = await self._pg_connection()
        try:
            rows = await conn.fetch("SELECT * FROM agent_performance ORDER BY agent_name ASC")
        finally:
            await conn.close()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["disabled_at_utc"] = self._iso(d.get("disabled_at_utc"))
            d["disabled"] = bool(d.get("disabled"))
            out.append(d)
        return out

    @staticmethod
    def _run_coro_sync(coro: Any) -> Any:
        """Run an async repository coroutine from synchronous code, even inside an event loop."""
        try:
            asyncio.get_running_loop()
            in_loop = True
        except RuntimeError:
            in_loop = False
        if not in_loop:
            return asyncio.run(coro)
        result: dict[str, Any] = {}

        def _runner() -> None:
            try:
                result["value"] = asyncio.run(coro)
            except BaseException as exc:  # pragma: no cover - re-raised in caller
                result["error"] = exc

        thread = threading.Thread(target=_runner, name="ausight-db-bridge", daemon=True)
        thread.start()
        thread.join()
        if "error" in result:
            raise result["error"]
        return result.get("value")

    def _use_timescale(self) -> bool:
        return self.backend == "timescaledb" and bool(self.database_url)

    # ------------------------------------------------------------------ sync public API
    def save_candles(self, symbol: str, timeframe: str, df: Any, source: str = "unknown") -> int:
        """Insert or update OHLCV candles keyed on (symbol, timeframe, timestamp)."""
        if self._use_timescale():
            try:
                return self._run_coro_sync(self.async_save_candles(symbol, timeframe, df, source))
            except Exception as exc:
                self._demote_from_timescale("save_candles", exc)
        return self._sqlite_save_candles(symbol, timeframe, df, source)

    def _sqlite_save_candles(self, symbol: str, timeframe: str, df: Any, source: str = "unknown") -> int:
        rows = self._candle_records(symbol, timeframe, df, source, for_pg=False)
        if not rows:
            return 0
        with self._sqlite_tx() as conn:
            conn.executemany(
                """
                INSERT INTO candles (
                    symbol, timeframe, timestamp, open, high, low, close, volume, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (symbol, timeframe, timestamp) DO UPDATE SET
                    open = excluded.open,
                    high = excluded.high,
                    low = excluded.low,
                    close = excluded.close,
                    volume = excluded.volume,
                    source = excluded.source
                """,
                rows,
            )
        return len(rows)

    def count_candles(self, symbol: str, timeframe: str) -> int:
        """Return the number of stored candle rows for a symbol/timeframe."""
        if self._use_timescale():
            try:
                return self._run_coro_sync(self.async_count_candles(symbol, timeframe))
            except Exception as exc:
                self._demote_from_timescale("count_candles", exc)
        with self._sqlite_tx() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM candles WHERE symbol = ? AND timeframe = ?",
                (symbol, timeframe),
            ).fetchone()
        return int(row[0]) if row else 0

    def save_signal(self, record: dict[str, Any]) -> int:
        """Persist signal decision (accept or reject) with full audit reasons."""
        if self._use_timescale():
            try:
                return self._run_coro_sync(self.async_save_signal(record))
            except Exception as exc:
                self._demote_from_timescale("save_signal", exc)
        return self._sqlite_save_signal(record)

    def _sqlite_save_signal(self, record: dict[str, Any]) -> int:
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
        if self._use_timescale():
            try:
                self._run_coro_sync(
                    self.async_log_forensics(symbol, stage, decision, reasons, details, timestamp)
                )
                return
            except Exception as exc:
                self._demote_from_timescale("log_forensics", exc)
        self._sqlite_log_forensics(symbol, stage, decision, reasons, details, timestamp)

    def _sqlite_log_forensics(
        self,
        symbol: str,
        stage: str,
        decision: str,
        reasons: list[str],
        details: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> None:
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
        if self._use_timescale():
            try:
                self._run_coro_sync(self.async_save_paper_trade(trade))
                return
            except Exception as exc:
                self._demote_from_timescale("save_paper_trade", exc)
        self._sqlite_save_paper_trade(trade)

    def _sqlite_save_paper_trade(self, trade: dict[str, Any]) -> None:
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
        if self._use_timescale():
            try:
                self._run_coro_sync(self.async_upsert_agent_performance(perf))
                return
            except Exception as exc:
                self._demote_from_timescale("upsert_agent_performance", exc)
        self._sqlite_upsert_agent_performance(perf)

    def _sqlite_upsert_agent_performance(self, perf: dict[str, Any]) -> None:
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

    def record_agent_pnl(
        self,
        agent_name: str,
        trade_id: str,
        symbol: str,
        direction: str,
        net_pnl: float,
        won: bool,
        closed_at_utc: str,
    ) -> None:
        """Persist one settled-trade P&L attribution row for an agent."""
        if self._use_timescale():
            try:
                self._run_coro_sync(
                    self.async_record_agent_pnl(
                        agent_name, trade_id, symbol, direction, net_pnl, won, closed_at_utc
                    )
                )
                return
            except Exception as exc:
                self._demote_from_timescale("record_agent_pnl", exc)
        self._sqlite_record_agent_pnl(agent_name, trade_id, symbol, direction, net_pnl, won, closed_at_utc)

    def _sqlite_record_agent_pnl(
        self,
        agent_name: str,
        trade_id: str,
        symbol: str,
        direction: str,
        net_pnl: float,
        won: bool,
        closed_at_utc: str,
    ) -> None:
        with self._sqlite_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO agent_pnl (
                    agent_name, trade_id, symbol, direction, net_pnl, won, closed_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(agent_name),
                    str(trade_id),
                    str(symbol),
                    str(direction),
                    float(net_pnl),
                    1 if won else 0,
                    str(closed_at_utc),
                ),
            )

    def get_agent_pnl(self, agent_name: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        """Return persisted agent P&L attribution rows, newest first."""
        if self._use_timescale():
            try:
                return self._run_coro_sync(self.async_get_agent_pnl(agent_name, limit))
            except Exception as exc:
                self._demote_from_timescale("get_agent_pnl", exc)
        return self._sqlite_get_agent_pnl(agent_name, limit)

    def _sqlite_get_agent_pnl(
        self, agent_name: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        with self._sqlite_tx() as conn:
            if agent_name:
                rows = conn.execute(
                    "SELECT * FROM agent_pnl WHERE agent_name = ? ORDER BY closed_at_utc DESC LIMIT ?",
                    (agent_name, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM agent_pnl ORDER BY closed_at_utc DESC LIMIT ?", (int(limit),)
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["won"] = bool(d.get("won"))
            d["net_pnl"] = float(d.get("net_pnl", 0.0))
            out.append(d)
        return out

    def get_candles(self, symbol: str, timeframe: str, limit: int = 200) -> list[dict[str, Any]]:
        """Return stored OHLCV candles in ascending timestamp order."""
        if self._use_timescale():
            try:
                return self._run_coro_sync(self.async_get_candles(symbol, timeframe, limit))
            except Exception as exc:
                self._demote_from_timescale("get_candles", exc)
        return self._sqlite_get_candles(symbol, timeframe, limit)

    def _sqlite_get_candles(
        self, symbol: str, timeframe: str, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self._sqlite_tx() as conn:
            rows = conn.execute(
                """
                SELECT symbol, timeframe, timestamp, open, high, low, close, volume, source
                FROM candles
                WHERE symbol = ? AND timeframe = ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (symbol, timeframe, int(limit)),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in reversed(rows):
            item = dict(row)
            for field in ("open", "high", "low", "close", "volume"):
                item[field] = float(item[field]) if item.get(field) is not None else 0.0
            out.append(item)
        return out

    def get_recent_signals(self, limit: int = 50) -> list[dict[str, Any]]:
        if self._use_timescale():
            try:
                return self._run_coro_sync(self.async_get_recent_signals(limit))
            except Exception as exc:
                self._demote_from_timescale("get_recent_signals", exc)
        return self._sqlite_get_recent_signals(limit)

    def _sqlite_get_recent_signals(self, limit: int = 50) -> list[dict[str, Any]]:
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
        if self._use_timescale():
            try:
                return self._run_coro_sync(self.async_get_forensics(limit))
            except Exception as exc:
                self._demote_from_timescale("get_forensics", exc)
        return self._sqlite_get_forensics(limit)

    def _sqlite_get_forensics(self, limit: int = 100) -> list[dict[str, Any]]:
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
        if self._use_timescale():
            try:
                return self._run_coro_sync(self.async_get_paper_trades(limit))
            except Exception as exc:
                self._demote_from_timescale("get_paper_trades", exc)
        return self._sqlite_get_paper_trades(limit)

    def _sqlite_get_paper_trades(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._sqlite_tx() as conn:
            rows = conn.execute("SELECT * FROM paper_trades ORDER BY opened_at_utc DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_agent_performance(self) -> list[dict[str, Any]]:
        if self._use_timescale():
            try:
                return self._run_coro_sync(self.async_get_agent_performance())
            except Exception as exc:
                self._demote_from_timescale("get_agent_performance", exc)
        return self._sqlite_get_agent_performance()

    def _sqlite_get_agent_performance(self) -> list[dict[str, Any]]:
        with self._sqlite_tx() as conn:
            rows = conn.execute("SELECT * FROM agent_performance ORDER BY agent_name ASC").fetchall()
        return [dict(r) for r in rows]

    def save_macro_cache(self, payload: dict[str, Any]) -> None:
        if self._use_timescale():
            try:
                self._run_coro_sync(self.async_save_macro_cache(payload))
                return
            except Exception as exc:
                self._demote_from_timescale("save_macro_cache", exc)
        self._sqlite_save_macro_cache(payload)

    def _sqlite_save_macro_cache(self, payload: dict[str, Any]) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        with self._sqlite_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO macro_cache (fetched_at_utc, payload) VALUES (?, ?)",
                (ts, json.dumps(payload)),
            )
