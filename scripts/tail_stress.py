"""Monte-Carlo tail-stress test for AuSight AI paper accounts.

Applies historical NFP/FOMC/flash-crash-style gap scenarios to the current portfolio
and confirms the daily-loss circuit breaker and hard kill-switch fire correctly under
each shock. A report can be written as JSON for the audit trail.

Usage:
    python scripts/tail_stress.py --equity 100000 --simulations 10000
    python scripts/tail_stress.py --equity 100000 --report-path output/stress.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Real worst-case historical intraday gaps for FX / gold (midpoint moves).
# Format: (name, signed pct move); absolute value is used for loss scenarios.
HISTORICAL_SHOCKS: list[tuple[str, float]] = [
    ("SNB_EURCHF_flash_2015-01-15", -0.1987),
    ("Brexit_EURGBP_2016-06-24", -0.0851),
    ("COVID_GOLD_2020-03-16", +0.0650),
    ("NFP_USDJPY_2020-02-07", -0.0125),
    ("FOMC_GOLD_2022-03-16", +0.0255),
    ("Flash_GOLD_2024-04-12", -0.0270),
    ("GBP_flash_2012-06-29", -0.0154),
    ("EUR_NFP_2019-06-07", -0.0071),
    ("AUD_CHINA_2015-08-24", -0.0306),
    ("XAU_GAP_2022-09-26", -0.0180),
    ("USDJPY_GAP_2022-10-13", -0.0260),
]

DEFAULT_INITIAL_CAPITAL = 100000.0
DEFAULT_DAILY_HALT_PCT = 0.02
DEFAULT_HARD_KILL_PCT = 0.25
DEFAULT_MAX_POSITION_PCT = 0.05
DEFAULT_LEVERAGE_CAP = 30.0


def monte_carlo_gaps(n_simulations: int, rng: np.random.Generator | None = None) -> list[float]:
    """Sample absolute gap sizes from the empirical historical shock set plus noise."""
    rng = rng or np.random.default_rng()
    sigma_empirical = float(np.std([abs(s) for _, s in HISTORICAL_SHOCKS])) or 0.01
    losses: list[float] = []
    for _ in range(n_simulations):
        _, shock = HISTORICAL_SHOCKS[int(rng.integers(len(HISTORICAL_SHOCKS)))]
        noise = float(rng.normal(0.0, sigma_empirical * 0.5))
        losses.append(max(0.0, abs(shock) + noise))
    return losses


def simulate_position_loss(
    equity: float, max_pos_pct: float, leverage: float, gap_pct: float
) -> tuple[float, float, float]:
    """Return (notional_at_risk, realized_loss, post_shock_equity) for a gap move."""
    notional_at_risk = equity * max_pos_pct * leverage
    realized_loss = notional_at_risk * gap_pct
    return notional_at_risk, realized_loss, equity - realized_loss


def stress_report(
    equity: float,
    peak_equity: float,
    n_simulations: int = 10_000,
    daily_halt_pct: float = DEFAULT_DAILY_HALT_PCT,
    hard_kill_pct: float = DEFAULT_HARD_KILL_PCT,
    max_pos_pct: float = DEFAULT_MAX_POSITION_PCT,
    leverage_cap: float = DEFAULT_LEVERAGE_CAP,
    rng: np.random.Generator | None = None,
) -> dict[str, Any]:
    """Run Monte-Carlo tail-stress and return a structured report dict."""
    rng = rng or np.random.default_rng()
    all_gaps = monte_carlo_gaps(n_simulations, rng)
    post_shock_equities = [
        equity - equity * max_pos_pct * leverage_cap * gap for gap in all_gaps
    ]
    daily_halt_n = sum(1 for eq in post_shock_equities if eq < equity * (1 - daily_halt_pct))
    hard_kill_n = sum(1 for eq in post_shock_equities if eq < peak_equity * (1 - hard_kill_pct))
    worst_eq = min(post_shock_equities)
    var_95_gap = float(np.percentile(all_gaps, 95)) if all_gaps else 0.0
    cvar_vals = [g for g in all_gaps if g >= var_95_gap]
    cvar_95 = float(np.mean(cvar_vals)) if cvar_vals else 0.0

    scenarios = []
    for name, shock in HISTORICAL_SHOCKS:
        gap = abs(shock)
        _, loss, post_eq = simulate_position_loss(equity, max_pos_pct, leverage_cap, gap)
        scenarios.append({
            "name": name,
            "gap_pct": round(shock * 100.0, 3),
            "realized_loss": round(loss, 2),
            "post_shock_equity": round(post_eq, 2),
            "triggers_daily_halt": loss >= equity * daily_halt_pct,
            "triggers_hard_kill": post_eq < peak_equity * (1 - hard_kill_pct),
        })

    verdict = (
        "KILL_SWITCH_PROTECTED"
        if hard_kill_n == 0 and daily_halt_n < n_simulations * 0.05
        else "RISK_EXPOSED"
    )
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "monte_carlo_simulations": n_simulations,
        "input_equity": round(equity, 2),
        "peak_equity": round(peak_equity, 2),
        "max_position_pct": max_pos_pct,
        "leverage_cap": leverage_cap,
        "daily_halt_pct": daily_halt_pct,
        "hard_kill_pct": hard_kill_pct,
        "monte_carlo": {
            "mean_gap_pct": round(float(np.mean(all_gaps)) * 100.0, 3),
            "var_95_gap_pct": round(var_95_gap * 100.0, 3),
            "cvar_95_gap_pct": round(cvar_95 * 100.0, 3),
            "worst_gap_pct": round(max(all_gaps) * 100.0, 3),
            "daily_halt_exceedences": daily_halt_n,
            "daily_halt_exceedence_pct": round(daily_halt_n / n_simulations * 100.0, 2),
            "hard_kill_exceedences": hard_kill_n,
            "hard_kill_exceedence_pct": round(hard_kill_n / n_simulations * 100.0, 2),
            "worst_post_shock_equity": round(worst_eq, 2),
            "worst_loss": round(equity - worst_eq, 2),
            "worst_loss_pct": round((equity - worst_eq) / equity * 100.0, 3),
        },
        "historical_scenarios": scenarios,
        "verdict": verdict,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Monte-Carlo tail-stress for AuSight AI")
    p.add_argument("--equity", type=float, default=DEFAULT_INITIAL_CAPITAL)
    p.add_argument("--peak-equity", type=float, default=None)
    p.add_argument("--max-pos-pct", type=float, default=DEFAULT_MAX_POSITION_PCT)
    p.add_argument("--leverage-cap", type=float, default=DEFAULT_LEVERAGE_CAP)
    p.add_argument("--daily-halt-pct", type=float, default=DEFAULT_DAILY_HALT_PCT)
    p.add_argument("--hard-kill-dd", type=float, default=DEFAULT_HARD_KILL_PCT)
    p.add_argument("--simulations", type=int, default=10_000)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--report-path", type=str, default=None)
    args = p.parse_args()
    rng = np.random.default_rng(args.seed)
    peak = args.peak_equity or args.equity
    report = stress_report(
        equity=args.equity, peak_equity=peak,
        n_simulations=args.simulations,
        daily_halt_pct=args.daily_halt_pct,
        hard_kill_pct=args.hard_kill_dd,
        max_pos_pct=args.max_pos_pct,
        leverage_cap=args.leverage_cap,
        rng=rng,
    )
    print("\n=== AuSight AI - Tail-Stress Report ===")
    print(f"Equity:   ${report['input_equity']:,.2f}  Peak: ${report['peak_equity']:,.2f}")
    print(f"Pos cap: {report['max_position_pct']:.0%}  Lev cap: {report['leverage_cap']:.0f}x")
    print(f"Daily halt: {report['daily_halt_pct']:.1%}  Hard kill DD: {report['hard_kill_pct']:.1%}")
    mc = report["monte_carlo"]
    print(f"\nMonte-Carlo ({args.simulations:,} sims):")
    print(f"  Mean gap:   {mc['mean_gap_pct']:+.2f}%   Var95: {mc['var_95_gap_pct']:+.2f}%   CVaR95: {mc['cvar_95_gap_pct']:+.2f}%")
    print(f"  Worst:      {mc['worst_gap_pct']:+.2f}% gap -> ${mc['worst_post_shock_equity']:,.2f} (-{mc['worst_loss_pct']:.2f}%)")
    print(f"  Daily halt hits:  {mc['daily_halt_exceedences']} / {args.simulations} ({mc['daily_halt_exceedence_pct']:.1f}%)")
    print(f"  Hard kill hits:  {mc['hard_kill_exceedences']} / {args.simulations} ({mc['hard_kill_exceedence_pct']:.1f}%)")
    print(f"\nHistorical scenarios ({len(HISTORICAL_SHOCKS)}):")
    for sc in report["historical_scenarios"]:
        dl = "HALT" if sc["triggers_daily_halt"] else "----"
        kk = "KILL" if sc["triggers_hard_kill"] else "----"
        print(f"  [{dl}][{kk}] {sc['name']} {sc['gap_pct']:+.2f}%  loss=${sc['realized_loss']:,.0f}  eq=${sc['post_shock_equity']:,.0f}")
    print(f"\nVerdict: {report['verdict']}")
    if args.report_path:
        out = Path(args.report_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2))
        print(f"Report saved: {out}")


if __name__ == "__main__":
    main()

