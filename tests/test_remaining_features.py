"""Tests for remaining audit features: wiring, multi-currency, ML uncertainty, feed hardening."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import economic_calendar as calendar_mod
from ausight_ai.core.config import (
    get_account_currency,
    get_currency_converter,
    get_pip_definition,
)
from backtester import BacktestConfig, Backtester, RSIStrategy
from council_v2 import AgentVote
from data_collector import DataCollector
from economic_calendar import EconomicCalendar
from feature_engineer import FeatureEngineer
from meta_labeler import MetaLabeler
from ml_trainer import MLTrainer, ModelConfig
from monitoring_system.execution_engine import PaperTradingEngine
from monitoring_system.monitoring_api import create_app
from risk_manager import RiskManager
from sentiment_providers import SentimentProviderManager
from trading_orchestrator import TradingOrchestrator


# ------------------------------------------------------------------ multi-currency
def test_currency_converter_and_pip_values() -> None:
    assert get_account_currency({}) == "USD"
    assert get_account_currency({"account_currency": "eur"}) == "EUR"
    assert get_account_currency({"account_currency": "??"}) == "USD"

    eur = get_currency_converter({"account_currency": "EUR"})
    assert eur.account_currency == "EUR"
    assert eur.rate("USD", "EUR") == pytest.approx(1.0 / 1.10)
    assert eur.convert(1.10, "EUR", "USD") == pytest.approx(1.21)
    assert eur.usd_to_account(110.0) == pytest.approx(100.0)
    assert eur.account_to_usd(100.0) == pytest.approx(110.0)

    override = get_currency_converter({"account_currency": "GBP", "fx_rates_usd_per_unit": {"GBP": 1.5}})
    assert override.rate("GBP", "USD") == pytest.approx(1.5)
    with pytest.raises(ValueError):
        override.rate("XXX", "USD")

    # Unknown account currency fails safe to USD
    unknown = get_currency_converter({"account_currency": "ZZZ"})
    assert unknown.account_currency == "USD"

    eur_usd = get_pip_definition("EUR_USD")
    assert eur_usd.pip_value_usd_per_lot_at(1.10) == pytest.approx(10.0)
    assert eur_usd.pip_value_per_lot_at(1.10, "EUR", eur) == pytest.approx(10.0 / 1.10)

    jpy = get_pip_definition("USD_JPY")
    assert jpy.pip_value_usd_per_lot_at(152.0) == pytest.approx(1000.0 / 152.0)
    jpy_conv = get_currency_converter({"account_currency": "JPY"})
    assert jpy.pip_value_per_lot_at(152.0, "JPY", jpy_conv) == pytest.approx(1000.0)


def test_paper_engine_account_currency_conversion(app_config: dict) -> None:
    usd_cfg = copy.deepcopy(app_config)
    usd_cfg["account_currency"] = "USD"
    eur_cfg = copy.deepcopy(app_config)
    eur_cfg["account_currency"] = "EUR"
    usd_engine = PaperTradingEngine(usd_cfg)
    eur_engine = PaperTradingEngine(eur_cfg)

    pnl_usd, pips_usd = usd_engine._compute_pnl_usd("EUR_USD", "BUY", 100000.0, 1.10, 1.1010)
    pnl_eur, pips_eur = eur_engine._compute_pnl_account("EUR_USD", "BUY", 100000.0, 1.10, 1.1010)
    assert pips_usd == pytest.approx(10.0)
    assert pips_eur == pytest.approx(10.0)
    assert pnl_usd == pytest.approx(100.0)
    assert pnl_eur == pytest.approx(100.0 / 1.10)

    jpy_conv = get_currency_converter({"account_currency": "JPY"})
    pnl_jpy, _ = eur_engine._compute_pnl_in(
        "USD_JPY", "BUY", 100000.0, 152.0, 152.01, "JPY", jpy_conv
    )
    assert pnl_jpy == pytest.approx(1000.0)

    t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
    pos = eur_engine.open_order("XAU_USD", "BUY", 10.0, 2650.0, stop_loss=2600.0, take_profit=2700.0, now_utc=t0)
    rec = eur_engine.close_position(pos.position_id, 2660.0, "manual", t0 + timedelta(minutes=10))
    assert eur_engine.cash_balance == pytest.approx(eur_engine.initial_capital + rec.net_pnl, abs=0.1)
    snap = eur_engine.snapshot()
    assert snap.account_currency == "EUR"
    assert snap.equity > 0


def test_risk_manager_eur_account_sizes_equivalently_and_reports_eur_margin(app_config: dict) -> None:
    t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
    usd_cfg = copy.deepcopy(app_config)
    usd_cfg["account_currency"] = "USD"
    eur_cfg = copy.deepcopy(app_config)
    eur_cfg["account_currency"] = "EUR"
    rm_usd = RiskManager(usd_cfg)
    rm_eur = RiskManager(eur_cfg)

    # 100,000 EUR == 110,000 USD at the default 1.10 rate
    rc_usd = rm_usd.evaluate_trade("EUR_USD", "BUY", 1.10, equity=110000.0, win_prob=0.62, now_utc=t0)
    rc_eur = rm_eur.evaluate_trade("EUR_USD", "BUY", 1.10, equity=100000.0, win_prob=0.62, now_utc=t0)
    assert rc_usd.approved is True and rc_eur.approved is True
    assert rc_eur.recommended_size == pytest.approx(rc_usd.recommended_size, rel=1e-3)
    assert rc_eur.recommended_lots == pytest.approx(rc_usd.recommended_lots, rel=1e-3)
    assert rc_eur.margin_required == pytest.approx(rc_usd.margin_required / 1.10, rel=1e-3)


def test_backtester_eur_account_matches_usd_returns_in_base_currency(app_config: dict) -> None:
    df = DataCollector.generate_synthetic_ohlcv("XAU_USD", "15m", bars=400, seed=3)
    usd_cfg = copy.deepcopy(app_config)
    usd_cfg["account_currency"] = "USD"
    eur_cfg = copy.deepcopy(app_config)
    eur_cfg["account_currency"] = "EUR"

    res_usd = Backtester(usd_cfg, BacktestConfig(initial_capital=100000.0)).run(df, RSIStrategy(), symbol="XAU_USD")
    res_eur = Backtester(eur_cfg, BacktestConfig(initial_capital=100000.0 / 1.10)).run(
        df, RSIStrategy(), symbol="XAU_USD"
    )
    assert res_usd.trades and res_eur.trades
    assert len(res_usd.trades) == len(res_eur.trades)
    assert res_eur.metrics.total_return == pytest.approx(res_usd.metrics.total_return, abs=1e-6)
    assert res_eur.metrics.win_rate == pytest.approx(res_usd.metrics.win_rate, abs=1e-9)
    first_usd = res_usd.trades[0]
    first_eur = res_eur.trades[0]
    assert first_eur["gross_pnl"] == pytest.approx(first_usd["gross_pnl"] / 1.10, rel=1e-4)
    assert first_eur["fees"] == pytest.approx(first_usd["fees"] / 1.10, rel=1e-4)


# ------------------------------------------------------------------ runtime wiring
def test_orchestrator_wires_probation_retraining_and_closed_trade_feedback(app_config: dict) -> None:
    orch = TradingOrchestrator(app_config)
    t0 = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)
    pos = orch.paper_engine.open_order("EUR_USD", "BUY", 10000.0, 1.10, stop_loss=1.09, take_profit=1.20, now_utc=t0)
    orch._position_supporters[pos.position_id] = ["MomentumAgent"]
    rec = orch.paper_engine.close_position(pos.position_id, 1.11, "manual", t0 + timedelta(minutes=5))
    orch._handle_closed_trades([rec], t0 + timedelta(minutes=5))

    prob = orch.probation.status("MomentumAgent")
    assert prob["enrolled"] is True
    assert prob["in_probation"] is True
    assert prob["weight_multiplier"] == 0.5
    assert orch.signal_gen.council.performance["MomentumAgent"].wins >= 1

    bundle = SimpleNamespace(
        council_signal=SimpleNamespace(
            direction="BUY",
            agent_votes=[AgentVote("MomentumAgent", "Technical", "BUY", 0.8)],
        )
    )
    assert orch._probation_multiplier(bundle) == 0.5
    assert orch.last_retraining_status is not None
    assert any(row["trade_id"] == rec.trade_id for row in orch.db.get_paper_trades(10))

    perf = orch.signal_gen.council.performance["MomentumAgent"]
    perf.total_signals = 35
    perf.passed_gate = 10
    perf.rejected_gate = 25
    orch._enforce_agent_policy(t0 + timedelta(minutes=6))
    assert perf.disabled is True
    persisted = {r["agent_name"]: r for r in orch.db.get_agent_performance()}
    assert bool(persisted["MomentumAgent"]["disabled"]) is True


def test_monitoring_api_pair_reports_and_agent_probation_fields(app_config: dict) -> None:
    app, _ = create_app(app_config)
    client = app.test_client()

    bt = client.post("/api/backtest", json={"symbol": "XAU_USD", "strategy": "sma", "bars": 120})
    assert bt.status_code == 200

    report = client.get("/api/reports/pairs")
    assert report.status_code == 200
    body = report.get_json()
    assert "instruments" in body and "correlation_matrix" in body
    for sym in app_config["fx_universe"]:
        assert sym in body["instruments"]
    assert "backtest" in body["instruments"]["XAU_USD"]

    agents = client.get("/api/agents").get_json()["agents"]
    assert len(agents) == 15
    assert all("in_probation" in a and "weight_multiplier" in a for a in agents)

    overview = client.get("/api/overview").get_json()
    assert overview["account_currency"] == "USD"
    assert "retraining" in overview
    settings = client.get("/api/settings").get_json()
    assert settings["account_currency"] == "USD"


# ------------------------------------------------------------------ ML uncertainty + shipped artifacts
@pytest.mark.ml
def test_ml_trainer_mc_dropout_uncertainty(tmp_path: Path, app_config: dict) -> None:
    df = DataCollector.generate_synthetic_ohlcv("EUR_USD", "15m", bars=150, seed=13)
    feat_df = FeatureEngineer(app_config).build_features(df, symbol="EUR_USD")
    cfg = ModelConfig(
        model_type="lstm",
        seq_len=15,
        hidden_size=32,
        num_layers=1,
        dropout=0.3,
        epochs=2,
        patience=2,
        batch_size=16,
        horizons=[1, 4],
        embargo_bars=4,
    )
    trainer = MLTrainer(cfg)
    with pytest.raises(RuntimeError):
        trainer.predict_with_uncertainty(feat_df)
    trainer.train(feat_df, save_dir=tmp_path, symbol="EUR_USD")

    res = trainer.predict_with_uncertainty(feat_df, n_samples=8, seed=7)
    assert len(res["mean"]) == 2
    assert len(res["std"]) == 2
    assert len(res["lower"]) == 2 and len(res["upper"]) == 2
    assert res["n_samples"] == 8
    assert res["confidence"] == pytest.approx(0.95)
    assert res["horizons"] == [1, 4]
    assert res["direction"] in {"BUY", "SELL", "NEUTRAL"}
    for lo, mean, hi, std in zip(res["lower"], res["mean"], res["upper"], res["std"], strict=True):
        assert lo <= mean <= hi
        assert std >= 0.0
    assert res["mean_uncertainty"] > 0.0
    assert trainer.model is not None and trainer.model.training is False

    res2 = trainer.predict_with_uncertainty(feat_df, n_samples=8, seed=7)
    assert res2["mean"] == pytest.approx(res["mean"])
    assert res2["std"] == pytest.approx(res["std"])

    with pytest.raises(ValueError):
        trainer.predict_with_uncertainty(feat_df, n_samples=1)


def test_shipped_smoke_model_artifacts_load(app_config: dict) -> None:
    models_dir = Path("models")
    assert (models_dir / "meta_labeler.json").exists()
    assert (models_dir / "xau_usd_lstm.pt").exists()
    assert (models_dir / "xau_usd_lstm_meta.json").exists()
    assert (models_dir / "README.md").exists()

    ml = MetaLabeler({"models_dir": str(models_dir)})
    assert ml.model is not None
    prob = ml.predict_success_probability(
        {"rsi_14": 55.0, "spread_bps": 1.0, "atr_pct": 0.2, "session_current": "london", "volatility_regime": "TRENDING_UP"}
    )
    assert 0.0 <= prob <= 1.0

    trainer = MLTrainer().load(models_dir / "xau_usd_lstm.pt")
    df = DataCollector.generate_synthetic_ohlcv("XAU_USD", "15m", bars=220, seed=4)
    feat_df = FeatureEngineer(app_config).build_features(df, symbol="XAU_USD")
    out = trainer.predict_with_uncertainty(feat_df, n_samples=4)
    assert len(out["mean"]) == 3
    assert out["direction"] in {"BUY", "SELL", "NEUTRAL"}


# ------------------------------------------------------------------ feed schema-drift hardening
def test_calendar_parses_forex_factory_xml_with_drift_and_dedupe(monkeypatch: pytest.MonkeyPatch) -> None:
    xml = b"""<?xml version="1.0" encoding="windows-1252"?><weeklyevents>
      <event><title>Non-Farm Employment Change</title><country>USD</country><date>12-22-2026</date><time>8:30am</time><impact>High</impact><forecast>150K</forecast><previous>120K</previous></event>
      <event><event_title>CPI m/m</event_title><currency_code>EUR</currency_code><event_date>2026-12-23T10:00:00+00:00</event_date><importance>3</importance></event>
      <event><title>Low impact</title><country>USD</country><date>12-22-2026</date><time>8:30am</time><impact>Low</impact></event>
      <event><title>Missing date</title><country>USD</country><impact>High</impact></event>
      <event><title>Non-Farm Employment Change</title><country>USD</country><date>12-22-2026</date><time>8:30am</time><impact>High</impact></event>
    </weeklyevents>"""

    class _Resp:
        content = xml

        def raise_for_status(self) -> None:
            return None

    monkeypatch.setattr(calendar_mod.requests, "get", lambda url, timeout=None: _Resp())
    cal = EconomicCalendar()
    cal.clear_events()
    added = cal.refresh_from_forex_factory("https://example.invalid/ff.xml")
    assert added == 2

    start = datetime(2026, 12, 20, tzinfo=timezone.utc)
    end = datetime(2026, 12, 31, tzinfo=timezone.utc)
    ff_events = [e for e in cal.get_high_impact_events(start, end) if e.source == "forex_factory_rss"]
    assert {e.title for e in ff_events} == {"Non-Farm Employment Change", "CPI m/m"}
    nfp = next(e for e in ff_events if e.title.startswith("Non-Farm"))
    assert nfp.timestamp_utc == datetime(2026, 12, 22, 8, 30, tzinfo=timezone.utc)
    assert nfp.forecast == "150K" and nfp.previous == "120K"

    # Repeated refresh replaces rather than duplicates
    assert cal.refresh_from_forex_factory("https://example.invalid/ff.xml") == 2
    ff_events2 = [e for e in cal.get_high_impact_events(start, end) if e.source == "forex_factory_rss"]
    assert len(ff_events2) == 2


def test_calendar_handles_garbage_and_rss_style_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Resp:
        def __init__(self, content: bytes) -> None:
            self.content = content

        def raise_for_status(self) -> None:
            return None

    cal = EconomicCalendar()
    cal.clear_events()
    monkeypatch.setattr(calendar_mod.requests, "get", lambda url, timeout=None: _Resp(b"<not xml"))
    assert cal.refresh_from_forex_factory("https://example.invalid/ff.xml") == 0

    rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>FF</title>
      <item><title>ECB Press Conference</title><country>EUR</country><impact>High</impact>
      <pubDate>Wed, 23 Dec 2026 13:15:00 GMT</pubDate></item></channel></rss>"""
    monkeypatch.setattr(calendar_mod.requests, "get", lambda url, timeout=None: _Resp(rss))
    assert cal.refresh_from_forex_factory("https://example.invalid/ff.xml") == 1


def test_orchestrator_refreshes_shared_calendar_when_enabled(monkeypatch: pytest.MonkeyPatch, app_config: dict) -> None:
    from trading_orchestrator import TradingOrchestrator

    calls: list[int] = []

    def fake_refresh(self: EconomicCalendar, url: str = "", timeout: int = 10) -> int:
        calls.append(timeout)
        return 0

    monkeypatch.setattr(EconomicCalendar, "refresh_from_forex_factory", fake_refresh)
    cfg = copy.deepcopy(app_config)
    cfg["economic_events"]["refresh_from_feed"] = True
    cfg["economic_events"]["feed_timeout_seconds"] = 7
    orch = TradingOrchestrator(cfg)
    assert calls == [7]
    assert orch.gate.calendar is orch.features.calendar
    assert orch.risk_manager.breakers.calendar is orch.features.calendar


def test_sentiment_rss_schema_drift_tolerated(app_config: dict) -> None:
    rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>
      <item><title>  Gold &amp; dollar outlook </title><description>&lt;p&gt;Fed decision preview&lt;/p&gt;</description><pubDate>Mon, 22 Jun 2026 12:00:00 GMT</pubDate><link>https://example.invalid/a</link></item>
      <item><title>   </title><description>missing title</description></item>
      <item><description>no title at all</description></item>
      <item><title>EURUSD drifts</title><pubDate>not-a-date</pubDate></item>
    </channel></rss>"""
    session = MagicMock()
    resp = MagicMock()
    resp.content = rss
    resp.raise_for_status = MagicMock()
    session.get.return_value = resp
    mgr = SentimentProviderManager(app_config, session=session)
    items = mgr.fetch_rss("fxstreet_rss")
    assert [i.title for i in items] == ["Gold & dollar outlook", "EURUSD drifts"]
    assert items[0].summary == "Fed decision preview"
    assert items[0].published_utc == datetime(2026, 6, 22, 12, 0, tzinfo=timezone.utc)
    assert items[0].url == "https://example.invalid/a"
    assert items[1].published_utc.tzinfo is not None
