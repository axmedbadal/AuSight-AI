# Installation Guide

## 1. Prerequisites

- **Python:** 3.10 or 3.11
- **Git** and **pip**
- Optional: **Docker** and **Docker Compose** (for containerized TimescaleDB + dashboard)
- Optional (recommended for live market prices): Free **OANDA practice account** (`oanda.com`)

---

## 2. Local Python Setup

```bash
git clone https://github.com/axmedbadal/AuSight-AI.git
cd AuSight-AI
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

pip install --upgrade pip
pip install -r requirements.txt -r requirements-dev.txt
```

---

## 3. OANDA Practice Account Setup (Read-Only Market Data)

This step is optional — AuSight AI works with zero API keys (Yahoo Finance, public RSS, synthetic offline fallback). AuSight AI never places broker orders; OANDA credentials, when supplied, are used strictly to read practice candles and bid/ask spreads.

1. Register a free OANDA v20 practice account at oanda.com.
2. Generate a Personal Access Token from the OANDA Developer Portal and note your Practice Account ID (`001-001-...`).
3. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
4. Populate `.env`:
   ```env
   OANDA_API_KEY=your_practice_token
   OANDA_ACCOUNT_ID=001-001-12345678-001
   DB_BACKEND=sqlite
   ```

OANDA practice credentials are optional. AuSight AI runs with zero API keys: when credentials are omitted, `DataCollector` automatically fails over to free Yahoo Finance (`GC=F` gold futures proxy for `XAU_USD`, `EURUSD=X`, `GBPUSD=X`, `JPY=X`, `AUDUSD=X`), and offline callers fall back to deterministic synthetic bars when live feeds are unreachable. News uses public RSS feeds and requires no key.

---

## 4. Docker Compose Setup (AuSight AI + TimescaleDB)

```bash
cp .env.example .env
docker compose up -d --build
```

Services started:
- `timescaledb` on port `5432`
- `ausight-ai` dashboard on `http://localhost:5000/dashboard`

---

## 5. Verification

```bash
python -m compileall -q .
python scripts/import_smoke.py
python scripts/dependency_audit.py
make test-fast
python main.py analyze --symbol XAU_USD
```

Optional free-data and integration checks:

```bash
python scripts/refresh_fx_rates.py          # keyless Yahoo FX cache overlay (data/fx_rates.json)
python scripts/validate_agents.py --source yahoo --symbol XAU_USD   # DRL/GA causal baseline comparison
python scripts/retrain_models.py --model both --source yahoo --symbol XAU_USD --timeframe 1h --bars 1200 --epochs 8
python scripts/verify_oanda_practice.py     # requires free OANDA_API_KEY + OANDA_ACCOUNT_ID; read-only
python scripts/verify_timescaledb.py --require-timescale   # requires DB_BACKEND=timescaledb + DATABASE_URL
python -m playwright install chromium       # only needed to run tests/test_browser_e2e.py locally
```
