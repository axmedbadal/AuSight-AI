"""Unit tests for config, symbol normalization, pip definitions, and causal indicators."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from ausight_ai.core import indicators as ind
from ausight_ai.core.config import get_pip_definition, load_config, normalize_symbol


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("XAU_USD", "XAU_USD"),
        ("XAUUSD", "XAU_USD"),
        ("XAU/USD", "XAU_USD"),
        ("XAUUSD=X", "XAU_USD"),
        ("eurusd", "EUR_USD"),
        ("EUR/USD", "EUR_USD"),
        ("EURUSD=X", "EUR_USD"),
        ("GBPUSD", "GBP_USD"),
        ("GBP/USD", "GBP_USD"),
        ("GBPUSD=X", "GBP_USD"),
        ("USDJPY", "USD_JPY"),
        ("USD/JPY", "USD_JPY"),
        ("JPY=X", "USD_JPY"),
        ("AUDUSD", "AUD_USD"),
        ("AUD/USD", "AUD_USD"),
        ("AUDUSD=X", "AUD_USD"),
    ],
)
def test_normalize_symbol_aliases(raw: str, expected: str) -> None:
    assert normalize_symbol(raw) == expected


@pytest.mark.parametrize(
    "symbol,pip_size,lot_size",
    [
        ("XAU_USD", 0.1, 100.0),
        ("EUR_USD", 0.0001, 100000.0),
        ("GBP_USD", 0.0001, 100000.0),
        ("USD_JPY", 0.01, 100000.0),
        ("AUD_USD", 0.0001, 100000.0),
    ],
)
def test_pip_definitions_and_conversions(symbol: str, pip_size: float, lot_size: float, app_config: dict) -> None:
    p = get_pip_definition(symbol, app_config)
    assert p.pip_size == pytest.approx(pip_size)
    assert p.lot_size == pytest.approx(lot_size)
    assert p.units_to_lots(lot_size * 0.25) == pytest.approx(0.25)
    assert p.lots_to_units(0.5) == pytest.approx(lot_size * 0.5)
    assert p.price_to_pips(p.pips_to_price(35.0)) == pytest.approx(35.0)


@pytest.mark.parametrize(
    "env_key,env_val,cfg_key",
    [
        ("OANDA_API_KEY", "test-oanda-key", "oanda_api_key"),
        ("OANDA_ACCOUNT_ID", "001-001-999", "oanda_account_id"),
        ("LOG_LEVEL", "DEBUG", "log_level"),
    ],
)
def test_load_config_env_overrides(monkeypatch: pytest.MonkeyPatch, env_key: str, env_val: str, cfg_key: str) -> None:
    monkeypatch.setenv(env_key, env_val)
    cfg = load_config("config.json")
    assert cfg[cfg_key] == env_val


def test_db_backend_defaults_to_sqlite_when_no_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DB_BACKEND", raising=False)
    cfg = load_config("config.json")
    assert cfg["database"]["database_url"] == ""
    assert cfg["database"]["backend"] == "sqlite"


def test_config_is_free_only_without_paid_provider_keys() -> None:
    cfg = load_config("config.json")
    assert cfg["data_source_priority"] == ["yahoo", "alpha_vantage"]
    assert "oanda" not in cfg["data_source_priority"]
    assert {k for k in cfg if "api_key" in k} == {"oanda_api_key"}
    assert set(cfg["sentiment_providers"]) == {
        "fxstreet_rss",
        "investing_rss",
        "marketwatch_rss",
    }


@pytest.mark.parametrize("period", [5, 10, 14, 20, 50])
def test_moving_averages_and_rsi_bounds(sample_ohlcv: pd.DataFrame, period: int) -> None:
    close = sample_ohlcv["close"]
    s = ind.sma(close, period)
    e = ind.ema(close, period)
    w = ind.wma(close, period)
    r = ind.rsi(close, period)
    assert len(s) == len(close)
    assert len(e) == len(close)
    assert len(w) == len(close)
    assert r.between(0.0, 100.0).all()


@pytest.mark.parametrize("period", [7, 14, 21])
def test_volatility_and_oscillator_indicators(sample_ohlcv: pd.DataFrame, period: int) -> None:
    atr_v = ind.atr(sample_ohlcv, period)
    adx_v, pdi, mdi = ind.adx(sample_ohlcv, period)
    k, d = ind.stochastic(sample_ohlcv, period)
    wr = ind.williams_r(sample_ohlcv, period)
    cci_v = ind.cci(sample_ohlcv, period)
    assert (atr_v >= 0).all()
    assert adx_v.between(0.0, 100.0).all()
    assert k.between(0.0, 100.0).all()
    assert d.between(0.0, 100.0).all()
    assert wr.between(-100.0, 0.0).all()
    assert np.isfinite(cci_v).all()


def test_session_vwap_resets_daily() -> None:
    ts = pd.date_range("2026-06-09 22:00", periods=6, freq="1h", tz="UTC")
    df = pd.DataFrame(
        {
            "timestamp": ts,
            "open": [1.0, 1.0, 2.0, 2.0, 2.0, 2.0],
            "high": [1.0, 1.0, 2.0, 2.0, 2.0, 2.0],
            "low": [1.0, 1.0, 2.0, 2.0, 2.0, 2.0],
            "close": [1.0, 1.0, 2.0, 2.0, 2.0, 2.0],
            "volume": [100.0] * 6,
        }
    )
    vw = ind.session_vwap(df, session_reset_hour_utc=0)
    # First two bars are 2026-06-09 (1.0), next four bars are 2026-06-10 (reset to 2.0)
    assert vw.iloc[1] == pytest.approx(1.0)
    assert vw.iloc[2] == pytest.approx(2.0)
