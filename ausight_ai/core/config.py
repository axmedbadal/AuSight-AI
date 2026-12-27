"""Configuration loader, environment overrides, and instrument pip definitions."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = Path("config.json")

DEFAULT_PIP_DEFINITIONS: dict[str, dict[str, float]] = {
    "XAU_USD": {"pip_size": 0.1, "pip_value_usd_per_lot": 10.0, "lot_size": 100.0, "default_spread_pips": 2.0},
    "EUR_USD": {"pip_size": 0.0001, "pip_value_usd_per_lot": 10.0, "lot_size": 100000.0, "default_spread_pips": 0.8},
    "GBP_USD": {"pip_size": 0.0001, "pip_value_usd_per_lot": 10.0, "lot_size": 100000.0, "default_spread_pips": 1.2},
    "USD_JPY": {"pip_size": 0.01, "pip_value_usd_per_lot": 9.09, "lot_size": 100000.0, "default_spread_pips": 1.0},
    "AUD_USD": {"pip_size": 0.0001, "pip_value_usd_per_lot": 10.0, "lot_size": 100000.0, "default_spread_pips": 1.1},
}

DEFAULT_ACCOUNT_CURRENCY = "USD"

# Static fallback conversion table: USD value of one unit of each currency.
# Override per deployment with ``config.json -> "fx_rates_usd_per_unit"``.
DEFAULT_FX_RATES_USD_PER_UNIT: dict[str, float] = {
    "USD": 1.0,
    "EUR": 1.10,
    "GBP": 1.27,
    "JPY": 0.0067,
    "AUD": 0.66,
    "CAD": 0.73,
    "CHF": 1.12,
    "NZD": 0.60,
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
            logger.warning(f"Invalid pip_size {self.pip_size} for {self.symbol}, returning inf")
            return float("inf") if price_delta != 0 else 0.0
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

    def pip_value_usd_per_lot_at(self, price: float) -> float:
        """USD value of one pip per standard lot at ``price``.

        Quote-USD instruments use the static ``pip_value_usd_per_lot``. USD-base instruments
        (e.g. USD_JPY) have a pip value in the quote currency that must be converted to USD
        with the prevailing exchange rate: ``pip_size * lot_size / price``.
        """
        return self.pip_value_per_lot_at(price, account_currency="USD")

    def pip_value_per_lot_at(
        self,
        price: float,
        account_currency: str = DEFAULT_ACCOUNT_CURRENCY,
        converter: CurrencyConverter | None = None,
    ) -> float:
        """Value of one pip per standard lot in ``account_currency`` at ``price``.

        Defaults to USD so existing callers are unchanged. For a non-USD account the
        quote-currency pip value is converted through the configured ``CurrencyConverter``.
        """
        acct = (account_currency or DEFAULT_ACCOUNT_CURRENCY).upper()
        conv = converter or CurrencyConverter(account_currency=acct)
        quote = self.symbol.split("_")[1] if "_" in self.symbol else "USD"

        if self.symbol.startswith("USD_") and price > 0:
            value_quote = self.pip_size * self.lot_size
            if acct == quote:
                return float(value_quote)
            value_usd = value_quote / price
            if acct == "USD":
                return float(value_usd)
            return float(conv.convert(value_usd, "USD", acct))

        if quote == acct:
            return float(self.pip_value_usd_per_lot) if quote == "USD" else float(self.pip_size * self.lot_size)

        value_usd = float(self.pip_value_usd_per_lot)
        if quote != "USD":
            value_usd = float(conv.convert(self.pip_size * self.lot_size, quote, "USD"))
        if acct == "USD":
            return value_usd
        return float(conv.convert(value_usd, "USD", acct))


class CurrencyConverter:
    """FX converter using USD value per unit of currency.

    Rates come from ``DEFAULT_FX_RATES_USD_PER_UNIT`` merged with the optional
    ``fx_rates_usd_per_unit`` config block and, when configured, a fresh keyless
    Yahoo Finance cache produced by ``scripts/refresh_fx_rates.py``
    (``fx_rates_cache_file``). Static defaults remain the deterministic offline
    fallback when the cache is missing/stale/malformed.
    """

    def __init__(
        self,
        rates_usd_per_unit: dict[str, Any] | None = None,
        account_currency: str = DEFAULT_ACCOUNT_CURRENCY,
    ) -> None:
        merged = dict(DEFAULT_FX_RATES_USD_PER_UNIT)
        for code, rate in (rates_usd_per_unit or {}).items():
            try:
                val = float(rate)
            except (TypeError, ValueError):
                continue
            if val > 0:
                merged[str(code).upper()] = val
        merged["USD"] = 1.0
        self.rates_usd_per_unit: dict[str, float] = merged
        self.account_currency: str = (account_currency or DEFAULT_ACCOUNT_CURRENCY).upper()

    def rate(self, from_currency: str, to_currency: str) -> float:
        """Return how many units of ``to_currency`` one unit of ``from_currency`` buys."""
        src = (from_currency or "USD").upper()
        dst = (to_currency or "USD").upper()
        if src == dst:
            return 1.0
        if src not in self.rates_usd_per_unit:
            raise ValueError(f"Unsupported currency: {src}")
        if dst not in self.rates_usd_per_unit:
            raise ValueError(f"Unsupported currency: {dst}")
        return self.rates_usd_per_unit[src] / self.rates_usd_per_unit[dst]

    def convert(self, amount: float, from_currency: str, to_currency: str) -> float:
        """Convert ``amount`` from ``from_currency`` into ``to_currency``."""
        return float(amount) * self.rate(from_currency, to_currency)

    def usd_to_account(self, amount_usd: float) -> float:
        return self.convert(amount_usd, "USD", self.account_currency)

    def account_to_usd(self, amount: float) -> float:
        return self.convert(amount, self.account_currency, "USD")


def get_account_currency(config: dict[str, Any] | None = None) -> str:
    """Return the configured paper-account base currency (default ``USD``)."""
    raw = str((config or {}).get("account_currency", DEFAULT_ACCOUNT_CURRENCY) or DEFAULT_ACCOUNT_CURRENCY)
    code = raw.strip().upper()
    return code if len(code) == 3 and code.isalpha() else DEFAULT_ACCOUNT_CURRENCY


def load_fx_rates_cache(
    cache_path: str | Path,
    max_age_hours: float = 24.0,
    now_utc: datetime | None = None,
) -> dict[str, float]:
    """Load a fresh ``rates_usd_per_unit`` overlay written by ``scripts/refresh_fx_rates.py``.

    Fails closed to an empty dict when the file is missing, malformed, or older than
    ``max_age_hours`` (use ``max_age_hours <= 0`` to ignore age). Only positive finite
    rates for 3-letter currency codes are accepted.
    """
    path = Path(cache_path)
    if not str(cache_path).strip() or not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Ignoring unreadable FX rates cache %s: %s", path, exc)
        return {}
    if not isinstance(payload, dict):
        return {}
    if max_age_hours > 0:
        raw_ts = str(payload.get("generated_at_utc", "") or "").strip()
        if not raw_ts:
            logger.warning("Ignoring FX rates cache %s without generated_at_utc", path)
            return {}
        try:
            generated = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
        except ValueError:
            logger.warning("Ignoring FX rates cache %s with invalid generated_at_utc", path)
            return {}
        if generated.tzinfo is None:
            generated = generated.replace(tzinfo=timezone.utc)
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        age_hours = (now.astimezone(timezone.utc) - generated.astimezone(timezone.utc)).total_seconds() / 3600.0
        if age_hours < -0.25 or age_hours > max_age_hours:
            logger.warning("Ignoring FX rates cache %s (age %.1fh > %.1fh)", path, age_hours, max_age_hours)
            return {}
    raw_rates = payload.get("rates_usd_per_unit")
    if not isinstance(raw_rates, dict):
        return {}
    out: dict[str, float] = {}
    for code, value in raw_rates.items():
        code_u = str(code).strip().upper()
        if len(code_u) != 3 or not code_u.isalpha():
            continue
        try:
            val = float(value)
        except (TypeError, ValueError):
            continue
        if val > 0 and val == val and val != float("inf"):
            out[code_u] = val
    if "USD" in out:
        out["USD"] = 1.0
    return out


def get_currency_converter(config: dict[str, Any] | None = None) -> CurrencyConverter:
    """Build a ``CurrencyConverter`` for the configured account currency and rates."""
    cfg = config or {}
    acct = get_account_currency(cfg)
    raw_rates = cfg.get("fx_rates_usd_per_unit", {})
    rates: dict[str, Any] = dict(raw_rates) if isinstance(raw_rates, dict) else {}
    cache_file = str(cfg.get("fx_rates_cache_file", "") or "").strip()
    if cache_file:
        try:
            max_age = float(cfg.get("fx_rates_cache_max_age_hours", 24.0))
        except (TypeError, ValueError):
            max_age = 24.0
        rates.update(load_fx_rates_cache(cache_file, max_age_hours=max_age))
    converter = CurrencyConverter(rates_usd_per_unit=rates, account_currency=acct)
    if acct not in converter.rates_usd_per_unit:
        # Unknown base currency: fall back to USD rather than crashing paper accounting.
        converter.account_currency = DEFAULT_ACCOUNT_CURRENCY
    return converter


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
            "data_source_priority": ["oanda", "yahoo"],
            "pip_definitions": DEFAULT_PIP_DEFINITIONS,
            "database": {"backend": "sqlite", "database_url": "", "db_path": "data/monitoring.db"},
            "initial_capital": 100000.0,
            "account_currency": DEFAULT_ACCOUNT_CURRENCY,
            "fx_rates_usd_per_unit": DEFAULT_FX_RATES_USD_PER_UNIT,
        }

    # Apply environment variable overrides
    env_map = {
        "OANDA_API_KEY": "oanda_api_key",
        "OANDA_ACCOUNT_ID": "oanda_account_id",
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
