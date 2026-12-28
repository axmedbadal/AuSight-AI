"""Flask + Socket.IO REST API and local dashboard for AuSight AI (no CDN dependencies)."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request
from flask_cors import CORS
from flask_socketio import SocketIO

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ausight_ai.core.config import load_config, normalize_symbol  # noqa: E402
from backtester import BacktestConfig, Backtester, MACDStrategy, RSIStrategy, SMAStrategy  # noqa: E402
from data_collector import DataCollector  # noqa: E402
from db_layer import DatabaseManager  # noqa: E402
from macro_sentiment import MacroSentimentCollector  # noqa: E402
from monitoring_system.execution_engine import PaperTradingEngine  # noqa: E402
from pair_report_generator import PairReportGenerator  # noqa: E402
from session_clock import SessionClock  # noqa: E402
from trading_orchestrator import TradingOrchestrator  # noqa: E402


def create_app(config: dict[str, Any] | None = None) -> tuple[Flask, SocketIO]:
    """Create configured Flask + SocketIO application."""
    app_cfg = config or load_config()
    template_dir = Path(__file__).resolve().parent / "templates"
    static_dir = Path(__file__).resolve().parent / "static"

    app = Flask(
        __name__,
        template_folder=str(template_dir),
        static_folder=str(static_dir),
    )
    app.config["SECRET_KEY"] = os.getenv("AUSIGHT_SECRET_KEY") or secrets.token_hex(32)
    CORS(app)
    socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

    db = DatabaseManager(app_cfg)
    if db.backend == "timescaledb":
        try:
            asyncio.run(db.init_timescaledb())
            logging.getLogger(__name__).info("TimescaleDB hypertables ready")
        except Exception as exc:
            db.fallback_to_sqlite(f"init failed: {exc}")
    paper_engine = PaperTradingEngine(app_cfg)
    clock = SessionClock(app_cfg)
    macro = MacroSentimentCollector(app_cfg)
    orchestrator = TradingOrchestrator(app_cfg, db=db, paper_engine=paper_engine)

    app.extensions["ausight"] = {
        "config": app_cfg,
        "db": db,
        "paper_engine": paper_engine,
        "health": orchestrator.collector.health,
        "clock": clock,
        "macro": macro,
        "orchestrator": orchestrator,
        "last_backtests": [],
        "backtest_results": {},
        "pair_reports": PairReportGenerator(),
    }

    @app.get("/")
    def landing() -> str:
        return render_template("index.html", universe=app_cfg.get("fx_universe", []))

    @app.get("/dashboard")
    def dashboard() -> str:
        return render_template(
            "dashboard.html",
            universe=app_cfg.get("fx_universe", []),
            timeframes=app_cfg.get("timeframes", ["5m", "15m", "1h", "4h", "1d"]),
            default_timeframe=app_cfg.get("default_timeframe", "15m"),
        )

    @app.get("/api/health")
    def api_health() -> Any:
        status = clock.get_status(datetime.now(timezone.utc))
        return jsonify(
            {
                "status": "ok",
                "mode": "paper_only",
                "backend": db.backend,
                "session": status.primary_session.value,
                "market_open": status.is_market_open,
                "london_ny_overlap": status.is_london_ny_overlap,
                "feeds": orchestrator.collector.health.summary(),
            }
        )

    @app.get("/api/overview")
    def api_overview() -> Any:
        snap = paper_engine.snapshot()
        sess = clock.get_status(datetime.now(timezone.utc))
        mac = macro.get_snapshot(offline_fallback=True)
        return jsonify(
            {
                "account": asdict(snap),
                "session": {
                    "primary": sess.primary_session.value,
                    "is_open": sess.is_market_open,
                    "overlap": sess.is_london_ny_overlap,
                    "friday_blackout": sess.is_friday_close_blackout,
                    "minutes_to_friday_close": round(sess.minutes_to_friday_close, 1),
                    "liquidity_score": sess.liquidity_score,
                },
                "macro": {
                    "dxy_level": round(mac.dxy_level, 2),
                    "treasury_10y_yield": round(mac.treasury_10y_yield, 2),
                    "vix_level": round(mac.vix_level, 2),
                    "gold_silver_ratio": round(mac.gold_silver_ratio, 2),
                    "fed_funds_rate": mac.fed_funds_rate,
                },
                "universe": app_cfg.get("fx_universe", []),
                "account_currency": snap.account_currency,
                "retraining": (
                    {
                        "retrain_required": orchestrator.last_retraining_status.retrain_required,
                        "reasons": orchestrator.last_retraining_status.reasons,
                        "rolling_win_rate": round(orchestrator.last_retraining_status.rolling_win_rate, 4),
                    }
                    if orchestrator.last_retraining_status is not None
                    else None
                ),
            }
        )

    @app.get("/api/candles/<symbol>")
    def api_candles(symbol: str) -> Any:
        norm = normalize_symbol(symbol)
        tf = str(request.args.get("timeframe", app_cfg.get("default_timeframe", "15m")))
        try:
            limit = int(request.args.get("limit", 120))
        except (TypeError, ValueError):
            limit = 120
        limit = max(1, min(limit, 500))
        candles = db.get_candles(norm, tf, limit=limit)
        return jsonify(
            {
                "symbol": norm,
                "timeframe": tf,
                "count": len(candles),
                "candles": candles,
            }
        )

    @app.get("/api/signals")
    def api_signals() -> Any:
        limit = max(1, min(int(request.args.get("limit", 50)), 500))
        return jsonify({"signals": db.get_recent_signals(limit=limit)})

    @app.get("/api/forensics")
    def api_forensics() -> Any:
        limit = max(1, min(int(request.args.get("limit", 100)), 1000))
        return jsonify({"events": db.get_forensics(limit=limit)})

    @app.get("/api/trades")
    def api_trades() -> Any:
        open_pos = [asdict(p) for p in paper_engine.open_positions.values()]
        closed = [asdict(t) for t in paper_engine.closed_trades[-50:]]
        persisted = db.get_paper_trades(limit=50)
        return jsonify({"open_positions": open_pos, "closed_trades": closed, "persisted": persisted})

    @app.get("/api/agents")
    def api_agents() -> Any:
        agents = []
        for a in orchestrator.signal_gen.council.agents:
            perf = orchestrator.signal_gen.council.performance[a.name]
            probation = orchestrator.probation.status(a.name)
            agents.append(
                {
                    "name": a.name,
                    "committee": a.committee,
                    "stub": False,
                    "total_signals": perf.total_signals,
                    "passed_gate": perf.passed_gate,
                    "rejected_gate": perf.rejected_gate,
                    "gate_pass_rate": round(perf.gate_pass_rate, 4),
                    "disabled": perf.disabled,
                    "disabled_reason": perf.disabled_reason,
                    "in_probation": probation["in_probation"],
                    "weight_multiplier": probation["weight_multiplier"],
                }
            )
        return jsonify({"agents": agents})

    @app.post("/api/analyze/<symbol>")
    def api_analyze(symbol: str) -> Any:
        norm = normalize_symbol(symbol)
        tf = request.args.get("timeframe", app_cfg.get("default_timeframe", "15m"))
        outcome = orchestrator.run_symbol_cycle(norm, timeframe=tf, allow_synthetic_fallback=True)
        payload = {
            "symbol": outcome.symbol,
            "direction": outcome.bundle.council_signal.direction,
            "confidence": round(outcome.bundle.council_signal.confidence, 4),
            "agreement_pct": round(outcome.bundle.council_signal.agreement_pct, 4),
            "regime": outcome.bundle.regime.value,
            "meta_probability": round(outcome.bundle.meta_probability, 4),
            "gate_passed": outcome.bundle.gate_result.passed,
            "gate_reasons": outcome.bundle.gate_result.reasons,
            "risk_approved": outcome.risk_check.approved,
            "risk_violations": outcome.risk_check.violations,
            "recommended_lots": outcome.risk_check.recommended_lots,
            "executed": outcome.execution.executed,
            "data_source": outcome.data_source,
        }
        socketio.emit("signal_update", payload)
        return jsonify(payload)

    @app.post("/api/backtest")
    def api_backtest() -> Any:
        body = request.get_json(silent=True) or {}
        sym = normalize_symbol(str(body.get("symbol", "XAU_USD")))
        strat_name = str(body.get("strategy", "sma")).lower()
        bars = max(50, min(int(body.get("bars", 250)), 5000))
        df = DataCollector.generate_synthetic_ohlcv(sym, timeframe="15m", bars=bars)
        bt = Backtester(app_cfg, BacktestConfig(initial_capital=float(app_cfg.get("initial_capital", 100000.0))))
        strat = (
            RSIStrategy()
            if strat_name == "rsi"
            else (MACDStrategy() if strat_name == "macd" else SMAStrategy())
        )
        res = bt.run(df, strat, symbol=sym)
        record = {
            "symbol": res.symbol,
            "strategy": res.strategy_name,
            "trade_count": len(res.trades),
            "metrics": asdict(res.metrics),
        }
        app.extensions["ausight"]["last_backtests"].insert(0, record)
        app.extensions["ausight"]["backtest_results"][sym] = res
        return jsonify(record)

    @app.get("/api/backtest/results")
    def api_backtest_results() -> Any:
        return jsonify({"results": app.extensions["ausight"]["last_backtests"][:20]})

    @app.get("/api/reports/pairs")
    def api_pair_report() -> Any:
        """Per-instrument summary and cross-pair correlation/backtest report."""
        universe = list(app_cfg.get("fx_universe", []))
        frames = {
            sym: DataCollector.generate_synthetic_ohlcv(sym, timeframe="15m", bars=120, seed=200 + i)
            for i, sym in enumerate(universe)
        }
        report = app.extensions["ausight"]["pair_reports"].generate(
            frames, app.extensions["ausight"]["backtest_results"]
        )
        return jsonify(report)

    @app.get("/api/settings")
    def api_settings() -> Any:
        safe_cfg = {
            "fx_universe": app_cfg.get("fx_universe"),
            "timeframes": app_cfg.get("timeframes"),
            "default_timeframe": app_cfg.get("default_timeframe"),
            "data_source_priority": app_cfg.get("data_source_priority"),
            "pip_definitions": app_cfg.get("pip_definitions"),
            "risk_management": app_cfg.get("risk_management"),
            "circuit_breakers": app_cfg.get("circuit_breakers"),
            "pair_strategy_boosts": app_cfg.get("pair_strategy_boosts"),
            "account_currency": app_cfg.get("account_currency", "USD"),
            "paper_trading_only": True,
        }
        return jsonify(safe_cfg)

    return app, socketio


if __name__ == "__main__":
    flask_app, sio = create_app()
    sio.run(flask_app, host="0.0.0.0", port=5000, debug=False, allow_unsafe_werkzeug=True)
