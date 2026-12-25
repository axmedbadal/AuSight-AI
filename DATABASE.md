# Database & Persistence Guide

`db_layer.DatabaseManager` abstracts persistence across two supported backends:

1. **SQLite (Default):** Stored at `data/monitoring.db` with `PRAGMA journal_mode=WAL;`, `PRAGMA busy_timeout=5000;`, and `PRAGMA synchronous=NORMAL;` for safe concurrent CLI + dashboard reads.
2. **TimescaleDB / PostgreSQL (Optional):** Enabled when `DB_BACKEND=timescaledb` and `DATABASE_URL` is configured. Time-series tables (`candles`, `signals`, `forensics_events`) are converted into TimescaleDB hypertables partitioned by `timestamp`. When the TimescaleDB extension/privilege is unavailable, `init_timescaledb()` logs a warning and creates plain PostgreSQL tables without hypertables (`DatabaseManager.timescale_extension_enabled=False`). `monitoring_system.monitoring_api.create_app()` initializes the schema at startup; connection/init failures are logged and the app falls back to SQLite.

### TimescaleDB Read/Write Routing
- `DatabaseManager` exposes async repository methods (`async_save_signal`, `async_log_forensics`, `async_save_paper_trade`, `async_upsert_agent_performance`, `async_save_macro_cache`, and matching `async_get_*` readers) using `asyncpg`. ISO timestamp strings are coerced to aware UTC `datetime` objects because asyncpg rejects strings for `timestamptz` parameters.
- When `backend == "timescaledb"` and `DATABASE_URL` is set, the synchronous `save_*`/`get_*` helpers route through those async methods on a dedicated event loop.
- If a TimescaleDB call fails, the helper logs a warning and falls back to the local SQLite file so persistence never silently stops during an outage. SQLite schema is always initialized for this reason.
- Local unit coverage (`tests/test_timescale_repo.py`) mocks the asyncpg connection, including extension-unavailable plain-PostgreSQL fallback and timestamp-type assertions.
- Live verification: `python scripts/verify_timescaledb.py` creates the schema and verifies write/read roundtrips for signals, forensics, paper trades, agent performance, and macro cache; `--require-timescale` fails unless the extension and hypertables are active. Plain PostgreSQL roundtrip was verified live locally against a temporary database (extension absent). CI runs `python scripts/verify_timescaledb.py --require-timescale` against the `timescale/timescaledb:latest-pg15` service container.

---

## Schema Tables

| Table | Purpose |
|---|---|
| `candles` | Cached OHLCV bars keyed by `(symbol, timeframe, timestamp)` |
| `signals` | Every council decision, gate pass/reject status, reasons, and risk approval |
| `forensics_events` | Auditable accept/reject timeline across gate, alpha filters, risk, and execution |
| `paper_trades` | Simulated paper positions and closed trade PnL/slippage/commissions |
| `agent_performance` | Per-agent signal counts, gate-pass rate, and auto-disable metadata |
| `macro_cache` | Latest DXY, US10Y, VIX, S&P 500, and Gold-Silver ratio snapshot |

---

## Migration Scripts

### Initialize TimescaleDB Hypertables
```bash
python migrate_to_timescaledb.py --database-url postgresql://ausight:pass@localhost:5432/ausight
```

### Migrate Existing SQLite Data to PostgreSQL
```bash
python migrate_to_postgres.py --sqlite-path data/monitoring.db --database-url postgresql://ausight:pass@localhost:5432/ausight
```

---

## Backups & Retention

- **SQLite backup:** Use SQLite online backup (`sqlite3 data/monitoring.db ".backup data/monitoring_backup.db"`) so WAL frames are flushed cleanly.
- **PostgreSQL / TimescaleDB backup:** Run `pg_dump -Fc "$DATABASE_URL" > ausight_backup.dump`.
- **Retention:** Retain `signals` and `forensics_events` for at least 6 months during forward paper testing to audit gate pass rates and agent decay.
