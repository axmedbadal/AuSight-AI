"""Read-only daily/weekly health report for an AuSight AI soak database.

Usage:
    python scripts/soak_report.py
    python scripts/soak_report.py --weekly
    python scripts/soak_report.py --db data/soak_smoke.db --weekly
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from datetime import time as dt_time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ausight_ai.core.config import load_config  # noqa: E402
from session_clock import SessionClock  # noqa: E402

TIMEFRAME_MINUTES = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}
DEFAULT_UNIVERSE = ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"]
HEALTHY_COVERAGE_PCT = 80.0


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _ensure_utc(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _ensure_utc(dt)


def _bar_minutes(timeframe: str) -> int:
    return TIMEFRAME_MINUTES.get(str(timeframe), 15)


def _query(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
    cursor = conn.execute(sql, tuple(params))
    return [tuple(row) for row in cursor.fetchall()]


def _parse_json_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(x) for x in raw]
    text = str(raw).strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return [text]
    if isinstance(parsed, list):
        return [str(x) for x in parsed]
    if parsed is None:
        return []
    return [str(parsed)]


def _open_source(source: str | Path | sqlite3.Connection) -> tuple[sqlite3.Connection, bool, str]:
    if isinstance(source, sqlite3.Connection):
        return source, False, "in-memory"
    path = Path(source)
    if not path.exists():
        raise FileNotFoundError(f"database not found: {path}")
    uri = f"{path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    return conn, True, str(path)


def _db_size_bytes(path: Path) -> int:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            total += candidate.stat().st_size
    return total


def _human_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024.0 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{size} B"


def _fmt_dt(value: Any) -> str:
    dt = _parse_dt(value)
    if dt is None:
        return "n/a"
    return dt.strftime("%Y-%m-%d %H:%M")


def _fmt_2(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):.2f}"


def _fmt_money(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):,.2f}"


def _fmt_pct(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):.1f}%"


def _fmt_sources(sources: dict[str, int]) -> str:
    if not sources:
        return "none"
    return ", ".join(f"{k}={v}" for k, v in sorted(sources.items()) if v)


def _conf_stats(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "median": None, "max": None}
    ordered = sorted(values)
    return {
        "min": float(ordered[0]),
        "median": float(statistics.median(ordered)),
        "max": float(ordered[-1]),
    }


def _format_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    str_rows = [[str(cell) for cell in row] for row in rows]
    widths: list[int] = []
    for idx, header in enumerate(headers):
        col_width = len(str(header))
        for row in str_rows:
            col_width = max(col_width, len(row[idx]))
        widths.append(col_width)

    def render(vals: Sequence[str]) -> str:
        return "| " + " | ".join(vals[i].ljust(widths[i]) for i in range(len(widths))) + " |"

    separator = "+-" + "-+-".join("-" * width for width in widths) + "-+"
    lines = [separator, render([str(h) for h in headers]), separator]
    lines.extend(render(row) for row in str_rows)
    lines.append(separator)
    return "\n".join(lines)


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    def esc(value: Any) -> str:
        return str(value).replace("|", "\\|").replace("\n", " ")

    lines = [
        "| " + " | ".join(esc(h) for h in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(esc(cell) for cell in row) + " |")
    return "\n".join(lines)


def _build_weekly(
    config: dict[str, Any],
    coverage: list[dict[str, Any]],
    candle_rows: list[tuple[Any, ...]],
    signal_rows: list[tuple[Any, ...]],
    now: datetime,
) -> dict[str, Any]:
    clock = SessionClock(config)
    start = now - timedelta(days=7)
    actual_in_window: Counter[tuple[str, str]] = Counter()
    synthetic_groups: Counter[tuple[str, str]] = Counter()
    for sym, tf, ts_raw, source in candle_rows:
        ts = _parse_dt(ts_raw)
        if ts is not None and start <= ts <= now:
            actual_in_window[(str(sym), str(tf))] += 1
        if str(source or "").strip().lower() == "synthetic":
            synthetic_groups[(str(sym), str(tf))] += 1

    expected_cache: dict[str, int] = {}
    matrix: list[dict[str, Any]] = []
    low_coverage: list[str] = []
    stale: list[str] = []
    for entry in coverage:
        sym = str(entry["symbol"])
        tf = str(entry["timeframe"])
        if tf not in expected_cache:
            expected_cache[tf] = _expected_bars(clock, tf, start, now)
        expected = expected_cache[tf]
        actual = actual_in_window.get((sym, tf), 0)
        pct = round(min(100.0, actual / expected * 100.0), 1) if expected > 0 else 0.0
        matrix.append(
            {
                "symbol": sym,
                "timeframe": tf,
                "expected": expected,
                "actual": actual,
                "coverage_pct": pct,
            }
        )
        if pct < HEALTHY_COVERAGE_PCT:
            low_coverage.append(f"{sym} {tf} coverage {pct:.1f}% (<{HEALTHY_COVERAGE_PCT:.0f}%)")
        newest = _parse_dt(entry.get("newest"))
        if newest is not None:
            age_min = (now - newest).total_seconds() / 60.0
            if age_min > 2.0 * _bar_minutes(tf):
                stale.append(
                    f"{sym} {tf} newest candle is {age_min / _bar_minutes(tf):.1f} bars old (>2x)"
                )

    day_counts: Counter[str] = Counter()
    for row in signal_rows:
        ts_text = str(row[0])
        day_key = ts_text[:10]
        parsed = _parse_dt(ts_text)
        if parsed is not None:
            day_key = parsed.date().isoformat()
        day_counts[day_key] += 1

    silent_days: list[str] = []
    for offset in range(6, -1, -1):
        day = (now - timedelta(days=offset)).date()
        noon = datetime.combine(day, dt_time(12, 0), tzinfo=timezone.utc)
        if clock.is_market_open(noon) and day_counts.get(day.isoformat(), 0) == 0:
            silent_days.append(f"zero signals on {day.isoformat()}")

    synthetic_anomalies = [
        f"synthetic candles in {sym} {tf}: {count} rows"
        for (sym, tf), count in sorted(synthetic_groups.items())
    ]

    anomalies: list[str] = []
    anomalies.extend(low_coverage)
    anomalies.extend(stale)
    anomalies.extend(silent_days)
    anomalies.extend(synthetic_anomalies)

    reasons: list[str] = []
    if low_coverage:
        reasons.append(f"{len(low_coverage)} symbol/timeframe pair(s) below {HEALTHY_COVERAGE_PCT:.0f}% coverage")
    if stale:
        reasons.append(f"{len(stale)} stale pair(s) (>2x bar interval)")
    if silent_days:
        reasons.append(f"{len(silent_days)} market day(s) with zero signals")
    if synthetic_anomalies:
        reasons.append(f"{len(synthetic_anomalies)} pair(s) with synthetic candles")
    if reasons:
        verdict = "SOAK DEGRADED - " + "; ".join(reasons)
    else:
        verdict = "SOAK HEALTHY - no anomalies detected"

    return {
        "window_start": start.isoformat(),
        "window_end": now.isoformat(),
        "matrix": matrix,
        "anomalies": anomalies,
        "verdict": verdict,
    }


def _expected_bars(clock: SessionClock, timeframe: str, start: datetime, end: datetime) -> int:
    step_seconds = _bar_minutes(timeframe) * 60
    start_epoch = int(start.timestamp())
    end_epoch = int(end.timestamp())
    first = start_epoch - (start_epoch % step_seconds)
    if first < start_epoch:
        first += step_seconds
    count = 0
    tick = first
    while tick <= end_epoch:
        if clock.is_market_open(datetime.fromtimestamp(tick, tz=timezone.utc)):
            count += 1
        tick += step_seconds
    return count


def build_report(
    source: str | Path | sqlite3.Connection,
    config: dict[str, Any] | None = None,
    now_utc: datetime | None = None,
    weekly: bool = False,
) -> dict[str, Any]:
    """Build a soak report from a SQLite path or an existing connection (read-only for paths)."""
    config = config or {}
    now = _ensure_utc(now_utc)
    conn, should_close, db_label = _open_source(source)
    try:
        candle_rows = _query(conn, "SELECT symbol, timeframe, timestamp, source FROM candles")
        candle_agg = _query(
            conn,
            """
            SELECT symbol, timeframe, COUNT(*), MIN(timestamp), MAX(timestamp)
            FROM candles
            GROUP BY symbol, timeframe
            """,
        )
        source_rows = _query(
            conn,
            "SELECT symbol, timeframe, source, COUNT(*) FROM candles GROUP BY symbol, timeframe, source",
        )
        signal_rows = _query(conn, "SELECT timestamp, gate_passed, confidence FROM signals")
        reason_rows = _query(
            conn,
            "SELECT reasons FROM forensics_events WHERE stage = 'signal_integrity_gate' AND decision = 'REJECTED'",
        )
        trade_rows = _query(
            conn,
            """
            SELECT trade_id, symbol, exit_price, closed_at_utc, net_pnl, status
            FROM paper_trades
            ORDER BY opened_at_utc ASC
            """,
        )
        candle_error_rows = _query(
            conn,
            """
            SELECT COUNT(*) FROM forensics_events
            WHERE lower(stage) LIKE '%candle%' AND upper(decision) IN ('ERROR', 'FAILED')
            """,
        )
        feed_event_rows = _query(
            conn,
            """
            SELECT timestamp, symbol, stage, decision, reasons FROM forensics_events
            WHERE lower(stage) LIKE '%feed%' OR stage = 'soak_collection'
            ORDER BY id DESC LIMIT 10
            """,
        )
        last_forensics = _query(
            conn,
            "SELECT timestamp, symbol, stage, decision, reasons FROM forensics_events ORDER BY id DESC LIMIT 5",
        )
    finally:
        if should_close:
            conn.close()

    agg_map = {(str(r[0]), str(r[1])): r for r in candle_agg}
    source_map: dict[tuple[str, str], dict[str, int]] = {}
    for sym, tf, src, count in source_rows:
        key = (str(sym), str(tf))
        source_map.setdefault(key, {})[str(src or "unknown")] = int(count)

    configured_symbols = [str(s) for s in (config.get("fx_universe") or DEFAULT_UNIVERSE)]
    observed_symbols = {str(r[0]) for r in candle_rows}
    symbols = configured_symbols + sorted(observed_symbols - set(configured_symbols))
    observed_timeframes = {str(r[1]) for r in candle_rows}
    if not observed_timeframes:
        observed_timeframes = {str(config.get("default_timeframe", "15m"))}
    timeframes = sorted(observed_timeframes, key=lambda tf: (_bar_minutes(tf), tf))

    coverage: list[dict[str, Any]] = []
    for sym in symbols:
        for tf in timeframes:
            row = agg_map.get((sym, tf))
            count = int(row[2]) if row else 0
            oldest_dt = _parse_dt(row[3]) if row else None
            newest_dt = _parse_dt(row[4]) if row else None
            staleness_bars = None
            if newest_dt is not None:
                staleness_bars = round(max(0.0, (now - newest_dt).total_seconds() / 60.0 / _bar_minutes(tf)), 2)
            coverage.append(
                {
                    "symbol": sym,
                    "timeframe": tf,
                    "count": count,
                    "oldest": oldest_dt.isoformat() if oldest_dt else None,
                    "newest": newest_dt.isoformat() if newest_dt else None,
                    "staleness_bars": staleness_bars,
                    "sources": source_map.get((sym, tf), {}),
                }
            )

    total_signals = len(signal_rows)
    accepted_conf = [float(r[2]) for r in signal_rows if int(r[1] or 0)]
    rejected_conf = [float(r[2]) for r in signal_rows if not int(r[1] or 0)]
    passed_signals = len(accepted_conf)
    rejected_signals = total_signals - passed_signals
    pass_rate = (passed_signals / total_signals * 100.0) if total_signals else 0.0

    reason_counter: Counter[str] = Counter()
    for row in reason_rows:
        for reason in _parse_json_list(row[0]):
            reason_counter[reason] += 1
    top_reasons = sorted(reason_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:10]

    by_symbol: Counter[str] = Counter()
    closed_pnls: list[tuple[datetime, float]] = []
    gross_wins = 0.0
    gross_losses = 0.0
    wins = 0
    for _trade_id, sym, exit_price, closed_at, net_pnl, status in trade_rows:
        by_symbol[str(sym)] += 1
        is_closed = (
            str(status or "").upper() != "OPEN"
            or exit_price is not None
            or closed_at is not None
        )
        if not is_closed:
            continue
        pnl = float(net_pnl or 0.0)
        closed_dt = _parse_dt(closed_at) or datetime.min.replace(tzinfo=timezone.utc)
        closed_pnls.append((closed_dt, pnl))
        if pnl > 0:
            wins += 1
            gross_wins += pnl
        elif pnl < 0:
            gross_losses += abs(pnl)

    closed_pnls.sort(key=lambda item: item[0])
    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for _, pnl in closed_pnls:
        cumulative += pnl
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)
    closed_count = len(closed_pnls)
    cumulative_pnl = sum(pnl for _, pnl in closed_pnls)
    win_rate = (wins / closed_count * 100.0) if closed_count else None
    profit_factor = (gross_wins / gross_losses) if gross_losses > 0 else None

    db_size = _db_size_bytes(Path(source)) if not isinstance(source, sqlite3.Connection) else 0
    last_events = [
        {
            "timestamp": str(row[0]),
            "symbol": str(row[1]),
            "stage": str(row[2]),
            "decision": str(row[3]),
            "reasons": "; ".join(_parse_json_list(row[4])),
        }
        for row in last_forensics
    ]
    feed_events = [
        {
            "timestamp": str(row[0]),
            "symbol": str(row[1]),
            "stage": str(row[2]),
            "decision": str(row[3]),
            "reasons": "; ".join(_parse_json_list(row[4])),
        }
        for row in feed_event_rows
    ]

    report: dict[str, Any] = {
        "generated_at_utc": now.isoformat(),
        "report_date": now.strftime("%Y%m%d"),
        "db_label": db_label,
        "coverage": coverage,
        "signals": {
            "total": total_signals,
            "passed": passed_signals,
            "rejected": rejected_signals,
            "pass_rate": pass_rate,
            "confidence": {
                "accepted": _conf_stats(accepted_conf),
                "rejected": _conf_stats(rejected_conf),
            },
            "rejection_reasons": top_reasons,
        },
        "paper_trades": {
            "total": len(trade_rows),
            "closed": closed_count,
            "open": len(trade_rows) - closed_count,
            "by_symbol": dict(sorted(by_symbol.items())),
            "wins": wins,
            "win_rate": win_rate,
            "cumulative_pnl": cumulative_pnl,
            "max_drawdown": max_drawdown if closed_count else None,
            "profit_factor": profit_factor,
        },
        "system_health": {
            "db_size_bytes": db_size,
            "db_size_human": _human_bytes(db_size) if db_size else ("in-memory" if isinstance(source, sqlite3.Connection) else "0 B"),
            "candle_write_errors": int(candle_error_rows[0][0]) if candle_error_rows else 0,
            "feed_health_events": len(feed_events),
            "feed_health_transitions": feed_events,
            "last_forensics": last_events,
        },
        "weekly": None,
    }
    if weekly:
        report["weekly"] = _build_weekly(config, coverage, candle_rows, signal_rows, now)
    return report


def render_console(report: dict[str, Any]) -> str:
    lines: list[str] = [
        "=" * 78,
        f"AuSight AI Soak Report - {_fmt_dt(report['generated_at_utc'])} UTC",
        "=" * 78,
        f"Database: {report['db_label']} | size: {report['system_health']['db_size_human']}",
        "",
        "[1] DATA COVERAGE (candles)",
    ]
    cov_rows = [
        (
            entry["symbol"],
            entry["timeframe"],
            entry["count"],
            _fmt_dt(entry["oldest"]),
            _fmt_dt(entry["newest"]),
            "n/a" if entry["staleness_bars"] is None else f"{entry['staleness_bars']:.1f}",
            _fmt_sources(entry["sources"]),
        )
        for entry in report["coverage"]
    ]
    lines.append(
        _format_table(["Symbol", "TF", "Count", "Oldest(UTC)", "Newest(UTC)", "Stale(bars)", "Sources"], cov_rows)
    )

    sig = report["signals"]
    lines.extend(
        [
            "",
            "[2] SIGNALS",
            f"Total signals: {sig['total']} | gate PASS: {sig['passed']} | REJECT: {sig['rejected']} "
            f"| pass rate: {sig['pass_rate']:.1f}%",
        ]
    )
    for label in ("accepted", "rejected"):
        conf = sig["confidence"][label]
        if conf["min"] is None:
            lines.append(f"Confidence {label}: n/a")
        else:
            lines.append(
                f"Confidence {label}: min={conf['min']:.2f} median={conf['median']:.2f} max={conf['max']:.2f}"
            )
    if sig["rejection_reasons"]:
        lines.append("Top rejection reasons (forensics):")
        lines.append(
            _format_table(
                ["Count", "Reason"],
                [(count, reason) for reason, count in sig["rejection_reasons"]],
            )
        )
    else:
        lines.append("Top rejection reasons (forensics): none")

    trades = report["paper_trades"]
    lines.extend(
        [
            "",
            "[3] PAPER TRADES",
            f"Total: {trades['total']} | closed: {trades['closed']} | open: {trades['open']} "
            f"| win rate: {_fmt_pct(trades['win_rate'])} | cumulative P&L: {_fmt_money(trades['cumulative_pnl'])} "
            f"| max drawdown: {_fmt_money(trades['max_drawdown'])} "
            f"| profit factor: {_fmt_2(trades['profit_factor'])}",
            "Per-symbol count: "
            + (", ".join(f"{sym}={cnt}" for sym, cnt in trades["by_symbol"].items()) or "none"),
        ]
    )

    health = report["system_health"]
    lines.extend(
        [
            "",
            "[4] SYSTEM HEALTH",
            f"DB size: {health['db_size_human']}",
            f"Candle-write errors (forensics): {health['candle_write_errors']}",
            f"Feed-health/collection events (forensics): {health['feed_health_events']}",
        ]
    )
    if health.get("feed_health_transitions"):
        lines.append(
            "Recent feed-health/collection events: "
            + "; ".join(
                f"{_fmt_dt(ev['timestamp'])} {ev['symbol']} {ev['stage']}={ev['decision']}"
                for ev in health["feed_health_transitions"][:5]
            )
        )
    else:
        lines.append("Recent feed-health/collection events: none recorded")
    lines.append("Last 5 forensics events:")
    if health["last_forensics"]:
        lines.append(
            _format_table(
                ["Time(UTC)", "Symbol", "Stage", "Decision", "Reasons"],
                [
                    (
                        _fmt_dt(ev["timestamp"]),
                        ev["symbol"],
                        ev["stage"],
                        ev["decision"],
                        ev["reasons"][:70],
                    )
                    for ev in health["last_forensics"]
                ],
            )
        )
    else:
        lines.append("  none")

    weekly = report.get("weekly")
    if weekly:
        lines.extend(
            [
                "",
                "[5] WEEKLY INTEGRITY DRILL (last 7 days, market-hours-aware)",
                _format_table(
                    ["Symbol", "TF", "Expected", "Actual", "Coverage %"],
                    [
                        (
                            row["symbol"],
                            row["timeframe"],
                            row["expected"],
                            row["actual"],
                            f"{row['coverage_pct']:.1f}%",
                        )
                        for row in weekly["matrix"]
                    ],
                ),
                "Anomalies:",
            ]
        )
        if weekly["anomalies"]:
            lines.extend(f"  - {item}" for item in weekly["anomalies"])
        else:
            lines.append("  none")
        lines.append(f"Verdict: {weekly['verdict']}")

    lines.extend(
        [
            "",
            "=" * 78,
            "Reference bands (project plan):",
            "  Gate pass rate healthy band: 5-20%",
            "  Win rate expectation: 45-55% once enough trades exist",
            "  Profit factor expectation: 1.0-1.5",
            "=" * 78,
        ]
    )
    return "\n".join(lines)


def render_markdown(report: dict[str, Any]) -> str:
    sig = report["signals"]
    trades = report["paper_trades"]
    health = report["system_health"]
    lines: list[str] = [
        f"# AuSight AI Soak Report - {_fmt_dt(report['generated_at_utc'])} UTC",
        "",
        f"- **Database:** `{report['db_label']}` ({health['db_size_human']})",
        "",
        "## 1. Data coverage (candles)",
        "",
        _md_table(
            ["Symbol", "TF", "Count", "Oldest(UTC)", "Newest(UTC)", "Stale(bars)", "Sources"],
            [
                (
                    entry["symbol"],
                    entry["timeframe"],
                    entry["count"],
                    _fmt_dt(entry["oldest"]),
                    _fmt_dt(entry["newest"]),
                    "n/a" if entry["staleness_bars"] is None else f"{entry['staleness_bars']:.1f}",
                    _fmt_sources(entry["sources"]),
                )
                for entry in report["coverage"]
            ],
        ),
        "",
        "## 2. Signals",
        "",
        f"- Total signals: **{sig['total']}** | gate PASS: **{sig['passed']}** | REJECT: **{sig['rejected']}** "
        f"| pass rate: **{sig['pass_rate']:.1f}%**",
    ]
    for label in ("accepted", "rejected"):
        conf = sig["confidence"][label]
        if conf["min"] is None:
            lines.append(f"- Confidence {label}: n/a")
        else:
            lines.append(
                f"- Confidence {label}: min={conf['min']:.2f}, median={conf['median']:.2f}, max={conf['max']:.2f}"
            )
    lines.append("")
    if sig["rejection_reasons"]:
        lines.append("### Top rejection reasons (forensics)")
        lines.append("")
        lines.append(
            _md_table(
                ["Count", "Reason"],
                [(count, reason) for reason, count in sig["rejection_reasons"]],
            )
        )
    else:
        lines.append("Top rejection reasons (forensics): none")
    lines.extend(
        [
            "",
            "## 3. Paper trades",
            "",
            f"- Total: **{trades['total']}** | closed: **{trades['closed']}** | open: **{trades['open']}**",
            f"- Win rate: **{_fmt_pct(trades['win_rate'])}** | cumulative P&L: **{_fmt_money(trades['cumulative_pnl'])}** "
            f"| max drawdown: **{_fmt_money(trades['max_drawdown'])}** | profit factor: **{_fmt_2(trades['profit_factor'])}**",
            "- Per-symbol count: "
            + (", ".join(f"{sym}={cnt}" for sym, cnt in trades["by_symbol"].items()) or "none"),
            "",
            "## 4. System health",
            "",
            f"- DB size: {health['db_size_human']}",
            f"- Candle-write errors (forensics): {health['candle_write_errors']}",
            f"- Feed-health/collection events (forensics): {health['feed_health_events']}",
        ]
    )
    if health.get("feed_health_transitions"):
        lines.append(
            "- Recent feed-health/collection events: "
            + "; ".join(
                f"{_fmt_dt(ev['timestamp'])} {ev['symbol']} {ev['stage']}={ev['decision']}"
                for ev in health["feed_health_transitions"][:5]
            )
        )
    else:
        lines.append("- Recent feed-health/collection events: none recorded")
    lines.extend(["- Last 5 forensics events:", ""])
    if health["last_forensics"]:
        lines.append(
            _md_table(
                ["Time(UTC)", "Symbol", "Stage", "Decision", "Reasons"],
                [
                    (
                        _fmt_dt(ev["timestamp"]),
                        ev["symbol"],
                        ev["stage"],
                        ev["decision"],
                        ev["reasons"][:120],
                    )
                    for ev in health["last_forensics"]
                ],
            )
        )
    else:
        lines.append("none")

    weekly = report.get("weekly")
    if weekly:
        lines.extend(
            [
                "",
                "## 5. Weekly integrity drill (last 7 days, market-hours-aware)",
                "",
                _md_table(
                    ["Symbol", "TF", "Expected", "Actual", "Coverage %"],
                    [
                        (
                            row["symbol"],
                            row["timeframe"],
                            row["expected"],
                            row["actual"],
                            f"{row['coverage_pct']:.1f}%",
                        )
                        for row in weekly["matrix"]
                    ],
                ),
                "",
                "### Anomalies",
                "",
            ]
        )
        if weekly["anomalies"]:
            lines.extend(f"- {item}" for item in weekly["anomalies"])
        else:
            lines.append("none")
        lines.extend(["", f"**Verdict:** {weekly['verdict']}"])

    lines.extend(
        [
            "",
            "## Reference bands (project plan)",
            "",
            "- Gate pass rate healthy band: **5-20%**",
            "- Win rate expectation: **45-55%** once enough trades exist",
            "- Profit factor expectation: **1.0-1.5**",
            "",
        ]
    )
    return "\n".join(lines)


def write_markdown(report: dict[str, Any], output_dir: str | Path) -> Path:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"soak_report_{report['report_date']}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AuSight AI read-only soak health report")
    parser.add_argument("--config", default="config.json", help="Path to config.json")
    parser.add_argument("--db", default="", help="SQLite database path override")
    parser.add_argument("--weekly", action="store_true", help="Include 7-day integrity drill and verdict")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_config(args.config)
    if args.db:
        config.setdefault("database", {})["db_path"] = args.db
    db_path = Path(str((config.get("database") or {}).get("db_path", "data/monitoring.db")))
    if not db_path.exists():
        print(f"[SOAK REPORT] database not found: {db_path}")
        return 1
    try:
        report = build_report(db_path, config, weekly=args.weekly)
    except Exception as exc:  # noqa: BLE001 - CLI failure path
        print(f"[SOAK REPORT] failed to build report: {type(exc).__name__}: {exc}")
        return 1
    print(render_console(report))
    out_path = write_markdown(report, config.get("output_dir", "output"))
    print(f"[SOAK REPORT] markdown copy: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
