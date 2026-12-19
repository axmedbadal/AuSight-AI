"""Smoke tests for CLI modes and Flask + Socket.IO dashboard API (zero CDN check)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from monitoring_system.monitoring_api import create_app


@pytest.mark.smoke
def test_cli_help_and_modes() -> None:
    proc = subprocess.run([sys.executable, "main.py", "--help"], capture_output=True, text=True, check=False)
    assert proc.returncode == 0
    for mode in ("collect", "analyze", "monitor", "trade", "backtest", "train"):
        assert mode in proc.stdout


@pytest.mark.smoke
def test_cli_analyze_and_trade_dry_run() -> None:
    p1 = subprocess.run(
        [sys.executable, "main.py", "analyze", "--symbol", "XAU_USD"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p1.returncode == 0
    assert "[ANALYZE]" in p1.stdout

    p2 = subprocess.run(
        [sys.executable, "main.py", "trade", "--test", "--dry-run", "--symbol", "EUR_USD"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p2.returncode == 0
    assert "[PAPER-TRADE]" in p2.stdout


@pytest.mark.smoke
def test_dashboard_flask_routes_and_no_cdn(app_config: dict) -> None:
    app, _ = create_app(app_config)
    client = app.test_client()

    r_home = client.get("/")
    assert r_home.status_code == 200
    assert b"AuSight AI" in r_home.data

    r_dash = client.get("/dashboard")
    assert r_dash.status_code == 200
    html = r_dash.data.decode("utf-8")
    assert "https://cdn" not in html.lower()
    assert "unpkg.com" not in html.lower()
    assert "jsdelivr" not in html.lower()
    for view in ("live", "trading", "forensics", "backtest", "intelligence", "agents", "validation", "reports", "settings"):
        assert f'id="view-{view}"' in html

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/overview").status_code == 200
    assert client.get("/api/signals").status_code == 200
    assert client.get("/api/forensics").status_code == 200
    assert client.get("/api/trades").status_code == 200
    agents_resp = client.get("/api/agents")
    assert agents_resp.status_code == 200
    assert len(agents_resp.get_json()["agents"]) == 15

    r_analyze = client.post("/api/analyze/XAU_USD")
    assert r_analyze.status_code == 200
    assert r_analyze.get_json()["symbol"] == "XAU_USD"

    r_bt = client.post("/api/backtest", json={"symbol": "EUR_USD", "strategy": "sma", "bars": 120})
    assert r_bt.status_code == 200
    assert len(r_bt.get_json()["metrics"]) == 16
