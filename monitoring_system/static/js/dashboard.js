(function () {
  "use strict";

  const tabs = document.querySelectorAll(".tab");
  const views = document.querySelectorAll(".view");

  tabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      tabs.forEach((t) => t.classList.remove("active"));
      views.forEach((v) => v.classList.remove("active"));
      tab.classList.add("active");
      const target = document.getElementById("view-" + tab.dataset.view);
      if (target) target.classList.add("active");
    });
  });

  async function fetchJson(url, opts) {
    const res = await fetch(url, opts);
    return res.json();
  }

  async function refreshAll() {
    try {
      const [overview, signals, forensics, trades, agents, reports, pairReport, settings] = await Promise.all([
        fetchJson("/api/overview"),
        fetchJson("/api/signals?limit=25"),
        fetchJson("/api/forensics?limit=50"),
        fetchJson("/api/trades"),
        fetchJson("/api/agents"),
        fetchJson("/api/backtest/results"),
        fetchJson("/api/reports/pairs"),
        fetchJson("/api/settings"),
      ]);

      document.getElementById("kpi-equity").textContent = "$" + Number(overview.account.equity).toLocaleString(undefined, { minimumFractionDigits: 2 });
      document.getElementById("kpi-pnl").textContent = "$" + Number(overview.account.realized_pnl).toFixed(2);
      document.getElementById("kpi-macro").textContent = `${overview.macro.dxy_level} / ${overview.macro.vix_level} / ${overview.macro.treasury_10y_yield}%`;
      document.getElementById("kpi-session").textContent = `${overview.session.primary.toUpperCase()} (${overview.session.is_open ? "OPEN" : "CLOSED"})`;
      document.getElementById("session-banner").textContent =
        `Session: ${overview.session.primary} | Overlap: ${overview.session.overlap} | Fri Close: ${overview.session.minutes_to_friday_close}m`;

      const sigBody = document.getElementById("signals-body");
      sigBody.innerHTML = (signals.signals || []).map((s) => `
        <tr>
          <td>${String(s.timestamp).slice(0, 19)}</td>
          <td>${s.symbol}</td>
          <td>${s.direction}</td>
          <td>${Number(s.confidence).toFixed(2)}</td>
          <td>${s.regime}</td>
          <td class="${s.gate_passed ? "pass" : "reject"}">${s.gate_passed ? "PASS" : "REJECT"}</td>
          <td>${(s.gate_reasons || []).join("; ") || "OK"}</td>
        </tr>`).join("");

      const foreBody = document.getElementById("forensics-body");
      foreBody.innerHTML = (forensics.events || []).map((e) => `
        <tr>
          <td>${String(e.timestamp).slice(0, 19)}</td>
          <td>${e.symbol}</td>
          <td>${e.stage}</td>
          <td class="${e.decision === "ACCEPTED" ? "pass" : "reject"}">${e.decision}</td>
          <td>${(e.reasons || []).join("; ")}</td>
        </tr>`).join("");

      const trBody = document.getElementById("trades-body");
      const allTrades = (trades.open_positions || []).map((p) => ({
        id: p.position_id, symbol: p.symbol, direction: p.direction, lots: p.lots,
        entry: p.entry_price, pnl: p.unrealized_pnl, status: "OPEN"
      })).concat((trades.closed_trades || []).map((c) => ({
        id: c.trade_id, symbol: c.symbol, direction: c.direction, lots: c.lots,
        entry: c.entry_price, pnl: c.net_pnl, status: c.exit_reason
      })));
      trBody.innerHTML = allTrades.map((t) => `
        <tr>
          <td>${t.id}</td><td>${t.symbol}</td><td>${t.direction}</td><td>${t.lots}</td>
          <td>${Number(t.entry).toFixed(5)}</td><td>$${Number(t.pnl).toFixed(2)}</td><td>${t.status}</td>
        </tr>`).join("");

      const agBody = document.getElementById("agents-body");
      agBody.innerHTML = (agents.agents || []).map((a) => `
        <tr>
          <td>${a.name}${a.stub ? " (STUB)" : ""}</td><td>${a.committee}</td>
          <td>${a.total_signals}</td><td>${a.passed_gate}</td>
          <td>${(a.gate_pass_rate * 100).toFixed(1)}%</td>
          <td class="${a.disabled ? "reject" : "pass"}">${a.disabled ? "DISABLED" : (a.in_probation ? "PROBATION 0.5x" : "ACTIVE")}</td>
        </tr>`).join("");

      document.getElementById("reports-box").textContent = JSON.stringify(
        { backtests: reports.results || [], pair_report: pairReport },
        null,
        2
      );
      document.getElementById("settings-box").textContent = JSON.stringify(settings, null, 2);
    } catch (err) {
      console.error("Dashboard refresh error:", err);
    }
  }

  document.getElementById("btn-run-cycle").addEventListener("click", async () => {
    const sym = document.getElementById("symbol-select").value;
    const res = await fetchJson(`/api/analyze/${encodeURIComponent(sym)}`, { method: "POST" });
    document.getElementById("intelligence-summary").textContent = JSON.stringify(res, null, 2);
    await refreshAll();
  });

  document.getElementById("btn-run-backtest").addEventListener("click", async () => {
    const symbol = document.getElementById("bt-symbol").value;
    const strategy = document.getElementById("bt-strategy").value;
    const res = await fetchJson("/api/backtest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ symbol, strategy, bars: 300 }),
    });
    document.getElementById("backtest-output").textContent = JSON.stringify(res, null, 2);
    await refreshAll();
  });

  refreshAll();
  setInterval(refreshAll, 15000);
})();
