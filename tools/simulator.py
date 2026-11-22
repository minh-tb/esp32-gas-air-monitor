"""CLI ESP32 simulator for safe live classroom demos without physical gas."""

from __future__ import annotations

import argparse
import math
import random
import sys
import time
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import BaseConfig


def _generate_step(
    step: int, mode: str, include_pm25: bool
) -> dict[str, dict[str, float]]:
    """Compute realistic synthetic sensor readings + voltage estimates."""
    wave = math.sin(step / 5.0)
    mq2 = max(5.0, 55.0 + 12.0 * wave + random.uniform(-4.0, 4.0))
    mq9 = max(1.0, 8.5 + 2.0 * math.cos(step / 6.0) + random.uniform(-1.0, 1.0))
    mq135 = max(400.0, 490.0 + 35.0 * wave + random.uniform(-8.0, 8.0))
    pm25 = max(4.0, 16.0 + 4.0 * wave + random.uniform(-1.5, 1.5))

    if mode == "leak":
        # Progressive LPG leak ramp crossing warning (150) -> danger (300) -> recovery
        phase = step % 20
        if 3 <= phase <= 11:
            mq2 = 120.0 + (phase - 2) * 35.0 + random.uniform(-5, 5)
        elif 12 <= phase <= 16:
            mq2 = max(60.0, 420.0 - (phase - 11) * 75.0)
    elif mode == "co_spike":
        phase = step % 15
        if phase in {4, 5, 6}:
            mq9 = 58.0 + random.uniform(-3.0, 8.0)
    elif mode == "poor_air":
        mq135 = 920.0 + 220.0 * max(0.0, math.sin(step / 4.0)) + random.uniform(-15, 15)
        pm25 = 52.0 + 32.0 * max(0.0, math.sin(step / 4.0))
    elif mode == "cycle":
        phase = step % 36
        if 8 <= phase <= 13:
            mq2 = 160.0 + (phase - 7) * 38.0
        elif 20 <= phase <= 23:
            mq9 = 56.0 + random.uniform(0.0, 10.0)
        elif 28 <= phase <= 31:
            mq135 = 1120.0 + random.uniform(-20.0, 40.0)
            pm25 = 82.0 + random.uniform(-4.0, 6.0)

    def _approx_volt(val: float, scale: float) -> float:
        return round(min(4.8, max(0.25, 0.45 + (val / scale) * 2.2)), 3)

    readings = {
        "mq2": {"value": round(mq2, 2), "voltage": _approx_volt(mq2, 400.0)},
        "mq9": {"value": round(mq9, 2), "voltage": _approx_volt(mq9, 80.0)},
        "mq135": {"value": round(mq135, 2), "voltage": _approx_volt(mq135, 1500.0)},
    }
    if include_pm25:
        readings["pm25"] = {"value": round(pm25, 2), "voltage": _approx_volt(pm25, 120.0)}
    return readings


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Simulate an ESP32 node pushing gas sensor readings to Flask."
    )
    parser.add_argument(
        "--url",
        default=f"http://127.0.0.1:{BaseConfig.FLASK_PORT}/api/v1/readings",
        help="Target Flask ingestion endpoint URL",
    )
    parser.add_argument("--api-key", default=BaseConfig.INGEST_API_KEY)
    parser.add_argument("--device-id", default="esp32-sim-01")
    parser.add_argument("--location", default="Phòng Lab (Giả lập)")
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument(
        "--mode",
        choices=["normal", "leak", "co_spike", "poor_air", "cycle"],
        default="normal",
    )
    parser.add_argument("--include-pm25", action="store_true")
    parser.add_argument(
        "--count",
        type=int,
        default=0,
        help="Number of batches to send (0 = run indefinitely until Ctrl+C)",
    )
    args = parser.parse_args()

    print(
        f"Bắt đầu giả lập '{args.device_id}' -> {args.url} "
        f"(mode={args.mode}, interval={args.interval}s, pm25={args.include_pm25})"
    )

    step = 0
    try:
        while args.count == 0 or step < args.count:
            readings = _generate_step(step, args.mode, args.include_pm25)
            payload = {
                "device_id": args.device_id,
                "location": args.location,
                "readings": readings,
            }
            try:
                resp = requests.post(
                    args.url,
                    json=payload,
                    headers={"X-API-Key": args.api_key},
                    timeout=5.0,
                )
                body = resp.json() if resp.headers.get("Content-Type", "").startswith("application/json") else {}
                events = body.get("events", [])
                ev_str = f" | Sự cố: {[e['action'] + ':' + e['sensor'] for e in events]}" if events else ""
                pm_str = f" PM2.5={readings['pm25']['value']}" if "pm25" in readings else ""
                print(
                    f"[#{step + 1}] HTTP {resp.status_code} | "
                    f"MQ2={readings['mq2']['value']} MQ9={readings['mq9']['value']} "
                    f"MQ135={readings['mq135']['value']}{pm_str}{ev_str}"
                )
            except requests.RequestException as exc:
                print(f"[#{step + 1}] Lỗi kết nối: {exc}")

            step += 1
            if args.count == 0 or step < args.count:
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nĐã dừng bộ giả lập ESP32.")


if __name__ == "__main__":
    main()
