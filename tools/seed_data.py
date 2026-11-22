"""CLI script to seed 48-72h of realistic historical readings and incidents."""

from __future__ import annotations

import argparse
import math
import random
import sys
from datetime import timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import DevelopmentConfig
from app.db import DatabaseManager
from app.models import Base
from app.repositories import AlertRepository, DeviceRepository, ReadingRepository
from app.services.alert_engine import AlertEngine
from app.services.notifiers import NotificationDispatcher
from app.services.telemetry_service import TelemetryService
from app.utils.time_utils import utc_now


def seed_history(
    hours: int = 48,
    step_minutes: int = 2,
    device_id: str = "esp32-gas-01",
    location: str = "Phòng thí nghiệm",
    include_pm25: bool = False,
    reset: bool = False,
) -> tuple[int, int]:
    """Generate deterministic-feeling historical sensor data without firing external alerts."""
    random.seed(42)
    db_manager = DatabaseManager(DevelopmentConfig.DATABASE_URL)
    if reset:
        Base.metadata.drop_all(db_manager.engine)
    db_manager.init_db(seed=True)

    session = db_manager.get_session()
    try:
        device_repo = DeviceRepository(session)
        reading_repo = ReadingRepository(session)
        alert_repo = AlertRepository(session)
        dispatcher = NotificationDispatcher([], async_default=False)
        engine = AlertEngine(alert_repo, reading_repo, dispatcher)
        telemetry = TelemetryService(device_repo, reading_repo, alert_repo, engine)

        now = utc_now()
        total_steps = max(10, int((hours * 60) / step_minutes))
        start_ts = now - timedelta(minutes=total_steps * step_minutes)

        # Pick 3 localized episode windows across the timeline
        ep_lpg_start = int(total_steps * 0.30)
        ep_co_start = int(total_steps * 0.62)
        ep_air_start = int(total_steps * 0.84)

        inserted_batches = 0
        for idx in range(total_steps + 1):
            ts = start_ts + timedelta(minutes=idx * step_minutes)
            diurnal = math.sin((idx * step_minutes) / 180.0)

            mq2 = max(10.0, 52.0 + 18.0 * diurnal + random.uniform(-5.0, 5.0))
            mq9 = max(2.0, 9.0 + 3.0 * math.cos(idx / 30.0) + random.uniform(-1.2, 1.2))
            mq135 = max(410.0, 520.0 + 95.0 * diurnal + random.uniform(-12.0, 12.0))
            pm25 = max(5.0, 18.0 + 6.0 * diurnal + random.uniform(-2.0, 2.0))

            # Episode 1: LPG leak crossing Warning -> Danger -> Recovery
            if ep_lpg_start <= idx <= ep_lpg_start + 8:
                offset = idx - ep_lpg_start
                mq2 = 165.0 + min(offset, 4) * 52.0 - max(0, offset - 4) * 58.0

            # Episode 2: Sudden CO spike
            if ep_co_start <= idx <= ep_co_start + 4:
                mq9 = 58.0 if idx in {ep_co_start + 1, ep_co_start + 2} else 32.0

            # Episode 3: Poor ventilation / elevated CO2 + dust
            if ep_air_start <= idx <= ep_air_start + 10:
                mq135 = 1080.0 + random.uniform(-25.0, 65.0)
                pm25 = 78.0 + random.uniform(-4.0, 9.0)

            readings = {
                "mq2": {"value": round(mq2, 2), "voltage": round(min(4.8, 0.4 + mq2 / 180.0), 3)},
                "mq9": {"value": round(mq9, 2), "voltage": round(min(4.8, 0.4 + mq9 / 30.0), 3)},
                "mq135": {"value": round(mq135, 2), "voltage": round(min(4.8, 0.5 + mq135 / 650.0), 3)},
            }
            if include_pm25:
                readings["pm25"] = {
                    "value": round(pm25, 2),
                    "voltage": round(min(4.8, 0.35 + pm25 / 55.0), 3),
                }

            telemetry.ingest(
                {
                    "device_id": device_id,
                    "location": location,
                    "readings": readings,
                },
                recorded_at=ts,
                notify=False,
            )
            inserted_batches += 1

        total_readings = reading_repo.count_total()
        total_incidents = len(alert_repo.list_incidents(limit=500))
        return total_readings, total_incidents
    finally:
        db_manager.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed 48-72h of realistic historical IoT gas data into SQLite."
    )
    parser.add_argument("--hours", type=int, default=48)
    parser.add_argument("--step-minutes", type=int, default=2)
    parser.add_argument("--device-id", default="esp32-gas-01")
    parser.add_argument("--location", default="Phòng thí nghiệm")
    parser.add_argument("--include-pm25", action="store_true")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Drop and recreate database tables before seeding",
    )
    args = parser.parse_args()

    total_readings, total_incidents = seed_history(
        hours=args.hours,
        step_minutes=args.step_minutes,
        device_id=args.device_id,
        location=args.location,
        include_pm25=args.include_pm25,
        reset=args.reset,
    )
    print(
        f"Đã tạo dữ liệu mẫu thành công: {total_readings} bản ghi cảm biến, "
        f"{total_incidents} sự cố cảnh báo ({args.hours} giờ)."
    )


if __name__ == "__main__":
    main()
