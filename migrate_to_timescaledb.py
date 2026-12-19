"""Initialize TimescaleDB hypertables and retention policies for AuSight AI."""

from __future__ import annotations

import argparse
import asyncio

from ausight_ai.core.config import load_config
from db_layer import DatabaseManager


async def setup_timescaledb(database_url: str) -> None:
    cfg = load_config()
    cfg.setdefault("database", {})["backend"] = "timescaledb"
    cfg["database"]["database_url"] = database_url
    mgr = DatabaseManager(cfg)
    await mgr.init_timescaledb()


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize TimescaleDB hypertables")
    parser.add_argument("--database-url", default="")
    args = parser.parse_args()
    cfg = load_config()
    db_url = args.database_url or cfg.get("database", {}).get("database_url", "")
    if not db_url:
        raise SystemExit("Provide --database-url or set DATABASE_URL")
    asyncio.run(setup_timescaledb(db_url))
    print("TimescaleDB hypertables initialized.")


if __name__ == "__main__":
    main()
