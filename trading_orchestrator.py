"""End-to-end pipeline orchestrator wiring data -> features -> council -> gate -> risk -> paper engine -> DB."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from alpha_filters import AlphaFilterPipeline
from ausight_ai.core.config import get_pip_definition, load_config, normalize_symbol
from data_collector import DataCollector
from db_layer import DatabaseManager
from feature_engineer import FeatureEngineer
from meta_labeler import MetaLabeler
from monitoring_system.execution_engine import PaperTradingEngine
from news_analyzer import NewsAnalyzer
from order_executor import ExecutionReceipt, OrderExecutor
from performance_profiler import PerformanceProfiler
from regime_detector import RegimeDetector
from risk_manager import RiskCheck, RiskManager
from session_clock import SessionClock
from signal_generator import GeneratedSignalBundle, SignalGenerator
from signal_integrity_gate import SignalIntegrityGate

logger = logging.getLogger(__name__)


@dataclass
class CycleOutcome:
    """Auditable outcome of running one instrument through the full pipeline."""

    symbol: str
    bundle: GeneratedSignalBundle
    risk_check: RiskCheck
    execution: ExecutionReceipt
    data_source: str


class TradingOrchestrator:
    """Full 15-agent research & paper-trading pipeline orchestrator."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        collector: DataCollector | None = None,
        db: DatabaseManager | None = None,
        paper_engine: PaperTradingEngine | None = None,
    ) -> None:
        self.config = config or load_config()
        self.collector = collector or DataCollector(self.config)
        self.db = db or DatabaseManager(self.config)
        self.clock = SessionClock(self.config)
        self.features = FeatureEngineer(self.config, clock=self.clock)
        self.regime = RegimeDetector()
        self.meta_labeler = MetaLabeler(self.config)
        self.gate = SignalIntegrityGate(self.config, clock=self.clock, calendar=self.features.calendar)
        self.signal_gen = SignalGenerator(
            self.config,
            regime_detector=self.regime,
            meta_labeler=self.meta_labeler,
            gate=self.gate,
        )
        self.alpha_filters = AlphaFilterPipeline()
        self.risk_manager = RiskManager(self.config, clock=self.clock)
        self.paper_engine = paper_engine or PaperTradingEngine(self.config)
        self.executor = OrderExecutor(self.config, engine=self.paper_engine, risk_manager=self.risk_manager)
        self.news_analyzer = NewsAnalyzer(self.config)
        self.profiler = PerformanceProfiler()

    def run_symbol_cycle(
        self,
        symbol: str,
        timeframe: str = "15m",
        df_override: pd.DataFrame | None = None,
        peer_frames: dict[str, pd.DataFrame] | None = None,
        mtf_frames: dict[str, pd.DataFrame] | None = None,
        extra_context: dict[str, Any] | None = None,
        allow_synthetic_fallback: bool = False,
    ) -> CycleOutcome:
        """Execute one full end-to-end research & paper-execution cycle for ``symbol``."""
        norm = normalize_symbol(symbol)
        now_utc = (extra_context or {}).get("now_utc") or datetime.now(timezone.utc)

        with self.profiler.measure("collect"):
            if df_override is not None:
                raw_df = df_override
                source = "override"
                spread_bps = 1.0
            else:
                try:
                    res = self.collector.collect_ohlcv(norm, timeframe=timeframe, count=250)
                    raw_df = res.data
                    source = res.source
                    spread_bps = res.spread_bps
                except Exception as exc:
                    if not allow_synthetic_fallback:
                        raise
                    logger.warning("Live feeds unavailable (%s); using synthetic offline bars for %s", exc, norm)
                    raw_df = DataCollector.generate_synthetic_ohlcv(norm, timeframe=timeframe, bars=250)
                    source = "synthetic"
                    spread_bps = 1.0

        with self.profiler.measure("features"):
            feat_df = self.features.build_features(raw_df, symbol=norm, spread_bps=spread_bps)

        last_price = float(feat_df["close"].iloc[-1])
        self.paper_engine.mark_to_market({norm: last_price}, now_utc=now_utc)

        ctx = dict(extra_context or {})
        ctx.setdefault("peer_data", peer_frames or {})
        ctx.setdefault("now_utc", now_utc)
        if "sentiment_score" not in ctx:
            ctx["sentiment_score"] = 0.0

        with self.profiler.measure("signal"):
            bundle = self.signal_gen.generate(
                symbol=norm,
                df=feat_df,
                timeframe=timeframe,
                mtf_frames=mtf_frames,
                extra_context=ctx,
            )

        # Update per-agent gate performance
        for av in bundle.council_signal.agent_votes:
            if av.direction == bundle.council_signal.direction and av.direction in {"BUY", "SELL"}:
                self.signal_gen.council.record_gate_outcome(av.agent_name, passed=bundle.gate_result.passed)

        # Post-gate alpha filter & Risk evaluation
        pip_def = get_pip_definition(norm, self.config)
        session_status = self.clock.get_status(now_utc)
        spread_pips = (spread_bps / 10000.0) * last_price / max(pip_def.pip_size, 1e-8)
        alpha = self.alpha_filters.apply(bundle.council_signal, session_status, spread_pips, pip_def.default_spread_pips)

        if not bundle.gate_result.passed:
            risk_check = RiskCheck(
                approved=False,
                recommended_size=0.0,
                recommended_lots=0.0,
                risk_score=1.0,
                violations=["Blocked by SignalIntegrityGate"],
            )
            exec_receipt = ExecutionReceipt(executed=False, reason="; ".join(bundle.gate_result.reasons), risk_check=risk_check)
            self.db.log_forensics(
                symbol=norm,
                stage="signal_integrity_gate",
                decision="REJECTED",
                reasons=bundle.gate_result.reasons,
                details=bundle.gate_result.metadata,
                timestamp=now_utc.isoformat(),
            )
        elif not alpha.accepted:
            risk_check = RiskCheck(
                approved=False,
                recommended_size=0.0,
                recommended_lots=0.0,
                risk_score=1.0,
                violations=alpha.adjustments,
            )
            exec_receipt = ExecutionReceipt(executed=False, reason="; ".join(alpha.adjustments), risk_check=risk_check)
            self.db.log_forensics(
                symbol=norm,
                stage="alpha_filters",
                decision="REJECTED",
                reasons=alpha.adjustments,
                timestamp=now_utc.isoformat(),
            )
        else:
            returns_hist = feat_df["log_ret_1"].tail(100).to_numpy(dtype=float)
            with self.profiler.measure("risk"):
                risk_check = self.risk_manager.evaluate_trade(
                    symbol=norm,
                    direction=bundle.council_signal.direction,
                    entry_price=last_price,
                    equity=self.paper_engine.get_equity(),
                    win_prob=max(0.5, bundle.meta_probability),
                    open_positions_notional=self.paper_engine.get_open_notional_map(),
                    returns_history=returns_hist,
                    now_utc=now_utc,
                )
            with self.profiler.measure("execute"):
                exec_receipt = self.executor.execute_signal(
                    symbol=norm,
                    direction=bundle.council_signal.direction,
                    entry_price=last_price,
                    risk_check=risk_check,
                    spread_pips=spread_pips,
                    now_utc=now_utc,
                )
            if exec_receipt.executed and exec_receipt.position is not None:
                pos = exec_receipt.position
                self.db.save_paper_trade(
                    {
                        "trade_id": pos.position_id,
                        "symbol": pos.symbol,
                        "direction": pos.direction,
                        "units": pos.units,
                        "lots": pos.lots,
                        "entry_price": pos.entry_price,
                        "opened_at_utc": pos.opened_at_utc.isoformat(),
                        "commission": pos.commission_paid,
                        "status": "OPEN",
                    }
                )
                self.db.log_forensics(
                    symbol=norm,
                    stage="paper_execution",
                    decision="ACCEPTED",
                    reasons=[f"Opened {pos.direction} {pos.lots} lots @ {pos.entry_price:.5f}"],
                    details={"trade_id": pos.position_id, "risk_score": risk_check.risk_score},
                    timestamp=now_utc.isoformat(),
                )
            else:
                self.db.log_forensics(
                    symbol=norm,
                    stage="risk_manager",
                    decision="REJECTED",
                    reasons=risk_check.violations,
                    details={"risk_score": risk_check.risk_score, "leverage": risk_check.leverage_used},
                    timestamp=now_utc.isoformat(),
                )

        # Persist signal decision regardless of outcome (audit trail)
        self.db.save_signal(
            {
                "timestamp": now_utc.isoformat(),
                "symbol": norm,
                "timeframe": timeframe,
                "direction": bundle.council_signal.direction,
                "confidence": bundle.council_signal.confidence,
                "agreement_pct": bundle.council_signal.agreement_pct,
                "regime": bundle.regime.value,
                "meta_probability": bundle.meta_probability,
                "gate_passed": bundle.gate_result.passed,
                "gate_reasons": bundle.gate_result.reasons,
                "risk_approved": risk_check.approved,
                "risk_violations": risk_check.violations,
                "recommended_lots": risk_check.recommended_lots,
                "metadata": {"source": source, "executed": exec_receipt.executed},
            }
        )

        return CycleOutcome(
            symbol=norm,
            bundle=bundle,
            risk_check=risk_check,
            execution=exec_receipt,
            data_source=source,
        )
