# ESP32 Gas & Air Quality Monitor

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.1-000000?logo=flask&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0-D71F00)
![Plotly](https://img.shields.io/badge/Plotly-Offline%20JS-3F4F75?logo=plotly&logoColor=white)
![Matplotlib](https://img.shields.io/badge/Matplotlib-PDF%20%2F%20PNG-11557C)
![ESP32](https://img.shields.io/badge/ESP32-Arduino-E7352C?logo=espressif&logoColor=white)

A real-time IoT air quality and gas safety monitoring platform built around an **ESP32** telemetry node and a layered OOP **Python (Flask + SQLAlchemy)** backend. It collects calibrated **MQ-2 (LPG)**, **MQ-9 (CO)**, and **MQ-135 (CO₂)** readings (plus optional **GP2Y1010AU0F PM2.5**) every **1 second**, persists measurements in SQLite WAL (or PostgreSQL), runs statistical & anomaly analytics, sends non-blocking **Telegram** danger alerts, and renders a dark Vietnamese web dashboard with 1-click **PDF / PNG / CSV** reports.

---

## Key Features

- **1-Second Real-Time Telemetry & Flicker-Free UI:** ESP32 pushes structured JSON (`value` + ADC `voltage`) via `HTTP POST /api/v1/readings` protected with `X-API-Key`. The dashboard refreshes every 1 second using `Plotly.react()` with `uirevision` to preserve zoom, pan, and legend toggles.
- **100% Offline-Ready Dashboard:** Serves `plotly.min.js` directly from the installed Python `plotly` package (`/vendor/plotly.min.js`) with zero external CDN dependencies—ideal for local LAN or mobile-hotspot demos.
- **Normalized Database & Dynamic Sensors:** SQLAlchemy 2.x schema (`devices`, `sensor_types`, `sensor_readings`, `alert_rules`, `alert_incidents`) configured with SQLite `WAL` mode by default and PostgreSQL support via `DATABASE_URL`. Unknown future sensor codes auto-register dynamically without migrations.
- **Smart Alert Engine & Hysteresis:** Supports per-sensor `WARNING` and `DANGER` thresholds, 2-sample `90%` hysteresis resolution to avoid alert flapping, and 15-second rapid `SPIKE` detection.
- **Non-Blocking Telegram Notifications:** Dispatches danger and spike notifications in a background daemon thread (`NOTIFY_ASYNC=true`) with per-sensor cooldowns so slow or offline networks never stall the ESP32's 1-second push cycle.
- **Analytics & Anomaly Detection:** Computes `min`, `max`, `avg`, `p95`, standard deviation, danger breach counts, auto-bucketed time averages, pairwise **Pearson** correlation matrices, and **Z-score (`|Z| >= 3.0`)** outliers.
- **1-Click Export Reports (`DejaVu Sans`):** Headless `matplotlib` generator exports 2-page A4 **PDF** reports and 2×2 **PNG** executive summaries with full Vietnamese diacritics and `µg/m³` support, alongside **UTF-8 BOM CSV** downloads for Excel.
- **Hardware-Free Demo Tools:** Includes a multi-mode live CLI ESP32 simulator (`tools/simulator.py`) and a 48–72h historical data generator (`tools/seed_data.py`).

---

## System Architecture

```mermaid
flowchart LR
    ESP["ESP32 D1 R32<br/>MQ-2 / MQ-9 / MQ-135 (+ PM2.5)"] -->|"HTTP POST /api/v1/readings<br/>X-API-Key (1s)"| API["Flask REST API<br/>app/api/routes.py"]
    SIM["tools/simulator.py<br/>(Live Demo Simulator)"] -->|"HTTP POST /api/v1/readings"| API
    API --> TS["TelemetryService"]
    TS --> REPO["Repositories<br/>(SQLAlchemy 2.x)"]
    REPO --> DB[("SQLite WAL<br/>(PostgreSQL-ready)")]
    TS --> AE["AlertEngine<br/>(Hysteresis + Spike)"]
    AE -->|"Daemon Thread (Async)<br/>or Sync in Tests"| DISP["NotificationDispatcher"]
    DISP --> TG["TelegramNotifier"]
    WEB["Vietnamese Dark Dashboard<br/>Plotly.react + uirevision"] <-->|"GET /latest, /analytics,<br/>/incidents, /thresholds"| API
    WEB -->|"GET /reports/export"| REP["ReportService<br/>matplotlib DejaVu Sans<br/>PDF / PNG / CSV"]
```

---

## Project Structure

```text
.
├── app/
│   ├── __init__.py               # Flask app factory, DB init & blueprint registration
│   ├── config.py                 # Environment & Testing configurations
│   ├── db.py                     # SQLAlchemy engine (SQLite WAL) & default sensor seeding
│   ├── models/                   # Device, SensorType, SensorReading, AlertRule, AlertIncident
│   ├── repositories/             # Data access repositories
│   ├── services/
│   │   ├── telemetry_service.py  # Payload validation, ingestion & dynamic sensor registration
│   │   ├── alert_engine.py       # Threshold state machine, hysteresis & spike detection
│   │   ├── analytics_service.py  # Stats, P95, time buckets, Pearson correlation & Z-score
│   │   ├── chart_service.py      # Plotly Figure JSON builders with uirevision
│   │   ├── report_service.py     # Matplotlib (DejaVu Sans) PDF/PNG & UTF-8 BOM CSV exports
│   │   └── notifiers/            # BaseNotifier (ABC), TelegramNotifier & NotificationDispatcher
│   ├── api/                      # X-API-Key auth & /api/v1/* REST endpoints
│   └── web/                      # Offline Plotly route & dark Vietnamese 4-tab dashboard
├── firmware/esp32_gas_monitor/   # Refactored ESP32 sketch & secrets.example.h
├── tools/                        # simulator.py & seed_data.py CLI helpers
├── tests/                        # pytest unit & integration test suite (16 tests)
├── docs/                         # Architecture Mermaid diagrams, spec & wiring guide
├── requirements.txt
├── .env.example
└── run.py                        # Server entry point (0.0.0.0:5000 + LAN IP detection)
```

---

## Hardware Pinout & Default Thresholds

| Sensor Code | Gas / Particulate | ESP32 Pin (ADC1) | Unit | Warning | Danger | Spike (≤15s) |
|---|---|---|---|---|---|---|
| `mq2` | MQ-2 (LPG / Gas) | `GPIO 35` (`A2`) | `ppm` | `150.0` | `300.0` | `80.0` |
| `mq9` | MQ-9 (Carbon Monoxide) | `GPIO 34` (`A3`) | `ppm` | `25.0` | `50.0` | `15.0` |
| `mq135` | MQ-135 (Air Quality / CO₂) | `GPIO 36` (`A4`) | `ppm` | `700.0` | `1000.0` | `200.0` |
| `pm25` *(optional)* | GP2Y1010AU0F (Dust PM2.5) | `GPIO 39` (`VO`), `GPIO 26` (`LED`) | `µg/m³` | `35.0` | `75.0` | `25.0` |

See [docs/wiring_and_setup.md](docs/wiring_and_setup.md) for voltage-divider notes, `R0` calibration constants, and hotspot demo checklists.

---

## Quick Start

### 1. Clone and Create a Virtual Environment

```bash
git clone https://github.com/minh-tb/esp32-gas-air-monitor.git
cd esp32-gas-air-monitor
python -m venv .venv
```

Activate the environment:
- **Windows (PowerShell):** `.venv\Scripts\Activate.ps1`
- **macOS / Linux:** `source .venv/bin/activate`

### 2. Install Dependencies & Configure `.env`

```bash
pip install -r requirements.txt
```

Copy `.env.example` to `.env`:
- **Windows:** `copy .env.example .env`
- **macOS / Linux:** `cp .env.example .env`

*(To use PostgreSQL instead of SQLite, set `DATABASE_URL=postgresql+psycopg://...` in `.env`.)*

### 3. *(Optional)* Seed 48 Hours of Sample History

Populate realistic historical baselines and sample alert incidents (notifications suppressed):

```bash
python tools/seed_data.py --hours 48 --reset
```

Add `--include-pm25` to include simulated `pm25` readings.

### 4. Start the Flask Server

```bash
python run.py
```

Open **`http://127.0.0.1:5000`** in your browser. `run.py` automatically prints your laptop's LAN/hotspot URLs for configuring the ESP32 firmware.

---

## Live Simulator (Hardware-Free Demo)

Stream live synthetic sensor batches every 1 second without connecting an ESP32:

```bash
python tools/simulator.py --mode cycle --include-pm25
```

Available `--mode` presets: `normal`, `leak`, `co_spike`, `poor_air`, `cycle`.

---

## ESP32 Firmware Setup

1. Copy `firmware/esp32_gas_monitor/secrets.example.h` to `firmware/esp32_gas_monitor/secrets.h` (ignored by git).
2. Edit `secrets.h` with your **2.4 GHz** Wi-Fi / hotspot credentials and the `SERVER_URL` printed by `python run.py` (e.g., `http://192.168.137.1:5000/api/v1/readings`).
3. *(Optional)* Set `#define ENABLE_PM25_SENSOR 1` in `esp32_gas_monitor.ino` if a GP2Y1010AU0F dust sensor is wired.
4. Flash `firmware/esp32_gas_monitor/esp32_gas_monitor.ino` via Arduino IDE (`115200` baud Serial Monitor displays `[HTTP 201] OK` every second).

---

## Telegram Bot Alerts Setup

1. Create a bot via **`@BotFather`** on Telegram and copy the bot token.
2. Open your bot chat, tap **Start** (send any message), then visit `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` to copy your numeric `chat.id`.
3. Add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` to `.env`, restart `python run.py`, and click **Gửi cảnh báo thử nghiệm** in **Tab 4 (`Cài đặt & Cảnh báo`)**.

---

## REST API Reference

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `POST` | `/api/v1/readings` | `X-API-Key` | Ingest sensor readings (structured or flat JSON) |
| `GET` | `/api/v1/readings` | — | Query raw readings by `device_id`, `sensor`, `range` / `start` / `end` |
| `GET` | `/api/v1/latest` | — | Latest KPIs, online status, open alerts & live Plotly figure |
| `GET` | `/api/v1/analytics` | — | Summary stats, `P95`, Z-score anomalies, Pearson matrix & charts |
| `GET` / `PUT` | `/api/v1/thresholds` | — | View or update `warning`, `danger`, `spike_delta`, `cooldown`, `enabled` |
| `GET` | `/api/v1/incidents` | — | List alert episodes (`status=all\|open\|resolved`) with duration |
| `POST` | `/api/v1/alerts/test` | — | Synchronously send a test notification via Telegram |
| `GET` | `/api/v1/reports/export` | — | Download `format=pdf\|png\|csv` report for a selected time window |
| `GET` | `/api/v1/health` | — | Database, device count & Telegram configuration health check |

**Example `POST /api/v1/readings` payload:**

```json
{
  "device_id": "esp32-gas-01",
  "location": "Phòng thí nghiệm",
  "readings": {
    "mq2": { "value": 115.4, "voltage": 1.08 },
    "mq9": { "value": 12.1, "voltage": 0.78 },
    "mq135": { "value": 540.0, "voltage": 1.42 }
  }
}
```

---

## Running Tests

```bash
pytest tests -v
```

Covers repository seeding, alert engine hysteresis & spike logic, analytics math & downsampling, non-blocking daemon-thread Telegram notifications, `matplotlib` PDF/PNG glyph verification, and Flask API/dashboard endpoints.

---

## Documentation

- [System Architecture & Mermaid Diagrams (UML / ER / Sequence)](docs/architecture.md)
- [Hardware Wiring & Live Demo Guide](docs/wiring_and_setup.md)
- [Design Specification](docs/design_spec.md)
