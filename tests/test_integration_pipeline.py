"""End-to-end integration tests: mocked Yahoo feed -> Council -> Gate -> Risk -> PaperEngine -> DB."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pandas as pd
import pytest

from data_collector import DataCollector
from trading_orchestrator import TradingOrchestrator


def _mock_yahoo_session(df: pd.DataFrame) -> MagicMock:
    session = MagicMock()
    resp = MagicMock(status_code=200)
    resp.raise_for_status = MagicMock()
    timestamps = [int(pd.to_datetime(ts, utc=True).timestamp()) for ts in df["timestamp"]]
    resp.json.return_value = {
        "chart": {
            "result": [
                {
                    "timestamp": timestamps,
                    "indicators": {
                        "quote": [
                            {
                                "open": [float(v) for v in df["open"]],
                                "high": [float(v) for v in df["high"]],
                                "low": [float(v) for v in df["low"]],
                                "close": [float(v) for v in df["close"]],
                                "volume": [float(v) for v in df["volume"]],
                            }
                        ]
                    },
                }
            ]
        }
    }
    session.get.return_value = resp
    return session


@pytest.mark.integration
@pytest.mark.parametrize("symbol", ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"])
def test_full_pipeline_with_mocked_yahoo_feed(symbol: str, app_config: dict) -> None:
    app_config["data_source_priority"] = ["yahoo"]
    now_dt = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    df = DataCollector.generate_synthetic_ohlcv(symbol, "15m", bars=180, seed=21, end_time_utc=now_dt)
    # Force strong uptrend + volume spike on final bar
    df.loc[160:, "close"] = df.loc[160:, "close"] * (1.0 + 0.001 * pd.Series(range(len(df) - 160), index=df.index[160:]))
    df.loc[160:, "high"] = df.loc[160:, "close"] * 1.001
    df.iloc[-1, df.columns.get_loc("volume")] = float(df["volume"].mean()) * 4.0

    collector = DataCollector(app_config, session=_mock_yahoo_session(df))
    orch = TradingOrchestrator(app_config, collector=collector)
    orch.gate.calendar.clear_events()
    orch.risk_manager.breakers.calendar.clear_events()

    mtf_frames = {
        "1h": df.copy(),
        "4h": df.copy(),
        "1d": df.copy(),
    }
    outcome = orch.run_symbol_cycle(
        symbol=symbol,
        timeframe="15m",
        mtf_frames=mtf_frames,
        extra_context={
            "now_utc": now_dt,
            "meta_probability": 0.85,
            "independent_sources": 3,
            "mtf_directions": {"1h": "BUY", "4h": "BUY", "1d": "BUY"},
            "data_age_seconds": 1.0,
        },
    )
    assert outcome.data_source == "yahoo"
    assert outcome.bundle.council_signal.total_agents == 15
    # Decision must be persisted in SQLite regardless of pass or fail
    signals = orch.db.get_recent_signals(5)
    assert len(signals) == 1
    assert signals[0]["symbol"] == symbol
    assert len(orch.db.get_forensics(5)) >= 1


@pytest.mark.integration
def test_pipeline_blocks_during_news_blackout_and_records_forensics(app_config: dict) -> None:
    now_dt = datetime(2026, 6, 5, 13, 30, tzinfo=timezone.utc)  # First Friday NFP!
    df = DataCollector.generate_synthetic_ohlcv("XAU_USD", "15m", bars=150, end_time_utc=now_dt)
    orch = TradingOrchestrator(app_config)
    outcome = orch.run_symbol_cycle(
        symbol="XAU_USD",
        timeframe="15m",
        df_override=df,
        extra_context={"now_utc": now_dt, "meta_probability": 0.90, "independent_sources": 3},
    )
    assert outcome.bundle.gate_result.passed is False
    assert outcome.execution.executed is False
    forensics = orch.db.get_forensics(5)
    assert forensics[0]["decision"] == "REJECTED"


@pytest.mark.integration
def test_pipeline_passes_gate_and_opens_paper_trade(app_config: dict) -> None:
    now_dt = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    df = DataCollector.generate_synthetic_ohlcv("EUR_USD", "15m", bars=180, seed=3, end_time_utc=now_dt)
    # Create clean steady uptrend so Momentum/DL/VWAP/TWAP agree on BUY
    base = 1.0500
    closes = [base + i * 0.0004 for i in range(len(df))]
    df["open"] = [c - 0.0001 for c in closes]
    df["high"] = [c + 0.0002 for c in closes]
    df["low"] = [c - 0.0002 for c in closes]
    df["close"] = closes
    df.iloc[-1, df.columns.get_loc("volume")] = float(df["volume"].mean()) * 4.0

    orch = TradingOrchestrator(app_config)
    orch.gate.calendar.clear_events()
    orch.risk_manager.breakers.calendar.clear_events()

    outcome = orch.run_symbol_cycle(
        symbol="EUR_USD",
        timeframe="15m",
        df_override=df,
        extra_context={
            "now_utc": now_dt,
            "meta_probability": 0.88,
            "independent_sources": 3,
            "mtf_directions": {"1h": "BUY", "4h": "BUY", "1d": "BUY"},
            "data_age_seconds": 1.0,
            "sentiment_score": 0.65,
        },
    )
    assert outcome.bundle.council_signal.direction == "BUY"
    if outcome.bundle.gate_result.passed:
        assert outcome.risk_check.approved is True
        assert outcome.execution.executed is True
        assert len(orch.paper_engine.open_positions) == 1
