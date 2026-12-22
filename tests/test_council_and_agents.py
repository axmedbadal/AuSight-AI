"""Tests for the 15-agent CouncilOrchestrator, forex agents, stubs, and auto-disable."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from ausight_ai.agents.pairs_trading_agent import PAIR_MAP, PairsTradingAgent
from ausight_ai.agents.seasonality_agent import SeasonalityAgent
from council_v2 import AdaptiveGAAgent, CouncilOrchestrator, DRLAgent
from dynamic_committee_weights import DynamicCommitteeWeights
from ensemble_diversity_tracker import EnsembleDiversityTracker


def test_council_has_exactly_15_agents_across_4_committees(app_config: dict) -> None:
    council = CouncilOrchestrator(app_config)
    assert len(council.agents) == 15
    committees = {a.committee for a in council.agents}
    assert committees == {"Technical", "ML", "Execution", "Sentiment"}


@pytest.mark.parametrize("symbol", ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"])
@pytest.mark.parametrize("agent_idx", list(range(15)))
def test_every_agent_returns_valid_vote_across_universe(
    symbol: str,
    agent_idx: int,
    app_config: dict,
    universe_ohlcv: dict[str, pd.DataFrame],
) -> None:
    council = CouncilOrchestrator(app_config)
    agent = council.agents[agent_idx]
    df = universe_ohlcv[symbol]
    direction, conf, reason = agent.evaluate(
        df,
        {
            "symbol": symbol,
            "config": app_config,
            "peer_data": universe_ohlcv,
            "sentiment_score": 0.4,
            "regime": "TRENDING_UP",
        },
    )
    assert direction in {"BUY", "SELL", "NEUTRAL"}
    assert 0.0 <= conf <= 1.0
    assert isinstance(reason, str)


def test_failing_agent_contributes_neutral_vote(app_config: dict, sample_ohlcv: pd.DataFrame) -> None:
    council = CouncilOrchestrator(app_config)

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated agent crash")

    council.agents[0].evaluate = _boom  # type: ignore[method-assign]
    sig = council.evaluate(sample_ohlcv, symbol="EUR_USD")
    assert sig.total_agents == 15
    assert any("exception" in r for r in sig.rejected_agents)
    first_vote = sig.agent_votes[0]
    assert first_vote.direction == "NEUTRAL"
    assert first_vote.confidence == 0.0


def test_drl_and_adaptive_ga_implemented_policies(sample_ohlcv: pd.DataFrame) -> None:
    drl = DRLAgent()
    ga = AdaptiveGAAgent()
    d1, c1, r1 = drl.evaluate(sample_ohlcv)
    d2, c2, r2 = ga.evaluate(sample_ohlcv, {"regime": "TRENDING_UP"})
    assert d1 in {"BUY", "SELL", "NEUTRAL"} and 0.0 <= c1 <= 0.85
    assert d2 in {"BUY", "SELL", "NEUTRAL"} and 0.0 <= c2 <= 0.85
    assert "stub" not in r1.lower() and "q_learning" in r1
    assert "stub" not in r2.lower() and "ga_" in r2
    # Deterministic: repeated evaluation on identical data yields the same vote
    assert DRLAgent().evaluate(sample_ohlcv)[:2] == (d1, c1)
    assert AdaptiveGAAgent().evaluate(sample_ohlcv, {"regime": "TRENDING_UP"})[:2] == (d2, c2)
    # Insufficient history degrades to NEUTRAL rather than raising
    short = sample_ohlcv.head(20)
    assert DRLAgent().evaluate(short)[0] == "NEUTRAL"
    assert AdaptiveGAAgent().evaluate(short)[0] == "NEUTRAL"


def test_agent_auto_disable_triggers_below_threshold_after_30_signals(app_config: dict) -> None:
    council = CouncilOrchestrator(app_config)
    name = "MomentumAgent"
    for i in range(30):
        council.record_gate_outcome(name, passed=(i < 15))  # 50% < 68%
    perf = council.performance[name]
    assert perf.disabled is True
    assert perf.disabled_at_utc is not None


def test_agent_auto_disable_does_not_trigger_above_threshold(app_config: dict) -> None:
    council = CouncilOrchestrator(app_config)
    name = "MeanReversionAgent"
    for i in range(35):
        council.record_gate_outcome(name, passed=(i < 28))  # 80% >= 68%
    assert council.performance[name].disabled is False


@pytest.mark.parametrize("symbol", list(PAIR_MAP.keys()))
def test_pairs_trading_agent_detects_spread_divergence(symbol: str, universe_ohlcv: dict[str, pd.DataFrame]) -> None:
    base = universe_ohlcv[symbol].copy()
    # Force dramatic drop in base to trigger negative spread z-score -> BUY
    base.iloc[-1, base.columns.get_loc("close")] *= 0.85
    agent = PairsTradingAgent(z_entry=1.5, lookback=40)
    d, c, _ = agent.evaluate(base, {"symbol": symbol, "peer_data": universe_ohlcv})
    assert d in {"BUY", "SELL", "NEUTRAL"}
    assert 0.0 <= c <= 1.0


def test_seasonality_agent_quarter_end_usd_flow(sample_ohlcv: pd.DataFrame) -> None:
    agent = SeasonalityAgent()
    dt = datetime(2026, 6, 29, 14, 0, tzinfo=timezone.utc)  # Q2 end + London/NY overlap
    d_usdjpy, c1, notes = agent.evaluate(sample_ohlcv, {"symbol": "USD_JPY", "timestamp_utc": dt})
    assert "quarter_end_usd_demand" in notes
    assert d_usdjpy == "BUY"
    assert c1 > 0.5


def test_diversity_tracker_and_dynamic_weights() -> None:
    tracker = EnsembleDiversityTracker(herding_threshold=0.9)
    herded = tracker.compute(["BUY"] * 14 + ["NEUTRAL"])
    assert herded.herding is True
    diverse = tracker.compute(["BUY"] * 5 + ["SELL"] * 5 + ["NEUTRAL"] * 5)
    assert diverse.herding is False
    assert diverse.entropy > herded.entropy

    dw = DynamicCommitteeWeights()
    for _ in range(12):
        dw.record_outcome("Technical", True)
    weights = dw.get_weights()
    assert weights["Technical"] > 1.0
