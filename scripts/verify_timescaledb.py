"""Live integration check for the TimescaleDB/PostgreSQL repository layer.

Creates the schema (hypertables when the TimescaleDB extension is available, plain
PostgreSQL tables otherwise) and verifies a write/read roundtrip for signals,
forensics, paper trades, agent performance, and macro cache. Fails closed on any
roundtrip mismatch. Never prints the database URL or credentials.

Usage:
    set DATABASE_URL=postgresql://user:pass@localhost:5432/ausight_test
    python scripts/verify_timescaledb.py --require-timescale
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ausight_ai.core.config import load_config  # noqa: E402
from db_layer import DatabaseManager  # noqa: E402


async def verify_roundtrip(database_url: str, config_path: str = "config.json") -> dict[str, Any]:
    """Initialize schema and verify async repository persistence against a live database."""
    cfg = load_config(config_path)
    cfg.setdefault("database", {})["backend"] = "timescaledb"
    cfg["database"]["database_url"] = database_url
    # Keep SQLite fallback file isolated so this check never touches user data.
    tmp_dir = tempfile.TemporaryDirectory()
    cfg["database"]["db_path"] = str(Path(tmp_dir.name) / "fallback.db")
    db = DatabaseManager(cfg)
    try:
        await db.init_timescaledb()
        if db.backend != "timescaledb":
            raise RuntimeError("DatabaseManager did not remain on the timescaledb backend")

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        symbol = f"VRF{stamp[-8:]}"
        signal_id = await db.async_save_signal(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "symbol": symbol,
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
                "metadata": {"verify": stamp},
            }
        )
        if signal_id <= 0:
            raise RuntimeError("signal insert returned no id")

        await db.async_log_forensics(symbol, "verify", "ACCEPTED", ["ok"], {"stamp": stamp})
        await db.async_save_paper_trade(
            {
                "trade_id": f"verify-{stamp}",
                "symbol": symbol,
                "direction": "BUY",
                "units": 1000.0,
                "lots": 0.01,
                "entry_price": 1.1,
                "opened_at_utc": datetime.now(timezone.utc).isoformat(),
                "status": "OPEN",
            }
        )
        await db.async_upsert_agent_performance(
            {
                "agent_name": f"VerifyAgent-{stamp}",
                "total_signals": 1,
                "passed_gate": 1,
                "rejected_gate": 0,
                "wins": 0,
                "losses": 0,
                "disabled": False,
            }
        )
        await db.async_save_macro_cache({"verify_stamp": stamp})

        signals = await db.async_get_recent_signals(10)
        if not any(s.get("symbol") == symbol and s.get("metadata", {}).get("verify") == stamp for s in signals):
            raise RuntimeError("signal roundtrip mismatch")
        forensics = await db.async_get_forensics(10)
        if not any(f.get("symbol") == symbol and f.get("details", {}).get("stamp") == stamp for f in forensics):
            raise RuntimeError("forensics roundtrip mismatch")
        trades = await db.async_get_paper_trades(10)
        if not any(t.get("trade_id") == f"verify-{stamp}" for t in trades):
            raise RuntimeError("paper_trades roundtrip mismatch")
        agents = await db.async_get_agent_performance()
        if not any(a.get("agent_name") == f"VerifyAgent-{stamp}" for a in agents):
            raise RuntimeError("agent_performance roundtrip mismatch")

        import asyncpg

        conn = await asyncpg.connect(database_url)
        try:
            ext_version = await conn.fetchval(
                "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'"
            )
            hypertables = await conn.fetch(
                """
                SELECT hypertable_name FROM timescaledb_information.hypertables
                """
                if ext_version
                else "SELECT NULL::text AS hypertable_name WHERE FALSE"
            )
            macro = await conn.fetchrow(
                "SELECT payload->>'verify_stamp' AS verify_stamp FROM macro_cache "
                "WHERE payload->>'verify_stamp' = $1 LIMIT 1",
                stamp,
            )
            if not macro or macro.get("verify_stamp") != stamp:
                raise RuntimeError("macro_cache roundtrip mismatch")
        finally:
            await conn.close()

        return {
            "ok": True,
            "database_url_configured": True,
            "extension_version": ext_version,
            "hypertables": sorted(str(r["hypertable_name"]) for r in hypertables if r and r.get("hypertable_name")),
            "tables_verified": [
                "signals",
                "forensics_events",
                "paper_trades",
                "agent_performance",
                "macro_cache",
            ],
            "signal_id": signal_id,
        }
    finally:
        tmp_dir.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify live TimescaleDB/PostgreSQL persistence roundtrip")
    parser.add_argument("--database-url", default="", help="Override DATABASE_URL")
    parser.add_argument("--config", default="config.json", help="Path to config.json")
    parser.add_argument(
        "--require-timescale",
        action="store_true",
        help="Fail if the TimescaleDB extension/hypertables are not active (plain PostgreSQL still passes without this flag)",
    )
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    db_url = args.database_url or str(cfg.get("database", {}).get("database_url", "") or "")
    if not db_url:
        print("[DB] DATABASE_URL not configured; set it or pass --database-url")
        return 2
    try:
        report = asyncio.run(verify_roundtrip(db_url, args.config))
    except Exception as exc:  # noqa: BLE001 - CLI failure path (no URL printed)
        print(f"[DB] live verification failed: {type(exc).__name__}: {exc}")
        return 1
    print(json.dumps(report, indent=2))
    if args.require_timescale and not (report.get("extension_version") and report.get("hypertables")):
        print("[DB] TimescaleDB extension/hypertables not active; failing as requested")
        return 1
    mode = "TimescaleDB hypertables" if report.get("extension_version") else "plain PostgreSQL tables"
    print(f"[DB] live persistence roundtrip verified ({mode})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
