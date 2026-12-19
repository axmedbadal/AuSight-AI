# Risk Management Guide

`risk_manager.py` and `circuit_breakers.py` enforce fail-closed, pip-aware, leverage-bounded risk rules across all 5 FX & Gold instruments.

---

## 1. Position Sizing Methods (`PositionSizer`)

- **Fractional Kelly:** `f = ((b * p - q) / b) * kelly_fraction`, capped at `0.25` (`kelly_fraction = 0.5`).
- **Fixed Fractional:** `units = (equity * risk_pct) / (entry_price * stop_distance_pct)`.
- **Volatility-Adjusted:** `daily_vol = annualized_vol / sqrt(252)`.
- **Risk Parity:** SLSQP equal risk-contribution allocation across instruments (`PortfolioOptimizer`).

Position sizes are computed in **units** (or troy ounces for `XAU_USD`) and converted to **lots** via `PipDefinition.units_to_lots(units)`.

---

## 2. Pip Values & Stop-Loss Defaults

| Symbol | Pip Size | Lot Size | USD / Pip / Lot | Default SL | Default TP |
|---|---:|---:|---:|---:|---:|
| `XAU_USD` | `0.1` | `100 oz` | `$10.00` | `200 pips` (`$20.00/oz`) | `400 pips` (`$40.00/oz`) |
| `EUR_USD` | `0.0001` | `100,000` | `$10.00` | `30 pips` | `60 pips` |
| `GBP_USD` | `0.0001` | `100,000` | `$10.00` | `40 pips` | `80 pips` |
| `USD_JPY` | `0.01` | `100,000` | `$9.09` | `30 pips` | `60 pips` |
| `AUD_USD` | `0.0001` | `100,000` | `$10.00` | `30 pips` | `60 pips` |

---

## 3. Risk Limits (`RiskLimits`)

- `max_position_size`: `5%` per instrument
- `max_total_exposure`: `80%`
- `max_correlated_exposure`: `30%` (e.g., `XAU_USD` + `USD_JPY` + `AUD_USD` cluster)
- `max_daily_loss`: `2%` (`circuit_breakers.daily_loss_halt_pct`)
- `max_weekly_loss`: `5%`
- `max_drawdown`: `15%`
- `var_confidence` / `expected_shortfall_confidence`: `95%`
- `leverage_cap`: `30:1`

Every `RiskCheck` computes `leverage_used` and `margin_required` and approves **only** if `len(violations) == 0`, `risk_score < 0.7`, and `leverage_used <= leverage_cap`.

---

## 4. Circuit Breakers (7)

| Breaker | Trigger | Resume Condition |
|---|---|---|
| Daily loss | Daily PnL <= `-2%` | Next UTC trading day |
| Consecutive losses | `5` losses in a row | After `4 hours` |
| Trailing win rate | Below threshold over `>= 20` trades | After `48 hours` |
| ATR spike | `>= 2.0 sigma` volatility spike | After `2 hours` |
| News event blackout | High-impact NFP/CPI/FOMC/ECB/BoE/BoJ | `30 min` after release |
| Weekend gap risk | Friday `20:30 UTC` onward / weekend | Sunday `17:00 ET` (`22:00 UTC`) reopen |
| Session open volatility | First `5 min` of London or NY open | `5 min` after open |

Approaching Friday close (`>= 17:00 UTC` on Friday), `MarketRiskCalculator` applies a `50%` weekend gap VaR surcharge and emits a `weekend_gap_warning`.
