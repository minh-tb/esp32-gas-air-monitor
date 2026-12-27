"""Pure-Python statistical analytics, time bucketing, correlation, and anomaly detection."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta

from app.constants import AlertSeverity, sensor_sort_key
from app.models import AlertIncident, AlertRule, SensorReading, SensorType
from app.repositories import AlertRepository, DeviceRepository, ReadingRepository
from app.repositories.reading_repo import ReadingPoint
from app.utils.time_utils import parse_iso_utc, to_iso_utc, to_local, to_local_str, utc_now

_RANGE_DELTAS = {
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
}


def _percentile(sorted_vals: list[float], pct: float) -> float:
    """Compute linear-interpolated percentile on an already sorted non-empty list."""
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _downsample_preserving_peaks(
    readings: Sequence[ReadingPoint | SensorReading],
    anomaly_indices: set[int],
    max_points: int = 500,
) -> list[ReadingPoint | SensorReading]:
    """Downsample a sorted reading list while keeping global/bucket peaks and anomalies."""
    n = len(readings)
    if n <= max_points:
        return readings

    num_buckets = 200
    selected: set[int] = {0, n - 1}
    selected.update(anomaly_indices)

    bucket_size = n / num_buckets
    for b in range(num_buckets):
        start_idx = int(b * bucket_size)
        end_idx = min(n, int((b + 1) * bucket_size))
        if start_idx >= end_idx:
            continue
        min_idx = min(range(start_idx, end_idx), key=lambda i: readings[i].value)
        max_idx = max(range(start_idx, end_idx), key=lambda i: readings[i].value)
        selected.add(min_idx)
        selected.add(max_idx)

    return [readings[i] for i in sorted(selected)]


def _pearson_r(xs: list[float], ys: list[float]) -> float | None:
    """Compute Pearson correlation coefficient for paired lists, or None if insufficient."""
    n = len(xs)
    if n < 2:
        return None
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    dx = [x - mean_x for x in xs]
    dy = [y - mean_y for y in ys]
    sum_xx = sum(v * v for v in dx)
    sum_yy = sum(v * v for v in dy)
    if sum_xx <= 0.0 or sum_yy <= 0.0:
        return 0.0
    r = sum(a * b for a, b in zip(dx, dy)) / math.sqrt(sum_xx * sum_yy)
    return round(max(-1.0, min(1.0, r)), 3)


class AnalyticsService:
    """Aggregates historical readings into KPIs, buckets, correlations, and anomalies."""

    def __init__(
        self,
        reading_repo: ReadingRepository,
        alert_repo: AlertRepository,
        device_repo: DeviceRepository,
        timezone_offset_hours: int = 7,
    ) -> None:
        self.reading_repo = reading_repo
        self.alert_repo = alert_repo
        self.device_repo = device_repo
        self.timezone_offset_hours = timezone_offset_hours

    def resolve_time_range(
        self,
        range_key: str = "24h",
        start_str: str | None = None,
        end_str: str | None = None,
        now_utc: datetime | None = None,
    ) -> tuple[datetime, datetime, str]:
        """Resolve a range selector ('1h'|'6h'|'24h'|'7d'|'custom') into UTC bounds."""
        normalized = (range_key or "24h").strip().lower()
        end_dt = now_utc or utc_now()

        if normalized == "custom" and start_str and end_str:
            start_dt = parse_iso_utc(start_str)
            end_dt = parse_iso_utc(end_str)
            if start_dt > end_dt:
                raise ValueError("Thời gian bắt đầu phải nhỏ hơn thời gian kết thúc.")
            return start_dt, end_dt, "custom"

        if normalized not in _RANGE_DELTAS:
            normalized = "24h"
        start_dt = end_dt - _RANGE_DELTAS[normalized]
        return start_dt, end_dt, normalized

    def compute_safety_verdict(
        self,
        latest_readings: dict[str, SensorReading | ReadingPoint],
        rules_by_code: dict[str, AlertRule],
        open_incidents: list[AlertIncident],
        is_online: bool | None = None,
        stale_codes: set[str] | None = None,
    ) -> str:
        """Compute overall Vietnamese safety badge accounting for online/stale status."""
        if not latest_readings and not open_incidents:
            return "CHƯA CÓ DỮ LIỆU"

        for inc in open_incidents:
            if inc.severity in {AlertSeverity.DANGER, AlertSeverity.SPIKE}:
                return "NGUY HIỂM"

        if is_online is False:
            return "MẤT TÍN HIỆU"

        fresh_readings = {
            code: reading
            for code, reading in latest_readings.items()
            if not stale_codes or code not in stale_codes
        }
        for code, reading in fresh_readings.items():
            rule = rules_by_code.get(code)
            if rule and rule.enabled and reading.value >= rule.danger_threshold:
                return "NGUY HIỂM"

        for inc in open_incidents:
            if inc.severity == AlertSeverity.WARNING:
                return "CẢNH BÁO"

        for code, reading in fresh_readings.items():
            rule = rules_by_code.get(code)
            if rule and rule.enabled and reading.value >= rule.warning_threshold:
                return "CẢNH BÁO"

        # Only previously reporting channels can be stale. A missing optional
        # sensor must not prevent a healthy station from reporting normally.
        if not fresh_readings or any(
            code in rules_by_code and rules_by_code[code].enabled for code in stale_codes or ()
        ):
            return "MẤT TÍN HIỆU"

        return "AN TOÀN"

    def _choose_bucket_spec(
        self, start_utc: datetime, end_utc: datetime
    ) -> tuple[int, str, str]:
        """Return (bucket_minutes, strftime_fmt, human_label)."""
        hours = max(0.0, (end_utc - start_utc).total_seconds() / 3600.0)
        if hours <= 2.0:
            return 5, "%H:%M", "5 phút"
        if hours <= 8.0:
            return 15, "%H:%M", "15 phút"
        if hours <= 48.0:
            return 60, "%d/%m %H:00", "Theo giờ"
        return 1440, "%d/%m", "Theo ngày"

    def _bucket_key(
        self, dt_utc: datetime, bucket_minutes: int, fmt: str
    ) -> tuple[datetime, str]:
        local_dt = to_local(dt_utc, offset_hours=self.timezone_offset_hours)
        if bucket_minutes >= 1440:
            floored = local_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        elif bucket_minutes == 60:
            floored = local_dt.replace(minute=0, second=0, microsecond=0)
        else:
            floored_min = (local_dt.minute // bucket_minutes) * bucket_minutes
            floored = local_dt.replace(minute=floored_min, second=0, microsecond=0)
        return floored, floored.strftime(fmt)

    def compute_analytics(
        self,
        start_utc: datetime,
        end_utc: datetime,
        device_uid: str | None = None,
        range_key: str = "24h",
    ) -> dict:
        """Compute summary stats, downsampled series, buckets, anomalies, and correlation."""
        device_id: int | None = None
        if device_uid:
            device = self.device_repo.get_by_uid(device_uid)
            if device is None:
                return self._empty_payload(start_utc, end_utc, range_key)
            device_id = device.id

        sql_stats = self.reading_repo.get_sql_summary_stats(
            start_utc, end_utc, device_id=device_id
        )
        points_by_sensor_id = self.reading_repo.get_range_points(
            start_utc, end_utc, device_id=device_id
        )
        rules_by_code = {r.sensor_type.code: r for r in self.alert_repo.list_rules()}
        sensors_list = self.reading_repo.list_sensor_types()
        sensors_by_code: dict[str, SensorType] = {s.code: s for s in sensors_list}
        sensors_by_id: dict[int, SensorType] = {s.id: s for s in sensors_list}
        open_incidents = self.alert_repo.list_incidents(
            status="open",
            device_id=device_id,
            start_utc=start_utc,
            end_utc=end_utc,
            limit=50,
        )

        if not points_by_sensor_id:
            return self._empty_payload(start_utc, end_utc, range_key)

        grouped: dict[str, list[ReadingPoint]] = {}
        minute_buckets: dict[str, dict[datetime, list[float]]] = defaultdict(
            lambda: defaultdict(list)
        )
        bucket_minutes, bucket_fmt, bucket_granularity = self._choose_bucket_spec(
            start_utc, end_utc
        )
        time_buckets: dict[tuple[datetime, str], dict[str, list[float]]] = defaultdict(
            lambda: defaultdict(list)
        )

        total_readings = 0
        for sensor_type_id, pts in points_by_sensor_id.items():
            sensor_meta = sensors_by_id.get(sensor_type_id)
            if sensor_meta is None:
                continue
            code = sensor_meta.code
            grouped[code] = pts
            total_readings += len(pts)

            for r in pts:
                minute_key = r.recorded_at.replace(second=0, microsecond=0)
                minute_buckets[code][minute_key].append(r.value)

                b_dt, b_label = self._bucket_key(r.recorded_at, bucket_minutes, bucket_fmt)
                time_buckets[(b_dt, b_label)][code].append(r.value)

        active_codes = sorted(grouped.keys(), key=sensor_sort_key)
        summary_stats: dict[str, dict] = {}
        series: dict[str, dict] = {}
        anomalies: dict[str, list[dict]] = {}
        latest_in_range: dict[str, ReadingPoint] = {}

        for code in active_codes:
            s_readings = grouped[code]
            latest_in_range[code] = s_readings[-1]
            meta = sensors_by_code[code]
            rule = rules_by_code.get(code)
            s_sql = sql_stats.get(meta.id)

            vals = [r.value for r in s_readings]
            count = int(s_sql["count"]) if s_sql else len(vals)
            avg = float(s_sql["avg"]) if s_sql else (sum(vals) / count)
            min_val = float(s_sql["min"]) if s_sql else min(vals)
            max_val = float(s_sql["max"]) if s_sql else max(vals)

            sorted_vals = sorted(vals)
            variance = sum((v - avg) ** 2 for v in vals) / count
            std = math.sqrt(variance) if count >= 2 else 0.0
            p95 = _percentile(sorted_vals, 95.0)
            breach_count = (
                sum(1 for v in vals if v >= rule.danger_threshold)
                if rule is not None
                else 0
            )

            summary_stats[code] = {
                "code": code,
                "display_name": meta.display_name,
                "unit": meta.unit,
                "axis_group": meta.axis_group,
                "color": meta.color,
                "min": round(min_val, 2),
                "max": round(max_val, 2),
                "avg": round(avg, 2),
                "p95": round(p95, 2),
                "std": round(std, 2),
                "count": count,
                "breach_count": breach_count,
                "warning_threshold": rule.warning_threshold if rule else None,
                "danger_threshold": rule.danger_threshold if rule else None,
            }

            anomaly_indices: set[int] = set()
            sensor_anomalies: list[dict] = []
            if count >= 10 and std > 0.0:
                for idx, r in enumerate(s_readings):
                    z = (r.value - avg) / std
                    if abs(z) >= 3.0:
                        anomaly_indices.add(idx)
                        sensor_anomalies.append(
                            {
                                "timestamp_local": to_local_str(
                                    r.recorded_at, offset_hours=self.timezone_offset_hours
                                ),
                                "timestamp_utc": to_iso_utc(r.recorded_at),
                                "value": round(r.value, 2),
                                "z_score": round(z, 2),
                            }
                        )
            anomalies[code] = sensor_anomalies

            sampled = _downsample_preserving_peaks(s_readings, anomaly_indices, max_points=500)
            series[code] = {
                "display_name": meta.display_name,
                "unit": meta.unit,
                "axis_group": meta.axis_group,
                "color": meta.color,
                "timestamps_local": [
                    to_local_str(r.recorded_at, offset_hours=self.timezone_offset_hours)
                    for r in sampled
                ],
                "timestamps_utc": [to_iso_utc(r.recorded_at) for r in sampled],
                "values": [round(r.value, 2) for r in sampled],
            }

        # Sorted bucketed averages
        sorted_bucket_keys = sorted(time_buckets.keys(), key=lambda pair: pair[0])
        bucket_labels = [label for _, label in sorted_bucket_keys]
        bucket_series: dict[str, list[float | None]] = {c: [] for c in active_codes}
        for b_key in sorted_bucket_keys:
            per_sensor = time_buckets[b_key]
            for c in active_codes:
                vals_in_b = per_sensor.get(c)
                bucket_series[c].append(
                    round(sum(vals_in_b) / len(vals_in_b), 2) if vals_in_b else None
                )

        # Pairwise Pearson correlation matrix aligned by 1-minute averages
        correlation = None
        if len(active_codes) >= 2:
            minute_means = {
                c: {ts: sum(v) / len(v) for ts, v in minute_buckets[c].items()}
                for c in active_codes
            }
            matrix: list[list[float | None]] = []
            for c1 in active_codes:
                row_vals: list[float | None] = []
                for c2 in active_codes:
                    if c1 == c2:
                        row_vals.append(1.0)
                    else:
                        common_ts = sorted(
                            set(minute_means[c1].keys()) & set(minute_means[c2].keys())
                        )
                        xs = [minute_means[c1][ts] for ts in common_ts]
                        ys = [minute_means[c2][ts] for ts in common_ts]
                        row_vals.append(_pearson_r(xs, ys))
                matrix.append(row_vals)
            correlation = {
                "sensors": active_codes,
                "labels": [sensors_by_code[c].display_name for c in active_codes],
                "matrix": matrix,
            }

        verdict = self.compute_safety_verdict(
            latest_readings=latest_in_range,
            rules_by_code=rules_by_code,
            open_incidents=open_incidents,
        )

        return {
            "has_data": True,
            "range_key": range_key,
            "range_label": (
                f"{to_local_str(start_utc, '%d/%m/%Y %H:%M', self.timezone_offset_hours)} "
                f"→ {to_local_str(end_utc, '%d/%m/%Y %H:%M', self.timezone_offset_hours)}"
            ),
            "start_utc": to_iso_utc(start_utc),
            "end_utc": to_iso_utc(end_utc),
            "total_readings": total_readings,
            "sensors_order": active_codes,
            "safety_verdict": verdict,
            "summary_stats": summary_stats,
            "series": series,
            "anomalies": anomalies,
            "buckets": {
                "granularity": bucket_granularity,
                "labels": bucket_labels,
                "series": bucket_series,
            },
            "correlation": correlation,
        }

    def _empty_payload(
        self, start_utc: datetime, end_utc: datetime, range_key: str
    ) -> dict:
        return {
            "has_data": False,
            "range_key": range_key,
            "range_label": (
                f"{to_local_str(start_utc, '%d/%m/%Y %H:%M', self.timezone_offset_hours)} "
                f"→ {to_local_str(end_utc, '%d/%m/%Y %H:%M', self.timezone_offset_hours)}"
            ),
            "start_utc": to_iso_utc(start_utc),
            "end_utc": to_iso_utc(end_utc),
            "total_readings": 0,
            "sensors_order": [],
            "safety_verdict": "CHƯA CÓ DỮ LIỆU",
            "summary_stats": {},
            "series": {},
            "anomalies": {},
            "buckets": {"granularity": "Theo giờ", "labels": [], "series": {}},
            "correlation": None,
        }
