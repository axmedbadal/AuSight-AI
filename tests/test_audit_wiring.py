"""Regression tests for the 2026-12-20 audit fixes: consensus, gate, wiring, ML persistence."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

import economic_calendar as calendar_mod
from data_collector import DataCollector
from economic_calendar import EconomicCalendar
from hierarchical_consensus_manager import HierarchicalConsensusManager
from regime_detector import RegimeDetector
from sentiment_providers import SentimentProviderManager
from signal_generator import SignalGenerator
from signal_integrity_gate import SignalIntegrityGate
from trading_orchestrator import TradingOrchestrator


def test_consensus_confidence_not_diluted_by_neutral_agents() -> None:
    mgr = HierarchicalConsensusManager()
    votes: list[dict] = []
    for i in range(6):  # Technical: 2 of 6 BUY
        votes.append({"committee": "Technical", "direction": "BUY" if i < 2 else "NEUTRAL",
                      "confidence": 0.70 if i < 2 else 0.30, "boost": 1.0})
    for i in range(4):  # ML: 2 of 4 BUY
        votes.append({"committee": "ML", "direction": "BUY" if i < 2 else "NEUTRAL",
                      "confidence": 0.70 if i < 2 else 0.30, "boost": 1.0})
    for i in range(4):  # Execution: 3 of 4 BUY
        votes.append({"committee": "Execution", "direction": "BUY" if i < 3 else "NEUTRAL",
                      "confidence": 0.65 if i < 3 else 0.30, "boost": 1.0})
    votes.append({"committee": "Sentiment", "direction": "NEUTRAL", "confidence": 0.30, "boost": 1.0})

    direction, confidence, agreement_pct, _ = mgr.aggregate(votes)
    assert direction == "BUY"
    assert confidence >= 0.65  # must clear the TRENDING gate threshold
    assert 0.0 < agreement_pct <= 1.0

    neutral_only = [
        {"committee": c, "direction": "NEUTRAL", "confidence": 0.30, "boost": 1.0}
        for c in ("Technical", "ML", "Execution", "Sentiment")
    ]
    d2, c2, _, _ = mgr.aggregate(neutral_only)
    assert d2 == "NEUTRAL" and c2 == 0.0


def test_gate_freshness_allows_one_candle_interval_old_bar(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    gate = SignalIntegrityGate(app_config)
    gate.calendar.clear_events()
    ts = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)  # Wednesday overlap, no events
    df = sample_ohlcv.copy()
    df["timestamp"] = pd.date_range(end=ts - timedelta(minutes=8), periods=len(df), freq="15min", tz="UTC")
    df.iloc[-1, df.columns.get_loc("volume")] = float(df["volume"].iloc[:-1].mean()) * 3.0
    sig = SimpleNamespace(direction="BUY", confidence=0.88, timestamp=ts)
    ctx = {
        "timeframe": "15m",
        "now_utc": ts,
        "regime": "TRENDING_UP",
        "lead_agent": "MomentumAgent",
        "stop_distance_pct": 0.01,
        "mtf_directions": {"1h": "BUY", "4h": "BUY"},
        "meta_probability": 0.85,
        "independent_sources": 2,
    }
    res = gate.evaluate(sig, df, ctx)
    assert "freshness" in res.checks_passed
    assert res.passed is True

    old_df = df.copy()
    old_df["timestamp"] = df["timestamp"] - timedelta(hours=2)
    res_old = gate.evaluate(sig, old_df, ctx)
    assert "freshness" in res_old.checks_failed


def test_orchestrator_builds_synthetic_mtf_frames(app_config: dict) -> None:
    orch = TradingOrchestrator(app_config)
    now = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    frames = orch._fetch_mtf_frames("EUR_USD", "15m", synthetic=True, now_utc=now)
    assert set(frames) == {"1h", "4h"}
    assert all(len(f) == 120 for f in frames.values())


class _FakeCouncil:
    def evaluate(self, df: pd.DataFrame, symbol: str = "EUR_USD", context: dict | None = None):
        from council_v2 import AgentVote, CouncilSignal
        from ensemble_diversity_tracker import DiversityMetrics
        from hierarchical_consensus_manager import CommitteeVote

        votes = [
            AgentVote("MomentumAgent", "Technical", "BUY", 0.70, "x"),
            AgentVote("MeanReversionAgent", "Technical", "BUY", 0.60, "x"),
            AgentVote("DLAnalysisAgent", "ML", "BUY", 0.80, "x"),
            AgentVote("VWAPAgent", "Execution", "BUY", 0.65, "x"),
            AgentVote("SentimentAgent", "Sentiment", "NEUTRAL", 0.30, "x"),
        ]
        comm = {
            "Technical": CommitteeVote("Technical", 1.0, "BUY", 0.65, 0.65, 0.0, 2),
            "ML": CommitteeVote("ML", 0.9, "BUY", 0.80, 0.80, 0.0, 1),
            "Execution": CommitteeVote("Execution", 0.8, "BUY", 0.65, 0.65, 0.0, 1),
            "Sentiment": CommitteeVote("Sentiment", 0.6, "NEUTRAL", 0.0, 0.0, 0.0, 1),
        }
        return CouncilSignal(
            symbol=symbol,
            direction="BUY",
            confidence=0.80,
            agreement_pct=0.80,
            committee_votes=comm,
            passed_gate_count=5,
            total_agents=5,
            rejected_agents=[],
            timestamp=datetime.now(timezone.utc),
            diversity=DiversityMetrics(0.5, 0.8, False, {"BUY": 4, "SELL": 0, "NEUTRAL": 1}),
            agent_votes=votes,
        )


def test_signal_generator_derives_lead_agent_for_gate(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    sg = SignalGenerator(app_config, council=_FakeCouncil())
    now = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    df = sample_ohlcv.copy()
    df["timestamp"] = pd.date_range(end=now, periods=len(df), freq="15min", tz="UTC")
    df.iloc[-1, df.columns.get_loc("volume")] = float(df["volume"].iloc[:-1].mean()) * 3.0
    bundle = sg.generate(
        "EUR_USD",
        df,
        timeframe="15m",
        extra_context={
            "now_utc": now,
            "meta_probability": 0.85,
            "independent_sources": 3,
            "mtf_directions": {"1h": "BUY", "4h": "BUY"},
        },
    )
    assert bundle.gate_result.metadata["lead_agent"] == "DLAnalysisAgent"


def test_cli_parser_bare_invocation_defaults_are_complete() -> None:
    from main import build_parser

    args = build_parser().parse_args([])
    assert args.mode is None
    assert args.symbol == "" and args.timeframe == ""
    assert args.bars == 250 and args.cycles == 1 and args.sleep_cap == 5


def test_signal_generator_preserves_engineered_features_for_meta_labeler(
    app_config: dict, sample_ohlcv: pd.DataFrame
) -> None:
    from feature_engineer import FeatureEngineer

    feat = FeatureEngineer(app_config).build_features(sample_ohlcv, symbol="EUR_USD")
    captured: dict[str, pd.DataFrame] = {}

    class _SpyMetaLabeler:
        def predict_success_probability(self, features: pd.DataFrame) -> float:
            captured["df"] = features
            return 0.42

    sg = SignalGenerator(app_config, council=_FakeCouncil(), meta_labeler=_SpyMetaLabeler())  # type: ignore[arg-type]
    bundle = sg.generate("EUR_USD", feat, timeframe="15m")
    seen = captured["df"]
    assert "dxy_change_1d" in seen.columns
    assert seen["dxy_change_1d"].iloc[-1] == pytest.approx(feat["dxy_change_1d"].iloc[-1])
    assert "volatility_regime" in seen.columns
    assert seen["volatility_regime"].iloc[-1] in {"SIDEWAYS", "TRENDING_UP", "TRENDING_DOWN", "VOLATILE", "UNKNOWN"}
    assert bundle.meta_probability == pytest.approx(0.42)


def test_regime_detector_refits_when_series_changes() -> None:
    a = DataCollector.generate_synthetic_ohlcv("EUR_USD", "15m", bars=120, seed=1)
    b = DataCollector.generate_synthetic_ohlcv("XAU_USD", "15m", bars=120, seed=2)
    rd = RegimeDetector()
    rd.detect_regime(a)
    first_key = rd._fit_key
    rd.detect_regime(b)
    assert rd._fit_key != first_key


def test_meta_labeler_save_and_autoload_roundtrip(app_config: dict) -> None:
    from feature_engineer import FeatureEngineer
    from meta_labeler import MetaLabeler

    df = DataCollector.generate_synthetic_ohlcv("XAU_USD", "15m", bars=140, seed=8)
    feat = FeatureEngineer(app_config).build_features(df, symbol="XAU_USD")
    app_config["meta_labeler"]["walk_forward_rounds"] = 2
    ml = MetaLabeler(app_config)
    labels = MetaLabeler.compute_triple_barrier_labels(feat, tp_pct=0.002, sl_pct=0.002, max_holding_candles=10)
    labels.iloc[:5] = 1
    labels.iloc[5:10] = 0
    ml.train(feat, labels, embargo_bars=4)
    assert ml.model is not None
    expected = ml.predict_success_probability(feat.tail(1))
    path = ml.save()
    assert path.exists()

    reloaded = MetaLabeler(app_config)
    assert reloaded.model is not None
    assert reloaded.predict_success_probability(feat.tail(1)) == pytest.approx(expected, abs=1e-6)


def test_calendar_refresh_passes_timeout_to_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, object] = {}

    class _Resp:
        content = b""

        def raise_for_status(self) -> None:
            return None

    def fake_get(url: str, timeout: float | None = None) -> _Resp:
        calls["timeout"] = timeout
        return _Resp()

    monkeypatch.setattr(calendar_mod.requests, "get", fake_get)
    cal = EconomicCalendar()
    added = cal.refresh_from_forex_factory("https://example.invalid/ff.xml", timeout=7)
    assert added == 0
    assert calls["timeout"] == 7


def test_sentiment_rss_fetch_uses_configured_timeout(app_config: dict) -> None:
    session = MagicMock()
    resp = MagicMock()
    resp.content = b""
    resp.raise_for_status = MagicMock()
    session.get.return_value = resp
    mgr = SentimentProviderManager(app_config, session=session)
    assert mgr.fetch_rss("fxstreet_rss") == []
    _, kwargs = session.get.call_args
    assert kwargs["timeout"] == 15.0


def test_collector_rejects_empty_provider_data_and_fails_over(app_config: dict) -> None:
    from feed_health import FeedState

    collector = DataCollector(app_config)
    collector.priority = ["yahoo", "oanda"]
    empty = pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    good = DataCollector.generate_synthetic_ohlcv("EUR_USD", "15m", bars=5)
    collector._fetch_yahoo = lambda *_a: (empty, 1.0)  # type: ignore[method-assign]
    collector._fetch_oanda = lambda *_a: (good, 1.5)  # type: ignore[method-assign]
    for src in collector.priority:
        collector.health.register(src)

    res = collector.collect_ohlcv("EUR_USD", timeframe="15m", count=5)
    assert res.source == "oanda"
    assert len(res.data) == 5
    assert collector.health.get_state("yahoo") == FeedState.DEGRADED

    collector.priority = ["yahoo"]
    with pytest.raises(RuntimeError, match="empty OHLCV"):
        collector.collect_ohlcv("EUR_USD", timeframe="15m", count=5)


def test_triple_barrier_labels_short_side_inverted() -> None:
    from meta_labeler import MetaLabeler

    closes = [100.0 - i for i in range(10)]
    df = pd.DataFrame(
        {
            "open": closes,
            "high": [c + 0.1 for c in closes],
            "low": [c - 0.1 for c in closes],
            "close": closes,
        }
    )
    long_labels = MetaLabeler.compute_triple_barrier_labels(df, tp_pct=0.01, sl_pct=0.005, max_holding_candles=3)
    short_labels = MetaLabeler.compute_triple_barrier_labels(
        df, tp_pct=0.01, sl_pct=0.005, max_holding_candles=3, directions=pd.Series(["SELL"] * len(df))
    )
    assert long_labels.iloc[0] == 0
    assert short_labels.iloc[0] == 1


def test_orchestrator_passes_spread_pips_to_council(app_config: dict) -> None:
    orch = TradingOrchestrator(app_config)
    captured: dict[str, object] = {}
    original_generate = orch.signal_gen.generate

    def _spy(*args, **kwargs):
        captured.update(kwargs.get("extra_context") or {})
        return original_generate(*args, **kwargs)

    orch.signal_gen.generate = _spy  # type: ignore[method-assign]
    now = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    df = DataCollector.generate_synthetic_ohlcv("EUR_USD", "15m", bars=120, end_time_utc=now)
    orch.run_symbol_cycle("EUR_USD", timeframe="15m", df_override=df, extra_context={"now_utc": now})
    assert float(captured["spread_pips"]) > 0.0
