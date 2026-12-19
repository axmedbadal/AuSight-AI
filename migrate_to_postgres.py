"""Migrate historical SQLite monitoring data to PostgreSQL."""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
from pathlib import Path

from ausight_ai.core.config import load_config


async def migrate_sqlite_to_postgres(sqlite_path: str | Path, database_url: str) -> dict[str, int]:
    """Copy signals and paper trades from SQLite to PostgreSQL."""
    import asyncpg

    src = Path(sqlite_path)
    if not src.exists():
        raise FileNotFoundError(f"SQLite DB not found: {src}")

    sconn = sqlite3.connect(str(src))
    sconn.row_factory = sqlite3.Row
    pg = await asyncpg.connect(database_url)
    migrated = {"signals": 0, "forensics_events": 0}
    try:
        await pg.execute(
            """
            CREATE TABLE IF NOT EXISTS signals (
                id BIGSERIAL PRIMARY KEY,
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
        rows = sconn.execute("SELECT * FROM signals").fetchall()
        for r in rows:
            await pg.execute(
                """
                INSERT INTO signals (
                    timestamp, symbol, timeframe, direction, confidence, agreement_pct,
                    regime, meta_probability, gate_passed, gate_reasons,
                    risk_approved, risk_violations, recommended_lots, metadata
                ) VALUES ($1::timestamptz, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11, $12::jsonb, $13, $14::jsonb)
                """,
                r["timestamp"],
                r["symbol"],
                r["timeframe"],
                r["direction"],
                float(r["confidence"]),
                float(r["agreement_pct"]),
                r["regime"],
                float(r["meta_probability"]),
                bool(r["gate_passed"]),
                r["gate_reasons"],
                bool(r["risk_approved"]),
                r["risk_violations"],
                float(r["recommended_lots"]),
                r["metadata"],
            )
            migrated["signals"] += 1
    finally:
        sconn.close()
        await pg.close()
    return migrated


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate AuSight SQLite DB to PostgreSQL")
    parser.add_argument("--sqlite-path", default="data/monitoring.db")
    parser.add_argument("--database-url", default="")
    args = parser.parse_args()
    cfg = load_config()
    db_url = args.database_url or cfg.get("database", {}).get("database_url", "")
    if not db_url:
        raise SystemExit("Provide --database-url or set DATABASE_URL")
    res = asyncio.run(migrate_sqlite_to_postgres(args.sqlite_path, db_url))
    print(f"Migrated rows: {res}")


if __name__ == "__main__":
    main()
