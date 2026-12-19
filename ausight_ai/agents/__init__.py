"""Specialized Forex & Gold agents for the AuSight AI 15-agent council."""

from __future__ import annotations

from ausight_ai.agents.pairs_trading_agent import PAIR_MAP, PairsTradingAgent
from ausight_ai.agents.seasonality_agent import WEEKLY_SEASONAL_BIAS, SeasonalityAgent

__all__ = ["PAIR_MAP", "PairsTradingAgent", "WEEKLY_SEASONAL_BIAS", "SeasonalityAgent"]
