"""Long-running, restart-safe soak runner for real market data + paper trades.

Cycles every ``--interval-min`` minutes across the configured FX/gold universe,
skips closed-market periods, refuses synthetic fallback, and persists candles
plus signal/forensics/paper-trade state into the database (SQLite by default).

Usage:
    python scripts/run_soak.py --interval-min 15
    python scripts/run_soak.py --interval-min 1 --max-cycles 3 --db data/soak_smoke.db
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ausight_ai.core.config import load_config, normalize_symbol  # noqa: E402
from session_clock import SessionClock  # noqa: E402
from trading_orchestrator import TradingOrchestrator  # noqa: E402

logger = logging.getLogger("ausight.soak")
PrintFn = Callable[[str], None]


def _default_print(message: str) -> None:
    print(message, flush=True)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AuSight AI soak runner (paper-only)")
    parser.add_argument("--config", default="config.json", help="Path to config.json")
    parser.add_argument(
        "--interval-min",
        type=int,
        default=15,
        help="Minutes between cycles (5-60 for unbounded soak; 1-4 allowed only with finite --max-cycles)",
    )
    parser.add_argument("--db", default="", help="SQLite database path override (default: config database.db_path)")
    parser.add_argument("--max-cycles", type=int, default=0, help="Maximum cycles to run (0 = infinite)")
    parser.add_argument("--dry-run", action="store_true", help="Print planned cycles without fetching or DB writes")
    return parser


def validate_interval(interval_min: int, max_cycles: int) -> None:
    if max_cycles < 0:
        raise ValueError("--max-cycles must be >= 0")
    if interval_min < 1 or interval_min > 60:
        raise ValueError("--interval-min must be within 1-60 minutes")
    if interval_min < 5 and max_cycles == 0:
        raise ValueError(
            "--interval-min must be 5-60 for an unbounded soak "
            "(1-4 allowed only with finite --max-cycles for smoke runs)"
        )


def _count_candles(orch: Any, symbol: str, timeframe: str) -> int | None:
    db = getattr(orch, "db", None)
    counter = getattr(db, "count_candles", None)
    if not callable(counter):
        return None
    try:
        return int(counter(symbol, timeframe))
    except Exception:  # noqa: BLE001 - reporting helper must never break a soak cycle
        return None


def _log_collection_failure(
    orch: Any,
    symbol: str,
    timeframe: str,
    exc: Exception,
    now_utc: datetime,
    emit: PrintFn,
) -> None:
    emit(f"  {symbol}: collection failed ({type(exc).__name__}: {exc}); logged to forensics, continuing")
    db = getattr(orch, "db", None)
    if db is None:
        return
    try:
        db.log_forensics(
            symbol=symbol,
            stage="soak_collection",
            decision="SKIPPED",
            reasons=[f"Collection failed: {exc}"],
            details={
                "timeframe": timeframe,
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
            timestamp=now_utc.isoformat(),
        )
    except Exception as exc2:  # noqa: BLE001 - runner must survive forensics failures too
        logger.warning("Failed to log soak collection failure for %s: %s", symbol, exc2)


def _interruptible_sleep(total_seconds: float, stop_event: threading.Event, sleep_fn: Callable[[float], None]) -> None:
    deadline = time.monotonic() + max(0.0, float(total_seconds))
    while not stop_event.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        sleep_fn(min(1.0, remaining))


def run_soak(
    args: argparse.Namespace,
    config: dict[str, Any] | None = None,
    *,
    stop_event: threading.Event | None = None,
    clock: SessionClock | None = None,
    orchestrator_factory: Callable[[dict[str, Any]], Any] | None = None,
    now_fn: Callable[[], datetime] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    print_fn: PrintFn | None = None,
) -> int:
    emit = print_fn or _default_print
    interval_min = int(getattr(args, "interval_min", 15))
    max_cycles = int(getattr(args, "max_cycles", 0))
    dry_run = bool(getattr(args, "dry_run", False))
    validate_interval(interval_min, max_cycles)

    config = config or load_config(getattr(args, "config", "config.json"))
    db_override = str(getattr(args, "db", "") or "")
    if db_override:
        config.setdefault("database", {})["db_path"] = db_override
    db_cfg = config.get("database", {}) or {}
    db_path = str(db_cfg.get("db_path", "data/monitoring.db"))
    backend = str(db_cfg.get("backend", "sqlite"))
    symbols = [normalize_symbol(str(s)) for s in (config.get("fx_universe") or [])]
    timeframe = str(config.get("default_timeframe", "15m"))
    bars = int(config.get("soak_bars", 250))

    emit("[SOAK] AuSight AI soak runner (paper-only, fail-closed data)")
    emit(
        f"[SOAK] interval: {interval_min} min | max_cycles: {max_cycles}"
        f"{' (infinite)' if max_cycles == 0 else ''} | dry_run: {dry_run}"
    )
    emit(f"[SOAK] universe: {', '.join(symbols)}")
    emit(f"[SOAK] timeframe: {timeframe} | bars_per_fetch: {bars}")
    emit(f"[SOAK] db: {db_path} (backend={backend})")
    emit(f"[SOAK] python: {sys.version.split()[0]} | pid: {os.getpid()}")

    if stop_event is None:
        stop_event = threading.Event()
    if clock is None:
        clock = SessionClock(config)
    if now_fn is None:
        now_fn = _utc_now
    factory = orchestrator_factory or TradingOrchestrator

    orch: Any = None
    cycles_run = 0
    while not stop_event.is_set():
        if max_cycles > 0 and cycles_run >= max_cycles:
            break
        cycles_run += 1
        now_utc = now_fn()
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)
        else:
            now_utc = now_utc.astimezone(timezone.utc)
        total_label = str(max_cycles) if max_cycles > 0 else "inf"
        emit(f"[SOAK] cycle {cycles_run}/{total_label} @ {now_utc.isoformat()}")

        if not clock.is_market_open(now_utc):
            emit("[SOAK] market closed, skipping")
        elif dry_run:
            for sym in symbols:
                emit(f"[SOAK] DRY-RUN {sym} {timeframe}: would fetch + analyze (no DB writes)")
        else:
            if orch is None:
                try:
                    orch = factory(config)
                except Exception as exc:  # noqa: BLE001 - clear startup failure without traceback
                    emit(f"[SOAK] orchestrator initialization failed: {type(exc).__name__}: {exc}")
                    return 1
            for sym in symbols:
                try:
                    outcome = orch.run_symbol_cycle(
                        sym,
                        timeframe=timeframe,
                        allow_synthetic_fallback=False,
                        bars=bars,
                        extra_context={"now_utc": now_utc},
                    )
                    sig = outcome.bundle.council_signal
                    gate = "PASS" if outcome.bundle.gate_result.passed else "REJECT"
                    count = _count_candles(orch, sym, timeframe)
                    count_text = str(count) if count is not None else "n/a"
                    emit(
                        f"  {sym}: source={outcome.data_source} dir={sig.direction} "
                        f"conf={sig.confidence:.2f} gate={gate} "
                        f"exec={'OPEN' if outcome.execution.executed else 'NONE'} "
                        f"candles={count_text}"
                    )
                except Exception as exc:  # noqa: BLE001 - one failed symbol must not crash the soak
                    _log_collection_failure(orch, sym, timeframe, exc, now_utc, emit)

        if stop_event.is_set():
            break
        if max_cycles > 0 and cycles_run >= max_cycles:
            break
        emit(f"[SOAK] sleeping {interval_min} min until next cycle (Ctrl+C to stop gracefully)")
        _interruptible_sleep(interval_min * 60, stop_event, sleep_fn)

    emit(f"[SOAK] stopped cleanly after {cycles_run} cycle(s)")
    return 0


def _install_signal_handlers(stop_event: threading.Event, emit: PrintFn) -> dict[Any, Any]:
    def handler(signum: int, _frame: Any) -> None:
        if not stop_event.is_set():
            emit(f"[SOAK] signal {signum} received; finishing current cycle and exiting cleanly")
            stop_event.set()

    previous: dict[Any, Any] = {}
    for name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            previous[sig] = signal.signal(sig, handler)
        except (ValueError, OSError):
            continue
    return previous


def _restore_signal_handlers(previous: dict[Any, Any]) -> None:
    for sig, old in previous.items():
        try:
            signal.signal(sig, old)
        except (ValueError, OSError):
            continue


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        validate_interval(args.interval_min, args.max_cycles)
    except ValueError as exc:
        print(f"[SOAK] {exc}")
        return 2
    config = load_config(args.config)
    stop_event = threading.Event()
    previous = _install_signal_handlers(stop_event, _default_print)
    try:
        return run_soak(args, config, stop_event=stop_event)
    finally:
        _restore_signal_handlers(previous)


if __name__ == "__main__":
    sys.exit(main())
