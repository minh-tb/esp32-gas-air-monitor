# Hardware Wiring & Live Demo Setup Guide

## 1. ESP32 D1 R32 / UNO R3 Pinout

| Sensor | Signal | ESP32 GPIO | Board Label | Notes |
|---|---|---|---|---|
| **MQ-2** (LPG / Gas) | `AOUT` (via voltage divider) | `GPIO 35` | `A2` | `R0 = 1.06`, Warning `> 150 ppm`, Danger `> 300 ppm` |
| **MQ-9** (CO) | `AOUT` (via voltage divider) | `GPIO 34` | `A3` | `R0 = 1.08`, Warning `> 25 ppm`, Danger `> 50 ppm` |
| **MQ-135** (CO₂ / Air) | `AOUT` (via voltage divider) | `GPIO 36` | `A4` | `R0 = 3.81`, Warning `> 700 ppm`, Danger `> 1000 ppm` |
| **GP2Y1010AU0F** *(Optional PM2.5)* | `LED` (IRED control) | `GPIO 26` | `IO26` | Set `#define ENABLE_PM25_SENSOR 1` in firmware |
| **GP2Y1010AU0F** *(Optional PM2.5)* | `VO` (analog out via divider) | `GPIO 39` | `SVN` | ADC1-safe while Wi-Fi is active |

> **Important ADC Warning:** Pins `34`, `35`, `36`, and `39` belong to **ADC1**. Never move analog sensors onto ADC2 pins (`GPIO 0, 2, 4, 12–15, 25–27`), because ESP32 Wi-Fi disables ADC2 reads.

### Voltage Divider Notes
The MQ modules output up to `5.0V` (`VCC = 5.0V`), while the ESP32 ADC input limit is `3.3V`. Keep the existing `1kΩ + 1kΩ + 1kΩ` (`DIVIDER_RATIO = 1.5`) resistor divider between sensor `AOUT` and the ESP32 ADC pins.

## 2. Flashing Refactored Firmware

1. Copy `firmware/esp32_gas_monitor/secrets.example.h` → `firmware/esp32_gas_monitor/secrets.h`.
2. Start the Python server first (`python run.py`) and note the printed **LAN/Hotspot IP** (e.g. `http://192.168.43.100:5000/api/v1/readings`).
3. Update `WIFI_SSID`, `WIFI_PASSWORD`, `SERVER_URL`, and `API_KEY` in `secrets.h`.
4. Open `esp32_gas_monitor.ino` in Arduino IDE (`ESP32 Dev Module` / `WEMOS D1 R32`), compile, and upload.
5. Open Serial Monitor at `115200 baud` to confirm `[HTTP 201] OK` every 1 second.

## 3. Classroom Demo Checklist (Phone Hotspot Recommended)

Campus Wi-Fi often enforces client isolation (AP isolation), preventing the ESP32 from reaching your laptop's port `5000`.

1. Enable a mobile hotspot on your phone (`2.4 GHz` band — ESP32 does not support 5 GHz).
2. Connect **both** your laptop and the ESP32 (`secrets.h`) to that hotspot.
3. Run `python tools/seed_data.py --hours 48 --reset` before class so historical charts, correlation heatmaps, and PDF reports have 48h of realistic baseline data ready.
4. Run `python run.py` and open `http://127.0.0.1:5000` in your browser.
5. Allow TCP port `5000` in Windows Defender Firewall if prompted on first launch.
6. If hardware Wi-Fi fails during the presentation, launch `python tools/simulator.py --mode cycle` for an instant live demo.
