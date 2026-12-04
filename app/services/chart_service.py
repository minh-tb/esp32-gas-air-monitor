"""Server-side Plotly figure builder with dark theme and uirevision preservation."""

from __future__ import annotations

import json
from collections import defaultdict

import plotly.graph_objects as go

from app.models import AlertRule, SensorReading, SensorType
from app.utils.time_utils import to_local_str

_CANONICAL_ORDER = {"mq2": 0, "mq9": 1, "mq135": 2, "pm25": 3}


def _sensor_sort_key(code: str) -> tuple[int, str]:
    return (_CANONICAL_ORDER.get(code, 99), code)


def _base_dark_layout(uirevision: str, height: int = 410) -> dict:
    return {
        "paper_bgcolor": "#131c2b",
        "plot_bgcolor": "#0f1724",
        "font": {
            "color": "#cbd5e1",
            "family": "IBM Plex Sans, Segoe UI, system-ui, -apple-system, sans-serif",
            "size": 12,
        },
        "margin": {"l": 58, "r": 62, "t": 40, "b": 44},
        "height": height,
        "hovermode": "x unified",
        "hoverlabel": {
            "bgcolor": "#172234",
            "bordercolor": "#2b3b54",
            "font": {"color": "#f1f5f9", "size": 12},
        },
        "uirevision": uirevision,
        "legend": {
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.02,
            "xanchor": "left",
            "x": 0.0,
            "bgcolor": "rgba(19, 28, 43, 0.8)",
        },
        "xaxis": {
            "gridcolor": "rgba(148, 163, 184, 0.12)",
            "linecolor": "#233148",
            "zeroline": False,
        },
    }


class ChartService:
    """Builds JSON-serializable Plotly figures for live and historical views."""

    def __init__(self, timezone_offset_hours: int = 7) -> None:
        self.timezone_offset_hours = timezone_offset_hours

    @staticmethod
    def _to_dict(fig: go.Figure) -> dict:
        return json.loads(fig.to_json())

    @staticmethod
    def _empty_annotation(text: str) -> list[dict]:
        return [
            {
                "text": text,
                "xref": "paper",
                "yref": "paper",
                "x": 0.5,
                "y": 0.5,
                "showarrow": False,
                "font": {"size": 15, "color": "#888888"},
            }
        ]

    def build_live_figure(
        self,
        window_readings: list[SensorReading],
        sensors_by_code: dict[str, SensorType],
        rules_by_code: dict[str, AlertRule],
    ) -> dict:
        """Build the dual-axis rolling live chart with uirevision='live-monitor-v1'."""
        fig = go.Figure()
        grouped: dict[str, list[SensorReading]] = defaultdict(list)
        for r in window_readings:
            grouped[r.sensor_type.code].append(r)

        active_codes = sorted(grouped.keys(), key=_sensor_sort_key)
        has_right_axis = any(
            sensors_by_code.get(c) and sensors_by_code[c].axis_group == "right"
            for c in active_codes
        )

        shapes: list[dict] = []
        for code in active_codes:
            meta = sensors_by_code[code]
            rows = grouped[code]
            use_right = meta.axis_group == "right"
            fig.add_trace(
                go.Scatter(
                    x=[
                        to_local_str(r.recorded_at, "%H:%M:%S", self.timezone_offset_hours)
                        for r in rows
                    ],
                    y=[round(r.value, 2) for r in rows],
                    name=f"{meta.display_name} ({meta.unit})",
                    mode="lines+markers",
                    line={"color": meta.color, "width": 2.4},
                    marker={"size": 5},
                    yaxis="y2" if use_right else "y",
                )
            )
            rule = rules_by_code.get(code)
            if rule and rule.enabled:
                shapes.append(
                    {
                        "type": "line",
                        "xref": "paper",
                        "x0": 0,
                        "x1": 1,
                        "yref": "y2" if use_right else "y",
                        "y0": rule.danger_threshold,
                        "y1": rule.danger_threshold,
                        "line": {"color": meta.color, "width": 1.2, "dash": "dash"},
                        "opacity": 0.55,
                    }
                )

        layout = _base_dark_layout("live-monitor-v1", height=410)
        layout["yaxis"] = {
            "title": "LPG / CO / PM2.5 (ppm | µg/m³)",
            "gridcolor": "#262626",
            "zeroline": False,
            "rangemode": "tozero",
        }
        if has_right_axis:
            layout["yaxis2"] = {
                "title": "CO₂ / Không khí (ppm)",
                "overlaying": "y",
                "side": "right",
                "showgrid": False,
                "zeroline": False,
                "rangemode": "tozero",
            }
        layout["shapes"] = shapes
        if not active_codes:
            layout["annotations"] = self._empty_annotation(
                "Đang chờ dữ liệu từ ESP32 hoặc bộ giả lập..."
            )

        fig.update_layout(**layout)
        return self._to_dict(fig)

    def build_historical_figure(self, analytics_data: dict, range_key: str) -> dict:
        """Build historical trend chart with danger thresholds and Z-score anomalies."""
        fig = go.Figure()
        uirevision = f"history-{range_key}"

        if not analytics_data.get("has_data"):
            layout = _base_dark_layout(uirevision, height=400)
            layout["yaxis"] = {"gridcolor": "#262626", "rangemode": "tozero"}
            layout["annotations"] = self._empty_annotation(
                "Chưa có dữ liệu lịch sử trong khoảng thời gian đã chọn"
            )
            fig.update_layout(**layout)
            return self._to_dict(fig)

        series = analytics_data["series"]
        stats = analytics_data["summary_stats"]
        anomalies = analytics_data["anomalies"]
        order = analytics_data["sensors_order"]

        has_right_axis = any(
            series[c]["axis_group"] == "right" for c in order if c in series
        )
        shapes: list[dict] = []

        for code in order:
            s_data = series[code]
            use_right = s_data["axis_group"] == "right"
            fig.add_trace(
                go.Scatter(
                    x=s_data["timestamps_local"],
                    y=s_data["values"],
                    name=f"{s_data['display_name']} ({s_data['unit']})",
                    mode="lines",
                    line={"color": s_data["color"], "width": 2.1},
                    yaxis="y2" if use_right else "y",
                )
            )

            sensor_anoms = anomalies.get(code, [])
            if sensor_anoms:
                fig.add_trace(
                    go.Scatter(
                        x=[a["timestamp_local"] for a in sensor_anoms],
                        y=[a["value"] for a in sensor_anoms],
                        name=f"Bất thường {code.upper()} (|Z|≥3)",
                        mode="markers",
                        marker={
                            "color": "#ff1744",
                            "size": 9,
                            "symbol": "diamond",
                            "line": {"color": "#ffffff", "width": 1},
                        },
                        yaxis="y2" if use_right else "y",
                    )
                )

            danger = stats.get(code, {}).get("danger_threshold")
            if danger is not None:
                shapes.append(
                    {
                        "type": "line",
                        "xref": "paper",
                        "x0": 0,
                        "x1": 1,
                        "yref": "y2" if use_right else "y",
                        "y0": danger,
                        "y1": danger,
                        "line": {"color": s_data["color"], "width": 1.1, "dash": "dot"},
                        "opacity": 0.5,
                    }
                )

        layout = _base_dark_layout(uirevision, height=400)
        layout["yaxis"] = {
            "title": "LPG / CO / PM2.5",
            "gridcolor": "#262626",
            "zeroline": False,
            "rangemode": "tozero",
        }
        if has_right_axis:
            layout["yaxis2"] = {
                "title": "CO₂ (ppm)",
                "overlaying": "y",
                "side": "right",
                "showgrid": False,
                "zeroline": False,
                "rangemode": "tozero",
            }
        layout["shapes"] = shapes
        fig.update_layout(**layout)
        return self._to_dict(fig)

    def build_bucket_bar_figure(self, analytics_data: dict) -> dict:
        """Build grouped time-bucketed average bar chart."""
        fig = go.Figure()
        layout = _base_dark_layout("bucket-bars-v1", height=340)

        if not analytics_data.get("has_data") or not analytics_data["buckets"]["labels"]:
            layout["yaxis"] = {"gridcolor": "#262626"}
            layout["annotations"] = self._empty_annotation("Chưa đủ dữ liệu để gộp theo khung giờ")
            fig.update_layout(**layout)
            return self._to_dict(fig)

        buckets = analytics_data["buckets"]
        stats = analytics_data["summary_stats"]
        labels = buckets["labels"]
        order = analytics_data["sensors_order"]
        has_right_axis = any(
            stats[c]["axis_group"] == "right" for c in order if c in stats
        )

        for code in order:
            meta = stats[code]
            use_right = meta["axis_group"] == "right"
            fig.add_trace(
                go.Bar(
                    x=labels,
                    y=buckets["series"].get(code, []),
                    name=f"{code.upper()} TB",
                    marker_color=meta["color"],
                    yaxis="y2" if use_right else "y",
                    offsetgroup=code,
                )
            )

        layout["barmode"] = "group"
        layout["yaxis"] = {
            "title": "Giá trị TB (trục trái)",
            "gridcolor": "#262626",
            "rangemode": "tozero",
        }
        if has_right_axis:
            layout["yaxis2"] = {
                "title": "CO₂ TB (ppm)",
                "overlaying": "y",
                "side": "right",
                "showgrid": False,
                "rangemode": "tozero",
            }
        fig.update_layout(**layout)
        return self._to_dict(fig)

    def build_correlation_heatmap(self, analytics_data: dict) -> dict:
        """Build pairwise Pearson correlation matrix heatmap."""
        fig = go.Figure()
        layout = _base_dark_layout("corr-heatmap-v1", height=340)
        layout["hovermode"] = "closest"

        corr = analytics_data.get("correlation")
        if not corr or len(corr.get("sensors", [])) < 2:
            layout["annotations"] = self._empty_annotation(
                "Cần ít nhất 2 cảm biến hoạt động đồng thời để tính tương quan"
            )
            fig.update_layout(**layout)
            return self._to_dict(fig)

        short_labels = [s.upper() for s in corr["sensors"]]
        z_vals = corr["matrix"]
        text_matrix = [
            [f"{v:.2f}" if v is not None else "N/A" for v in row] for row in z_vals
        ]

        fig.add_trace(
            go.Heatmap(
                z=z_vals,
                x=short_labels,
                y=short_labels,
                zmin=-1.0,
                zmax=1.0,
                colorscale="RdBu",
                text=text_matrix,
                texttemplate="%{text}",
                colorbar={"title": "r"},
            )
        )
        layout["yaxis"] = {"autorange": "reversed"}
        fig.update_layout(**layout)
        return self._to_dict(fig)
