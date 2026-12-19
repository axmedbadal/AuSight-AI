"""Configuration loader, environment overrides, and instrument pip definitions."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path("config.json")

DEFAULT_PIP_DEFINITIONS: dict[str, dict[str, float]] = {
    "XAU_USD": {"pip_size": 0.1, "pip_value_usd_per_lot": 10.0, "lot_size": 100.0, "default_spread_pips": 2.0},
    "EUR_USD": {"pip_size": 0.0001, "pip_value_usd_per_lot": 10.0, "lot_size": 100000.0, "default_spread_pips": 0.8},
    "GBP_USD": {"pip_size": 0.0001, "pip_value_usd_per_lot": 10.0, "lot_size": 100000.0, "default_spread_pips": 1.2},
    "USD_JPY": {"pip_size": 0.01, "pip_value_usd_per_lot": 9.09, "lot_size": 100000.0, "default_spread_pips": 1.0},
    "AUD_USD": {"pip_size": 0.0001, "pip_value_usd_per_lot": 10.0, "lot_size": 100000.0, "default_spread_pips": 1.1},
}

SYMBOL_ALIASES: dict[str, str] = {
    "XAUUSD": "XAU_USD",
    "XAU/USD": "XAU_USD",
    "XAUUSD=X": "XAU_USD",
    "EURUSD": "EUR_USD",
    "EUR/USD": "EUR_USD",
    "EURUSD=X": "EUR_USD",
    "GBPUSD": "GBP_USD",
    "GBP/USD": "GBP_USD",
    "GBPUSD=X": "GBP_USD",
    "USDJPY": "USD_JPY",
    "USD/JPY": "USD_JPY",
    "JPY=X": "USD_JPY",
    "AUDUSD": "AUD_USD",
    "AUD/USD": "AUD_USD",
    "AUDUSD=X": "AUD_USD",
}


@dataclass(frozen=True)
class PipDefinition:
    """Forex/gold pip and lot specification for a single instrument."""

    symbol: str
    pip_size: float
    pip_value_usd_per_lot: float
    lot_size: float
    default_spread_pips: float = 1.0

    def price_to_pips(self, price_delta: float) -> float:
        """Convert an absolute price difference to pips."""
        if self.pip_size <= 0:
            raise ValueError(f"Invalid pip_size for {self.symbol}: {self.pip_size}")
        return abs(price_delta) / self.pip_size

    def pips_to_price(self, pips: float) -> float:
        """Convert a pip distance to an absolute price difference."""
        return pips * self.pip_size

    def units_to_lots(self, units: float) -> float:
        """Convert position size in units (or oz for XAU_USD) to standard lots."""
        if self.lot_size <= 0:
            raise ValueError(f"Invalid lot_size for {self.symbol}: {self.lot_size}")
        return units / self.lot_size

    def lots_to_units(self, lots: float) -> float:
        """Convert standard lots to position size in units (or oz for XAU_USD)."""
        return lots * self.lot_size


def normalize_symbol(symbol: str) -> str:
    """Normalize common forex/gold symbol formats to OANDA underscore style (e.g. ``EUR_USD``)."""
    cleaned = symbol.strip().upper()
    if cleaned in DEFAULT_PIP_DEFINITIONS:
        return cleaned
    if cleaned in SYMBOL_ALIASES:
        return SYMBOL_ALIASES[cleaned]
    if "/" in cleaned:
        return cleaned.replace("/", "_")
    return cleaned


def _load_dotenv_if_present(dotenv_path: Path = Path(".env")) -> None:
    """Best-effort .env loader without requiring external dependency."""
    if not dotenv_path.exists():
        return
    try:
        for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


def load_config(config_path: str | Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Load configuration JSON and apply environment variable overrides."""
    _load_dotenv_if_present()
    path = Path(config_path)
    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            cfg: dict[str, Any] = json.load(f)
    else:
        cfg = {
            "fx_universe": list(DEFAULT_PIP_DEFINITIONS.keys()),
            "timeframes": ["5m", "15m", "1h", "4h", "1d"],
            "default_timeframe": "15m",
            "data_source_priority": ["oanda", "twelvedata", "yahoo", "alpha_vantage"],
            "pip_definitions": DEFAULT_PIP_DEFINITIONS,
            "database": {"backend": "sqlite", "database_url": "", "db_path": "data/monitoring.db"},
            "initial_capital": 100000.0,
        }

    # Apply environment variable overrides
    env_map = {
        "OANDA_API_KEY": "oanda_api_key",
        "OANDA_ACCOUNT_ID": "oanda_account_id",
        "TWELVEDATA_API_KEY": "twelvedata_api_key",
        "ALPHAVANTAGE_API_KEY": "alphavantage_api_key",
        "NEWSAPI_KEY": "newsapi_key",
        "LOG_LEVEL": "log_level",
    }
    for env_key, cfg_key in env_map.items():
        val = os.getenv(env_key)
        if val is not None and val != "":
            cfg[cfg_key] = val

    db_cfg = cfg.setdefault("database", {})
    if os.getenv("DATABASE_URL"):
        db_cfg["database_url"] = os.environ["DATABASE_URL"]
    if os.getenv("DB_BACKEND"):
        db_cfg["backend"] = os.environ["DB_BACKEND"].lower()
    elif not db_cfg.get("database_url"):
        # Fail-safe default to SQLite when no DATABASE_URL is configured
        db_cfg.setdefault("backend", "sqlite")

    return cfg


def get_pip_definition(symbol: str, config: dict[str, Any] | None = None) -> PipDefinition:
    """Return ``PipDefinition`` for the given instrument."""
    norm = normalize_symbol(symbol)
    raw_defs = (config or {}).get("pip_definitions", {})
    entry = raw_defs.get(norm) or DEFAULT_PIP_DEFINITIONS.get(norm)
    if entry is None:
        return PipDefinition(
            symbol=norm,
            pip_size=0.0001,
            pip_value_usd_per_lot=10.0,
            lot_size=100000.0,
            default_spread_pips=1.5,
        )
    return PipDefinition(
        symbol=norm,
        pip_size=float(entry["pip_size"]),
        pip_value_usd_per_lot=float(entry["pip_value_usd_per_lot"]),
        lot_size=float(entry["lot_size"]),
        default_spread_pips=float(entry.get("default_spread_pips", 1.0)),
    )
