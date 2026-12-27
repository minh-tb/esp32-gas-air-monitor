"""Headless matplotlib PDF/PNG report generator (DejaVu Sans) and UTF-8 BOM CSV export."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Iterator

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

matplotlib.rcParams["font.family"] = "sans-serif"
matplotlib.rcParams["font.sans-serif"] = ["DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False

from app.models import SensorReading
from app.utils.time_utils import to_local_str, utc_now

_VERDICT_COLORS = {
    "AN TOÀN": "#2e7d32",
    "CẢNH BÁO": "#ef6c00",
    "NGUY HIỂM": "#c62828",
    "CHƯA CÓ DỮ LIỆU": "#546e7a",
}


_CSV_HEADERS = [
    "thoi_gian_local",
    "thiet_bi",
    "ma_cam_bien",
    "ten_cam_bien",
    "gia_tri",
    "don_vi",
    "dien_ap_v",
]


class ReportService:
    """Generates downloadable Vietnamese PDF, PNG, and CSV analytics reports."""

    def __init__(self, timezone_offset_hours: int = 7) -> None:
        self.timezone_offset_hours = timezone_offset_hours

    def _reading_to_csv_row(self, reading: SensorReading) -> list[str]:
        return [
            to_local_str(reading.recorded_at, offset_hours=self.timezone_offset_hours) or "",
            reading.device.device_uid if reading.device else "",
            reading.sensor_type.code if reading.sensor_type else "",
            reading.sensor_type.display_name if reading.sensor_type else "",
            f"{reading.value:.2f}",
            reading.sensor_type.unit if reading.sensor_type else "",
            f"{reading.raw_voltage:.3f}" if reading.raw_voltage is not None else "",
        ]

    def _plot_time_series(self, ax, analytics_data: dict) -> None:
        if not analytics_data.get("has_data"):
            ax.text(
                0.5,
                0.5,
                "Chưa có dữ liệu cảm biến trong khoảng thời gian này",
                ha="center",
                va="center",
                fontsize=11,
                color="#555555",
            )
            ax.set_axis_off()
            return

        series = analytics_data["series"]
        stats = analytics_data["summary_stats"]
        order = analytics_data["sensors_order"]

        right_ax = None
        has_right = any(series[c]["axis_group"] == "right" for c in order)
        if has_right:
            right_ax = ax.twinx()

        lines = []
        labels = []
        for code in order:
            s_data = series[code]
            vals = s_data["values"]
            xs = list(range(len(vals)))
            target_ax = right_ax if (s_data["axis_group"] == "right" and right_ax) else ax
            (line,) = target_ax.plot(
                xs,
                vals,
                label=f"{s_data['display_name']} ({s_data['unit']})",
                color=s_data["color"],
                linewidth=1.6,
            )
            lines.append(line)
            labels.append(f"{code.upper()} ({s_data['unit']})")

            danger = stats[code].get("danger_threshold")
            if danger is not None:
                target_ax.axhline(
                    danger,
                    color=s_data["color"],
                    linestyle="--",
                    linewidth=0.9,
                    alpha=0.65,
                )

            # Readable sparse X tick labels
            if xs and target_ax is ax:
                ts_list = s_data["timestamps_local"]
                step = max(1, len(xs) // 6)
                tick_idx = list(range(0, len(xs), step))
                ax.set_xticks(tick_idx)
                ax.set_xticklabels(
                    [ts_list[i][11:16] if len(ts_list[i]) >= 16 else ts_list[i] for i in tick_idx],
                    fontsize=8,
                )

        ax.set_title("Biến thiên nồng độ khí & bụi theo thời gian", fontsize=11, fontweight="bold")
        ax.set_ylabel("LPG / CO / PM2.5 (ppm | µg/m³)", fontsize=9)
        ax.grid(True, linestyle=":", alpha=0.45)
        if right_ax is not None:
            right_ax.set_ylabel("CO₂ (ppm)", fontsize=9)
        if lines:
            ax.legend(lines, labels, loc="upper left", fontsize=8, framealpha=0.85)

    def _plot_bucket_bars(self, ax, analytics_data: dict) -> None:
        buckets = analytics_data.get("buckets", {})
        labels = buckets.get("labels", [])
        if not analytics_data.get("has_data") or not labels:
            ax.text(0.5, 0.5, "Chưa có dữ liệu trung bình theo khung giờ", ha="center", va="center")
            ax.set_axis_off()
            return

        order = [c for c in analytics_data["sensors_order"] if c != "mq135"]
        if not order:
            order = analytics_data["sensors_order"]

        x_positions = list(range(len(labels)))
        width = 0.8 / max(1, len(order))
        stats = analytics_data["summary_stats"]

        for idx, code in enumerate(order):
            vals = [v if v is not None else 0.0 for v in buckets["series"].get(code, [])]
            offset = [x + (idx - (len(order) - 1) / 2) * width for x in x_positions]
            ax.bar(
                offset,
                vals,
                width=width,
                label=f"{code.upper()} ({stats[code]['unit']})",
                color=stats[code]["color"],
                alpha=0.88,
            )

        step = max(1, len(labels) // 8)
        tick_idx = list(range(0, len(labels), step))
        ax.set_xticks(tick_idx)
        ax.set_xticklabels([labels[i] for i in tick_idx], rotation=20, ha="right", fontsize=8)
        ax.set_title(
            f"Trung bình theo khung thời gian ({buckets.get('granularity', '')})",
            fontsize=10,
            fontweight="bold",
        )
        ax.grid(True, axis="y", linestyle=":", alpha=0.4)
        ax.legend(fontsize=8)

    def _plot_correlation(self, ax, analytics_data: dict) -> None:
        corr = analytics_data.get("correlation")
        if not corr or len(corr.get("sensors", [])) < 2:
            ax.text(0.5, 0.5, "Cần >= 2 cảm biến để tính tương quan", ha="center", va="center")
            ax.set_axis_off()
            return

        sensors = [s.upper() for s in corr["sensors"]]
        raw_matrix = corr["matrix"]
        num_matrix = [[0.0 if v is None else float(v) for v in row] for row in raw_matrix]
        im = ax.imshow(num_matrix, cmap="RdBu", vmin=-1.0, vmax=1.0)
        ax.set_xticks(range(len(sensors)))
        ax.set_yticks(range(len(sensors)))
        ax.set_xticklabels(sensors, fontsize=9)
        ax.set_yticklabels(sensors, fontsize=9)
        for i, row in enumerate(raw_matrix):
            for j, val in enumerate(row):
                txt = f"{val:.2f}" if val is not None else "N/A"
                txt_color = "white" if (val is not None and abs(val) > 0.55) else "black"
                ax.text(j, i, txt, ha="center", va="center", color=txt_color, fontsize=9)
        ax.set_title("Ma trận tương quan Pearson giữa các cảm biến", fontsize=10, fontweight="bold")
        plt.colorbar(im, ax=ax, fraction=0.046, pad=0.04)

    def generate_pdf(
        self,
        analytics_data: dict,
        incidents: list[dict],
        device_info: dict,
        range_label: str,
    ) -> bytes:
        """Render a 2-page A4 landscape Vietnamese PDF report using DejaVu Sans."""
        buf = io.BytesIO()
        generated_local = to_local_str(utc_now(), offset_hours=self.timezone_offset_hours) or ""
        verdict = analytics_data.get("safety_verdict", "CHƯA CÓ DỮ LIỆU")
        verdict_color = _VERDICT_COLORS.get(verdict, "#546e7a")
        dev_label = (
            f"{device_info.get('name', 'Tất cả thiết bị')} "
            f"({device_info.get('device_uid', 'ALL')}) - {device_info.get('location', '')}"
        )

        with PdfPages(buf) as pdf:
            # Page 1: Header + Time-series + Summary Statistics Table
            fig1 = plt.figure(figsize=(11.69, 8.27))
            try:
                fig1.suptitle(
                    "BÁO CÁO GIÁM SÁT CHẤT LƯỢNG KHÔNG KHÍ & KHÍ GAS (IoT)",
                    fontsize=15,
                    fontweight="bold",
                    y=0.97,
                )
                fig1.text(
                    0.05,
                    0.915,
                    f"Thiết bị: {dev_label}   |   Khoảng thời gian: {range_label}\n"
                    f"Thời điểm xuất báo cáo (UTC+7): {generated_local}   |   "
                    f"Tổng số mẫu: {analytics_data.get('total_readings', 0)}",
                    fontsize=9.5,
                    color="#333333",
                )
                fig1.text(
                    0.95,
                    0.92,
                    f"ĐÁNH GIÁ: {verdict}",
                    fontsize=10.5,
                    fontweight="bold",
                    color="white",
                    ha="right",
                    bbox={"boxstyle": "round,pad=0.4", "facecolor": verdict_color, "edgecolor": "none"},
                )

                gs1 = fig1.add_gridspec(2, 1, height_ratios=[2.2, 1.3], top=0.86, bottom=0.06, left=0.07, right=0.93, hspace=0.32)
                ax_ts = fig1.add_subplot(gs1[0])
                self._plot_time_series(ax_ts, analytics_data)

                ax_tbl = fig1.add_subplot(gs1[1])
                ax_tbl.set_axis_off()
                stats = analytics_data.get("summary_stats", {})
                if stats:
                    headers = [
                        "Cảm biến",
                        "Đơn vị",
                        "Min",
                        "Trung bình",
                        "P95",
                        "Max",
                        "Số mẫu",
                        "Vượt ngưỡng",
                    ]
                    rows = []
                    for code in analytics_data["sensors_order"]:
                        st = stats[code]
                        rows.append(
                            [
                                st["display_name"],
                                st["unit"],
                                f"{st['min']:.1f}",
                                f"{st['avg']:.1f}",
                                f"{st['p95']:.1f}",
                                f"{st['max']:.1f}",
                                str(st["count"]),
                                str(st["breach_count"]),
                            ]
                        )
                    table = ax_tbl.table(
                        cellText=rows,
                        colLabels=headers,
                        loc="center",
                        cellLoc="center",
                    )
                    table.auto_set_font_size(False)
                    table.set_fontsize(8.5)
                    table.scale(1.0, 1.45)
                    for (r, _c), cell in table.get_celld().items():
                        if r == 0:
                            cell.set_facecolor("#263238")
                            cell.set_text_props(color="white", fontweight="bold")
                    ax_tbl.set_title("Bảng thống kê tổng hợp chỉ số cảm biến", fontsize=10.5, fontweight="bold", pad=6)
                else:
                    ax_tbl.text(0.5, 0.5, "Không có số liệu thống kê để hiển thị.", ha="center", va="center")

                pdf.savefig(fig1)
            finally:
                plt.close(fig1)

            # Page 2: Bucketed Bars + Correlation Heatmap + Incidents Table
            fig2 = plt.figure(figsize=(11.69, 8.27))
            try:
                fig2.suptitle(
                    "PHÂN TÍCH XU HƯỚNG, TƯƠNG QUAN & NHẬT KÝ CẢNH BÁO",
                    fontsize=14,
                    fontweight="bold",
                    y=0.96,
                )
                gs2 = fig2.add_gridspec(2, 2, height_ratios=[1.4, 1.2], top=0.88, bottom=0.06, left=0.06, right=0.95, hspace=0.35, wspace=0.25)

                ax_bar = fig2.add_subplot(gs2[0, 0])
                self._plot_bucket_bars(ax_bar, analytics_data)

                ax_corr = fig2.add_subplot(gs2[0, 1])
                self._plot_correlation(ax_corr, analytics_data)

                ax_inc = fig2.add_subplot(gs2[1, :])
                ax_inc.set_axis_off()
                if incidents:
                    inc_headers = [
                        "Bắt đầu (UTC+7)",
                        "Cảm biến",
                        "Mức độ",
                        "Trạng thái",
                        "Đỉnh đo",
                        "Kênh thông báo",
                        "Nội dung",
                    ]
                    inc_rows = []
                    for inc in incidents[:8]:
                        inc_rows.append(
                            [
                                inc.get("started_at_local", ""),
                                inc.get("sensor_code", "").upper(),
                                inc.get("severity", ""),
                                inc.get("status", ""),
                                f"{inc.get('peak_value', 0):.1f}",
                                inc.get("notified_channels") or "-",
                                (inc.get("message") or "")[:48],
                            ]
                        )
                    inc_table = ax_inc.table(
                        cellText=inc_rows,
                        colLabels=inc_headers,
                        loc="center",
                        cellLoc="center",
                    )
                    inc_table.auto_set_font_size(False)
                    inc_table.set_fontsize(8)
                    inc_table.scale(1.0, 1.35)
                    for (r, _c), cell in inc_table.get_celld().items():
                        if r == 0:
                            cell.set_facecolor("#263238")
                            cell.set_text_props(color="white", fontweight="bold")
                    ax_inc.set_title("Nhật ký sự cố cảnh báo gần nhất", fontsize=10.5, fontweight="bold", pad=6)
                else:
                    ax_inc.text(
                        0.5,
                        0.5,
                        "Không ghi nhận sự cố cảnh báo nào trong hệ thống.",
                        ha="center",
                        va="center",
                        fontsize=10.5,
                        color="#2e7d32",
                    )

                pdf.savefig(fig2)
            finally:
                plt.close(fig2)

        buf.seek(0)
        return buf.getvalue()

    def generate_png(
        self,
        analytics_data: dict,
        incidents: list[dict],
        device_info: dict,
        range_label: str,
    ) -> bytes:
        """Render a 2x2 executive summary PNG chart at 150 DPI using DejaVu Sans."""
        buf = io.BytesIO()
        verdict = analytics_data.get("safety_verdict", "CHƯA CÓ DỮ LIỆU")
        fig = plt.figure(figsize=(14, 8))
        try:
            fig.suptitle(
                f"TỔNG QUAN CHẤT LƯỢNG KHÔNG KHÍ & KHÍ GAS  •  Trạng thái: {verdict}\n"
                f"Thiết bị: {device_info.get('device_uid', 'ALL')}  |  {range_label}",
                fontsize=12.5,
                fontweight="bold",
                y=0.97,
            )
            gs = fig.add_gridspec(2, 2, top=0.87, bottom=0.07, left=0.06, right=0.95, hspace=0.34, wspace=0.25)

            ax1 = fig.add_subplot(gs[0, 0])
            self._plot_time_series(ax1, analytics_data)

            ax2 = fig.add_subplot(gs[0, 1])
            self._plot_bucket_bars(ax2, analytics_data)

            ax3 = fig.add_subplot(gs[1, 0])
            self._plot_correlation(ax3, analytics_data)

            ax4 = fig.add_subplot(gs[1, 1])
            ax4.set_axis_off()
            lines = ["TÓM TẮT THỐNG KÊ & CẢNH BÁO", "-" * 42]
            stats = analytics_data.get("summary_stats", {})
            if stats:
                for code in analytics_data["sensors_order"]:
                    st = stats[code]
                    lines.append(
                        f"• {code.upper()}: TB {st['avg']:.1f} | P95 {st['p95']:.1f} | "
                        f"Max {st['max']:.1f} {st['unit']} (Vượt: {st['breach_count']})"
                    )
            else:
                lines.append("• Chưa có dữ liệu đo trong khoảng thời gian.")
            lines.append("")
            lines.append(f"Sự cố ghi nhận: {len(incidents)} sự kiện")
            for inc in incidents[:4]:
                lines.append(
                    f"  - [{inc.get('severity')}] {inc.get('sensor_code', '').upper()} "
                    f"({inc.get('peak_value', 0):.1f}) lúc {inc.get('started_at_local', '')}"
                )
            ax4.text(
                0.02,
                0.95,
                "\n".join(lines),
                va="top",
                ha="left",
                fontsize=9.5,
                bbox={"boxstyle": "round,pad=0.6", "facecolor": "#f5f5f5", "edgecolor": "#cccccc"},
            )

            fig.savefig(buf, format="png", dpi=150)
        finally:
            plt.close(fig)

        buf.seek(0)
        return buf.getvalue()

    def generate_csv(self, readings: list[SensorReading]) -> bytes:
        """Export readings as UTF-8 BOM CSV with Vietnamese headers for Excel."""
        text_buf = io.StringIO()
        writer = csv.writer(text_buf)
        writer.writerow(_CSV_HEADERS)
        for r in readings:
            writer.writerow(self._reading_to_csv_row(r))
        return text_buf.getvalue().encode("utf-8-sig")

    def stream_csv(self, reading_batches: Iterable[list[SensorReading]]) -> Iterator[bytes]:
        """Yield UTF-8 BOM CSV header and rows incrementally across DB batches."""
        header_buf = io.StringIO()
        csv.writer(header_buf).writerow(_CSV_HEADERS)
        yield header_buf.getvalue().encode("utf-8-sig")

        for batch in reading_batches:
            if not batch:
                continue
            chunk_buf = io.StringIO()
            writer = csv.writer(chunk_buf)
            for r in batch:
                writer.writerow(self._reading_to_csv_row(r))
            yield chunk_buf.getvalue().encode("utf-8")
