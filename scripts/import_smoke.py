"""Import smoke check verifying every module in AuSight AI imports cleanly."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODULES = [
    "ausight_ai",
    "ausight_ai.core.config",
    "ausight_ai.core.indicators",
    "ausight_ai.agents.seasonality_agent",
    "ausight_ai.agents.pairs_trading_agent",
    "session_clock",
    "economic_calendar",
    "feed_health",
    "data_collector",
    "sentiment_providers",
    "news_analyzer",
    "macro_sentiment",
    "feature_engineer",
    "regime_detector",
    "meta_labeler",
    "ml_trainer",
    "heterogeneous_ensemble",
    "conformal_prediction",
    "shap_explainer",
    "adaptive_retraining",
    "council_v2",
    "hierarchical_consensus_manager",
    "dynamic_committee_weights",
    "ensemble_diversity_tracker",
    "signal_integrity_gate",
    "alpha_filters",
    "signal_preprocessor",
    "signal_generator",
    "probation_manager",
    "correlation_manager",
    "portfolio_optimizer",
    "circuit_breakers",
    "risk_manager",
    "slippage_model",
    "monitoring_system.execution_engine",
    "monitoring_system.monitoring_api",
    "order_executor",
    "db_layer",
    "backtester",
    "pair_report_generator",
    "performance_profiler",
    "report_writer",
    "trading_orchestrator",
    "main",
]


def main() -> int:
    for mod in MODULES:
        importlib.import_module(mod)
    print(f"Import smoke passed: {len(MODULES)} modules imported cleanly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
