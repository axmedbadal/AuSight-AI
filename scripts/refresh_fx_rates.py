"""Refresh the free, keyless FX conversion cache used for multi-currency paper accounting.

Fetches USD exchange rates from Yahoo Finance's public chart endpoint and writes a
timestamped JSON overlay read by ``ausight_ai.core.config.get_currency_converter``.
Older caches expire automatically; static ``fx_rates_usd_per_unit`` defaults stay as
the offline fail-safe when feeds are unavailable.

Usage:
    python scripts/refresh_fx_rates.py
    python scripts/refresh_fx_rates.py --config config.json --output data/fx_rates.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart"

# currency -> (Yahoo ticker, invert?) where direct tickers quote USD per unit and
# inverted tickers (USDJPY, USDCAD, USDCHF) quote units per USD.
YAHOO_FX_PAIRS: dict[str, tuple[str, bool]] = {
    "EUR": ("EURUSD=X", False),
    "GBP": ("GBPUSD=X", False),
    "AUD": ("AUDUSD=X", False),
    "NZD": ("NZDUSD=X", False),
    "JPY": ("JPY=X", True),
    "CAD": ("USDCAD=X", True),
    "CHF": ("USDCHF=X", True),
}


def fetch_yahoo_price(session: requests.Session, ticker: str, timeout: float = 15.0) -> float:
    """Fetch the latest price for ``ticker`` from Yahoo's public chart endpoint."""
    resp = session.get(
        f"{YAHOO_CHART_URL}/{ticker}",
        params={"range": "5d", "interval": "1d"},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=timeout,
    )
    resp.raise_for_status()
    payload = resp.json()
    chart = payload.get("chart") or {}
    results = chart.get("result") or []
    if not results:
        err = chart.get("error") or {}
        raise RuntimeError(f"Yahoo Finance error for {ticker}: {err.get('description', 'no result')}")
    result = results[0]
    meta = result.get("meta") or {}
    for candidate in (
        meta.get("regularMarketPrice"),
        meta.get("previousClose"),
    ):
        try:
            price = float(candidate)
        except (TypeError, ValueError):
            continue
        if price > 0:
            return price
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    closes = [float(c) for c in (quote.get("close") or []) if c is not None]
    if not closes or closes[-1] <= 0:
        raise RuntimeError(f"Yahoo Finance returned empty data for {ticker}")
    return closes[-1]


def fetch_fx_rates(
    session: requests.Session | None = None,
    timeout: float = 15.0,
) -> tuple[dict[str, float], list[str]]:
    """Return ``(rates_usd_per_unit, failures)`` for the supported currencies."""
    sess = session or requests.Session()
    rates: dict[str, float] = {"USD": 1.0}
    failures: list[str] = []
    for code, (ticker, invert) in YAHOO_FX_PAIRS.items():
        try:
            quoted = fetch_yahoo_price(sess, ticker, timeout=timeout)
            rate = (1.0 / quoted) if invert else quoted
            if rate <= 0:
                raise ValueError(f"non-positive rate from {ticker}")
            rates[code] = round(rate, 8)
        except Exception as exc:  # noqa: BLE001 - report each provider failure and continue
            failures.append(f"{code} ({ticker}): {exc}")
    return rates, failures


def write_fx_rates_cache(
    output_path: str | Path,
    rates: dict[str, float],
    failures: list[str] | None = None,
    generated_at_utc: datetime | None = None,
) -> Path:
    """Atomically write the timestamped FX cache JSON."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "generated_at_utc": (generated_at_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(),
        "source": "Yahoo Finance public chart endpoint",
        "rates_usd_per_unit": dict(sorted(rates.items())),
        "failures": list(failures or []),
    }
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)
    return path


def run_refresh(
    config_path: str,
    output: str = "",
    timeout: float = 15.0,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """Fetch FX rates and persist the cache according to config; raises when all fetches fail."""
    from ausight_ai.core.config import load_config

    cfg = load_config(config_path)
    target = output or str(cfg.get("fx_rates_cache_file", "data/fx_rates.json") or "data/fx_rates.json")
    rates, failures = fetch_fx_rates(session=session, timeout=timeout)
    if len(rates) <= 1:
        raise RuntimeError("No FX rates fetched; keeping existing cache/static defaults: " + "; ".join(failures))
    path = write_fx_rates_cache(target, rates, failures)
    return {"path": str(path), "rates_usd_per_unit": rates, "failures": failures}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh keyless Yahoo Finance FX conversion cache")
    parser.add_argument("--config", default="config.json", help="Path to config.json")
    parser.add_argument("--output", default="", help="Override cache output path")
    parser.add_argument("--timeout", type=float, default=15.0, help="Per-ticker request timeout seconds")
    args = parser.parse_args(argv)
    try:
        result = run_refresh(args.config, output=args.output, timeout=args.timeout)
    except Exception as exc:  # noqa: BLE001 - CLI failure path
        print(f"[FX] refresh failed: {exc}")
        return 1
    print(f"[FX] wrote {result['path']} with {len(result['rates_usd_per_unit']) - 1} rates")
    for code, rate in sorted(result["rates_usd_per_unit"].items()):
        print(f"[FX] {code} -> ${rate:.6f}")
    for failure in result["failures"]:
        print(f"[FX] warning: {failure}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
