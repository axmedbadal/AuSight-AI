"""End-to-end pipeline orchestrator wiring data -> features -> council -> gate -> risk -> paper engine -> DB."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from adaptive_retraining import AdaptiveRetrainingMonitor, RetrainingStatus
from alpha_filters import AlphaFilterPipeline
from ausight_ai.core.config import get_pip_definition, load_config, normalize_symbol
from circuit_breakers import CircuitBreakerManager
from data_collector import DataCollector
from db_layer import DatabaseManager
from economic_calendar import EconomicCalendar
from feature_engineer import FeatureEngineer
from meta_labeler import MetaLabeler
from monitoring_system.execution_engine import PaperTradingEngine
from news_analyzer import NewsAnalyzer
from order_executor import ExecutionReceipt, OrderExecutor
from performance_profiler import PerformanceProfiler
from price_streamer import StreamingPriceCache
from probation_manager import ProbationManager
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
        price_cache: StreamingPriceCache | None = None,
    ) -> None:
        self.config = config or load_config()
        self.price_cache = price_cache
        self.collector = collector or DataCollector(self.config)
        self.db = db or DatabaseManager(self.config)
        self.clock = SessionClock(self.config)
        calendar = EconomicCalendar(self.config)
        ev_cfg = self.config.get("economic_events", {}) or {}
        if bool(ev_cfg.get("refresh_from_feed", False)):
            timeout = int(ev_cfg.get("feed_timeout_seconds", 10))
            calendar.refresh_from_forex_factory(timeout=timeout)
        self.features = FeatureEngineer(self.config, clock=self.clock, calendar=calendar)
        self.regime = RegimeDetector()
        self.meta_labeler = MetaLabeler(self.config)
        self.gate = SignalIntegrityGate(self.config, clock=self.clock, calendar=calendar)
        self.signal_gen = SignalGenerator(
            self.config,
            regime_detector=self.regime,
            meta_labeler=self.meta_labeler,
            gate=self.gate,
        )
        self.alpha_filters = AlphaFilterPipeline()
        breakers = CircuitBreakerManager(self.config, clock=self.clock, calendar=calendar)
        self.risk_manager = RiskManager(self.config, clock=self.clock, breakers=breakers)
        self.paper_engine = paper_engine or PaperTradingEngine(self.config)
        self.executor = OrderExecutor(self.config, engine=self.paper_engine, risk_manager=self.risk_manager)
        self.news_analyzer = NewsAnalyzer(self.config)
        self.profiler = PerformanceProfiler()
        self.news_sentiment_enabled: bool = bool(self.config.get("news_sentiment_enabled", False))
        self._sentiment_cache: dict[str, tuple[datetime, float]] = {}
        self._position_supporters: dict[str, list[str]] = {}
        self.retraining_monitor = AdaptiveRetrainingMonitor(self.config)
        self.probation = ProbationManager()
        self.last_retraining_status: RetrainingStatus | None = None
        self._retrain_alerted: bool = False

    def run_symbol_cycle(
        self,
        symbol: str,
        timeframe: str = "15m",
        df_override: pd.DataFrame | None = None,
        peer_frames: dict[str, pd.DataFrame] | None = None,
        mtf_frames: dict[str, pd.DataFrame] | None = None,
        extra_context: dict[str, Any] | None = None,
        allow_synthetic_fallback: bool = False,
        bars: int = 250,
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
                    res = self.collector.collect_ohlcv(norm, timeframe=timeframe, count=bars)
                    raw_df = res.data
                    source = res.source
                    spread_bps = res.spread_bps
                except Exception as exc:
                    if not allow_synthetic_fallback:
                        raise
                    logger.warning("Live feeds unavailable (%s); using synthetic offline bars for %s", exc, norm)
                    raw_df = DataCollector.generate_synthetic_ohlcv(norm, timeframe=timeframe, bars=bars)
                    source = "synthetic"
                    spread_bps = 1.0

        # Persist real live candles only (never synthetic/override bars); failure must not break the cycle.
        if source not in {"override", "synthetic"}:
            try:
                saved = self.db.save_candles(norm, timeframe, raw_df, source)
                logger.debug("Persisted %d candles for %s (%s) from %s", saved, norm, timeframe, source)
            except Exception as exc:
                logger.warning("Candle persistence failed for %s (%s): %s", norm, timeframe, exc)
                try:
                    self.db.log_forensics(
                        symbol=norm,
                        stage="candle_persistence",
                        decision="ERROR",
                        reasons=[f"Candle persistence failed: {exc}"],
                        details={
                            "timeframe": timeframe,
                            "source": source,
                            "error_type": type(exc).__name__,
                        },
                        timestamp=now_utc.isoformat(),
                    )
                except Exception as forensic_exc:
                    logger.warning("Failed to record candle persistence error for %s: %s", norm, forensic_exc)
        elif source == "synthetic":
            logger.debug("Skipping candle persistence for %s (%s): synthetic source", norm, timeframe)

        # Higher-timeframe confirmation frames for the gate's MTF check (skipped for test overrides)
        if mtf_frames is None and source != "override":
            mtf_frames = self._fetch_mtf_frames(norm, timeframe, synthetic=(source == "synthetic"), now_utc=now_utc)

        with self.profiler.measure("features"):
            feat_df = self.features.build_features(raw_df, symbol=norm, spread_bps=spread_bps)

        last_price = float(feat_df["close"].iloc[-1])
        last_bar_high = float(raw_df["high"].iloc[-1]) if "high" in raw_df.columns else last_price
        last_bar_low = float(raw_df["low"].iloc[-1]) if "low" in raw_df.columns else last_price
        mark_price = last_price
        if self.price_cache is not None:
            max_age = float((self.config.get("streaming", {}) or {}).get("max_tick_age_seconds", 60.0))
            live_mid = self.price_cache.latest_mid(norm, max_age_seconds=max_age, now_utc=now_utc)
            if live_mid is not None and live_mid > 0:
                mark_price = float(live_mid)
        closed_trades = self.paper_engine.mark_to_market(
            {norm: mark_price},
            now_utc=now_utc,
            highs={norm: max(last_bar_high, mark_price)},
            lows={norm: min(last_bar_low, mark_price)},
        )
        if closed_trades:
            self._handle_closed_trades(closed_trades, now_utc)

        pip_def = get_pip_definition(norm, self.config)
        spread_pips = (spread_bps / 10000.0) * last_price / max(pip_def.pip_size, 1e-8)

        ctx = dict(extra_context or {})
        ctx.setdefault("peer_data", peer_frames or {})
        ctx.setdefault("now_utc", now_utc)
        ctx.setdefault("spread_pips", spread_pips)
        ctx.setdefault("live_price", mark_price)
        if "sentiment_score" not in ctx:
            ctx["sentiment_score"] = self._sentiment_score(norm, now_utc)

        with self.profiler.measure("signal"):
            bundle = self.signal_gen.generate(
                symbol=norm,
                df=feat_df,
                timeframe=timeframe,
                mtf_frames=mtf_frames,
                extra_context=ctx,
            )

        # Update per-agent gate performance and enforce retraining/auto-disable policy
        for av in bundle.council_signal.agent_votes:
            if av.direction == bundle.council_signal.direction and av.direction in {"BUY", "SELL"}:
                self.signal_gen.council.record_gate_outcome(av.agent_name, passed=bundle.gate_result.passed)
        self._enforce_agent_policy(now_utc)

        # Post-gate alpha filter & Risk evaluation
        session_status = self.clock.get_status(now_utc)
        alpha = self.alpha_filters.apply(bundle.council_signal, session_status, spread_pips, pip_def.default_spread_pips)
        alpha_min_conf = float(self.config.get("min_confidence", 0.5))
        probation_mult = 1.0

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
        elif alpha.adjusted_confidence < alpha_min_conf:
            violations = list(alpha.adjustments) + [
                f"Alpha-adjusted confidence {alpha.adjusted_confidence:.2f} < min_confidence {alpha_min_conf:.2f}"
            ]
            risk_check = RiskCheck(
                approved=False,
                recommended_size=0.0,
                recommended_lots=0.0,
                risk_score=1.0,
                violations=violations,
            )
            exec_receipt = ExecutionReceipt(executed=False, reason="; ".join(violations), risk_check=risk_check)
            self.db.log_forensics(
                symbol=norm,
                stage="alpha_filters",
                decision="REJECTED",
                reasons=violations,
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
            # Scale position size down while supporting agents are on probation (0.5x until graduation)
            probation_mult = self._probation_multiplier(bundle)
            probation_mult = float(probation_mult)
            if risk_check.approved and probation_mult < 1.0:
                risk_check.recommended_size = round(risk_check.recommended_size * probation_mult, 2)
                risk_check.recommended_lots = round(risk_check.recommended_lots * probation_mult, 4)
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
                self._position_supporters[pos.position_id] = [
                    av.agent_name
                    for av in bundle.council_signal.agent_votes
                    if av.direction == bundle.council_signal.direction
                ]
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
                "metadata": {
                    "source": source,
                    "executed": exec_receipt.executed,
                    "alpha_confidence": round(alpha.adjusted_confidence, 4),
                    "probation_multiplier": probation_mult,
                },
            }
        )

        return CycleOutcome(
            symbol=norm,
            bundle=bundle,
            risk_check=risk_check,
            execution=exec_receipt,
            data_source=source,
        )

    def _fetch_mtf_frames(
        self, symbol: str, timeframe: str, synthetic: bool, now_utc: datetime
    ) -> dict[str, pd.DataFrame]:
        """Build higher-timeframe confirmation frames required by the gate's MTF rules.

        Live mode fetches each confirmation timeframe from the collector (failures are logged and
        left missing so the gate fails closed). Synthetic offline mode derives deterministic bars
        with the same generator used for the primary frame.
        """
        from signal_integrity_gate import MTF_RULES

        confirm_tfs = list(MTF_RULES.get(timeframe, {}).get("confirm_tfs", []))
        frames: dict[str, pd.DataFrame] = {}
        for tf in confirm_tfs:
            if synthetic:
                frames[tf] = DataCollector.generate_synthetic_ohlcv(
                    symbol, timeframe=tf, bars=120, end_time_utc=now_utc
                )
                continue
            try:
                frames[tf] = self.collector.collect_ohlcv(symbol, timeframe=tf, count=120).data
            except Exception as exc:
                logger.warning("MTF confirmation feed failed for %s %s: %s", symbol, tf, exc)
        return frames

    def _sentiment_score(self, symbol: str, now_utc: datetime, ttl_minutes: float = 15.0) -> float:
        """Cached live news sentiment score; 0.0 when disabled or when RSS/news feeds fail."""
        if not self.news_sentiment_enabled:
            return 0.0
        cached = self._sentiment_cache.get(symbol)
        if cached is not None and 0.0 <= (now_utc - cached[0]).total_seconds() < ttl_minutes * 60.0:
            return cached[1]
        try:
            score = float(self.news_analyzer.analyze_symbol(symbol).score)
        except Exception as exc:
            logger.warning("News sentiment fetch failed for %s (using 0.0): %s", symbol, exc)
            score = 0.0
        self._sentiment_cache[symbol] = (now_utc, score)
        return score

    def _handle_closed_trades(self, closed: list[Any], now_utc: datetime) -> None:
        """Persist settled paper trades and feed the outcome back into breakers and agent stats."""
        committee_by_agent = {a.name: getattr(a, "committee", "") for a in self.signal_gen.council.agents}
        for rec in closed:
            self.db.save_paper_trade(
                {
                    "trade_id": rec.trade_id,
                    "symbol": rec.symbol,
                    "direction": rec.direction,
                    "units": rec.units,
                    "lots": rec.lots,
                    "entry_price": rec.entry_price,
                    "exit_price": rec.exit_price,
                    "opened_at_utc": rec.opened_at_utc.isoformat(),
                    "closed_at_utc": rec.closed_at_utc.isoformat(),
                    "gross_pnl": rec.gross_pnl,
                    "commission": rec.commission,
                    "slippage_cost": rec.slippage_cost,
                    "net_pnl": rec.net_pnl,
                    "pips": rec.pips,
                    "exit_reason": rec.exit_reason,
                    "status": "CLOSED",
                }
            )
            self.db.log_forensics(
                symbol=rec.symbol,
                stage="paper_execution",
                decision="CLOSED",
                reasons=[f"{rec.exit_reason} pnl={rec.net_pnl:.2f} pips={rec.pips:.2f}"],
                details={"trade_id": rec.trade_id, "won": rec.won},
                timestamp=now_utc.isoformat(),
            )
            self.risk_manager.breakers.record_trade_outcome(rec.won, now_utc=now_utc)
            supporters = self._position_supporters.pop(rec.trade_id, [])
            for agent_name in supporters:
                self.signal_gen.council.record_agent_win_loss(agent_name, rec.won)
                self.probation.record_trade(agent_name, rec.won)
                try:
                    self.db.record_agent_pnl(
                        agent_name=agent_name,
                        trade_id=rec.trade_id,
                        symbol=rec.symbol,
                        direction=rec.direction,
                        net_pnl=float(rec.net_pnl),
                        won=bool(rec.won),
                        closed_at_utc=rec.closed_at_utc.isoformat(),
                    )
                except Exception as exc:
                    logger.warning("Agent P&L attribution failed for %s (%s): %s", agent_name, rec.trade_id, exc)
                perf = self.signal_gen.council.performance.get(agent_name)
                if perf is not None:
                    self.db.upsert_agent_performance(
                        {
                            "agent_name": perf.agent_name,
                            "total_signals": perf.total_signals,
                            "passed_gate": perf.passed_gate,
                            "rejected_gate": perf.rejected_gate,
                            "wins": perf.wins,
                            "losses": perf.losses,
                            "disabled": perf.disabled,
                            "disabled_at_utc": (
                                perf.disabled_at_utc.isoformat() if perf.disabled_at_utc else None
                            ),
                            "disabled_reason": perf.disabled_reason,
                        }
                    )
            for committee in {committee_by_agent.get(n, "") for n in supporters} - {""}:
                self.signal_gen.council.dynamic_weights.record_outcome(committee, rec.won)

        # Evaluate rolling paper-trade decay and surface a retraining alert in forensics
        outcomes = [t.won for t in self.paper_engine.closed_trades[-50:]]
        status = self.retraining_monitor.evaluate_decay(outcomes, now_utc=now_utc)
        self.last_retraining_status = status
        if status.retrain_required and not self._retrain_alerted:
            self._retrain_alerted = True
            self.db.log_forensics(
                symbol=closed[-1].symbol if closed else "MULTI",
                stage="adaptive_retraining",
                decision="RETRAIN_REQUIRED",
                reasons=status.reasons,
                details={
                    "rolling_win_rate": round(status.rolling_win_rate, 4),
                    "samples": len(outcomes),
                },
                timestamp=now_utc.isoformat(),
            )
        elif not status.retrain_required:
            self._retrain_alerted = False

    def _probation_multiplier(self, bundle: GeneratedSignalBundle) -> float:
        """Minimum probation weight across agents supporting the council direction."""
        signal = bundle.council_signal
        supporters = [
            av.agent_name
            for av in signal.agent_votes
            if av.direction == signal.direction and av.direction in {"BUY", "SELL"}
        ]
        if not supporters:
            return 1.0
        return float(min(self.probation.weight_multiplier(name) for name in supporters))

    def _enforce_agent_policy(self, now_utc: datetime) -> None:
        """Apply AdaptiveRetrainingMonitor gate-pass and returns-based auto-disable thresholds."""
        council = self.signal_gen.council
        for perf in council.performance.values():
            if perf.disabled:
                continue
            reason = ""
            if self.retraining_monitor.should_disable_agent(perf.total_signals, perf.passed_gate):
                reason = (
                    f"Gate pass rate {perf.gate_pass_rate:.2%} < "
                    f"{self.retraining_monitor.min_wr_threshold:.2%} over {perf.total_signals} signals"
                )
            else:
                try:
                    pnl_rows = self.db.get_agent_pnl(agent_name=perf.agent_name, limit=self.retraining_monitor.pnl_lookback_trades * 2)
                except Exception as exc:
                    logger.warning("Agent P&L lookup failed for %s: %s", perf.agent_name, exc)
                    pnl_rows = []
                pnl_series = [float(r.get("net_pnl", 0.0)) for r in reversed(pnl_rows)]
                if self.retraining_monitor.should_disable_agent_on_pnl(pnl_series):
                    lookback_net = sum(pnl_series[-self.retraining_monitor.pnl_lookback_trades :])
                    reason = (
                        f"Attributed net P&L {lookback_net:+.2f} over last "
                        f"{self.retraining_monitor.pnl_lookback_trades} settled trades < 0"
                    )
            if not reason:
                continue
            if council.disable_agent(perf.agent_name, reason, now_utc=now_utc):
                self.db.upsert_agent_performance(
                    {
                        "agent_name": perf.agent_name,
                        "total_signals": perf.total_signals,
                        "passed_gate": perf.passed_gate,
                        "rejected_gate": perf.rejected_gate,
                        "wins": perf.wins,
                        "losses": perf.losses,
                        "disabled": True,
                        "disabled_at_utc": perf.disabled_at_utc.isoformat() if perf.disabled_at_utc else None,
                        "disabled_reason": perf.disabled_reason,
                    }
                )
