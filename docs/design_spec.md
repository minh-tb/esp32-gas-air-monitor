# Design Specification: IoT Air Quality & Gas Safety Monitoring System

## 1. Overview & Purpose
Extends the original ESP32 circuit into a modular, object-oriented **Python IoT Air Quality & Gas Safety Monitoring Platform** (Course Topic Bullet 2: *sensor collection → SQLite/PostgreSQL storage → matplotlib/Plotly visualization*).

- **ESP32 Node (`firmware/esp32_gas_monitor/`):** Retains the calibrated `MQ-2` (LPG), `MQ-9` (CO), and `MQ-135` (CO₂) hardware configuration plus an optional `ENABLE_PM25_SENSOR` block for `GP2Y1010AU0F` (`µg/m³`). Acts as a thin HTTP JSON producer pushing every 1 second to the Python Flask backend.
- **Python Backend (`app/`):** Modular OOP layers (`models` → `repositories` → `services` → `notifiers` → `api`/`web`) backed by SQLAlchemy 2.x (SQLite WAL default, PostgreSQL-ready via `DATABASE_URL`).
- **Visualization & Reporting:** Vietnamese dashboard with light and dark themes powered by locally served Plotly JS (`Plotly.react()` + `uirevision` for flicker-free updates) alongside headless `matplotlib` (`DejaVu Sans`) PDF/PNG summary reports and UTF-8 BOM CSV exports.
- **Alerting & Demo Safety:** Configurable Warning/Danger/Spike thresholds, 2-sample 90% hysteresis, non-blocking background daemon-thread Telegram notifications, a live CLI simulator (`tools/simulator.py`), and a 48–72h historical data seeder (`tools/seed_data.py`).

## 2. Seeded Sensor Defaults & Thresholds

| Code | Display Name | Unit | Axis | Color | Warning | Danger | Spike (≤15s) |
|---|---|---|---|---|---|---|---|
| `mq2` | MQ-2 (Khí Gas / LPG) | `ppm` | Left | `#00e676` | `150.0` | `300.0` | `80.0` |
| `mq9` | MQ-9 (Khí độc CO) | `ppm` | Left | `#ffab00` | `25.0` | `50.0` | `15.0` |
| `mq135` | MQ-135 (Không khí / CO₂) | `ppm` | Right | `#00b0ff` | `700.0` | `1000.0` | `200.0` |
| `pm25` | GP2Y1010 (Bụi mịn PM2.5) | `µg/m³` | Left | `#ab47bc` | `35.0` | `75.0` | `25.0` |

Unknown future sensors (e.g., `temperature`, `humidity`) sent in `POST /api/v1/readings` are auto-registered dynamically in `sensor_types` with a disabled fallback `AlertRule`.
