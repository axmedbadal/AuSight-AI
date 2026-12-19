"""Pipeline benchmark measuring cycle latency across all 5 FX/Gold instruments."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ausight_ai.core.config import load_config  # noqa: E402
from data_collector import DataCollector  # noqa: E402
from trading_orchestrator import TradingOrchestrator  # noqa: E402


def main() -> int:
    cfg = load_config()
    with tempfile.TemporaryDirectory() as tmp:
        cfg["database"]["backend"] = "sqlite"
        cfg["database"]["db_path"] = str(Path(tmp) / "bench.db")
        orch = TradingOrchestrator(cfg)
        for sym in cfg.get("fx_universe", ["XAU_USD", "EUR_USD"]):
            df = DataCollector.generate_synthetic_ohlcv(sym, timeframe="15m", bars=250)
            orch.run_symbol_cycle(sym, timeframe="15m", df_override=df)
        print("Pipeline benchmark (ms):", orch.profiler.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
