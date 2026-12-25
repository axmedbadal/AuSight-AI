# AuSight AI — Independent Code Audit

Date: 2026-12-20 · Scope: full repository (core pipeline, council, gate, risk, execution, DB, API, CLI, ML stack, ops files).
Baseline: `pytest -q` → **646 passed, 0 failed** (6m09s); `ruff check .` → clean; `mypy` on the 13-file Makefile/project set → 4 errors (see Low #1).

Findings marked **[verified]** were reproduced by executing the code.

## Resolution status — 2026-12-20 (all actionable items fixed)

| ID | Status | Fix |
|---|---|---|
| H1 | fixed | cooldown expiry resets `_consecutive_losses` (`circuit_breakers.py`) |
| H2 | fixed (smoke meta model shipped, still fail-closed when absent/uncalibrated) | dominance-free consensus confidence; MTF frames auto-fetched; `lead_agent` derived; `MetaLabeler.save()`/auto-load + `main.py train --model-type meta`; synthetic smoke `models/meta_labeler.json` shipped for path verification (see `models/README.md`) but is not production-calibrated |
| H3 | fixed | `_handle_closed_trades` persists closed trades, forensics, breaker outcomes, agent stats |
| H4 | fixed | freshness = candle interval + 60s grace |
| H5 | fixed | daily/weekly baselines re-anchor on UTC period roll |
| M1 | fixed | `record_trade_outcome`, `record_agent_win_loss`, `dynamic_weights.record_outcome`, `upsert_agent_performance` wired on trade close |
| M2 | fixed (opt-in) | `news_sentiment_enabled` flag + 15-min cache in orchestrator |
| M3 | fixed | `lead_agent` derived in `SignalGenerator` and recorded in gate metadata |
| M4 | fixed | alpha-adjusted confidence enforced against `min_confidence`, stored in signal metadata |
| M5 | fixed | correlated exposure computed in margin terms for existing + new positions |
| M6 | fixed | `PipDefinition.pip_value_usd_per_lot_at(price)` used by paper engine and backtester |
| M7 | fixed | `mark_to_market` accepts bar `highs`/`lows`; SL/TP exit at stop/limit level |
| M8 | partially | `limit`/`bars` clamped; auth left to the operator (localhost tool, documented below) |
| M9 | fixed | compose passes env vars with defaults (no `.env` required); TimescaleDB init at app startup |
| Low 1-10 | partially | Fixed: 2 (RSS/FF timeouts), 3 (regime refit), 4 (`spread_pips` wired into council context; `PairsTradingAgent` still uses its self fallback when the caller does not pass `peer_frames`), 6 (dead health monitor removed), 7 (`compute_triple_barrier_labels` supports short barriers via `directions`; meta CLI training labels both sides using a causal EMA proxy), 10 (empty provider frames are rejected and fail over). Kept/documented: 1 (mypy scope; `types-requests` is in `requirements-dev.txt`), 5 (dead config keys kept for compatibility), 8 (wired in the 2026-12-23 follow-up: `AdaptiveRetrainingMonitor`, `ProbationManager`, `PairReportGenerator`), 9 (resolved by removing key-based fallback providers in the zero-key cleanup) |

Regression coverage: `tests/test_audit_fixes.py` (6 tests) and `tests/test_audit_wiring.py` (11 tests).

### Follow-up completion — 2026-12-23

The remaining items tracked after the audit pass were completed (details and residual caveats in `REMAINING_ISSUES.md`):

| Item | Status | Follow-up |
|---|---|---|
| `REMAINING_ISSUES.md` #2 (README vs live path) | fixed | `README.md` and `AuSight-AI-build-prompt.md` Sections 21/23 synced: 15-agent `CouncilOrchestrator` is the actual live path; no 6-expert inline council exists. |
| `REMAINING_ISSUES.md` #3 (TimescaleDB helpers) | fixed (mock-tested locally) | Added async repository methods and sync routing with SQLite fallback (`tests/test_timescale_repo.py`); live TimescaleDB verified via CI service. |
| `REMAINING_ISSUES.md` #4 (streaming) | fixed (live credentials unverified) | `price_streamer.py` OANDA v20 practice pricing stream wired optionally into `TradingOrchestrator` and `main.py monitor`/`trade`; OHLCV candles remain REST-polled. |
| `REMAINING_ISSUES.md` #5 (ML uncertainty/weights) | fixed with caveats | `MLTrainer.predict_with_uncertainty()` added; synthetic smoke `models/` artifacts + model card shipped. Weights are not production-calibrated (`meta_labeler` walk-forward flagged `unstable=True`). |
| `REMAINING_ISSUES.md` #6/#7 (DRL/GA stubs) | fixed with caveats | `DRLAgent` = deterministic tabular Q-learning; `AdaptiveGAAgent` = deterministic GA over indicator-signal weights; both wired and `stub: false`. Out-of-sample edge unvalidated. |
| `REMAINING_ISSUES.md` #8 (feed hardening) | fixed | Forex Factory `<weeklyevents><event>` ElementTree fallback with schema-drift tolerance, dedupe, atomic replacement, and payload guards; RSS provider hardened. |
| `REMAINING_ISSUES.md` #9 (multi-currency) | fixed (static FX table) | `CurrencyConverter` + `account_currency`/`fx_rates_usd_per_unit`; engine/risk/backtester converted; dashboard/API expose account currency. |
| `REMAINING_ISSUES.md` #10 (browser E2E) | fixed | `tests/test_browser_e2e.py` Playwright suite (marker `browser`) passes locally; skips when Playwright/Chromium unavailable. |
| Audit Low #8 (unwired modules) | fixed | `AdaptiveRetrainingMonitor`, `ProbationManager`, and `PairReportGenerator` wired into orchestrator/API/dashboard. |
| Live OANDA practice connectivity | **open** | No real credentials in the audit environment; cannot verify live practice candles/stream until operator supplies credentials. |

### Follow-up completion — 2026-12-25 (remaining gap-closure pass)

Details and residual caveats are tracked in `REMAINING_ISSUES.md`, `models/README.md`, and `AGENT_VALIDATION.md`.

| Item | Status | Follow-up |
|---|---|---|
| Sentiment providers | fixed | Replaced dead DailyFX RSS and the non-headline Forex Factory XML sentiment entry with live-verified keyless `fxstreet_rss`, `investing_rss`, and `marketwatch_rss` (`sentiment_providers.py` / `config.json`). |
| Forex Factory XML calendar | fixed | Parser now combines sibling `<date>` + `<time>` tags (date-only fallback for `All Day`/`Tentative` rows); one shared calendar is refreshed by `TradingOrchestrator` when `economic_events.refresh_from_feed` is true and shared across features, gate, and risk/breakers, with fail-closed builtin fallback on feed errors/rate limits. |
| Multi-currency FX rates | fixed with cache overlay | `scripts/refresh_fx_rates.py` writes an atomic timestamped keyless Yahoo Finance cache (`data/fx_rates.json`, gitignored); `get_currency_converter()` applies it only while fresh/valid and fails closed to static `fx_rates_usd_per_unit` defaults. |
| Shipped model weights | fixed with caveats | Regenerated `models/meta_labeler.json` and `models/xau_usd_lstm.pt` (+ metadata) on 1,200 real Yahoo Finance `XAU_USD` 1h bars via `scripts/retrain_models.py`; no longer synthetic smoke weights, but the meta walk-forward is flagged `unstable=True` (mean accuracy `0.547`, std `0.214`) and no predictive edge is demonstrated. |
| DRL/GA validation | fixed (no robust edge) | Added causal walk-forward validation (`scripts/validate_agents.py`, `AGENT_VALIDATION.md`) with turnover costs and SMA/buy-hold/flat-cash baselines; results are sample-dependent and both agents underperformed on ~4-year daily gold. Sharpe now annualizes by decision periods (`bars_per_year / stride`). |
| TimescaleDB persistence | fixed / live-verified where available | `init_timescaledb()` degrades to plain PostgreSQL tables when the extension is unavailable; asyncpg `timestamptz` params are coerced to aware UTC `datetime`. `scripts/verify_timescaledb.py` passed a live plain-PostgreSQL roundtrip locally and CI enforces the real TimescaleDB extension with `--require-timescale`. |
| OANDA practice connectivity | **open (verifier ready)** | Added read-only `scripts/verify_oanda_practice.py` (practice candles across `fx_universe` + first pricing-stream `PRICE` tick, fails closed without credentials); a live run still requires operator `OANDA_API_KEY`/`OANDA_ACCOUNT_ID`. |
| Browser E2E in CI | fixed | CI installs Playwright Chromium and runs `tests/test_browser_e2e.py` as a dedicated step. |
| Test/CI hygiene | fixed | Added `tests/test_gap_solutions.py` and expanded `tests/test_timescale_repo.py`; CI now runs non-smoke/browser/smoke steps plus the live TimescaleDB verifier. |

---

## High Priority

### H1. Consecutive-loss circuit breaker can never release **[verified]**
`circuit_breakers.py:80`
```python
if self._consecutive_losses >= self.consecutive_losses_halt or (consec_until and ts < consec_until):
```
`_consecutive_losses` only resets in `record_trade_outcome(won=True)` — impossible while halted (no trades). Repro: 5 losses at `t0`, then `evaluate(t0 + 9h)` (cooldown is 4h) → `active_breakers=['consecutive_losses']` forever. Also `record_trade_outcome` is never called by the live pipeline (see M1), so in production this breaker is dead code until wired.
Fix: gate on the cooldown timestamp only, or reset `_consecutive_losses = 0` when `ts >= consec_until`.

### H2. The default pipeline can never open a paper trade — gate is permanently fail-closed **[verified]**
Three independent always-fail conditions in the SignalIntegrityGate path:
1. **Meta-labeler** — `MetaLabeler.predict_success_probability()` returns `0.5` when no model is loaded (`meta_labeler.py:245`), no model is shipped, and the gate requires `>= 0.75` (`signal_integrity_gate.py:236-241`). The `meta_labeler` check fails on every live cycle.
2. **MTF alignment** — `TradingOrchestrator.run_symbol_cycle()` / `main.py` never pass `mtf_frames`; `signal_generator` only builds `mtf_directions` from `mtf_frames` → `mtf_dirs={}` → for `15m` the rule needs 2 of `{1h,4h}` → always 0/2.
3. **Confidence calibration** — `HierarchicalConsensusManager.aggregate()` normalizes each committee score by `sum(boost of ALL agents)` including NEUTRALs (`hierarchical_consensus_manager.py:66`), so a directional council signal lands around 0.25–0.30 confidence, while the gate demands 0.65 (TREND) to 0.85 (VOLATILE) (`signal_integrity_gate.py:46-52`).
Repro (`XAU_USD`, 15m, synthetic fallback): `direction=SELL conf=0.268`; gate failed `['volume','mtf_alignment','regime_consistency','confidence_calibration','meta_labeler']`. The 646 green tests pass `mtf_frames`/`meta_probability`/high confidence explicitly, so they do not catch this.

### H3. Closed paper trades are never persisted
`trading_orchestrator.py:110`
```python
self.paper_engine.mark_to_market({norm: last_price}, now_utc=now_utc)
```
The returned `list[PaperTradeRecord]` is discarded. `db.save_paper_trade()` is only called when a position opens (`trading_orchestrator.py:195`). Result: every `paper_trades` row stays `status='OPEN'` with `exit_price IS NULL`, `net_pnl=0` forever; `/api/trades` `persisted` section is wrong after the first close.
Fix: iterate the returned records and upsert them (`status='CLOSED'`, exit fields).

### H4. Freshness check rejects real live candles **[verified]**
`signal_integrity_gate.py:215-225` requires `now - last_bar_ts <= 60s`. `DataCollector._fetch_oanda` drops incomplete candles (`data_collector.py:165`), so on the default `15m` timeframe the newest complete bar is 0–15 min old. Repro: last bar 8 minutes old → `checks_failed` contains `freshness`.
Fix: compare against the bar interval (e.g. `max_stale = 1.5 × tf_minutes`) rather than 60s.

### H5. Daily/weekly loss breakers never reset and measure since-inception PnL
`risk_manager.py:175-201`: `daily_start_equity` and `weekly_start_equity` are set once in `__init__` and never updated (no setter exists, no caller). `daily_pnl_pct` is therefore total return since launch, fed straight into `CircuitBreakerManager.evaluate(daily_pnl_pct=...)`. A 3% drawdown at any point in history trips `daily_loss` and it never clears.


---

## Medium Priority

### M1. Learning loops are disconnected
- `DynamicCommitteeWeights.record_outcome()` — never called in production → `get_weights()` always returns base weights (Technical 1.0 / ML 0.9 / Execution 0.8 / Sentiment 0.6).
- `CircuitBreakerManager.record_trade_outcome()` — never called → consecutive-loss breaker (H1) has no inputs.
- `CouncilOrchestrator.record_gate_outcome(..., won=...)` — orchestrator never passes `won` (`trading_orchestrator.py:130`) → `AgentPerformance.wins/losses` always 0; auto-disable is really "gate-reject-rate" disable.
- `DatabaseManager.upsert_agent_performance()` / `save_macro_cache()` — never called; `agent_performance` and `macro_cache` tables stay empty.

### M2. News/sentiment path is dead
`TradingOrchestrator.__init__` constructs `NewsAnalyzer` (`trading_orchestrator.py:70`) and never calls it; `ctx["sentiment_score"]` is hard-coded `0.0` (`trading_orchestrator.py:115-116`). `SentimentAgent` (1 of 15 agents) is therefore permanently NEUTRAL.

### M3. Gate regime-permission + Scalper-session rules never fire
`signal_integrity_gate.py:179-189` reads `ctx["lead_agent"]`; nothing outside `tests/` ever sets it. The whole `REGIME_PERMISSIONS` map and the "ScalperAgent only in London/NY overlap" rule are unreachable in production.

### M4. Alpha-filter confidence adjustment is computed and thrown away
`alpha_filters.py:30-50` returns `adjusted_confidence`; `trading_orchestrator.py:136` reads only `.accepted` / `.adjustments`. Overlap +5%, low-liquidity −8% and herding −10% have zero downstream effect (not in sizing, not in `save_signal`).

### M5. Correlated exposure mixes notional with margin
`risk_manager.py:351-353` adds `raw_notional / self.limits.leverage_cap` to `projected_map`, while `open_positions_notional` values from `PaperTradingEngine.get_open_notional_map()` are full notionals. The new trade's contribution to `cluster_exposure_pct` is understated by `leverage_cap` (30×). Verified: XAU 25k existing + 50k new computed as 26.7% instead of the true 75% (which should reject).

### M6. USD_JPY `pip_value_usd_per_lot = 9.09` is stale
`config.json:33`, `ausight_ai/core/config.py:17`. 9.09 ≈ 1000/110; at USDJPY ≈ 152 the true value is ≈ $6.58. Paper PnL, position sizing and backtester results for `USD_JPY` are overstated ~38%.

### M7. Paper engine SL/TP only sees the single mid price passed in
`execution_engine.py:211-259`: `mark_to_market` compares `px` (mid) against SL/TP, never the bar's high/low → wick-triggered stops are missed. Positions on symbols not present in the current cycle are not marked at all. Combined with H3, auto-closed trades vanish from the DB.

### M8. `monitoring_api` has an unauthenticated state-changing endpoint + wildcard CORS
`POST /api/analyze/<symbol>` runs the full pipeline and writes to SQLite with no auth (`monitoring_api.py:152`); `CORS(app)` allows all origins; `__main__` binds `0.0.0.0:5000` with `allow_unsafe_werkzeug=True`. Also `limit`/`bars` are unbounded ints. Fine for a localhost tool — risky if the port is exposed.

### M9. `docker-compose.yml` cannot start as shipped
`env_file: - .env` but only `.env.example` exists → `docker compose up` fails until the user copies it. Compose also sets `DB_BACKEND=timescaledb` / `DATABASE_URL` while the app only calls `init_timescaledb()` from `migrate_to_timescaledb.py` (already noted in `REMAINING_ISSUES.md` #3) → container writes silently go to SQLite.

---

## Low Priority

1. `mypy` (broader file set): `sentiment_providers.py:60` "`datetime` gets multiple values for keyword argument `tzinfo`" is a false positive — `struct_time[:6]` verified working at runtime; `execution_engine.py:220` optional-narrowing nit; missing `types-requests` stubs in `data_collector.py`/`sentiment_providers.py`. Makefile `typecheck` excludes those files.
2. `EconomicCalendar.refresh_from_forex_factory(url, timeout=10)` — `timeout` is never used; `feedparser.parse(url)` has no timeout. Same in `SentimentProviderManager.fetch_rss` (the `timeout` values in `config.json → sentiment_providers` are ignored for RSS). A hung host blocks the cycle.
3. `RegimeDetector` fits the HMM once and never refits (`regime_detector.py:137-140`); one instance is shared by `TradingOrchestrator` across all symbols → after the first symbol, every other instrument is classified by an HMM trained on the first symbol's data.
4. `PairsTradingAgent` always uses its single-series fallback in production (`peer_frames` never passed by the orchestrator); `MarketMakerAgent` reads `ctx["spread_pips"]` which the orchestrator never sets (`council_v2.py:234`).
5. Dead config keys: `min_confidence`, `mtf_alignment_required`, `mtf_min_agreement`, `signal_timeframe` in `config.json` are never read. `--bars` is ignored by `analyze`/`monitor`/`trade` (orchestrator hardcodes `count=250`).
6. `monitoring_api.create_app` builds `health_monitor = FeedHealthMonitor()` (line 49) that is never used; `/api/health` reads `orchestrator.collector.health` instead.
7. `MetaLabeler.compute_triple_barrier_labels` is long-only (TP above, SL below); SELL outcomes are not labeled — biases the meta model toward long success.
8. Unwired modules: `adaptive_retraining.py`, `probation_manager.py`, `pair_report_generator.py` are implemented and tested but never imported by the runtime.
9. (Resolved) Key-based fallback providers were removed in the zero-key cleanup; only OANDA practice, Yahoo Finance, and synthetic fallback remain.
10. A provider returning a 0-row DataFrame is recorded as HEALTHY in `collect_ohlcv` (`data_collector.py:319-329`). (Fixed: empty provider frames are rejected and fail over.)

---

## What is healthy
- 646 unit/integration tests pass; ruff clean.
- Fail-closed exception handling in `RiskManager.evaluate_trade` and `SignalIntegrityGate.evaluate` is correct.
- `PaperTradingEngine`, `Backtester` (fill at next open, causal slices), `MLTrainer` (split-before-scale, embargo), `HeterogeneousEnsemble` (walk-forward OOF stacking), `ConformalPredictor` (finite-sample quantile) are implemented correctly.
- SQLite WAL persistence, forensics trail on every cycle, and the paper-only invariant (no broker order endpoints anywhere) hold.

