# Dashboard REST & Socket.IO API Reference

Base URL (local development): `http://localhost:5000`

All UI static assets are served locally from `monitoring_system/static/` with zero external CDN requests.

---

## HTML Routes

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Landing page with universe overview & paper-only badge |
| `GET` | `/dashboard` | 9-view research dashboard (`Live`, `Trading`, `Forensics`, `Backtest`, `Intelligence`, `Agents`, `Validation`, `Reports`, `Settings`) |

---

## REST Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | Service status, active DB backend, FX session status, feed health summary |
| `GET` | `/api/overview` | Paper account snapshot (including `account_currency`), active session window, macro indicators (DXY/US10Y/VIX), universe, and last retraining-decay status |
| `GET` | `/api/signals?limit=50` | Recent persisted signal decisions with gate & risk flags |
| `GET` | `/api/forensics?limit=100` | Auditable accept/reject timeline across gate, alpha filters, risk, and execution |
| `GET` | `/api/trades` | Open paper positions, closed paper trades, and persisted DB trade records |
| `GET` | `/api/agents` | All 15 agents across 4 committees with signal counts, pass rates, `stub: false`, disabled state, and probation/weight-multiplier fields |
| `POST` | `/api/analyze/<symbol>?timeframe=15m` | Run one end-to-end research & paper-trading cycle for `<symbol>` and emit `signal_update` |
| `POST` | `/api/backtest` | Run a strategy backtest (`{"symbol": "XAU_USD", "strategy": "sma", "bars": 300}`) |
| `GET` | `/api/backtest/results` | Recent backtest summaries |
| `GET` | `/api/reports/pairs` | Per-instrument summary plus cross-pair correlation/backtest report from `PairReportGenerator` |
| `GET` | `/api/settings` | Sanitized `config.json` view (API keys omitted; includes `account_currency` and `paper_trading_only: true`) |

---

## Socket.IO Events

| Event | Direction | Payload |
|---|---|---|
| `signal_update` | Server -> Client | Latest cycle summary (`symbol`, `direction`, `confidence`, `regime`, `gate_passed`, `risk_approved`, `executed`) |
