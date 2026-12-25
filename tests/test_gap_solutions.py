"""Tests for gap-closing additions: FX cache/refresh, OANDA verifier, retrain, agent validation."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from ausight_ai.core.config import get_currency_converter, load_fx_rates_cache
from data_collector import DataCollector
from macro_sentiment import MacroSentimentCollector
from scripts import (
    refresh_fx_rates,
    retrain_models,
    validate_agents,
    verify_oanda_practice,
    verify_timescaledb,
)


# ------------------------------------------------------------------ FX cache
def _write_cache(path: Path, generated: datetime, rates: dict[str, Any]) -> None:
    path.write_text(
        json.dumps({"generated_at_utc": generated.isoformat(), "rates_usd_per_unit": rates}),
        encoding="utf-8",
    )


def test_fx_rates_cache_loads_fresh_and_overlays_static(tmp_path: Path) -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    cache = tmp_path / "fx_rates.json"
    _write_cache(cache, now - timedelta(hours=1), {"EUR": 1.08, "JPY": 0.0065, "BAD": -1, "usd": 2})

    rates = load_fx_rates_cache(cache, max_age_hours=24, now_utc=now)
    assert rates == {"EUR": 1.08, "JPY": 0.0065, "USD": 1.0}

    # get_currency_converter() checks freshness against real wall-clock time.
    _write_cache(cache, datetime.now(timezone.utc) - timedelta(minutes=5), {"EUR": 1.08, "JPY": 0.0065, "BAD": -1, "usd": 2})
    cfg = {
        "account_currency": "EUR",
        "fx_rates_usd_per_unit": {"EUR": 1.10},
        "fx_rates_cache_file": str(cache),
        "fx_rates_cache_max_age_hours": 24,
    }
    conv = get_currency_converter(cfg)
    assert conv.rate("EUR", "USD") == pytest.approx(1.08)


def test_fx_rates_cache_ignores_stale_and_malformed(tmp_path: Path) -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    cache = tmp_path / "fx_rates.json"
    _write_cache(cache, now - timedelta(hours=30), {"EUR": 1.08})
    assert load_fx_rates_cache(cache, max_age_hours=24, now_utc=now) == {}
    # max_age <= 0 disables freshness check
    assert load_fx_rates_cache(cache, max_age_hours=0, now_utc=now) == {"EUR": 1.08}

    cache.write_text("{not-json", encoding="utf-8")
    assert load_fx_rates_cache(cache, max_age_hours=24, now_utc=now) == {}
    assert load_fx_rates_cache(tmp_path / "missing.json", max_age_hours=24, now_utc=now) == {}


class _FakeJsonResp:
    def __init__(self, price: float) -> None:
        self._price = price

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {"chart": {"result": [{"meta": {"regularMarketPrice": self._price}}]}}


def test_refresh_fx_rates_fetches_inverts_and_writes_cache(tmp_path: Path) -> None:
    quotes = {
        "EURUSD=X": 1.1,
        "GBPUSD=X": 1.25,
        "AUDUSD=X": 0.65,
        "NZDUSD=X": 0.6,
        "JPY=X": 150.0,
        "USDCAD=X": 1.4,
        "USDCHF=X": 0.9,
    }

    class _Session:
        def get(self, url: str, **kwargs: Any) -> _FakeJsonResp:
            ticker = url.rsplit("/", 1)[-1]
            return _FakeJsonResp(quotes[ticker])

    rates, failures = refresh_fx_rates.fetch_fx_rates(session=_Session())  # type: ignore[arg-type]
    assert failures == []
    assert rates["EUR"] == pytest.approx(1.1)
    assert rates["JPY"] == pytest.approx(1.0 / 150.0, rel=1e-6)
    assert rates["CAD"] == pytest.approx(1.0 / 1.4, rel=1e-6)
    assert rates["CHF"] == pytest.approx(1.0 / 0.9, rel=1e-6)

    out = tmp_path / "fx_rates.json"
    result = refresh_fx_rates.run_refresh("config.json", output=str(out), session=_Session())  # type: ignore[arg-type]
    assert Path(result["path"]) == out
    assert out.exists()
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["source"].startswith("Yahoo Finance")
    assert loaded["rates_usd_per_unit"]["USD"] == 1.0
    assert len(load_fx_rates_cache(out, max_age_hours=24)) > 1


def test_refresh_fx_rates_all_fail_keeps_existing_cache(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    class _BrokenSession:
        def get(self, url: str, **kwargs: Any) -> Any:
            raise RuntimeError("offline")

    out = tmp_path / "fx_rates.json"
    out.write_text('{"keep": true}', encoding="utf-8")
    rates, failures = refresh_fx_rates.fetch_fx_rates(session=_BrokenSession())  # type: ignore[arg-type]
    assert rates == {"USD": 1.0}
    assert len(failures) == len(refresh_fx_rates.YAHOO_FX_PAIRS)
    with pytest.raises(RuntimeError, match="No FX rates fetched"):
        refresh_fx_rates.run_refresh("config.json", output=str(out), session=_BrokenSession())  # type: ignore[arg-type]
    assert out.read_text(encoding="utf-8") == '{"keep": true}'

    def fail_run(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("offline")

    monkeypatch.setattr(refresh_fx_rates, "run_refresh", fail_run)
    assert refresh_fx_rates.main(["--config", "config.json", "--output", str(out)]) == 1
    assert "[FX] refresh failed" in capsys.readouterr().out


# ------------------------------------------------------------------ OANDA verifier
def test_verify_oanda_requires_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify_oanda_practice, "load_config", lambda path: {"oanda_api_key": "", "oanda_account_id": ""})
    with pytest.raises(RuntimeError, match="credentials"):
        verify_oanda_practice.verify_practice_connectivity({"fx_universe": ["XAU_USD"]})
    assert verify_oanda_practice.main(["--config", "missing.json"]) == 1


def test_verify_oanda_candles_and_stream_with_mocks(
    monkeypatch: pytest.MonkeyPatch, app_config: dict[str, Any]
) -> None:
    df = DataCollector.generate_synthetic_ohlcv("XAU_USD", "15m", bars=12, seed=3)
    calls: list[tuple[str, str, int]] = []

    def fake_fetch(self: DataCollector, symbol: str, timeframe: str, count: int) -> tuple[pd.DataFrame, float]:
        calls.append((symbol, timeframe, count))
        return df.copy(), 1.5

    stream_calls: list[tuple[str, str, str]] = []

    def fake_stream(account_id: str, api_key: str, instrument: str, timeout: float = 10.0, session: Any = None) -> dict[str, Any]:
        stream_calls.append((account_id, api_key, instrument))
        return {"symbol": instrument, "bid": 2650.0, "ask": 2650.5, "mid": 2650.25, "spread_bps": 1.88, "timestamp": "2026-12-24T00:00:00+00:00"}

    monkeypatch.setattr(DataCollector, "_fetch_oanda", fake_fetch)
    monkeypatch.setattr(verify_oanda_practice, "read_practice_stream_tick", fake_stream)

    cfg = copy.deepcopy(app_config)
    cfg["oanda_api_key"] = "practice-token"
    cfg["oanda_account_id"] = "001-001-1234567-001"
    cfg["fx_universe"] = ["XAU_USD", "EUR_USD"]
    report = verify_oanda_practice.verify_practice_connectivity(cfg, timeframe="15m", count=7, timeout=3.0)
    assert report["ok"] is True
    assert report["failures"] == []
    assert set(report["candles"]) == {"XAU_USD", "EUR_USD"}
    assert report["candles"]["XAU_USD"]["bars"] == 12
    assert report["candles"]["XAU_USD"]["spread_bps"] == pytest.approx(1.5)
    assert calls == [("XAU_USD", "15m", 7), ("EUR_USD", "15m", 7)]
    assert stream_calls == [("001-001-1234567-001", "practice-token", "XAU_USD")]


def test_verify_oanda_reports_symbol_failure(monkeypatch: pytest.MonkeyPatch, app_config: dict[str, Any]) -> None:
    def fake_fetch(self: DataCollector, symbol: str, timeframe: str, count: int) -> tuple[pd.DataFrame, float]:
        if symbol == "EUR_USD":
            raise RuntimeError("no candles")
        return DataCollector.generate_synthetic_ohlcv(symbol, "15m", bars=10, seed=1), 1.0

    monkeypatch.setattr(DataCollector, "_fetch_oanda", fake_fetch)
    cfg = copy.deepcopy(app_config)
    cfg["oanda_api_key"] = "practice-token"
    cfg["oanda_account_id"] = "001-001-1234567-001"
    cfg["fx_universe"] = ["XAU_USD", "EUR_USD"]
    report = verify_oanda_practice.verify_practice_connectivity(cfg, count=2, include_stream=False)
    assert report["ok"] is False
    assert any("EUR_USD" in f for f in report["failures"])


def test_read_practice_stream_tick_parses_first_price_tick() -> None:
    price_line = json.dumps(
        {
            "type": "PRICE",
            "instrument": "XAU_USD",
            "time": "2026-12-24T01:02:03.123456789Z",
            "bids": [{"price": "2650.10"}],
            "asks": [{"price": "2650.60"}],
        }
    )

    class _Resp:
        def __init__(self, lines: list[str]) -> None:
            self._lines = lines
            self.closed = False

        def raise_for_status(self) -> None:
            return None

        def iter_lines(self, decode_unicode: bool = True) -> Any:
            return iter(self._lines)

        def close(self) -> None:
            self.closed = True

    class _Session:
        def __init__(self, resp: _Resp) -> None:
            self.resp = resp
            self.calls: list[dict[str, Any]] = []

        def get(self, url: str, **kwargs: Any) -> _Resp:
            self.calls.append({"url": url, **kwargs})
            return self.resp

    resp = _Resp([json.dumps({"type": "HEARTBEAT"}), price_line])
    sess = _Session(resp)
    tick = verify_oanda_practice.read_practice_stream_tick(
        "acct-1", "practice-token", "XAU_USD", timeout=2.0, session=sess  # type: ignore[arg-type]
    )
    assert tick["symbol"] == "XAU_USD"
    assert tick["bid"] == pytest.approx(2650.10)
    assert tick["ask"] == pytest.approx(2650.60)
    assert sess.calls[0]["url"] == "https://stream-fxpractice.oanda.com/v3/accounts/acct-1/pricing/stream"
    assert sess.calls[0]["params"] == {"instruments": "XAU_USD"}
    assert sess.calls[0]["headers"]["Authorization"] == "Bearer practice-token"
    assert resp.closed is True

    empty_resp = _Resp([json.dumps({"type": "HEARTBEAT"})])
    with pytest.raises(RuntimeError, match="No PRICE tick"):
        verify_oanda_practice.read_practice_stream_tick(
            "acct-1", "practice-token", "XAU_USD", timeout=1.0, session=_Session(empty_resp)  # type: ignore[arg-type]
        )


# ------------------------------------------------------------------ model retraining script
def test_retrain_helpers_synthetic_and_macro_failure_fallback(
    monkeypatch: pytest.MonkeyPatch, app_config: dict[str, Any]
) -> None:
    df, prov = retrain_models.fetch_training_data(app_config, "EUR_USD", "15m", 100, source="synthetic")
    assert prov["source"] == "synthetic"
    assert prov["synthetic_warning"]
    assert len(df) == 320

    def boom(self: MacroSentimentCollector, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("macro feed down")

    monkeypatch.setattr(MacroSentimentCollector, "get_snapshot", boom)
    feat, macro_info = retrain_models.build_feature_frame(app_config, df, "EUR_USD")
    assert len(feat) == len(df)
    assert "default_fallback" in macro_info["source"]
    assert "RuntimeError" in macro_info["source"]

    with pytest.raises(ValueError, match="Unsupported training source"):
        retrain_models.fetch_training_data(app_config, "EUR_USD", "15m", 100, source="unsupported")


def test_run_retrain_synthetic_meta_writes_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ausight_ai.core.config import load_config

    cfg = copy.deepcopy(load_config("config.json"))
    rm = cfg.setdefault("risk_management", {})
    rm.setdefault("stop_loss_pips", {})["EUR_USD"] = 5
    rm.setdefault("take_profit_pips", {})["EUR_USD"] = 10
    cfg.setdefault("win_definition", {})["max_holding_candles"] = 8
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

    monkeypatch.setattr(MacroSentimentCollector, "get_snapshot", lambda self, **kw: self.default_snapshot())
    out_dir = tmp_path / "models"
    result = retrain_models.run_retrain(
        config_path=str(cfg_path),
        model="meta",
        source="synthetic",
        symbol="EUR_USD",
        timeframe="15m",
        bars=100,
        models_dir=str(out_dir),
    )
    meta = result["meta"]
    assert meta["provenance"]["source"] == "synthetic"
    sidecar = out_dir / "meta_labeler_meta.json"
    assert sidecar.exists()
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["provenance"]["source"] == "synthetic"
    assert payload["walk_forward"]["rounds_completed"] >= 2
    assert (out_dir / "meta_labeler.json").exists() or meta["saved_path"] is None


# ------------------------------------------------------------------ agent validation
def test_validate_agents_synthetic_returns_metrics_for_all_strategies() -> None:
    df = DataCollector.generate_synthetic_ohlcv("XAU_USD", "1h", bars=260, seed=11)
    report = validate_agents.validate_agents(
        df, timeframe="1h", stride=30, window=100, warmup=60, cost_bps=1.0
    )
    assert report["evaluation"]["decision_points"] >= 2
    assert set(report["results"]) == {
        "drl_q_learning",
        "adaptive_ga",
        "sma_20_50",
        "buy_hold",
        "flat_cash",
    }
    for metrics in report["results"].values():
        assert metrics["max_drawdown"] <= 0.0
        assert metrics["active_periods"] >= 0
        assert metrics["trades"] >= 0
    assert report["results"]["flat_cash"]["total_return"] == pytest.approx(0.0)
    assert report["results"]["flat_cash"]["max_drawdown"] == pytest.approx(0.0)


def test_validate_agents_rejects_insufficient_bars() -> None:
    df = DataCollector.generate_synthetic_ohlcv("EUR_USD", "1h", bars=80, seed=2)
    with pytest.raises(ValueError, match="Insufficient bars"):
        validate_agents.validate_agents(df, timeframe="1h", stride=10, window=60, warmup=60)


def test_validate_agents_sharpe_uses_periods_per_year() -> None:
    import numpy as np

    rets = np.array([0.01, -0.005, 0.02, -0.01, 0.003])
    m = validate_agents._metrics(rets, np.ones_like(rets), periods_per_year=604.8)
    expected = float(np.mean(rets) / np.std(rets, ddof=1) * np.sqrt(604.8))
    assert m["sharpe_annualized"] == pytest.approx(round(expected, 4))


def test_train_cli_parser_accepts_source_flag() -> None:
    from main import build_parser

    parser = build_parser()
    args = parser.parse_args(["train", "--model-type", "meta", "--source", "yahoo"])
    assert args.source == "yahoo"
    default_args = parser.parse_args(["train"])
    assert default_args.source == "synthetic"


# ------------------------------------------------------------------ TimescaleDB live verifier
def test_verify_timescaledb_requires_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify_timescaledb, "load_config", lambda path: {"database": {"database_url": ""}})
    assert verify_timescaledb.main(["--config", "missing.json"]) == 2


def test_verify_timescaledb_roundtrip_with_fake_pg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import sys
    import types

    stored: dict[str, Any] = {
        "signals": [],
        "forensics": [],
        "trades": [],
        "agents": [],
        "macro": None,
    }

    class _FakeDB:
        def __init__(self, cfg: dict[str, Any]) -> None:
            self.backend = "timescaledb"
            self.config = cfg

        async def init_timescaledb(self) -> None:
            return None

        async def async_save_signal(self, record: dict[str, Any]) -> int:
            stored["signals"].append(record)
            return len(stored["signals"])

        async def async_log_forensics(self, symbol: str, stage: str, decision: str, reasons: list[str], details: dict[str, Any]) -> None:
            stored["forensics"].append({"symbol": symbol, "details": details})

        async def async_save_paper_trade(self, trade: dict[str, Any]) -> None:
            stored["trades"].append(trade)

        async def async_upsert_agent_performance(self, perf: dict[str, Any]) -> None:
            stored["agents"].append(perf)

        async def async_save_macro_cache(self, payload: dict[str, Any]) -> None:
            stored["macro"] = payload

        async def async_get_recent_signals(self, limit: int = 50) -> list[dict[str, Any]]:
            return stored["signals"][-limit:]

        async def async_get_forensics(self, limit: int = 100) -> list[dict[str, Any]]:
            return stored["forensics"][-limit:]

        async def async_get_paper_trades(self, limit: int = 100) -> list[dict[str, Any]]:
            return stored["trades"][-limit:]

        async def async_get_agent_performance(self) -> list[dict[str, Any]]:
            return stored["agents"]

    class _FakeConn:
        async def fetchval(self, sql: str, *args: Any) -> Any:
            return stored["ext_version"]

        async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
            if "hypertables" in sql:
                return stored["hypertables"]
            return []

        async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
            if stored["macro"] and args and stored["macro"].get("verify_stamp") == args[0]:
                return {"verify_stamp": args[0]}
            return None

        async def close(self) -> None:
            return None

    module = types.ModuleType("asyncpg")

    async def connect(url: str) -> _FakeConn:
        return _FakeConn()

    module.connect = connect  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "asyncpg", module)
    monkeypatch.setattr(verify_timescaledb, "DatabaseManager", _FakeDB)
    monkeypatch.setattr(verify_timescaledb, "load_config", lambda path: {"database": {}})

    stored["ext_version"] = "2.15.0"
    stored["hypertables"] = [{"hypertable_name": "signals"}]
    report = verify_timescaledb.asyncio.run(verify_timescaledb.verify_roundtrip("postgresql://fake/db"))
    assert report["ok"] is True
    assert report["extension_version"] == "2.15.0"
    assert report["hypertables"] == ["signals"]

    # Plain PostgreSQL (no extension) passes the roundtrip but fails --require-timescale
    stored["ext_version"] = None
    stored["hypertables"] = []
    monkeypatch.setattr(verify_timescaledb, "load_config", lambda path: {"database": {"database_url": "postgresql://fake/db"}})
    assert verify_timescaledb.main(["--require-timescale"]) == 1
    assert verify_timescaledb.main([]) == 0
