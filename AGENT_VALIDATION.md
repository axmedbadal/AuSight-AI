# DRL / GA Out-of-Sample Validation

`DRLAgent` (deterministic tabular Q-learning) and `AdaptiveGAAgent` (deterministic genetic algorithm over indicator-signal weights) are evaluated by `scripts/validate_agents.py` with a causal walk-forward protocol against three baselines: `sma_20_50`, `buy_hold`, and `flat_cash`.

## Method

- Bars are replayed chronologically from free/keyless Yahoo Finance history (`--source yahoo`, or explicit `--source synthetic` for smoke checks).
- Rebalance every `stride=10` bars after a `warmup=120`-bar warm-up and a rolling `window=260`-bar lookback. At decision point `t`, only bars `<= t` are passed to each agent; no future data is visible.
- Positions are `+1` (BUY), `0` (NEUTRAL), or `-1` (SELL), held for the next `stride` bars. Turnover is charged `cost_bps=1.0` per unit position change.
- Metric definitions: total return compounds net period returns; Sharpe annualizes per-decision mean/std using `bars_per_year / stride` decision periods per year (for 1h, `252 * 24 / 10 = 604.8`); max drawdown is on the compounded equity curve; hit rate is the fraction of active periods with positive net return; trades count position changes.
- Reports are written as JSON to `output/agent_validation*.json` (gitignored). Commands used:

```bash
python scripts/validate_agents.py --source yahoo --symbol XAU_USD --timeframe 1h --bars 1000 --stride 10 --window 260 --warmup 120 --cost-bps 1.0 --report-path output/agent_validation.json
python scripts/validate_agents.py --source yahoo --symbol XAU_USD --timeframe 1d --bars 1000 --stride 10 --window 260 --warmup 120 --cost-bps 1.0 --report-path output/agent_validation_xau_1d.json
# same for EUR_USD, GBP_USD, USD_JPY, AUD_USD at 1h
```

## Measured results (2026-12-24/25)

### XAU_USD 1h (2026-10-22 to 2026-12-24, 1,000 bars, 87 decision points)

| Strategy | Total return | Ann. Sharpe | Max DD | Hit rate | Trades |
|---|---:|---:|---:|---:|---:|
| DRL Q-learning | +4.57% | +1.20 | -11.99% | 52.9% | 45 |
| Adaptive GA | -6.99% | -2.43 | -11.20% | 45.3% | 44 |
| SMA 20/50 | +2.05% | +0.62 | -16.25% | 47.1% | 21 |
| Buy & hold | -9.99% | -2.33 | -14.67% | 41.4% | 1 |
| Flat cash | 0.00% | 0.00 | 0.00% | 0.0% | 0 |

### XAU_USD 1d (2023-01-05 to 2026-12-24, 1,000 bars, 87 decision points)

| Strategy | Total return | Ann. Sharpe | Max DD | Hit rate | Trades |
|---|---:|---:|---:|---:|---:|
| DRL Q-learning | -35.91% | -0.51 | -53.23% | 43.0% | 45 |
| Adaptive GA | -23.75% | -0.39 | -38.04% | 45.8% | 46 |
| SMA 20/50 | +59.62% | +0.75 | -28.00% | 59.8% | 13 |
| Buy & hold | +95.18% | +1.04 | -31.37% | 56.3% | 1 |
| Flat cash | 0.00% | 0.00 | 0.00% | 0.0% | 0 |

### Other 1h pairs (2026-10-28 to 2026-12-25, 1,000 bars each, 87 decision points)

| Pair | DRL return / Sharpe | GA return / Sharpe | SMA return / Sharpe | Buy & hold return / Sharpe |
|---|---:|---:|---:|---:|
| EUR_USD | +0.98% / +1.14 | -0.17% / -0.20 | -0.33% / -0.34 | -5.00% / -5.87 |
| GBP_USD | -4.57% / -5.67 | -1.02% / -1.48 | +0.35% / +0.42 | -5.22% / -6.14 |
| USD_JPY | +1.76% / +2.57 | -1.23% / -2.56 | -0.55% / -0.77 | +2.34% / +3.38 |
| AUD_USD | +0.69% / +0.60 | +1.50% / +1.94 | +0.53% / +0.46 | -7.00% / -5.92 |

## Interpretation (honest)

- **No robust edge is demonstrated.** `DRLAgent` was positive on 4 of 5 short (~2-month) 1h windows but lost money on GBP_USD and lost heavily on the ~4-year daily XAU sample while buy-and-hold and SMA substantially outperformed. `AdaptiveGAAgent` was negative on 5 of 6 runs and only positive on AUD_USD.
- The 1h sample covers only ~87 overlapping decision periods in one market regime; results are sensitive to sample, timeframe, cost assumptions, and the absence of funding/borrow/slippage modeling beyond a flat 1 bp turnover charge.
- These agents remain single votes inside the 15-agent council; fail-closed `SignalIntegrityGate` checks and `RiskManager` limits are unchanged. Do not treat the positive short-sample numbers as evidence of a tradable edge or use them to loosen risk controls.
- Re-run `scripts/validate_agents.py` on longer histories, additional regimes, and out-of-sample periods before drawing conclusions.
