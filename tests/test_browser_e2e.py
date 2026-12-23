"""Playwright browser end-to-end tests for the local dashboard.

The module skips cleanly when Playwright or its Chromium browser is not installed.
No CDN requests are allowed; the dashboard must be fully self-hosted.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any

import pytest
from werkzeug.serving import make_server

from macro_sentiment import MacroSentimentCollector
from monitoring_system.monitoring_api import create_app


@pytest.fixture
def live_dashboard(app_config: dict[str, Any]) -> Iterator[str]:
    app, _ = create_app(app_config)
    # Seed macro caches so browser flows never block on Yahoo Finance network calls.
    exts = app.extensions["ausight"]
    exts["macro"]._cache = MacroSentimentCollector.default_snapshot()
    exts["orchestrator"].features.macro._cache = MacroSentimentCollector.default_snapshot()
    server = make_server("127.0.0.1", 0, app, threaded=True)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)


@pytest.mark.browser
def test_dashboard_browser_end_to_end(live_dashboard: str) -> None:
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright not installed")
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"Chromium browser unavailable: {exc}")

        try:
            page = browser.new_page()
            page_errors: list[str] = []
            requested_urls: list[str] = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on("request", lambda req: requested_urls.append(req.url))

            resp = page.goto(f"{live_dashboard}/dashboard", wait_until="load")
            assert resp is not None and resp.ok
            assert "AuSight AI" in page.title() or "AuSight AI" in page.content()

            # Dashboard JS must populate the council table from the local API.
            page.wait_for_function(
                "document.querySelectorAll('#agents-body tr').length === 15", timeout=20000
            )
            page.wait_for_function(
                "document.getElementById('reports-box').textContent.includes('pair_report')",
                timeout=20000,
            )

            # All 9 views exist and tab switching works client-side.
            for view in ("live", "trading", "forensics", "backtest", "intelligence", "agents", "validation", "reports", "settings"):
                assert page.locator(f"#view-{view}").count() == 1
            page.locator("button.tab[data-view='backtest']").click()
            assert page.locator("#view-backtest.active").count() == 1

            # Run a synthetic backtest through the UI and confirm JSON renders.
            page.locator("#btn-run-backtest").click()
            page.wait_for_function(
                "document.getElementById('backtest-output').textContent.includes('\"metrics\"')",
                timeout=20000,
            )

            # Reports view shows the wired pair report endpoint.
            page.locator("button.tab[data-view='reports']").click()
            reports_text = page.locator("#reports-box").text_content() or ""
            assert "pair_report" in reports_text

            # Analyze button updates the intelligence view (synthetic fallback allowed).
            page.locator("button.tab[data-view='intelligence']").click()
            page.locator("#btn-run-cycle").click()
            page.wait_for_function(
                "document.getElementById('intelligence-summary').textContent.includes('gate_passed')",
                timeout=30000,
            )
            summary_text = page.locator("#intelligence-summary").text_content() or ""
            assert "direction" in summary_text and "confidence" in summary_text

            # Zero CDN dependencies: every request must be local.
            assert all(url.startswith(live_dashboard) for url in requested_urls), requested_urls
            for blocked in ("cdn", "unpkg", "jsdelivr", "googleapis", "cloudflare"):
                assert blocked not in " ".join(requested_urls).lower()
            assert page_errors == []
        finally:
            browser.close()
