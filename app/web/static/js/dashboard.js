"use strict";

const PLOT_CONFIG = {
  responsive: true,
  displaylogo: false,
  modeBarButtonsToRemove: ["lasso2d", "select2d"],
};

const state = {
  activeTab: "live",
  selectedDevice: "",
  rangeKey: "24h",
  soundEnabled: false,
  isPollingLive: false,
  lastBeepAt: 0,
  audioCtx: null,
};

function escapeHtml(text) {
  const div = document.createElement("div");
  div.innerText = text == null ? "" : String(text);
  return div.innerHTML;
}

function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === "tab-" + tabName);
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

function toggleSound() {
  state.soundEnabled = !state.soundEnabled;
  const btn = document.getElementById("btn-sound");
  btn.textContent = state.soundEnabled ? "🔊 Âm báo: Bật" : "🔇 Âm báo: Tắt";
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

function updateDeviceSelector(devices, activeDevice) {
  const select = document.getElementById("device-select");
  const prevVal = state.selectedDevice;
  const options = ['<option value="">Thiết bị hoạt động gần nhất</option>'];
  (devices || []).forEach((d) => {
    const label = `${d.name} (${d.device_uid})`;
    options.push(`<option value="${escapeHtml(d.device_uid)}">${escapeHtml(label)}</option>`);
  });
  select.innerHTML = options.join("");
  select.value = prevVal || "";
  if (!prevVal && activeDevice && !select.value) {
    // Keep default auto-follow selection
    select.value = "";
  }
}

document.getElementById("device-select").addEventListener("change", (e) => {
  state.selectedDevice = e.target.value;
  if (state.activeTab === "live") pollLive();
  else if (state.activeTab === "analytics") loadAnalytics();
  else if (state.activeTab === "incidents") loadIncidents();
});

function renderKpis(data) {
  const grid = document.getElementById("kpi-grid");
  const latest = data.latest || {};
  const order = data.sensor_order || Object.keys(latest);
  const coreAlwaysShow = new Set(["mq2", "mq9", "mq135"]);

  const cards = [];
  order.forEach((code) => {
    const item = latest[code];
    if (!item) return;
    // Show wired MQ sensors always; reveal pm25 / extra sensors as soon as readings exist
    if (!coreAlwaysShow.has(code) && item.value === null) return;

    const statusClass =
      item.status === "DANGER" ? "danger" : item.status === "WARNING" ? "warning" : "";
    const valText = item.value !== null ? item.value.toFixed(1) : "--";
    const voltText = item.voltage !== null ? `Điện áp ADC: ${item.voltage.toFixed(2)} V` : "Chưa có điện áp";
    const axisLabel = item.axis_group === "right" ? "Trục phải" : "Trục trái";
    const threshText =
      item.warning_threshold != null && item.danger_threshold != null
        ? `${axisLabel} • Cảnh báo: ${item.warning_threshold} / Nguy hiểm: ${item.danger_threshold}`
        : axisLabel;

    cards.push(`
      <div class="kpi-card ${statusClass}" style="border-left-color: ${escapeHtml(item.color)}">
        <div>
          <div class="kpi-title">${escapeHtml(item.display_name)}</div>
          <div class="kpi-sub">${escapeHtml(threshText)}</div>
          <div class="kpi-volt">${escapeHtml(voltText)}</div>
        </div>
        <div class="kpi-right">
          <span class="kpi-val">${escapeHtml(valText)}</span>
          <span class="kpi-unit">${escapeHtml(item.unit)}</span>
        </div>
      </div>
    `);
  });

  grid.innerHTML = cards.join("");
}

function renderHeaderStatus(data) {
  const conn = document.getElementById("conn-status");
  if (data.device && data.online) {
    conn.className = "pill pill-online";
    conn.textContent = `● ${data.device.device_uid} Online`;
  } else if (data.device) {
    conn.className = "pill pill-offline";
    conn.textContent = `● ${data.device.device_uid} Offline`;
  } else {
    conn.className = "pill pill-offline";
    conn.textContent = "● Chưa có thiết bị";
  }

  const lastSeen = document.getElementById("last-seen-label");
  lastSeen.textContent =
    data.device && data.device.last_seen_local
      ? `Cập nhật gần nhất: ${data.device.last_seen_local}`
      : "";

  const verdict = data.safety_verdict || "CHƯA CÓ DỮ LIỆU";
  const badge = document.getElementById("verdict-badge");
  badge.textContent = verdict;
  if (verdict === "AN TOÀN") badge.className = "pill pill-safe";
  else if (verdict === "CẢNH BÁO") badge.className = "pill pill-warning";
  else if (verdict === "NGUY HIỂM") badge.className = "pill pill-danger";
  else badge.className = "pill pill-muted";

  maybePlayAlarm(verdict);

  const banner = document.getElementById("active-alerts-banner");
  const openIncs = data.open_incidents || [];
  if (openIncs.length === 0) {
    banner.classList.add("hidden");
    banner.innerHTML = "";
  } else {
    const hasDanger = openIncs.some((i) => i.severity === "DANGER" || i.severity === "SPIKE");
    banner.className = hasDanger ? "alert-banner" : "alert-banner warning";
    const lines = openIncs
      .slice(0, 3)
      .map((i) => `<strong>[${escapeHtml(i.severity)}]</strong> ${escapeHtml(i.message)} (Đỉnh: ${i.peak_value} ${escapeHtml(i.unit)})`)
      .join("<br>");
    banner.innerHTML = lines;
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

    const fig = data.live_figure;
    if (fig && window.Plotly) {
      Plotly.react("live-chart", fig.data || [], fig.layout || {}, PLOT_CONFIG);
    }
  } catch (err) {
    const conn = document.getElementById("conn-status");
    conn.className = "pill pill-offline";
    conn.textContent = `● Mất kết nối Flask (${err.message})`;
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
      tbody.innerHTML = `<tr><td colspan="9" class="empty-cell">${escapeHtml(data.error || "Lỗi tải dữ liệu")}</td></tr>`;
      return;
    }

    document.getElementById("analytics-range-label").textContent = data.range_label || "";
    const gran = data.buckets ? data.buckets.granularity : "";
    document.getElementById("bucket-chart-title").textContent = gran
      ? `Trung bình theo khung thời gian (${gran})`
      : "Trung bình theo khung thời gian";

    if (!data.has_data) {
      tbody.innerHTML = '<tr><td colspan="9" class="empty-cell">Chưa có dữ liệu trong khoảng thời gian đã chọn.</td></tr>';
    } else {
      const rows = (data.sensors_order || []).map((code) => {
        const st = data.summary_stats[code];
        const anomCount = (data.anomalies[code] || []).length;
        return `
          <tr>
            <td><strong style="color:${escapeHtml(st.color)}">${escapeHtml(st.display_name)}</strong></td>
            <td>${escapeHtml(st.unit)}</td>
            <td>${st.min.toFixed(1)}</td>
            <td>${st.avg.toFixed(1)}</td>
            <td>${st.p95.toFixed(1)}</td>
            <td>${st.max.toFixed(1)}</td>
            <td>${st.count}</td>
            <td>${st.breach_count}</td>
            <td>${anomCount}</td>
          </tr>
        `;
      });
      tbody.innerHTML = rows.join("");
    }

    if (window.Plotly) {
      const hf = data.historical_figure;
      const bf = data.bucket_figure;
      const cf = data.correlation_figure;
      if (hf) Plotly.react("hist-chart", hf.data || [], hf.layout || {}, PLOT_CONFIG);
      if (bf) Plotly.react("bucket-chart", bf.data || [], bf.layout || {}, PLOT_CONFIG);
      if (cf) Plotly.react("corr-chart", cf.data || [], cf.layout || {}, PLOT_CONFIG);
    }
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty-cell">Lỗi kết nối: ${escapeHtml(err.message)}</td></tr>`;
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
  const status = document.getElementById("inc-status-filter").value;
  const sensor = document.getElementById("inc-sensor-filter").value;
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
      tbody.innerHTML = '<tr><td colspan="10" class="empty-cell">Không có sự cố nào phù hợp bộ lọc.</td></tr>';
      return;
    }

    tbody.innerHTML = items
      .map((inc) => {
        const sevClass = `badge-${inc.severity.toLowerCase()}`;
        const stClass = `badge-${inc.status.toLowerCase()}`;
        return `
          <tr>
            <td>${escapeHtml(inc.started_at_local)}</td>
            <td>${escapeHtml(inc.ended_at_local || "Đang diễn ra")}</td>
            <td>${escapeHtml(formatDuration(inc.duration_seconds))}</td>
            <td>${escapeHtml(inc.device_uid)}</td>
            <td>${escapeHtml(inc.sensor_code.toUpperCase())}</td>
            <td><span class="badge ${sevClass}">${escapeHtml(inc.severity)}</span></td>
            <td><span class="badge ${stClass}">${escapeHtml(inc.status)}</span></td>
            <td>${inc.peak_value.toFixed(1)} ${escapeHtml(inc.unit)}</td>
            <td>${escapeHtml(inc.notified_channels || "-")}</td>
            <td>${escapeHtml(inc.message)}</td>
          </tr>
        `;
      })
      .join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty-cell">Lỗi tải sự cố: ${escapeHtml(err.message)}</td></tr>`;
  }
}

async function loadThresholds() {
  const box = document.getElementById("thresholds-container");
  try {
    const res = await fetch("/api/v1/thresholds");
    const data = await res.json();
    const rules = data.thresholds || [];
    box.innerHTML = rules
      .map(
        (r) => `
        <div class="rule-card" style="border-top: 3px solid ${escapeHtml(r.color)}">
          <h3>${escapeHtml(r.display_name)} (${escapeHtml(r.unit)})</h3>
          <div class="form-row">
            <label>Ngưỡng Cảnh báo:</label>
            <input type="number" step="0.1" id="warn-${escapeHtml(r.sensor_code)}" value="${r.warning_threshold}">
          </div>
          <div class="form-row">
            <label>Ngưỡng Nguy hiểm:</label>
            <input type="number" step="0.1" id="danger-${escapeHtml(r.sensor_code)}" value="${r.danger_threshold}">
          </div>
          <div class="form-row">
            <label>Tăng đột biến (≤15s):</label>
            <input type="number" step="0.1" id="spike-${escapeHtml(r.sensor_code)}" value="${r.spike_delta_threshold}">
          </div>
          <div class="form-row">
            <label>Cooldown gửi tin (s):</label>
            <input type="number" step="1" id="cool-${escapeHtml(r.sensor_code)}" value="${r.cooldown_seconds}">
          </div>
          <div class="form-row">
            <label>Kích hoạt cảnh báo:</label>
            <input type="checkbox" id="enabled-${escapeHtml(r.sensor_code)}" ${r.enabled ? "checked" : ""}>
          </div>
          <button class="btn btn-primary" style="width:100%;margin-top:6px" onclick="saveThreshold('${escapeHtml(r.sensor_code)}')">
            Lưu cấu hình ${escapeHtml(r.sensor_code.toUpperCase())}
          </button>
        </div>
      `
      )
      .join("");
  } catch (err) {
    box.innerHTML = `<div class="muted-text">Lỗi tải ngưỡng: ${escapeHtml(err.message)}</div>`;
  }
}

async function saveThreshold(code) {
  const msgEl = document.getElementById("threshold-feedback");
  msgEl.className = "feedback-msg";
  const payload = {
    warning_threshold: Number(document.getElementById(`warn-${code}`).value),
    danger_threshold: Number(document.getElementById(`danger-${code}`).value),
    spike_delta_threshold: Number(document.getElementById(`spike-${code}`).value),
    cooldown_seconds: Number(document.getElementById(`cool-${code}`).value),
    enabled: document.getElementById(`enabled-${code}`).checked,
  };

  try {
    const res = await fetch(`/api/v1/thresholds/${encodeURIComponent(code)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      msgEl.className = "feedback-msg err";
      msgEl.textContent = `Lỗi lưu ${code.toUpperCase()}: ${data.error}`;
      return;
    }
    msgEl.textContent = `✓ Đã lưu ngưỡng cho cảm biến ${code.toUpperCase()}.`;
  } catch (err) {
    msgEl.className = "feedback-msg err";
    msgEl.textContent = `Lỗi kết nối: ${err.message}`;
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
        <div class="notifier-card">
          <h3>${escapeHtml(name.toUpperCase())}</h3>
          <span class="pill ${ok ? "pill-online" : "pill-muted"}">
            ${ok ? "✓ Đã cấu hình trong .env" : "○ Chưa cấu hình"}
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
  fb.className = "feedback-msg";
  fb.textContent = "Đang gửi thông báo thử nghiệm...";
  try {
    const res = await fetch("/api/v1/alerts/test", { method: "POST" });
    const data = await res.json();
    if (!data.configured_channels || !data.configured_channels.length) {
      fb.className = "feedback-msg err";
      fb.textContent =
        "Chưa cấu hình Telegram Bot trong tệp .env.";
      return;
    }
    const summary = (data.results || [])
      .map((r) => `${r.channel}: ${r.ok ? "Thành công" : "Thất bại (" + (r.error || r.status_code) + ")"}`)
      .join(" | ");
    const allOk = (data.results || []).every((r) => r.ok);
    fb.className = allOk ? "feedback-msg" : "feedback-msg err";
    fb.textContent = summary;
  } catch (err) {
    fb.className = "feedback-msg err";
    fb.textContent = `Lỗi gửi thử nghiệm: ${err.message}`;
  }
}

window.addEventListener("DOMContentLoaded", () => {
  pollLive();
  setInterval(() => {
    if (state.activeTab === "live") {
      pollLive();
    }
  }, 1000);
});
