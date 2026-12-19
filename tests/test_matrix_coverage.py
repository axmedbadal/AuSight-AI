"""Comprehensive cross-matrix behavioral tests (instruments x timeframes x regimes x sessions)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from ausight_ai.core.config import get_pip_definition, load_config
from data_collector import DataCollector
from economic_calendar import EconomicCalendar
from meta_labeler import FEATURE_NAMES, MetaLabeler
from regime_detector import MarketRegime
from risk_manager import RiskManager
from session_clock import SessionClock
from signal_integrity_gate import MTF_RULES, REGIME_PERMISSIONS, SignalIntegrityGate

UNIVERSE = ["XAU_USD", "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"]
TIMEFRAMES = ["5m", "15m", "1h", "4h", "1d"]
REGIMES = [r.value for r in MarketRegime]
AGENTS = list(REGIME_PERMISSIONS.keys())


@pytest.fixture(scope="module")
def shared_cfg() -> dict:
    return load_config()


@pytest.fixture(scope="module")
def shared_gate(shared_cfg: dict) -> SignalIntegrityGate:
    g = SignalIntegrityGate(shared_cfg)
    g.calendar.clear_events()
    return g


@pytest.fixture(scope="module")
def shared_risk(shared_cfg: dict) -> RiskManager:
    rm = RiskManager(shared_cfg)
    rm.breakers.calendar.clear_events()
    return rm


@pytest.fixture(scope="module")
def shared_df():
    df = DataCollector.generate_synthetic_ohlcv("EUR_USD", "15m", bars=120, seed=1)
    df.iloc[-1, df.columns.get_loc("volume")] = float(df["volume"].mean()) * 3.0
    return df


@pytest.mark.parametrize("symbol", UNIVERSE)
@pytest.mark.parametrize("tf", TIMEFRAMES)
def test_matrix_mtf_rules_and_synthetic_bars(symbol: str, tf: str) -> None:
    df = DataCollector.generate_synthetic_ohlcv(symbol, tf, bars=40, seed=1)
    assert len(df) == 40
    assert tf in MTF_RULES


@pytest.mark.parametrize("agent_name", AGENTS)
@pytest.mark.parametrize("regime", REGIMES)
def test_matrix_regime_permissions_enforcement(
    agent_name: str,
    regime: str,
    shared_gate: SignalIntegrityGate,
    shared_df,
) -> None:
    ts = datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc)
    sig = SimpleNamespace(direction="BUY", confidence=0.90, timestamp=ts)
    res = shared_gate.evaluate(
        sig,
        shared_df,
        {
            "timeframe": "15m",
            "now_utc": ts,
            "regime": regime,
            "lead_agent": agent_name,
            "stop_distance_pct": 0.01,
            "mtf_directions": {"1h": "BUY", "4h": "BUY"},
            "meta_probability": 0.85,
            "independent_sources": 3,
            "data_age_seconds": 1.0,
        },
    )
    allowed = regime in REGIME_PERMISSIONS[agent_name]
    assert res.passed is allowed


@pytest.mark.parametrize("symbol", UNIVERSE)
@pytest.mark.parametrize("hour", [1, 4, 8, 10, 13, 15, 18, 21])
def test_matrix_risk_manager_across_sessions_and_instruments(
    symbol: str,
    hour: int,
    shared_cfg: dict,
    shared_risk: RiskManager,
) -> None:
    px = {"XAU_USD": 2650.0, "EUR_USD": 1.085, "GBP_USD": 1.27, "USD_JPY": 152.0, "AUD_USD": 0.665}[symbol]
    dt = datetime(2026, 6, 10, hour, 30, tzinfo=timezone.utc)
    rc = shared_risk.evaluate_trade(symbol, "BUY", px, equity=100000.0, win_prob=0.60, now_utc=dt)
    assert rc.approved is True
    pip_def = get_pip_definition(symbol, shared_cfg)
    assert rc.recommended_lots == pytest.approx(pip_def.units_to_lots(rc.recommended_size), abs=1e-3)


@pytest.mark.parametrize("weekday", [0, 1, 2, 3, 4, 5, 6])
@pytest.mark.parametrize("hour", [0, 4, 8, 12, 14, 16, 19, 21, 22, 23])
def test_matrix_24_5_session_clock_week_coverage(weekday: int, hour: int, shared_cfg: dict) -> None:
    clock = SessionClock(shared_cfg)
    dt = datetime(2026, 6, 8 + weekday, hour, 15, tzinfo=timezone.utc)
    st = clock.get_status(dt)
    if weekday == 5 or (weekday == 4 and hour >= 21) or (weekday == 6 and hour < 22):
        assert st.is_market_open is False
        assert st.liquidity_score == 0.0
    else:
        assert st.is_market_open is True
        assert st.liquidity_score > 0.0


@pytest.mark.parametrize("feat_name", FEATURE_NAMES)
def test_matrix_meta_labeler_feature_encoding(feat_name: str) -> None:
    ml = MetaLabeler()
    vec = ml.extract_single({feat_name: 1.5, "session_current": "overlap", "volatility_regime": "TRENDING_UP"})
    assert vec.shape == (1, 26)


@pytest.mark.parametrize("month", list(range(1, 13)))
def test_matrix_economic_calendar_monthly_releases(month: int, shared_cfg: dict) -> None:
    cal = EconomicCalendar(shared_cfg)
    start = datetime(2026, month, 1, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, month, 28, 23, 59, tzinfo=timezone.utc)
    events = cal.get_high_impact_events(start, end)
    assert len(events) >= 4


@pytest.mark.parametrize("symbol", UNIVERSE)
@pytest.mark.parametrize("pips", [10.0, 25.0, 50.0, 100.0, 200.0, 400.0, 500.0, 1000.0, 1500.0, 2000.0])
def test_matrix_pip_roundtrip_precision(symbol: str, pips: float, shared_cfg: dict) -> None:
    p = get_pip_definition(symbol, shared_cfg)
    assert p.price_to_pips(p.pips_to_price(pips)) == pytest.approx(pips, rel=1e-6)


@pytest.mark.parametrize("symbol", UNIVERSE)
@pytest.mark.parametrize("lots", [0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0])
def test_matrix_lot_unit_roundtrip_precision(symbol: str, lots: float, shared_cfg: dict) -> None:
    p = get_pip_definition(symbol, shared_cfg)
    assert p.units_to_lots(p.lots_to_units(lots)) == pytest.approx(lots, rel=1e-6)
