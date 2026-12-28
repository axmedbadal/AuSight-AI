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

  function escapeXml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&apos;");
  }

  function formatPrice(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return "--";
    if (Math.abs(num) >= 100) return num.toFixed(2);
    if (Math.abs(num) >= 10) return num.toFixed(3);
    return num.toFixed(5);
  }

  function formatChartTime(value) {
    const text = String(value ?? "");
    if (!text) return "--";
    return text.slice(5, 16).replace("T", " ");
  }

  function renderPriceChart(payload) {
    const box = document.getElementById("price-chart");
    const meta = document.getElementById("chart-meta");
    const label = document.getElementById("chart-symbol-label");
    if (!box) return;
    const symbol = (payload && payload.symbol) || "--";
    const timeframe = (payload && payload.timeframe) || "--";
    const candles = (payload && Array.isArray(payload.candles) ? payload.candles : [])
      .filter((c) => ["open", "high", "low", "close"].every((k) => Number.isFinite(Number(c[k]))));
    if (label) label.textContent = `${symbol} - ${timeframe}`;
    if (candles.length === 0) {
      if (meta) meta.textContent = `No stored candles for ${symbol} ${timeframe} yet`;
      box.innerHTML = `<div class="chart-empty">No stored candles yet for ${escapeXml(symbol)} ${escapeXml(timeframe)}. Start the soak runner or run an analysis cycle to populate the chart.</div>`;
      return;
    }

    const W = 900;
    const H = 360;
    const M = { left: 68, right: 18, top: 18, bottom: 40 };
    const plotW = W - M.left - M.right;
    const plotH = H - M.top - M.bottom;
    const lows = candles.map((c) => Number(c.low));
    const highs = candles.map((c) => Number(c.high));
    let minP = Math.min(...lows);
    let maxP = Math.max(...highs);
    if (!Number.isFinite(minP) || !Number.isFinite(maxP)) {
      box.innerHTML = '<div class="chart-empty">Candle data is malformed.</div>';
      return;
    }
    const span = maxP - minP;
    const pad = span > 0 ? span * 0.06 : Math.max(Math.abs(maxP) * 0.001, 0.0001);
    minP -= pad;
    maxP += pad;
    const range = Math.max(maxP - minP, 1e-12);
    const y = (price) => M.top + ((maxP - price) / range) * plotH;
    const n = candles.length;
    const slot = plotW / n;
    const bodyW = Math.max(1, Math.min(14, slot * 0.66));

    const parts = [];
    for (let i = 0; i < 5; i += 1) {
      const price = minP + (range * i) / 4;
      const gy = y(price);
      parts.push(`<line class="chart-grid" x1="${M.left}" y1="${gy.toFixed(2)}" x2="${(W - M.right).toFixed(2)}" y2="${gy.toFixed(2)}"/>`);
      parts.push(`<text class="chart-axis-label" x="${M.left - 8}" y="${(gy + 4).toFixed(2)}" text-anchor="end">${escapeXml(formatPrice(price))}</text>`);
    }

    const labelCount = Math.min(5, n);
    const labelIdx = new Set();
    for (let i = 0; i < labelCount; i += 1) {
      labelIdx.add(labelCount === 1 ? 0 : Math.round((i * (n - 1)) / (labelCount - 1)));
    }
    labelIdx.forEach((idx) => {
      const cx = M.left + (idx + 0.5) * slot;
      parts.push(`<text class="chart-axis-label" x="${cx.toFixed(2)}" y="${H - 16}" text-anchor="middle">${escapeXml(formatChartTime(candles[idx].timestamp))}</text>`);
    });

    candles.forEach((c, i) => {
      const o = Number(c.open);
      const h = Number(c.high);
      const l = Number(c.low);
      const cl = Number(c.close);
      const cx = M.left + (i + 0.5) * slot;
      const up = cl >= o;
      const top = Math.min(y(o), y(cl));
      const bodyH = Math.max(1, Math.abs(y(o) - y(cl)));
      const x = cx - bodyW / 2;
      const title = `${symbol} ${c.timestamp} O:${formatPrice(o)} H:${formatPrice(h)} L:${formatPrice(l)} C:${formatPrice(cl)}${c.source ? " [" + c.source + "]" : ""}`;
      parts.push(`<g><title>${escapeXml(title)}</title>` +
        `<line class="${up ? "chart-wick-up" : "chart-wick-down"}" x1="${cx.toFixed(2)}" y1="${y(h).toFixed(2)}" x2="${cx.toFixed(2)}" y2="${y(l).toFixed(2)}"/>` +
        `<rect class="${up ? "chart-body-up" : "chart-body-down"}" x="${x.toFixed(2)}" y="${top.toFixed(2)}" width="${Math.max(bodyW, 1).toFixed(2)}" height="${bodyH.toFixed(2)}" rx="0.5"/>` +
        `</g>`);
    });

    if (n >= 20) {
      const period = 20;
      let rolling = 0;
      const maPoints = [];
      for (let i = 0; i < n; i += 1) {
        rolling += Number(candles[i].close);
        if (i >= period) rolling -= Number(candles[i - period].close);
        if (i >= period - 1) {
          const mean = rolling / period;
          const cx = M.left + (i + 0.5) * slot;
          maPoints.push(`${cx.toFixed(2)},${y(mean).toFixed(2)}`);
        }
      }
      if (maPoints.length > 1) {
        parts.push(`<polyline class="chart-ma" points="${maPoints.join(" ")}"/>`);
      }
    }

    const last = candles[n - 1];
    const lastClose = Number(last.close);
    const lastY = y(lastClose);
    parts.push(`<line class="chart-last" x1="${M.left}" y1="${lastY.toFixed(2)}" x2="${(W - M.right).toFixed(2)}" y2="${lastY.toFixed(2)}"/>`);
    parts.push(`<text class="chart-last-label" x="${(W - M.right - 4).toFixed(2)}" y="${Math.max(M.top + 12, lastY - 5).toFixed(2)}" text-anchor="end">last ${escapeXml(formatPrice(lastClose))}</text>`);

    box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${escapeXml(`${symbol} ${timeframe} candlestick chart`)}">${parts.join("")}</svg>`;
    if (meta) {
      meta.textContent = `${symbol} - ${timeframe} - ${n} bars - latest ${formatPrice(lastClose)} - source ${last.source || "unknown"} - ${String(last.timestamp || "").slice(0, 16).replace("T", " ")} UTC`;
    }
  }

  function renderEquityChart(trades) {
    const box = document.getElementById("equity-chart");
    const meta = document.getElementById("equity-meta");
    if (!box) return;
    const closed = (Array.isArray(trades) ? trades : [])
      .filter((t) => String(t.status || "").toUpperCase() === "CLOSED" || t.closed_at_utc || t.exit_price !== null)
      .map((t) => ({
        ts: t.closed_at_utc || t.opened_at_utc || "",
        pnl: Number(t.net_pnl) || 0,
      }))
      .sort((a, b) => String(a.ts).localeCompare(String(b.ts)));
    if (closed.length === 0) {
      if (meta) meta.textContent = "No closed paper trades yet";
      box.innerHTML = '<div class="chart-empty">No closed paper trades yet. Cumulative realized PnL will be plotted after paper positions settle.</div>';
      return;
    }

    let cumulative = 0;
    const points = [{ ts: "", value: 0 }];
    closed.forEach((t) => {
      cumulative += t.pnl;
      points.push({ ts: t.ts, value: cumulative });
    });

    const W = 900;
    const H = 240;
    const M = { left: 68, right: 18, top: 18, bottom: 34 };
    const plotW = W - M.left - M.right;
    const plotH = H - M.top - M.bottom;
    const values = points.map((p) => p.value);
    let minV = Math.min(0, ...values);
    let maxV = Math.max(0, ...values);
    const span = maxV - minV;
    const pad = span > 0 ? span * 0.12 : Math.max(Math.abs(maxV) * 0.01, 1);
    minV -= pad;
    maxV += pad;
    const range = Math.max(maxV - minV, 1e-12);
    const y = (value) => M.top + ((maxV - value) / range) * plotH;
    const x = (i) => M.left + (points.length === 1 ? plotW / 2 : (i * plotW) / (points.length - 1));

    const parts = [];
    for (let i = 0; i < 5; i += 1) {
      const value = minV + (range * i) / 4;
      const gy = y(value);
      parts.push(`<line class="chart-grid" x1="${M.left}" y1="${gy.toFixed(2)}" x2="${(W - M.right).toFixed(2)}" y2="${gy.toFixed(2)}"/>`);
      parts.push(`<text class="chart-axis-label" x="${M.left - 8}" y="${(gy + 4).toFixed(2)}" text-anchor="end">$${value.toFixed(2)}</text>`);
    }
    const zeroY = y(0);
    parts.push(`<line class="chart-zero" x1="${M.left}" y1="${zeroY.toFixed(2)}" x2="${(W - M.right).toFixed(2)}" y2="${zeroY.toFixed(2)}"/>`);

    const linePoints = points.map((p, i) => `${x(i).toFixed(2)},${y(p.value).toFixed(2)}`).join(" ");
    parts.push(`<polyline class="chart-equity-line" points="${linePoints}"/>`);
    const lastPoint = points[points.length - 1];
    parts.push(`<circle cx="${x(points.length - 1).toFixed(2)}" cy="${y(lastPoint.value).toFixed(2)}" r="3.5" fill="#f0b90b"/>`);

    const labelIdx = new Set([0, points.length - 1]);
    if (points.length > 4) {
      labelIdx.add(Math.round((points.length - 1) / 3));
      labelIdx.add(Math.round((2 * (points.length - 1)) / 3));
    }
    labelIdx.forEach((idx) => {
      const p = points[idx];
      const text = idx === 0 ? "start" : formatChartTime(p.ts);
      parts.push(`<text class="chart-axis-label" x="${x(idx).toFixed(2)}" y="${H - 12}" text-anchor="${idx === 0 ? "start" : (idx === points.length - 1 ? "end" : "middle")}">${escapeXml(text)}</text>`);
    });

    box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Cumulative realized PnL chart">${parts.join("")}</svg>`;
    if (meta) {
      meta.textContent = `${closed.length} closed trade(s) - cumulative realized PnL $${cumulative.toFixed(2)}`;
    }
  }

  async function refreshAll() {
    try {
      const chartSymbol = document.getElementById("symbol-select").value;
      const chartTimeframe = document.getElementById("chart-timeframe").value;
      const [overview, signals, forensics, trades, agents, reports, pairReport, settings, candles] = await Promise.all([
        fetchJson("/api/overview"),
        fetchJson("/api/signals?limit=25"),
        fetchJson("/api/forensics?limit=50"),
        fetchJson("/api/trades"),
        fetchJson("/api/agents"),
        fetchJson("/api/backtest/results"),
        fetchJson("/api/reports/pairs"),
        fetchJson("/api/settings"),
        fetchJson(`/api/candles/${encodeURIComponent(chartSymbol)}?timeframe=${encodeURIComponent(chartTimeframe)}&limit=120`),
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
      renderPriceChart(candles);
      renderEquityChart(trades.persisted || []);
    } catch (err) {
      console.error("Dashboard refresh error:", err);
    }
  }

  document.getElementById("symbol-select").addEventListener("change", refreshAll);
  document.getElementById("chart-timeframe").addEventListener("change", refreshAll);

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
