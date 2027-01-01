"""Shared pytest fixtures for AuSight AI test suite."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from ausight_ai.core.config import load_config
from data_collector import DataCollector


@pytest.fixture
def app_config(tmp_path: Path) -> dict[str, Any]:
    cfg = copy.deepcopy(load_config())
    cfg["database"]["backend"] = "sqlite"
    cfg["database"]["db_path"] = str(tmp_path / "test_monitoring.db")
    cfg["models_dir"] = str(tmp_path / "models")
    cfg["output_dir"] = str(tmp_path / "output")
    cfg["logs_dir"] = str(tmp_path / "logs")
    cfg["data_dir"] = str(tmp_path / "data")
    # Keep unit tests deterministic/offline: runtime config enables the live calendar
    # refresh and cached FX overlay; tests opt out unless they exercise those paths.
    cfg.setdefault("economic_events", {})["refresh_from_feed"] = False
    cfg["fx_rates_cache_file"] = ""
    return cfg


@pytest.fixture
def sample_ohlcv() -> pd.DataFrame:
    return DataCollector.generate_synthetic_ohlcv(
        symbol="EUR_USD",
        timeframe="15m",
        bars=220,
        seed=42,
        end_time_utc=datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc),
    )


@pytest.fixture
def universe_ohlcv() -> dict[str, pd.DataFrame]:
    end_dt = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    return {
        sym: DataCollector.generate_synthetic_ohlcv(sym, "15m", bars=220, seed=100 + i, end_time_utc=end_dt)
        for i, sym in enumerate(["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"])
    }
