"use strict";

const PLOT_CONFIG = {
  responsive: true,
  displaylogo: false,
  modeBarButtonsToRemove: ["lasso2d", "select2d"],
};

const TAB_TITLES = {
  live: "Giám sát trực tiếp",
  analytics: "Phân tích & Lịch sử",
  incidents: "Lịch sử cảnh báo",
  settings: "Cài đặt & Cảnh báo",
};

const state = {
  activeTab: "live",
  selectedDevice: "",
  rangeKey: "24h",
  soundEnabled: false,
  isPollingLive: false,
  lastBeepAt: 0,
  audioCtx: null,
  lastFigures: {},
  lastDeviceListKey: "",
};

function getAdminApiKey() {
  const input = document.getElementById("admin-api-key");
  const typed = input ? input.value.trim() : "";
  if (typed) return typed;
  try {
    return (sessionStorage.getItem("admin_api_key") || "").trim();
  } catch (_e) {
    return "";
  }
}

function saveAdminKey() {
  const input = document.getElementById("admin-api-key");
  const statusEl = document.getElementById("admin-key-status");
  const val = input ? input.value.trim() : "";
  try {
    if (val) {
      sessionStorage.setItem("admin_api_key", val);
    } else {
      sessionStorage.removeItem("admin_api_key");
    }
  } catch (_e) {}
  if (statusEl) {
    statusEl.textContent = val ? "Đã lưu khóa quản trị trong phiên trình duyệt." : "Đã xóa khóa quản trị.";
  }
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.innerText = text == null ? "" : String(text);
  return div.innerHTML;
}

function showToast(category, title, description) {
  const toaster = document.getElementById("toaster");
  if (toaster && typeof toaster.toast === "function") {
    toaster.toast({ category, title, description });
  }
}

function isDarkMode() {
  return document.documentElement.classList.contains("dark");
}

function applyChartTheme(rawLayout) {
  const dark = isDarkMode();
  const palette = dark
    ? {
        paper: "#131c2b",
        plot: "#0f1724",
        text: "#cbd5e1",
        grid: "rgba(148, 163, 184, 0.12)",
        line: "#233148",
        legendBg: "rgba(19, 28, 43, 0.8)",
        hoverBg: "#172234",
        hoverBorder: "#2b3b54",
        hoverText: "#f1f5f9",
      }
    : {
        paper: "#ffffff",
        plot: "#f8fafc",
        text: "#334155",
        grid: "#e2e8f0",
        line: "#cbd5e1",
        legendBg: "rgba(255, 255, 255, 0.9)",
        hoverBg: "#ffffff",
        hoverBorder: "#cfd9e6",
        hoverText: "#0f172a",
      };

  const layout = Object.assign({}, rawLayout || {});
  layout.paper_bgcolor = palette.paper;
  layout.plot_bgcolor = palette.plot;
  layout.font = Object.assign({}, layout.font || {}, { color: palette.text });
  layout.hoverlabel = {
    bgcolor: palette.hoverBg,
    bordercolor: palette.hoverBorder,
    font: { color: palette.hoverText, size: 12 },
  };
  if (layout.legend) {
    layout.legend = Object.assign({}, layout.legend, { bgcolor: palette.legendBg });
  }
  if (layout.xaxis) {
    layout.xaxis = Object.assign({}, layout.xaxis, {
      gridcolor: palette.grid,
      linecolor: palette.line,
    });
  }
  if (layout.yaxis) {
    layout.yaxis = Object.assign({}, layout.yaxis, {
      gridcolor: palette.grid,
      linecolor: palette.line,
    });
  }
  if (layout.yaxis2) {
    layout.yaxis2 = Object.assign({}, layout.yaxis2, {
      linecolor: palette.line,
    });
  }
  return layout;
}

function renderPlotly(elementId, fig) {
  if (!fig || !window.Plotly) return;
  state.lastFigures[elementId] = fig;
  Plotly.react(elementId, fig.data || [], applyChartTheme(fig.layout || {}), PLOT_CONFIG);
}

function rerenderActiveCharts() {
  Object.entries(state.lastFigures).forEach(([elId, fig]) => {
    const el = document.getElementById(elId);
    if (el && el.offsetParent !== null) {
      Plotly.react(elId, fig.data || [], applyChartTheme(fig.layout || {}), PLOT_CONFIG);
    }
  });
}

function toggleTheme() {
  const nextDark = !isDarkMode();
  document.documentElement.classList.toggle("dark", nextDark);
  try {
    localStorage.setItem("theme", nextDark ? "dark" : "light");
  } catch (_e) {}
  rerenderActiveCharts();
}

function switchTab(tabName) {
  state.activeTab = tabName;
  const titleEl = document.getElementById("page-title");
  if (titleEl && TAB_TITLES[tabName]) {
    titleEl.textContent = TAB_TITLES[tabName];
  }

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const selected = btn.dataset.tab === tabName;
    btn.classList.toggle("active", selected);
    btn.setAttribute("aria-selected", selected ? "true" : "false");
    btn.setAttribute("tabindex", selected ? "0" : "-1");
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    const active = panel.id === "tab-" + tabName;
    panel.classList.toggle("active", active);
    panel.hidden = !active;
  });

  if (tabName === "live") {
    pollLive();
  } else if (tabName === "analytics") {
    loadAnalytics();
  } else if (tabName === "incidents") {
    loadIncidents();
  } else if (tabName === "settings") {
    loadThresholds();
    refreshNotifierStatus();
  }
}

function initTabKeyboardNav() {
  const tablist = document.querySelector('[role="tablist"]');
  if (!tablist) return;
  const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
  tablist.addEventListener("keydown", (e) => {
    const idx = tabs.indexOf(document.activeElement);
    if (idx === -1) return;
    let nextIdx = idx;
    if (e.key === "ArrowDown" || e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
    else if (e.key === "ArrowUp" || e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = tabs.length - 1;
    else return;

    e.preventDefault();
    tabs[nextIdx].focus();
    switchTab(tabs[nextIdx].dataset.tab);
  });
}

function toggleSound() {
  state.soundEnabled = !state.soundEnabled;
  const btn = document.getElementById("btn-sound");
  const iconUse = document.querySelector("#sound-icon use");
  const label = document.getElementById("sound-label");
  btn.setAttribute("aria-pressed", state.soundEnabled ? "true" : "false");
  btn.dataset.variant = state.soundEnabled ? "secondary" : "outline";
  if (iconUse) {
    iconUse.setAttribute("href", state.soundEnabled ? "#icon-volume-on" : "#icon-volume-off");
  }
  if (label) {
    label.textContent = state.soundEnabled ? "Âm báo: Bật" : "Âm báo: Tắt";
  }
  if (state.soundEnabled && !state.audioCtx && (window.AudioContext || window.webkitAudioContext)) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    state.audioCtx = new Ctx();
  }
}

function maybePlayAlarm(verdict) {
  if (!state.soundEnabled || verdict !== "NGUY HIỂM") return;
  const now = Date.now();
  if (now - state.lastBeepAt < 4000) return;
  state.lastBeepAt = now;

  try {
    if (!state.audioCtx) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      state.audioCtx = new Ctx();
    }
    const ctx = state.audioCtx;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "square";
    osc.frequency.setValueAtTime(880, ctx.currentTime);
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.35);
  } catch (_err) {
    // Ignore browser autoplay restrictions
  }
}

function getSelectValue(elementId, fallback = "") {
  const el = document.getElementById(elementId);
  if (!el) return fallback;
  if (typeof el.value === "string") return el.value;
  const hiddenInput = el.querySelector('input[type="hidden"]');
  return hiddenInput ? hiddenInput.value : fallback;
}

function updateDeviceSelector(devices) {
  const select = document.getElementById("device-select");
  const listbox = document.getElementById("device-select-listbox");
  if (!select || !listbox) return;

  const list = devices || [];
  const listKey = list.map((d) => `${d.device_uid}:${d.name}`).join("|");
  if (listKey === state.lastDeviceListKey) return;
  state.lastDeviceListKey = listKey;

  const prevVal = state.selectedDevice || "";
  const options = [
    `<div role="option" data-value="" ${prevVal === "" ? 'aria-selected="true"' : ""}>Thiết bị hoạt động gần nhất</div>`,
  ];
  list.forEach((d) => {
    const label = `${d.name} (${d.device_uid})`;
    const selectedAttr = prevVal === d.device_uid ? 'aria-selected="true"' : "";
    options.push(
      `<div role="option" data-value="${escapeHtml(d.device_uid)}" ${selectedAttr}>${escapeHtml(label)}</div>`
    );
  });
  listbox.innerHTML = options.join("");
  if (typeof select.refresh === "function") {
    select.refresh();
  }
}

document.getElementById("device-select").addEventListener("change", (e) => {
  state.selectedDevice = e.detail ? e.detail.value : getSelectValue("device-select", "");
  if (state.activeTab === "live") pollLive();
  else if (state.activeTab === "analytics") loadAnalytics();
  else if (state.activeTab === "incidents") loadIncidents();
});

const incStatusSelect = document.getElementById("inc-status-filter");
if (incStatusSelect) {
  incStatusSelect.addEventListener("change", () => loadIncidents());
}
const incSensorSelect = document.getElementById("inc-sensor-filter");
if (incSensorSelect) {
  incSensorSelect.addEventListener("change", () => loadIncidents());
}

function renderKpis(data) {
  const grid = document.getElementById("kpi-grid");
  const latest = data.latest || {};
  const order = data.sensor_order || Object.keys(latest);
  const coreAlwaysShow = new Set(["mq2", "mq9", "mq135"]);

  const cards = [];
  order.forEach((code) => {
    const item = latest[code];
    if (!item) return;
    if (!coreAlwaysShow.has(code) && item.value === null) return;

    const isStale = Boolean(item.stale || item.status === "STALE");
    const statusClass =
      item.status === "DANGER"
        ? "danger"
        : item.status === "WARNING"
          ? "warning"
          : isStale
            ? "opacity-75"
            : "";
    const staleTag = isStale
      ? '<span class="badge status-badge-warning px-1.5 py-0.5 text-[10px]">Dữ liệu cũ</span>'
      : "";
    const valText = item.value !== null ? item.value.toFixed(1) : "--";
    const voltText =
      item.voltage !== null ? `Điện áp ADC: ${item.voltage.toFixed(2)} V` : "Chưa có điện áp";
    const axisLabel = item.axis_group === "right" ? "Trục phải" : "Trục trái";
    const threshText =
      item.warning_threshold != null && item.danger_threshold != null
        ? `${axisLabel} • Cảnh báo: ${item.warning_threshold} / Nguy hiểm: ${item.danger_threshold}`
        : axisLabel;

    const dangerMax = item.danger_threshold ? item.danger_threshold * 1.25 : 0;
    const fillPct =
      item.value !== null && dangerMax > 0
        ? Math.max(0, Math.min(100, (item.value / dangerMax) * 100))
        : 0;
    const warnMarkPct =
      item.warning_threshold != null && dangerMax > 0
        ? Math.max(0, Math.min(100, (item.warning_threshold / dangerMax) * 100))
        : null;

    cards.push(`
      <article class="card kpi-card ${statusClass} gap-3 p-5" style="border-left-color: ${escapeHtml(item.color)}">
        <div class="flex items-start justify-between gap-3">
          <div class="flex flex-wrap items-center gap-1.5 text-sm font-semibold text-card-foreground">
            <span>${escapeHtml(item.display_name)}</span>
            ${staleTag}
          </div>
          <div class="flex shrink-0 items-baseline gap-1.5">
            <span class="tabular-mono text-2xl font-semibold tracking-tight text-foreground">${escapeHtml(valText)}</span>
            <span class="tabular-mono text-xs text-muted-foreground">${escapeHtml(item.unit)}</span>
          </div>
        </div>
        <div class="kpi-meter" aria-hidden="true">
          <div class="kpi-meter-fill" style="width: ${fillPct.toFixed(1)}%"></div>
          ${warnMarkPct !== null ? `<span class="kpi-meter-warn-mark" style="left: ${warnMarkPct.toFixed(1)}%"></span>` : ""}
        </div>
        <div class="space-y-0.5">
          <div class="text-xs text-muted-foreground">${escapeHtml(threshText)}</div>
          <div class="tabular-mono text-xs text-muted-foreground/80">${escapeHtml(voltText)}</div>
        </div>
      </article>
    `);
  });

  grid.innerHTML = cards.join("");
}

function renderHeaderStatus(data) {
  const conn = document.getElementById("conn-status");
  const connText = conn.querySelector(".conn-text");
  if (data.device && data.online) {
    conn.className = "badge status-badge-safe max-w-full gap-1.5 px-2.5 py-1 text-xs";
    connText.textContent = `${data.device.device_uid} Online`;
  } else if (data.device) {
    conn.className = "badge status-badge-danger max-w-full gap-1.5 px-2.5 py-1 text-xs";
    connText.textContent = `${data.device.device_uid} Offline`;
  } else {
    conn.className = "badge status-badge-danger max-w-full gap-1.5 px-2.5 py-1 text-xs";
    connText.textContent = "Chưa có thiết bị";
  }

  const lastSeen = document.getElementById("last-seen-label");
  lastSeen.textContent =
    data.device && data.device.last_seen_local
      ? `Cập nhật gần nhất: ${data.device.last_seen_local}`
      : "";

  const verdict = data.safety_verdict || "CHƯA CÓ DỮ LIỆU";
  const badge = document.getElementById("verdict-badge");
  badge.textContent = verdict;
  badge.removeAttribute("data-variant");
  if (verdict === "AN TOÀN") badge.className = "badge status-badge-safe px-2.5 py-1 text-xs";
  else if (verdict === "CẢNH BÁO" || verdict === "MẤT TÍN HIỆU") badge.className = "badge status-badge-warning px-2.5 py-1 text-xs";
  else if (verdict === "NGUY HIỂM") badge.className = "badge status-badge-danger px-2.5 py-1 text-xs";
  else {
    badge.className = "badge px-2.5 py-1 text-xs";
    badge.dataset.variant = "secondary";
  }

  maybePlayAlarm(verdict);

  const banner = document.getElementById("active-alerts-banner");
  const openIncs = data.open_incidents || [];
  if (openIncs.length === 0) {
    banner.classList.add("hidden");
    banner.innerHTML = "";
  } else {
    const hasDanger = openIncs.some((i) => i.severity === "DANGER" || i.severity === "SPIKE");
    banner.className = `alert ${hasDanger ? "alert-banner-danger" : "alert-banner-warning"}`;
    const lines = openIncs
      .slice(0, 3)
      .map(
        (i) =>
          `<p><strong>[${escapeHtml(i.severity)}]</strong> ${escapeHtml(i.message)} (Đỉnh: ${i.peak_value} ${escapeHtml(i.unit)})</p>`
      )
      .join("");
    banner.innerHTML = `
      <svg class="size-4 shrink-0" aria-hidden="true"><use href="#icon-alert"/></svg>
      <section class="text-sm">${lines}</section>
    `;
  }
}

async function pollLive() {
  if (state.isPollingLive) return;
  state.isPollingLive = true;
  try {
    const params = new URLSearchParams({ limit: "60" });
    if (state.selectedDevice) params.set("device_id", state.selectedDevice);
    const res = await fetch(`/api/v1/latest?${params.toString()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    updateDeviceSelector(data.devices, data.device);
    renderHeaderStatus(data);
    renderKpis(data);

    if (data.live_figure) {
      renderPlotly("live-chart", data.live_figure);
    }
  } catch (err) {
    const conn = document.getElementById("conn-status");
    const connText = conn.querySelector(".conn-text");
    conn.className = "badge status-badge-danger max-w-full gap-1.5 px-2.5 py-1 text-xs";
    connText.textContent = `Mất kết nối Flask (${err.message})`;
  } finally {
    state.isPollingLive = false;
  }
}

function buildRangeQueryParams() {
  const params = new URLSearchParams({ range: state.rangeKey });
  if (state.selectedDevice) params.set("device_id", state.selectedDevice);
  if (state.rangeKey === "custom") {
    const s = document.getElementById("custom-start").value;
    const e = document.getElementById("custom-end").value;
    if (s && e) {
      params.set("start", new Date(s).toISOString());
      params.set("end", new Date(e).toISOString());
    }
  }
  return params;
}

function setRange(rangeKey) {
  state.rangeKey = rangeKey;
  document.querySelectorAll(".range-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.range === rangeKey);
  });
  const customBox = document.getElementById("custom-range-inputs");
  customBox.classList.toggle("hidden", rangeKey !== "custom");
  customBox.classList.toggle("flex", rangeKey === "custom");
  if (rangeKey !== "custom") {
    loadAnalytics();
  }
}

async function loadAnalytics() {
  const params = buildRangeQueryParams();
  const tbody = document.getElementById("stats-tbody");
  try {
    const res = await fetch(`/api/v1/analytics?${params.toString()}`);
    const data = await res.json();
    if (!res.ok) {
      tbody.innerHTML = `<tr><td colspan="9" class="py-8 text-center text-muted-foreground">${escapeHtml(data.error || "Lỗi tải dữ liệu")}</td></tr>`;
      return;
    }

    document.getElementById("analytics-range-label").textContent = data.range_label || "";
    const gran = data.buckets ? data.buckets.granularity : "";
    document.getElementById("bucket-chart-title").textContent = gran
      ? `Trung bình theo khung thời gian (${gran})`
      : "Trung bình theo khung thời gian";

    if (!data.has_data) {
      tbody.innerHTML = '<tr><td colspan="9" class="py-8 text-center text-muted-foreground">Chưa có dữ liệu trong khoảng thời gian đã chọn.</td></tr>';
    } else {
      const rows = (data.sensors_order || []).map((code) => {
        const st = data.summary_stats[code];
        const anomCount = (data.anomalies[code] || []).length;
        return `
          <tr>
            <td class="font-medium">
              <span class="inline-flex items-center gap-2">
                <span class="size-2 rounded-xs" style="background:${escapeHtml(st.color)}"></span>
                <span>${escapeHtml(st.display_name)}</span>
              </span>
            </td>
            <td class="tabular-mono text-muted-foreground">${escapeHtml(st.unit)}</td>
            <td class="tabular-mono text-end">${st.min.toFixed(1)}</td>
            <td class="tabular-mono text-end">${st.avg.toFixed(1)}</td>
            <td class="tabular-mono text-end">${st.p95.toFixed(1)}</td>
            <td class="tabular-mono text-end">${st.max.toFixed(1)}</td>
            <td class="tabular-mono text-end">${st.count}</td>
            <td class="tabular-mono text-end">${st.breach_count}</td>
            <td class="tabular-mono text-end">${anomCount}</td>
          </tr>
        `;
      });
      tbody.innerHTML = rows.join("");
    }

    renderPlotly("hist-chart", data.historical_figure);
    renderPlotly("bucket-chart", data.bucket_figure);
    renderPlotly("corr-chart", data.correlation_figure);
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="9" class="py-8 text-center text-muted-foreground">Lỗi kết nối: ${escapeHtml(err.message)}</td></tr>`;
  }
}

function exportReport(format) {
  const params = buildRangeQueryParams();
  params.set("format", format);
  window.location.href = `/api/v1/reports/export?${params.toString()}`;
}

function formatDuration(seconds) {
  if (seconds < 60) return `${seconds} giây`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  if (m < 60) return `${m}p ${s}s`;
  const h = Math.floor(m / 60);
  return `${h}g ${m % 60}p`;
}

async function loadIncidents() {
  const status = getSelectValue("inc-status-filter", "all");
  const sensor = getSelectValue("inc-sensor-filter", "");
  const params = new URLSearchParams({ status, limit: "100" });
  if (sensor) params.set("sensor", sensor);
  if (state.selectedDevice) params.set("device_id", state.selectedDevice);

  const tbody = document.getElementById("incidents-tbody");
  try {
    const res = await fetch(`/api/v1/incidents?${params.toString()}`);
    const data = await res.json();
    document.getElementById("incident-count-label").textContent = `Tổng: ${data.count || 0} sự cố`;

    const items = data.incidents || [];
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="10" class="py-8 text-center text-muted-foreground">Không có sự cố nào phù hợp bộ lọc.</td></tr>';
      return;
    }

    tbody.innerHTML = items
      .map((inc) => {
        const sevTone =
          inc.severity === "WARNING" ? "status-badge-warning" : "status-badge-danger";
        const stTone =
          inc.status === "RESOLVED" ? "status-badge-safe" : "status-badge-danger";
        return `
          <tr>
            <td class="tabular-mono text-xs">${escapeHtml(inc.started_at_local)}</td>
            <td class="tabular-mono text-xs">${escapeHtml(inc.ended_at_local || "Đang diễn ra")}</td>
            <td class="tabular-mono text-end">${escapeHtml(formatDuration(inc.duration_seconds))}</td>
            <td class="tabular-mono text-xs">${escapeHtml(inc.device_uid)}</td>
            <td class="tabular-mono text-xs font-medium">${escapeHtml(inc.sensor_code.toUpperCase())}</td>
            <td><span class="badge ${sevTone} text-xs">${escapeHtml(inc.severity)}</span></td>
            <td><span class="badge ${stTone} text-xs">${escapeHtml(inc.status)}</span></td>
            <td class="tabular-mono text-end">${inc.peak_value.toFixed(1)} ${escapeHtml(inc.unit)}</td>
            <td>${escapeHtml(inc.notified_channels || "-")}</td>
            <td class="whitespace-normal">${escapeHtml(inc.message)}</td>
          </tr>
        `;
      })
      .join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="10" class="py-8 text-center text-muted-foreground">Lỗi tải sự cố: ${escapeHtml(err.message)}</td></tr>`;
  }
}

async function loadThresholds() {
  const box = document.getElementById("thresholds-container");
  try {
    const res = await fetch("/api/v1/thresholds");
    const data = await res.json();
    const rules = data.thresholds || [];
    box.innerHTML = rules
      .map((r) => {
        const code = escapeHtml(r.sensor_code);
        return `
          <div class="card gap-4 p-5" style="border-top: 3px solid ${escapeHtml(r.color)}">
            <h3 class="text-sm font-semibold text-card-foreground">${escapeHtml(r.display_name)} (${escapeHtml(r.unit)})</h3>
            <div class="space-y-3">
              <div class="flex items-center justify-between gap-3">
                <label for="warn-${code}" class="text-xs text-muted-foreground">Ngưỡng Cảnh báo:</label>
                <input type="number" step="0.1" id="warn-${code}" class="input tabular-mono h-8 w-28 text-end text-xs" value="${r.warning_threshold}">
              </div>
              <div class="flex items-center justify-between gap-3">
                <label for="danger-${code}" class="text-xs text-muted-foreground">Ngưỡng Nguy hiểm:</label>
                <input type="number" step="0.1" id="danger-${code}" class="input tabular-mono h-8 w-28 text-end text-xs" value="${r.danger_threshold}">
              </div>
              <div class="flex items-center justify-between gap-3">
                <label for="spike-${code}" class="text-xs text-muted-foreground">Tăng đột biến (≤15s):</label>
                <input type="number" step="0.1" id="spike-${code}" class="input tabular-mono h-8 w-28 text-end text-xs" value="${r.spike_delta_threshold}">
              </div>
              <div class="flex items-center justify-between gap-3">
                <label for="cool-${code}" class="text-xs text-muted-foreground">Cooldown gửi tin (s):</label>
                <input type="number" step="1" id="cool-${code}" class="input tabular-mono h-8 w-28 text-end text-xs" value="${r.cooldown_seconds}">
              </div>
              <div class="flex items-center justify-between gap-3 pt-1">
                <label for="enabled-${code}" class="text-xs text-muted-foreground">Kích hoạt cảnh báo:</label>
                <input type="checkbox" role="switch" id="enabled-${code}" class="input" ${r.enabled ? "checked" : ""}>
              </div>
            </div>
            <button type="button" id="save-btn-${code}" class="btn mt-auto w-full" data-variant="primary" data-size="sm" onclick="saveThreshold('${code}')">
              Lưu cấu hình ${escapeHtml(r.sensor_code.toUpperCase())}
            </button>
          </div>
        `;
      })
      .join("");
  } catch (err) {
    box.innerHTML = `<div class="text-sm text-muted-foreground">Lỗi tải ngưỡng: ${escapeHtml(err.message)}</div>`;
  }
}

async function saveThreshold(code) {
  const msgEl = document.getElementById("threshold-feedback");
  const btn = document.getElementById(`save-btn-${code}`);
  msgEl.className = "feedback-msg mt-4";
  const payload = {
    warning_threshold: Number(document.getElementById(`warn-${code}`).value),
    danger_threshold: Number(document.getElementById(`danger-${code}`).value),
    spike_delta_threshold: Number(document.getElementById(`spike-${code}`).value),
    cooldown_seconds: Number(document.getElementById(`cool-${code}`).value),
    enabled: document.getElementById(`enabled-${code}`).checked,
  };

  if (btn) {
    btn.disabled = true;
    btn.textContent = "Đang lưu...";
  }

  try {
    const res = await fetch(`/api/v1/thresholds/${encodeURIComponent(code)}`, {
      method: "PUT",
      headers: {
        "Content-Type": "application/json",
        "X-Admin-Key": getAdminApiKey(),
      },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      msgEl.className = "feedback-msg err mt-4";
      msgEl.textContent = `Lỗi lưu ${code.toUpperCase()}: ${data.error}`;
      showToast("error", `Lỗi lưu ${code.toUpperCase()}`, data.error);
      return;
    }
    const okMsg = `Đã lưu ngưỡng cho cảm biến ${code.toUpperCase()}.`;
    msgEl.textContent = okMsg;
    showToast("success", "Cập nhật thành công", okMsg);
  } catch (err) {
    msgEl.className = "feedback-msg err mt-4";
    msgEl.textContent = `Lỗi kết nối: ${err.message}`;
    showToast("error", "Lỗi kết nối", err.message);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = `Lưu cấu hình ${code.toUpperCase()}`;
    }
  }
}

async function refreshNotifierStatus() {
  const box = document.getElementById("notifier-status-grid");
  try {
    const res = await fetch("/api/v1/health");
    const data = await res.json();
    const notifiers = data.notifiers || {};
    box.innerHTML = Object.entries(notifiers)
      .map(
        ([name, ok]) => `
        <div class="card flex-row items-center justify-between gap-3 p-4">
          <h3 class="text-sm font-semibold text-card-foreground">${escapeHtml(name.toUpperCase())}</h3>
          <span class="badge ${ok ? "status-badge-safe" : ""} text-xs" ${ok ? "" : 'data-variant="secondary"'}>
            ${ok ? "Đã cấu hình trong .env" : "Chưa cấu hình"}
          </span>
        </div>
      `
      )
      .join("");
  } catch (_err) {
    box.innerHTML = "";
  }
}

async function sendTestAlert() {
  const fb = document.getElementById("test-alert-feedback");
  const btn = document.getElementById("btn-test-alert");
  fb.className = "feedback-msg mt-4";
  fb.textContent = "Đang gửi thông báo thử nghiệm...";
  if (btn) btn.disabled = true;

  try {
    const res = await fetch("/api/v1/alerts/test", {
      method: "POST",
      headers: { "X-Admin-Key": getAdminApiKey() },
    });
    const data = await res.json();
    if (!res.ok) {
      fb.className = "feedback-msg err mt-4";
      fb.textContent = data.error || `Lỗi xác thực (HTTP ${res.status})`;
      showToast("error", "Cảnh báo thử nghiệm", fb.textContent);
      return;
    }
    if (!data.configured_channels || !data.configured_channels.length) {
      fb.className = "feedback-msg err mt-4";
      fb.textContent = "Chưa cấu hình Telegram Bot trong tệp .env.";
      showToast("warning", "Telegram Bot", "Chưa cấu hình Telegram Bot trong tệp .env.");
      return;
    }
    const summary = (data.results || [])
      .map((r) => `${r.channel}: ${r.ok ? "Thành công" : "Thất bại (" + (r.error || r.status_code) + ")"}`)
      .join(" | ");
    const allOk = (data.results || []).every((r) => r.ok);
    fb.className = allOk ? "feedback-msg mt-4" : "feedback-msg err mt-4";
    fb.textContent = summary;
    showToast(allOk ? "success" : "error", "Cảnh báo thử nghiệm", summary);
  } catch (err) {
    fb.className = "feedback-msg err mt-4";
    fb.textContent = `Lỗi gửi thử nghiệm: ${err.message}`;
    showToast("error", "Lỗi gửi thử nghiệm", err.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

window.addEventListener("DOMContentLoaded", () => {
  initTabKeyboardNav();
  try {
    const savedKey = (sessionStorage.getItem("admin_api_key") || "").trim();
    const keyInput = document.getElementById("admin-api-key");
    const keyStatus = document.getElementById("admin-key-status");
    if (savedKey && keyInput) keyInput.value = savedKey;
    if (savedKey && keyStatus) keyStatus.textContent = "Đã nạp khóa quản trị trong phiên trình duyệt.";
  } catch (_e) {}
  pollLive();
  setInterval(() => {
    if (state.activeTab === "live") {
      pollLive();
    }
  }, 1000);
});
