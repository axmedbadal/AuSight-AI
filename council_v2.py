"""Council of 15 AI Agents across 4 committees for Forex & Gold signal synthesis."""

from __future__ import annotations

import logging
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from ausight_ai.agents.pairs_trading_agent import PairsTradingAgent
from ausight_ai.agents.seasonality_agent import SeasonalityAgent
from ausight_ai.core import indicators as ind
from ausight_ai.core.config import get_pip_definition, normalize_symbol
from dynamic_committee_weights import DynamicCommitteeWeights
from ensemble_diversity_tracker import DiversityMetrics, EnsembleDiversityTracker
from hierarchical_consensus_manager import CommitteeVote, HierarchicalConsensusManager

logger = logging.getLogger(__name__)


@dataclass
class AgentVote:
    """Single agent evaluation result."""

    agent_name: str
    committee: str
    direction: str  # BUY, SELL, NEUTRAL
    confidence: float
    reason: str = ""
    boost: float = 1.0


@dataclass
class AgentPerformance:
    """Per-agent gate-pass and win-rate performance tracker."""

    agent_name: str
    total_signals: int = 0
    passed_gate: int = 0
    rejected_gate: int = 0
    wins: int = 0
    losses: int = 0
    disabled: bool = False
    disabled_at_utc: datetime | None = None
    disabled_reason: str = ""

    @property
    def gate_pass_rate(self) -> float:
        return self.passed_gate / self.total_signals if self.total_signals > 0 else 1.0

    @property
    def win_rate(self) -> float:
        settled = self.wins + self.losses
        return self.wins / settled if settled > 0 else 0.0


@dataclass
class CouncilSignal:
    """Structured output produced by ``CouncilOrchestrator.evaluate``."""

    symbol: str
    direction: str
    confidence: float
    agreement_pct: float
    committee_votes: dict[str, CommitteeVote]
    passed_gate_count: int
    total_agents: int
    rejected_agents: list[str]
    timestamp: datetime
    diversity: DiversityMetrics
    agent_votes: list[AgentVote] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class BaseCouncilAgent:
    """Base class for council agents (no network side effects during evaluation)."""

    name: str = "BaseAgent"
    committee: str = "Technical"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        return "NEUTRAL", 0.0, "not_implemented"


class MomentumAgent(BaseCouncilAgent):
    """RSI + MACD + RSI slope divergence override."""

    name = "MomentumAgent"
    committee = "Technical"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        close = df["close"]
        rsi_s = ind.rsi(close, 14)
        macd_line, sig_line, hist = ind.macd(close)
        r = float(rsi_s.iloc[-1])
        m = float(macd_line.iloc[-1])
        s = float(sig_line.iloc[-1])
        h = float(hist.iloc[-1])

        # RSI divergence check over last 10 bars
        if len(close) >= 12:
            price_up = close.iloc[-1] > close.iloc[-10]
            rsi_down = rsi_s.iloc[-1] < rsi_s.iloc[-10] - 5.0
            if price_up and rsi_down and r > 60:
                return "SELL", 0.72, f"bearish_rsi_divergence rsi={r:.1f}"
            price_down = close.iloc[-1] < close.iloc[-10]
            rsi_up = rsi_s.iloc[-1] > rsi_s.iloc[-10] + 5.0
            if price_down and rsi_up and r < 40:
                return "BUY", 0.72, f"bullish_rsi_divergence rsi={r:.1f}"

        if m > s and h > 0 and r > 52:
            return "BUY", min(0.88, 0.55 + (r - 50) / 100.0), f"macd_bull rsi={r:.1f}"
        if m < s and h < 0 and r < 48:
            return "SELL", min(0.88, 0.55 + (50 - r) / 100.0), f"macd_bear rsi={r:.1f}"
        return "NEUTRAL", 0.30, f"rsi={r:.1f}"


class MeanReversionAgent(BaseCouncilAgent):
    """Bollinger Bands first, RSI fallback."""

    name = "MeanReversionAgent"
    committee = "Technical"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        close = df["close"]
        upper, _, lower, _, pct_b = ind.bollinger_bands(close, 20, 2.0)
        b = float(pct_b.iloc[-1])
        r = float(ind.rsi(close, 14).iloc[-1])

        if b <= 0.05:
            return "BUY", min(0.85, 0.65 + (0.05 - b)), f"bb_oversold pct_b={b:.2f}"
        if b >= 0.95:
            return "SELL", min(0.85, 0.65 + (b - 0.95)), f"bb_overbought pct_b={b:.2f}"
        if r <= 30.0:
            return "BUY", 0.65, f"rsi_oversold={r:.1f}"
        if r >= 70.0:
            return "SELL", 0.65, f"rsi_overbought={r:.1f}"
        return "NEUTRAL", 0.30, f"pct_b={b:.2f}"


class VolBreakoutAgent(BaseCouncilAgent):
    """ATR-based Donchian/volatility breakout."""

    name = "VolBreakoutAgent"
    committee = "Technical"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        if len(df) < 22:
            return "NEUTRAL", 0.0, "insufficient_bars"
        close = df["close"]
        atr_val = float(ind.atr(df, 14).iloc[-1])
        prev_high = float(df["high"].iloc[-21:-1].max())
        prev_low = float(df["low"].iloc[-21:-1].min())
        last_close = float(close.iloc[-1])
        if last_close > prev_high + 0.25 * atr_val:
            return "BUY", 0.78, "atr_upside_breakout"
        if last_close < prev_low - 0.25 * atr_val:
            return "SELL", 0.78, "atr_downside_breakout"
        return "NEUTRAL", 0.30, "inside_range"


class ScalperAgent(BaseCouncilAgent):
    """3-bar micro-trend scalper (intended for London/NY overlap windows)."""

    name = "ScalperAgent"
    committee = "Technical"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        if len(df) < 5:
            return "NEUTRAL", 0.0, "insufficient_bars"
        c = df["close"].iloc[-4:].to_numpy(dtype=float)
        if c[3] > c[2] > c[1] > c[0]:
            return "BUY", 0.68, "3bar_bull_microtrend"
        if c[3] < c[2] < c[1] < c[0]:
            return "SELL", 0.68, "3bar_bear_microtrend"
        return "NEUTRAL", 0.25, "no_3bar_streak"


class PatternRecogAgent(BaseCouncilAgent):
    """Bollinger squeeze + RSI confirmation."""

    name = "PatternRecogAgent"
    committee = "Technical"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        close = df["close"]
        _, _, _, width, pct_b = ind.bollinger_bands(close, 20, 2.0)
        r = float(ind.rsi(close, 14).iloc[-1])
        b = float(pct_b.iloc[-1])
        w_now = float(width.iloc[-1])
        w_med = float(width.tail(40).median()) if len(width) >= 10 else w_now

        if w_now <= w_med * 0.9 and b > 0.65 and r > 55:
            return "BUY", 0.70, "squeeze_bull_expansion"
        if w_now <= w_med * 0.9 and b < 0.35 and r < 45:
            return "SELL", 0.70, "squeeze_bear_expansion"
        return "NEUTRAL", 0.30, "no_pattern"


class SmartRouterAgent(BaseCouncilAgent):
    """Tick-volume ratio surge confirmation with candle direction."""

    name = "SmartRouterAgent"
    committee = "Execution"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        if len(df) < 20:
            return "NEUTRAL", 0.0, "insufficient_bars"
        vol = df["volume"].astype(float)
        avg_vol = float(vol.iloc[-20:-1].mean()) or 1.0
        ratio = float(vol.iloc[-1]) / avg_vol
        bar_dir = float(df["close"].iloc[-1] - df["open"].iloc[-1])
        if ratio >= 1.5 and bar_dir > 0:
            return "BUY", min(0.82, 0.55 + ratio * 0.08), f"tick_vol_surge={ratio:.2f}x"
        if ratio >= 1.5 and bar_dir < 0:
            return "SELL", min(0.82, 0.55 + ratio * 0.08), f"tick_vol_surge={ratio:.2f}x"
        return "NEUTRAL", 0.30, f"tick_vol_ratio={ratio:.2f}x"


class MarketMakerAgent(BaseCouncilAgent):
    """Forex pip-spread activation with short-term mean reversion."""

    name = "MarketMakerAgent"
    committee = "Execution"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        ctx = context or {}
        symbol = normalize_symbol(str(ctx.get("symbol", "EUR_USD")))
        pip_def = get_pip_definition(symbol, ctx.get("config"))
        spread_pips = float(ctx.get("spread_pips", pip_def.default_spread_pips))
        if spread_pips > pip_def.default_spread_pips * 3.0:
            return "NEUTRAL", 0.1, f"wide_spread={spread_pips:.2f}pips"

        close = df["close"]
        sma20 = float(ind.sma(close, 20).iloc[-1])
        last = float(close.iloc[-1])
        dist_pips = (last - sma20) / pip_def.pip_size
        if dist_pips <= -15.0:
            return "BUY", 0.64, f"spread={spread_pips:.1f}pips dist={dist_pips:.1f}"
        if dist_pips >= 15.0:
            return "SELL", 0.64, f"spread={spread_pips:.1f}pips dist={dist_pips:.1f}"
        return "NEUTRAL", 0.30, f"spread={spread_pips:.1f}pips"


class TWAPAgent(BaseCouncilAgent):
    """Delegates execution pacing bias to MomentumAgent."""

    name = "TWAPAgent"
    committee = "Execution"

    def __init__(self) -> None:
        self._momentum = MomentumAgent()

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        d, c, reason = self._momentum.evaluate(df, context)
        return d, min(0.80, c * 0.9), f"twap_momentum({reason})"


class VWAPAgent(BaseCouncilAgent):
    """Deviation from session-scoped VWAP (resets at session open)."""

    name = "VWAPAgent"
    committee = "Execution"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        svwap = ind.session_vwap(df, session_reset_hour_utc=0)
        last = float(df["close"].iloc[-1])
        vw = float(svwap.iloc[-1])
        if vw <= 0:
            return "NEUTRAL", 0.0, "invalid_vwap"
        dev = (last - vw) / vw
        if dev >= 0.0015:
            return "BUY", min(0.82, 0.55 + abs(dev) * 30.0), f"above_session_vwap={dev:.4f}"
        if dev <= -0.0015:
            return "SELL", min(0.82, 0.55 + abs(dev) * 30.0), f"below_session_vwap={dev:.4f}"
        return "NEUTRAL", 0.30, f"near_session_vwap={dev:.4f}"


class DLAnalysisAgent(BaseCouncilAgent):
    """RSI + MACD agreement boost (deep learning analytical proxy)."""

    name = "DLAnalysisAgent"
    committee = "ML"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        close = df["close"]
        r = float(ind.rsi(close, 14).iloc[-1])
        _, _, hist = ind.macd(close)
        h = float(hist.iloc[-1])
        if r > 55 and h > 0:
            return "BUY", 0.76, f"dl_rsi_macd_agree_bull rsi={r:.1f}"
        if r < 45 and h < 0:
            return "SELL", 0.76, f"dl_rsi_macd_agree_bear rsi={r:.1f}"
        return "NEUTRAL", 0.35, "no_rsi_macd_agreement"


class SentimentAgent(BaseCouncilAgent):
    """Forex news sentiment agent using +/-0.30 threshold."""

    name = "SentimentAgent"
    committee = "Sentiment"

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        ctx = context or {}
        score = float(ctx.get("sentiment_score", 0.0))
        if score >= 0.30:
            return "BUY", min(0.85, 0.50 + score * 0.4), f"news_sentiment={score:+.2f}"
        if score <= -0.30:
            return "SELL", min(0.85, 0.50 + abs(score) * 0.4), f"news_sentiment={score:+.2f}"
        return "NEUTRAL", 0.30, f"neutral_sentiment={score:+.2f}"


class DRLAgent(BaseCouncilAgent):
    """Tabular Q-learning policy over discretized indicator states (causal, deterministic).

    Each evaluation replays the supplied history as state transitions using next-bar
    returns as per-action rewards (BUY=+ret, SELL=-ret, HOLD=0) and applies off-policy
    Bellman backups. The greedy action for the latest state is emitted with a confidence
    derived from its Q-advantage over HOLD. No network or order side effects.
    """

    name = "DRLAgent"
    committee = "ML"
    _ACTION_MULT = np.array([-1.0, 0.0, 1.0], dtype=float)  # SELL, HOLD, BUY

    def __init__(self, warmup: int = 60, alpha: float = 0.2, gamma: float = 0.85, epochs: int = 3) -> None:
        self.warmup = max(20, int(warmup))
        self.alpha = float(alpha)
        self.gamma = float(gamma)
        self.epochs = max(1, int(epochs))
        self.last_q: dict[str, float] = {}

    @staticmethod
    def _encode_states(df: pd.DataFrame) -> np.ndarray:
        close = pd.to_numeric(df["close"], errors="coerce").astype(float)
        ema_fast = close.ewm(span=5, adjust=False).mean()
        ema_slow = close.ewm(span=20, adjust=False).mean()
        denom = close.replace(0.0, np.nan)
        trend = np.sign(((ema_fast - ema_slow) / denom).fillna(0.0).to_numpy(dtype=float))
        rsi = ind.rsi(close, 14).to_numpy(dtype=float)
        rsi_bin = np.where(np.nan_to_num(rsi, nan=50.0) > 55.0, 1, np.where(np.nan_to_num(rsi, nan=50.0) < 45.0, -1, 0))
        _, _, hist = ind.macd(close)
        macd_bin = np.sign(np.nan_to_num(hist.to_numpy(dtype=float), nan=0.0))
        code = (trend.astype(int) + 1) * 9 + (rsi_bin.astype(int) + 1) * 3 + (macd_bin.astype(int) + 1)
        return code.astype(int)

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        if df is None or len(df) < self.warmup + 5:
            return "NEUTRAL", 0.15, "q_learning_insufficient_history"
        closes = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
        if len(closes) < self.warmup + 5 or not np.all(np.isfinite(closes[-self.warmup :])):
            return "NEUTRAL", 0.15, "q_learning_invalid_prices"

        states = self._encode_states(df)
        returns_bps = np.zeros(len(closes), dtype=float)
        prev = np.where(closes[:-1] == 0.0, 1.0, closes[:-1])
        returns_bps[:-1] = ((closes[1:] - closes[:-1]) / prev) * 10000.0

        q = np.zeros((27, 3), dtype=float)
        start = min(self.warmup, len(closes) - 2)
        for _ in range(self.epochs):
            for t in range(start, len(closes) - 1):
                s = int(states[t])
                s_next = int(states[t + 1])
                rewards = self._ACTION_MULT * returns_bps[t]
                targets = rewards + self.gamma * float(np.max(q[s_next]))
                q[s] += self.alpha * (targets - q[s])

        q_vals = q[int(states[-1])]
        sell_q, hold_q, buy_q = float(q_vals[0]), float(q_vals[1]), float(q_vals[2])
        self.last_q = {"SELL": sell_q, "HOLD": hold_q, "BUY": buy_q}
        edge = 0.0
        if buy_q > hold_q and buy_q >= sell_q:
            edge = buy_q - hold_q
            if edge > 0.05:
                conf = min(0.85, 0.45 + min(0.40, edge / 20.0))
                return "BUY", float(conf), f"q_learning_edge={edge:.2f}bps q_buy={buy_q:.2f} state={int(states[-1])}"
        elif sell_q > hold_q:
            edge = sell_q - hold_q
            if edge > 0.05:
                conf = min(0.85, 0.45 + min(0.40, edge / 20.0))
                return "SELL", float(conf), f"q_learning_edge={edge:.2f}bps q_sell={sell_q:.2f} state={int(states[-1])}"
        return "NEUTRAL", 0.20, f"q_learning_no_edge state={int(states[-1])} q=[{sell_q:.2f},{hold_q:.2f},{buy_q:.2f}]"


class AdaptiveGAAgent(BaseCouncilAgent):
    """Genetic-algorithm optimizer over causal indicator-signal weights.

    Evolves a small genome of feature weights on the supplied history (Sharpe-style
    fitness of past signals vs next-bar returns) using deterministic tournament
    selection, blend crossover, and Gaussian mutation. The fittest genome's latest
    signal is emitted with a confidence proportional to its magnitude.
    """

    name = "AdaptiveGAAgent"
    committee = "ML"
    N_FEATURES = 4

    def __init__(
        self,
        population_size: int = 16,
        generations: int = 6,
        mutation_sigma: float = 0.3,
        seed: int = 42,
        warmup: int = 80,
    ) -> None:
        self.population_size = max(4, int(population_size))
        self.generations = max(1, int(generations))
        self.mutation_sigma = float(mutation_sigma)
        self.seed = int(seed)
        self.warmup = max(40, int(warmup))
        self.best_genome: np.ndarray | None = None
        self.best_fitness: float = 0.0

    @staticmethod
    def _feature_matrix(df: pd.DataFrame) -> np.ndarray:
        close = pd.to_numeric(df["close"], errors="coerce").astype(float)
        denom = close.replace(0.0, np.nan)
        ema_fast = close.ewm(span=5, adjust=False).mean()
        ema_slow = close.ewm(span=20, adjust=False).mean()
        rsi = ind.rsi(close, 14)
        _, _, hist = ind.macd(close)
        roc = close.pct_change(12)
        raw = np.column_stack(
            [
                ((ema_fast - ema_slow) / denom).fillna(0.0).to_numpy(dtype=float),
                ((rsi - 50.0) / 20.0).fillna(0.0).to_numpy(dtype=float),
                (hist / denom).fillna(0.0).to_numpy(dtype=float),
                roc.fillna(0.0).to_numpy(dtype=float),
            ]
        )
        feats = np.zeros_like(raw)
        for j in range(raw.shape[1]):
            series = pd.Series(raw[:, j])
            mean = series.rolling(100, min_periods=20).mean()
            std = series.rolling(100, min_periods=20).std(ddof=0).replace(0.0, np.nan)
            feats[:, j] = ((series - mean) / std).fillna(0.0).clip(-3.0, 3.0).to_numpy(dtype=float)
        return feats

    def _fitness(self, weights: np.ndarray, features: np.ndarray, next_returns: np.ndarray) -> float:
        if len(features) == 0:
            return -1e9
        sig = np.tanh(features @ weights)
        strat = sig * next_returns
        std = float(np.std(strat))
        if std < 1e-12:
            return 0.0
        return float((np.mean(strat) / std) * 100.0)

    def evaluate(self, df: pd.DataFrame, context: dict[str, Any] | None = None) -> tuple[str, float, str]:
        ctx = context or {}
        regime = str(ctx.get("regime", "UNKNOWN"))
        if df is None or len(df) < self.warmup + 10:
            return "NEUTRAL", 0.15, "ga_insufficient_history"
        closes = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
        feats_all = self._feature_matrix(df)
        next_returns = np.zeros(len(closes), dtype=float)
        prev = np.where(closes[:-1] == 0.0, 1.0, closes[:-1])
        next_returns[:-1] = (closes[1:] - closes[:-1]) / prev

        start = min(self.warmup, len(closes) - 2)
        features = feats_all[start:-1]
        targets = next_returns[start:-1]
        if len(features) < 10:
            return "NEUTRAL", 0.15, "ga_insufficient_history"

        rng = np.random.default_rng(self.seed)
        pop = rng.normal(0.0, 0.5, size=(self.population_size, self.N_FEATURES))
        pop[0] = np.ones(self.N_FEATURES)
        fits = np.zeros(self.population_size, dtype=float)

        for _ in range(self.generations):
            fits = np.array([self._fitness(w, features, targets) for w in pop], dtype=float)
            order = np.argsort(fits)[::-1]
            new_pop: list[np.ndarray] = [pop[order[0]].copy(), pop[order[1]].copy()]
            while len(new_pop) < self.population_size:
                contenders = rng.integers(0, self.population_size, size=(2, 3))
                p1 = pop[contenders[0][int(np.argmax(fits[contenders[0]]))]]
                p2 = pop[contenders[1][int(np.argmax(fits[contenders[1]]))]]
                mask = rng.random(self.N_FEATURES) < 0.5
                child = np.where(mask, p1, p2) + rng.normal(0.0, self.mutation_sigma, size=self.N_FEATURES)
                new_pop.append(child)
            pop = np.asarray(new_pop, dtype=float)

        fits = np.array([self._fitness(w, features, targets) for w in pop], dtype=float)
        best_idx = int(np.argmax(fits))
        best = pop[best_idx]
        best_fit = float(fits[best_idx])
        self.best_genome = best.copy()
        self.best_fitness = best_fit

        signal = float(np.tanh(feats_all[-1] @ best))
        threshold = 0.55 if regime == "SIDEWAYS" else 0.30
        conf = float(min(0.85, 0.45 + 0.40 * min(1.0, abs(signal))))
        weights_txt = ",".join(f"{w:.2f}" for w in best)
        if signal > threshold:
            return "BUY", conf, f"ga_signal={signal:.2f} fitness={best_fit:.2f} regime={regime} w=[{weights_txt}]"
        if signal < -threshold:
            return "SELL", conf, f"ga_signal={signal:.2f} fitness={best_fit:.2f} regime={regime} w=[{weights_txt}]"
        return "NEUTRAL", 0.20, f"ga_neutral signal={signal:.2f} fitness={best_fit:.2f} regime={regime}"


class CouncilOrchestrator:
    """Orchestrates all 15 agents across 4 committees with auto-disable tracking."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or {}
        auto_cfg = self.config.get("agent_auto_disable", {})
        self.auto_disable_enabled: bool = bool(auto_cfg.get("enabled", True))
        self.min_wr_threshold: float = float(auto_cfg.get("min_wr_threshold", 0.68))

        self.agents: list[Any] = [
            # Technical (6)
            MomentumAgent(),
            MeanReversionAgent(),
            VolBreakoutAgent(),
            ScalperAgent(),
            PatternRecogAgent(),
            SeasonalityAgent(),
            # ML (4)
            PairsTradingAgent(),
            DLAnalysisAgent(),
            DRLAgent(),
            AdaptiveGAAgent(),
            # Execution (4)
            SmartRouterAgent(),
            MarketMakerAgent(),
            TWAPAgent(),
            VWAPAgent(),
            # Sentiment (1)
            SentimentAgent(),
        ]
        self.performance: dict[str, AgentPerformance] = {
            a.name: AgentPerformance(agent_name=a.name) for a in self.agents
        }
        self.consensus = HierarchicalConsensusManager()
        self.dynamic_weights = DynamicCommitteeWeights()
        self.diversity_tracker = EnsembleDiversityTracker()

    def _get_pair_boost(self, symbol: str, agent_name: str) -> float:
        boosts = self.config.get("pair_strategy_boosts", {}).get(symbol, {})
        val = boosts.get(agent_name, 1.0)
        if isinstance(val, (int, float)):
            return float(val)
        if isinstance(val, dict):
            return 1.15 if val.get("enabled", True) else 0.0
        return 1.0

    def record_gate_outcome(self, agent_name: str, passed: bool, won: bool | None = None) -> None:
        """Update per-agent performance and auto-disable if >=30 signals and pass rate < 0.68."""
        perf = self.performance.get(agent_name)
        if perf is None:
            return
        perf.total_signals += 1
        if passed:
            perf.passed_gate += 1
        else:
            perf.rejected_gate += 1
        if won is True:
            perf.wins += 1
        elif won is False:
            perf.losses += 1

        if (
            self.auto_disable_enabled
            and not perf.disabled
            and perf.total_signals >= 30
            and perf.gate_pass_rate < self.min_wr_threshold
        ):
            reason = (
                f"Gate pass rate {perf.gate_pass_rate:.2%} < {self.min_wr_threshold:.2%} "
                f"over {perf.total_signals} signals"
            )
            self.disable_agent(agent_name, reason)

    def disable_agent(self, agent_name: str, reason: str, now_utc: datetime | None = None) -> bool:
        """Disable an agent after decay/performance policy breach; returns True if newly disabled."""
        perf = self.performance.get(agent_name)
        if perf is None or perf.disabled:
            return False
        perf.disabled = True
        perf.disabled_at_utc = now_utc or datetime.now(timezone.utc)
        perf.disabled_reason = reason
        logger.warning("Auto-disabled agent %s: %s", agent_name, reason)
        return True

    def record_agent_win_loss(self, agent_name: str, won: bool) -> None:
        """Record a settled paper-trade win/loss for an agent (leaves gate counters untouched)."""
        perf = self.performance.get(agent_name)
        if perf is None:
            return
        if won:
            perf.wins += 1
        else:
            perf.losses += 1

    def evaluate(
        self,
        df: pd.DataFrame,
        symbol: str = "EUR_USD",
        context: dict[str, Any] | None = None,
    ) -> CouncilSignal:
        """Run all enabled agents (isolating exceptions) and return ``CouncilSignal``."""
        norm_symbol = normalize_symbol(symbol)
        ctx = dict(context or {})
        ctx["symbol"] = norm_symbol
        ctx.setdefault("config", self.config)

        votes: list[AgentVote] = []
        vote_dicts: list[dict[str, Any]] = []
        rejected_agents: list[str] = []

        for agent in self.agents:
            perf = self.performance[agent.name]
            if perf.disabled:
                rejected_agents.append(f"{agent.name} (disabled)")
                votes.append(AgentVote(agent.name, agent.committee, "NEUTRAL", 0.0, "auto_disabled"))
                continue

            try:
                direction, conf, reason = agent.evaluate(df, ctx)
                if direction not in {"BUY", "SELL", "NEUTRAL"}:
                    direction = "NEUTRAL"
                conf = float(np.clip(conf, 0.0, 1.0))
            except Exception:
                logger.error("Agent %s failed:\n%s", agent.name, traceback.format_exc())
                direction, conf, reason = "NEUTRAL", 0.0, "exception_neutral_fallback"
                rejected_agents.append(f"{agent.name} (exception)")

            boost = self._get_pair_boost(norm_symbol, agent.name)
            av = AgentVote(
                agent_name=agent.name,
                committee=agent.committee,
                direction=direction,
                confidence=conf,
                reason=reason,
                boost=boost,
            )
            votes.append(av)
            vote_dicts.append(
                {
                    "agent_name": agent.name,
                    "committee": agent.committee,
                    "direction": direction,
                    "confidence": conf,
                    "boost": boost,
                }
            )

        direction, confidence, agreement_pct, comm_votes = self.consensus.aggregate(
            vote_dicts,
            weights_override=self.dynamic_weights.get_weights(),
        )
        diversity = self.diversity_tracker.compute([v.direction for v in votes])

        return CouncilSignal(
            symbol=norm_symbol,
            direction=direction,
            confidence=confidence,
            agreement_pct=agreement_pct,
            committee_votes=comm_votes,
            passed_gate_count=len(self.agents) - len(rejected_agents),
            total_agents=len(self.agents),
            rejected_agents=rejected_agents,
            timestamp=datetime.now(timezone.utc),
            diversity=diversity,
            agent_votes=votes,
            metadata={"regime": ctx.get("regime", "UNKNOWN")},
        )
