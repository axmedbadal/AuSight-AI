"""Verify read-only OANDA v20 practice connectivity (candles + pricing stream).

Requires optional free credentials in ``OANDA_API_KEY`` and ``OANDA_ACCOUNT_ID``
(or the same fields in ``config.json`` / ``.env``). This script only calls read-only
market-data endpoints: ``/instruments/{symbol}/candles`` and the practice
``/pricing/stream`` endpoint. No order endpoints exist in this repository.

Usage:
    python scripts/verify_oanda_practice.py
    python scripts/verify_oanda_practice.py --timeframe 15m --count 10 --skip-stream
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ausight_ai.core.config import load_config, normalize_symbol  # noqa: E402
from data_collector import DataCollector  # noqa: E402
from price_streamer import OANDA_PRACTICE_STREAM_HTTP_BASE, parse_price_message  # noqa: E402


def read_practice_stream_tick(
    account_id: str,
    api_key: str,
    instrument: str,
    timeout: float = 10.0,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """Read the first valid ``PRICE`` tick from the read-only OANDA practice stream."""
    sess = session or requests.Session()
    url = f"{OANDA_PRACTICE_STREAM_HTTP_BASE}/{account_id}/pricing/stream"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept-Datetime-Format": "RFC3339",
    }
    resp = sess.get(
        url,
        headers=headers,
        params={"instruments": normalize_symbol(instrument)},
        stream=True,
        timeout=(min(5.0, timeout), timeout),
    )
    try:
        resp.raise_for_status()
        deadline = time.monotonic() + max(1.0, float(timeout))
        for raw_line in resp.iter_lines(decode_unicode=True):
            if raw_line is None:
                continue
            tick = parse_price_message(raw_line)
            if tick is not None:
                return {
                    "symbol": tick.symbol,
                    "bid": tick.bid,
                    "ask": tick.ask,
                    "mid": tick.mid,
                    "spread_bps": tick.spread_bps,
                    "timestamp": tick.timestamp.isoformat(),
                }
            if time.monotonic() > deadline:
                break
    finally:
        close = getattr(resp, "close", None)
        if callable(close):
            close()
    raise RuntimeError(f"No PRICE tick received for {instrument} within {timeout:.1f}s")


def verify_practice_connectivity(
    config: dict[str, Any],
    timeframe: str = "15m",
    count: int = 10,
    timeout: float = 15.0,
    include_stream: bool = True,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """Return a verification report for practice candles and (optionally) one stream tick."""
    api_key = str(config.get("oanda_api_key", "") or "").strip()
    account_id = str(config.get("oanda_account_id", "") or "").strip()
    if not api_key or not account_id:
        raise RuntimeError(
            "OANDA practice credentials not configured; set OANDA_API_KEY and OANDA_ACCOUNT_ID "
            "(optional free practice account) and re-run this script"
        )

    cfg = dict(config)
    cfg["oanda_api_key"] = api_key
    cfg["oanda_account_id"] = account_id
    collector = DataCollector(cfg, session=session)
    symbols = [normalize_symbol(s) for s in cfg.get("fx_universe", [])]
    if not symbols:
        raise RuntimeError("fx_universe is empty")

    candles: dict[str, Any] = {}
    failures: list[str] = []
    for symbol in symbols:
        try:
            df, spread_bps = collector._fetch_oanda(symbol, timeframe, count)
            if df.empty:
                raise RuntimeError("empty candles")
            candles[symbol] = {
                "bars": int(len(df)),
                "latest_timestamp": df["timestamp"].iloc[-1].isoformat(),
                "latest_close": float(df["close"].iloc[-1]),
                "spread_bps": float(spread_bps),
            }
        except Exception as exc:  # noqa: BLE001 - collect per-instrument failures
            failures.append(f"{symbol}: {exc}")

    report: dict[str, Any] = {
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "timeframe": timeframe,
        "candles": candles,
        "stream": None,
        "failures": failures,
        "ok": False,
    }
    if failures:
        report["ok"] = False
        return report

    if include_stream:
        try:
            report["stream"] = read_practice_stream_tick(
                account_id,
                api_key,
                symbols[0],
                timeout=timeout,
                session=session,
            )
        except Exception as exc:  # noqa: BLE001 - stream is part of required verification
            report["failures"].append(f"stream {symbols[0]}: {exc}")
            report["ok"] = False
            return report

    report["ok"] = True
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify read-only OANDA practice candles + pricing stream")
    parser.add_argument("--config", default="config.json", help="Path to config.json")
    parser.add_argument("--timeframe", default="15m", help="Candle timeframe to verify")
    parser.add_argument("--count", type=int, default=10, help="Candles requested per instrument")
    parser.add_argument("--timeout", type=float, default=15.0, help="Per-request/stream read timeout")
    parser.add_argument("--skip-stream", action="store_true", help="Verify candles only (skip stream tick)")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    try:
        report = verify_practice_connectivity(
            cfg,
            timeframe=args.timeframe,
            count=args.count,
            timeout=args.timeout,
            include_stream=not args.skip_stream,
        )
    except Exception as exc:  # noqa: BLE001 - CLI failure path
        print(f"[OANDA] verification blocked/failed: {exc}")
        return 1
    for symbol, info in report["candles"].items():
        print(
            f"[OANDA] {symbol}: {info['bars']} bars ({args.timeframe}) "
            f"close={info['latest_close']:.5f} spread={info['spread_bps']:.2f}bps "
            f"latest={info['latest_timestamp']}"
        )
    if report.get("stream"):
        tick = report["stream"]
        print(
            f"[OANDA] stream {tick['symbol']}: bid={tick['bid']:.5f} ask={tick['ask']:.5f} "
            f"spread={tick['spread_bps']:.2f}bps"
        )
    if not report["ok"]:
        for failure in report["failures"]:
            print(f"[OANDA] failure: {failure}")
        return 1
    print("[OANDA] read-only practice connectivity verified (paper-trading data only; no orders sent)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
