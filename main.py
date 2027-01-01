"""AuSight AI CLI Entry Point.

Modes:
    collect   Fetch historical candles for the configured FX/Gold universe
    analyze   Single-symbol analysis and signal generation
    monitor   Real-time signal + paper-trade loop (default mode)
    trade     Paper-trade simulation (--test --dry-run)
    backtest  Strategy backtests over historical/synthetic data
    train     Train ML models (lstm, gru, bilstm, attention) lazily

NOTE: Heavy ML libraries (torch/ml_trainer) are imported lazily inside ``train``
      to keep CLI startup fast.
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Any

from ausight_ai.core.config import get_pip_definition, load_config, normalize_symbol
from backtester import AISignalStrategy, BacktestConfig, Backtester, MACDStrategy, RSIStrategy, SMAStrategy
from data_collector import DataCollector
from logging_config import configure_logging
from price_streamer import StreamingPriceCache, create_price_poller
from report_writer import ReportWriter
from trading_orchestrator import TradingOrchestrator


def cmd_collect(args: argparse.Namespace, config: dict[str, Any]) -> int:
    collector = DataCollector(config)
    symbols = [normalize_symbol(args.symbol)] if args.symbol else list(config.get("fx_universe", []))
    tf = args.timeframe or config.get("default_timeframe", "15m")
    for sym in symbols:
        try:
            res = collector.collect_ohlcv(sym, timeframe=tf, count=args.bars)
            print(f"[COLLECT] {res.symbol} ({res.timeframe}) -> {len(res.data)} bars via {res.source}")
        except Exception as exc:
            print(f"[COLLECT] {sym} failed live fetch ({exc}); generating offline sample")
            df = DataCollector.generate_synthetic_ohlcv(sym, timeframe=tf, bars=args.bars)
            print(f"[COLLECT] {sym} ({tf}) -> {len(df)} synthetic bars")
    return 0


def cmd_analyze(args: argparse.Namespace, config: dict[str, Any]) -> int:
    orch = TradingOrchestrator(config)
    sym = normalize_symbol(args.symbol or "XAU_USD")
    tf = args.timeframe or config.get("default_timeframe", "15m")
    outcome = orch.run_symbol_cycle(sym, timeframe=tf, allow_synthetic_fallback=True, bars=args.bars)
    sig = outcome.bundle.council_signal
    print(
        f"[ANALYZE] {sig.symbol} ({tf}) | source={outcome.data_source} | "
        f"regime={outcome.bundle.regime.value} | dir={sig.direction} conf={sig.confidence:.2f} | "
        f"gate_passed={outcome.bundle.gate_result.passed} | reasons={outcome.bundle.gate_result.reasons}"
    )
    return 0


def _start_stream(config: dict[str, Any], orch: TradingOrchestrator) -> tuple[Any, Any]:
    """Start the free price poller (Frankfurter + Yahoo fallback); returns ``(cache, poller_or_None)``."""
    cache = StreamingPriceCache()
    poller = create_price_poller(config, orch, cache=cache)
    if poller is None:
        return cache, None
    try:
        poller.start()
        print("[STREAM] Free price poller active (Frankfurter.app + Yahoo fallback)")
        return cache, poller
    except Exception as exc:
        print(f"[STREAM] price poller unavailable ({exc}); continuing without live ticks")
        return cache, None


def cmd_monitor(args: argparse.Namespace, config: dict[str, Any]) -> int:
    cache = StreamingPriceCache()
    orch = TradingOrchestrator(config, price_cache=cache)
    cache, poller = _start_stream(config, orch)
    try:
        symbols = [normalize_symbol(args.symbol)] if args.symbol else list(config.get("fx_universe", ["XAU_USD"]))
        tf = args.timeframe or config.get("default_timeframe", "15m")
        cycles = args.cycles if args.cycles is not None else 1
        interval = int(config.get("monitoring_interval", 30))

        for cycle in range(1, cycles + 1):
            print(f"--- AuSight AI Monitor Cycle {cycle}/{cycles} (paper-only) ---")
            for sym in symbols:
                outcome = orch.run_symbol_cycle(sym, timeframe=tf, allow_synthetic_fallback=True, bars=args.bars)
                sig = outcome.bundle.council_signal
                print(
                    f"  {sym}: dir={sig.direction} conf={sig.confidence:.2f} "
                    f"gate={'PASS' if outcome.bundle.gate_result.passed else 'REJECT'} "
                    f"exec={'OPEN' if outcome.execution.executed else 'NONE'}"
                )
            if cycle < cycles:
                time.sleep(min(interval, args.sleep_cap))
        return 0
    finally:
        if poller is not None:
            poller.stop()


def cmd_trade(args: argparse.Namespace, config: dict[str, Any]) -> int:
    if not args.dry_run and not args.test:
        print("Refusing live trade mode: AuSight AI is paper-trading only. Pass --test --dry-run.")
        return 1
    cache = StreamingPriceCache()
    orch = TradingOrchestrator(config, price_cache=cache)
    cache, poller = _start_stream(config, orch)
    try:
        sym = normalize_symbol(args.symbol or "EUR_USD")
        outcome = orch.run_symbol_cycle(sym, timeframe=args.timeframe or "15m", allow_synthetic_fallback=True, bars=args.bars)
        snap = orch.paper_engine.snapshot()
        print(
            f"[PAPER-TRADE] {sym}: executed={outcome.execution.executed} "
            f"reason={outcome.execution.reason} | equity=${snap.equity:,.2f}"
        )
        return 0
    finally:
        if poller is not None:
            poller.stop()


def cmd_backtest(args: argparse.Namespace, config: dict[str, Any]) -> int:
    symbols = [normalize_symbol(args.symbol)] if args.symbol else list(config.get("fx_universe", []))
    tf = args.timeframe or config.get("default_timeframe", "15m")
    strategy_name = (args.strategy or "sma").lower()
    bt = Backtester(config, BacktestConfig(initial_capital=float(config.get("initial_capital", 100000.0))))
    results = []
    for sym in symbols:
        df = DataCollector.generate_synthetic_ohlcv(sym, timeframe=tf, bars=max(args.bars, 250))
        if strategy_name == "rsi":
            strat = RSIStrategy()
        elif strategy_name == "macd":
            strat = MACDStrategy()
        elif strategy_name == "ai":
            strat = AISignalStrategy(symbol=sym)
        else:
            strat = SMAStrategy()
        res = bt.run(df, strat, symbol=sym)
        results.append(res)
        m = res.metrics
        print(
            f"[BACKTEST] {sym} ({strat.name}): trades={len(res.trades)} "
            f"ret={m.total_return:.2%} wr={m.win_rate:.1%} pf={m.profit_factor:.2f} "
            f"sharpe={m.sharpe:.2f} dd={m.max_drawdown:.2%}"
        )
    json_path, md_path = ReportWriter(config.get("output_dir", "output")).write_backtest_report(results)
    print(f"Reports written: {json_path} & {md_path}")
    return 0


def cmd_train(args: argparse.Namespace, config: dict[str, Any]) -> int:
    # Lazy ML imports so CLI startup stays fast (Section 22)
    from feature_engineer import FeatureEngineer

    sym = normalize_symbol(args.symbol or "XAU_USD")
    tf = args.timeframe or config.get("default_timeframe", "15m")
    source_name = str(getattr(args, "source", "synthetic") or "synthetic").lower()
    provenance: dict[str, Any] = {
        "source": "synthetic",
        "generator": "DataCollector.generate_synthetic_ohlcv",
        "symbol": sym,
        "timeframe": tf,
        "requested_bars": int(max(args.bars, 320)),
    }
    if source_name == "yahoo":
        yahoo_cfg = dict(config)
        yahoo_cfg["data_source_priority"] = ["yahoo"]
        res = DataCollector(yahoo_cfg).collect_ohlcv(sym, timeframe=tf, count=max(args.bars, 320))
        df = res.data
        provenance = {
            "source": res.source,
            "feed": "Yahoo Finance public chart endpoint (keyless)",
            "symbol": sym,
            "timeframe": tf,
            "bars": int(len(df)),
            "start_utc": df["timestamp"].iloc[0].isoformat(),
            "end_utc": df["timestamp"].iloc[-1].isoformat(),
        }
    else:
        df = DataCollector.generate_synthetic_ohlcv(sym, timeframe=tf, bars=max(args.bars, 320))
    fe = FeatureEngineer(config)
    feat_df = fe.build_features(df, symbol=sym)

    if args.model_type == "meta":
        from meta_labeler import MetaLabeler

        pip_def = get_pip_definition(sym, config)
        rm = config.get("risk_management", {})
        sl_pips = float(rm.get("stop_loss_pips", {}).get(sym, 30.0))
        tp_pips = float(rm.get("take_profit_pips", {}).get(sym, 60.0))
        last_close = float(feat_df["close"].iloc[-1])
        max_hold = int(config.get("win_definition", {}).get("max_holding_candles", 24))
        # Causal trend proxy (fast/slow EMA spread) so both long and short outcomes are labeled
        directions = (
            feat_df["ema_cross_5_20"].map(lambda v: "SELL" if float(v) < 0.0 else "BUY")
            if "ema_cross_5_20" in feat_df.columns
            else None
        )
        labels = MetaLabeler.compute_triple_barrier_labels(
            feat_df,
            tp_pct=(tp_pips * pip_def.pip_size) / last_close if last_close > 0 else 0.004,
            sl_pct=(sl_pips * pip_def.pip_size) / last_close if last_close > 0 else 0.002,
            max_holding_candles=max_hold,
            directions=directions,
        )
        ml = MetaLabeler(config)
        report = ml.train(feat_df, labels)
        saved = ml.save() if ml.model is not None else None
        if saved is not None:
            meta_path = saved.with_name("meta_labeler_meta.json")
            import json as _json

            meta_path.write_text(
                _json.dumps(
                    {
                        "symbol": sym,
                        "timeframe": tf,
                        "provenance": provenance,
                        "walk_forward": {
                            "rounds_completed": report.rounds_completed,
                            "mean_win_rate": report.mean_win_rate,
                            "std_win_rate": report.std_win_rate,
                            "min_win_rate": report.min_win_rate,
                            "flagged_unstable": report.flagged_unstable,
                            "reasons": report.reasons,
                        },
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        print(
            f"[TRAIN] {sym} meta-labeler rounds={report.rounds_completed} "
            f"mean_wr={report.mean_win_rate:.3f} unstable={report.flagged_unstable} "
            f"saved={saved}"
        )
        return 0

    from ml_trainer import MLTrainer, ModelConfig

    m_cfg = ModelConfig(
        model_type=args.model_type,
        seq_len=min(int(config.get("sequence_length", 60)), 30),
        epochs=args.epochs,
        patience=5,
        hidden_size=64,
        num_layers=1,
    )
    trainer = MLTrainer(m_cfg)
    metrics = trainer.train(
        feat_df,
        save_dir=config.get("models_dir", "models"),
        symbol=sym,
        provenance=provenance,
    )
    print(
        f"[TRAIN] {sym} model={args.model_type} epochs={metrics['epochs_run']} "
        f"best_val_loss={metrics['best_val_loss']:.6f}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ausight-ai", description="AuSight AI — Forex & Gold Research Platform")
    parser.add_argument("--config", default="config.json", help="Path to config.json")
    # Defaults so a bare ``python main.py`` (implicit monitor mode) has a complete namespace.
    parser.set_defaults(symbol="", timeframe="", bars=250, cycles=1, sleep_cap=5, strategy="sma")
    sub = parser.add_subparsers(dest="mode")

    for mode_name in ("collect", "analyze", "monitor", "trade", "backtest", "train"):
        p = sub.add_parser(mode_name)
        p.add_argument("--symbol", default="", help="Instrument e.g. XAU_USD, EUR_USD")
        p.add_argument("--timeframe", default="", help="Timeframe: 5m, 15m, 1h, 4h, 1d")
        p.add_argument("--bars", type=int, default=250, help="Number of candles")
        if mode_name == "monitor":
            p.add_argument("--cycles", type=int, default=1, help="Monitor iterations (default 1)")
            p.add_argument("--sleep-cap", type=int, default=5, help="Max sleep between cycles in seconds")
        if mode_name == "trade":
            p.add_argument("--test", action="store_true", help="Run in test mode")
            p.add_argument("--dry-run", action="store_true", help="Paper simulation dry run")
        if mode_name == "backtest":
            p.add_argument("--strategy", default="sma", choices=["sma", "rsi", "macd", "ai"])
        if mode_name == "train":
            p.add_argument(
                "--model-type",
                default="lstm",
                choices=["lstm", "gru", "bilstm", "attention", "meta"],
                help="Neural architecture or 'meta' for the XGBoost meta-labeler",
            )
            p.add_argument("--epochs", type=int, default=8)
            p.add_argument(
                "--source",
                choices=["synthetic", "yahoo"],
                default="synthetic",
                help="Training data source (synthetic offline or live keyless Yahoo Finance history)",
            )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_config(args.config)
    configure_logging(level=config.get("log_level", "INFO"), logs_dir=config.get("logs_dir", "logs"))

    mode = args.mode or "monitor"
    if mode == "collect":
        return cmd_collect(args, config)
    if mode == "analyze":
        return cmd_analyze(args, config)
    if mode == "trade":
        return cmd_trade(args, config)
    if mode == "backtest":
        return cmd_backtest(args, config)
    if mode == "train":
        return cmd_train(args, config)
    # Default mode: monitor (parser.set_defaults provides symbol/timeframe/bars/cycles/sleep_cap)
    return cmd_monitor(args, config)


if __name__ == "__main__":
    sys.exit(main())
