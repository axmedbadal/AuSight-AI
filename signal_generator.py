"""Unified signal generator combining Council, Regime, MetaLabeler, and Integrity Gate."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from ausight_ai.core.config import get_pip_definition, normalize_symbol
from council_v2 import CouncilOrchestrator, CouncilSignal
from meta_labeler import MetaLabeler
from regime_detector import MarketRegime, RegimeDetector
from signal_integrity_gate import GateResult, SignalIntegrityGate
from signal_preprocessor import SignalPreprocessor


@dataclass
class GeneratedSignalBundle:
    """Full output of the signal generation stack for one symbol."""

    symbol: str
    council_signal: CouncilSignal
    gate_result: GateResult
    regime: MarketRegime
    meta_probability: float
    stop_distance_pct: float
    take_profit_pct: float


class SignalGenerator:
    """Runs Regime -> Council -> Meta-Labeler -> SignalIntegrityGate."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        council: CouncilOrchestrator | None = None,
        regime_detector: RegimeDetector | None = None,
        meta_labeler: MetaLabeler | None = None,
        gate: SignalIntegrityGate | None = None,
    ) -> None:
        self.config = config or {}
        self.council = council or CouncilOrchestrator(self.config)
        self.regime_detector = regime_detector or RegimeDetector()
        self.meta_labeler = meta_labeler or MetaLabeler(self.config)
        self.gate = gate or SignalIntegrityGate(self.config)

    def generate(
        self,
        symbol: str,
        df: pd.DataFrame,
        timeframe: str = "15m",
        mtf_frames: dict[str, pd.DataFrame] | None = None,
        extra_context: dict[str, Any] | None = None,
    ) -> GeneratedSignalBundle:
        norm = normalize_symbol(symbol)
        clean_df = SignalPreprocessor.clean_ohlcv(df)
        regime = self.regime_detector.detect_regime(clean_df)
        # Feed the detected regime into the meta-labeler feature schema (Section 11).
        clean_df["volatility_regime"] = regime.value

        ctx = dict(extra_context or {})
        ctx["regime"] = regime.value
        ctx["timeframe"] = timeframe
        council_signal = self.council.evaluate(clean_df, symbol=norm, context=ctx)

        last_price = float(clean_df["close"].iloc[-1])
        pip_def = get_pip_definition(norm, self.config)
        sl_pips = float(self.config.get("risk_management", {}).get("stop_loss_pips", {}).get(norm, 30.0))
        tp_pips = float(self.config.get("risk_management", {}).get("take_profit_pips", {}).get(norm, 60.0))
        stop_pct = (sl_pips * pip_def.pip_size) / last_price if last_price > 0 else 0.002
        tp_pct = (tp_pips * pip_def.pip_size) / last_price if last_price > 0 else 0.004

        if "meta_probability" in ctx and ctx["meta_probability"] is not None:
            meta_prob = float(ctx["meta_probability"])
        else:
            meta_prob = float(self.meta_labeler.predict_success_probability(clean_df))
        mtf_dirs = ctx.get("mtf_directions")
        if mtf_dirs is None and mtf_frames:
            mtf_dirs = SignalPreprocessor.build_mtf_directions(mtf_frames)

        # Count distinct non-neutral committees + news source if available
        active_committees = sum(
            1 for cv in council_signal.committee_votes.values() if cv.direction == council_signal.direction
        )
        indep_sources = int(ctx.get("independent_sources", active_committees))

        # Strongest agreeing directional agent is the lead agent for the gate's regime-permission checks
        lead_agent = str(ctx.get("lead_agent", "") or "")
        if not lead_agent and council_signal.direction in {"BUY", "SELL"}:
            agreeing_votes = [
                av
                for av in council_signal.agent_votes
                if av.direction == council_signal.direction
            ]
            if agreeing_votes:
                lead_agent = max(agreeing_votes, key=lambda av: av.confidence).agent_name

        gate_ctx = {
            **ctx,
            "timeframe": timeframe,
            "regime": regime.value,
            "stop_distance_pct": stop_pct,
            "meta_probability": meta_prob,
            "independent_sources": indep_sources,
            "mtf_directions": mtf_dirs or {},
            "lead_agent": lead_agent,
            "now_utc": ctx.get("now_utc", datetime.now(timezone.utc)),
        }
        gate_result = self.gate.evaluate(council_signal, clean_df, gate_ctx)

        return GeneratedSignalBundle(
            symbol=norm,
            council_signal=council_signal,
            gate_result=gate_result,
            regime=regime,
            meta_probability=meta_prob,
            stop_distance_pct=stop_pct,
            take_profit_pct=tp_pct,
        )
