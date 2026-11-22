# Hệ Thống Giám Sát Chất Lượng Không Khí & Khí Gas IoT

Đồ án môn học Python (UIT) nâng cấp từ prototype ESP32 standalone (`test/test.ino`) thành hệ thống **IoT Python Backend + SQLite/PostgreSQL + Phân tích & Cảnh báo + Plotly/matplotlib**.

## Tính năng chính

- **Thu thập dữ liệu qua REST API (`Flask`):** ESP32 đọc các cảm biến khí **MQ-2 (LPG)**, **MQ-9 (CO)**, **MQ-135 (CO₂)** (và tùy chọn **GP2Y1010AU0F PM2.5**) mỗi 1 giây và gửi JSON qua `HTTP POST /api/v1/readings` bảo vệ bằng `X-API-Key`.
- **Lưu trữ chuẩn hóa (`SQLAlchemy 2.x` + `SQLite WAL`):** Sẵn sàng chuyển sang PostgreSQL qua biến `DATABASE_URL`; tự động đăng ký động khi gắn thêm cảm biến mới (nhiệt độ, độ ẩm...) mà không cần sửa schema.
- **Dashboard Web tiếng Việt giao diện tối (100% Offline):** Phục vụ `plotly.min.js` trực tiếp từ gói Python (`/vendor/plotly.min.js`) không cần CDN; cập nhật mượt mỗi 1 giây bằng `Plotly.react()` kết hợp `uirevision` để giữ nguyên zoom/pan.
- **Phân tích thống kê & phát hiện bất thường:** Tính `Min / TB / P95 / Max`, gộp dữ liệu theo khung thời gian, ma trận tương quan **Pearson**, và phát hiện điểm ngoại lai **Z-Score (`|Z| >= 3`)**.
- **Hệ thống cảnh báo thông minh:** Hỗ trợ ngưỡng `WARNING` / `DANGER`, độ trễ chống nhiễu (hysteresis 2 mẫu dưới 90%), phát hiện tăng đột biến trong 15 giây (`SPIKE`), lưu lịch sử sự cố, và gửi thông báo khẩn cấp qua **Telegram Bot** trên **daemon thread** nền để không làm nghẽn chu kỳ 1 giây của ESP32.
- **Xuất báo cáo 1-click (`matplotlib` + `DejaVu Sans`):** Xuất **PDF (2 trang A4)**, **PNG (2×2 tổng quan)** hiển thị chuẩn dấu tiếng Việt & `µg/m³`, cùng file **CSV (UTF-8 BOM)** mở trực tiếp bằng Excel.

## Hướng dẫn chạy nhanh (Quickstart)

Từ thư mục gốc của dự án:

### 1. Cài đặt thư viện
```powershell
..\.jpyvenv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Tạo cấu hình `.env` (tùy chọn Telegram Bot)
```powershell
copy .env.example .env
```

### 3. Tạo dữ liệu lịch sử mẫu 48 giờ (nên chạy trước khi demo)
```powershell
d:\UIT_Doc\Python\.jpyvenv\Scripts\python.exe tools\seed_data.py --hours 48 --reset
```
*(Thêm `--include-pm25` nếu muốn mô phỏng cả cảm biến bụi PM2.5.)*

### 4. Khởi động máy chủ Flask
```powershell
d:\UIT_Doc\Python\.jpyvenv\Scripts\python.exe run.py
```
Mở trình duyệt tại `http://127.0.0.1:5000`. Địa chỉ IP LAN để nạp vào ESP32 `secrets.h` sẽ được in trực tiếp trên terminal.

### 5. Chạy bộ giả lập ESP32 (khi chưa cắm mạch thật)
```powershell
d:\UIT_Doc\Python\.jpyvenv\Scripts\python.exe tools\simulator.py --mode cycle --include-pm25
```
Các chế độ hỗ trợ: `normal`, `leak`, `co_spike`, `poor_air`, `cycle`.

### 6. Chạy kiểm thử đơn vị (`pytest`)
```powershell
d:\UIT_Doc\Python\.jpyvenv\Scripts\python.exe -m pytest tests -v
```

## Tham khảo API chính (`/api/v1/*`)

| Phương thức | Endpoint | Mô tả |
|---|---|---|
| `POST` | `/api/v1/readings` | Nhận dữ liệu cảm biến từ ESP32 (yêu cầu header `X-API-Key`) |
| `GET` | `/api/v1/latest` | Giá trị mới nhất, trạng thái Online/Offline, cảnh báo đang mở, đồ thị live |
| `GET` | `/api/v1/analytics?range=24h` | Thống kê, phân vị P95, Z-score, tương quan Pearson, đồ thị Plotly |
| `GET` / `PUT` | `/api/v1/thresholds` | Xem & cập nhật ngưỡng Warning / Danger / Spike / Cooldown |
| `GET` | `/api/v1/incidents` | Lịch sử sự cố (`status=all\|open\|resolved`) |
| `POST` | `/api/v1/alerts/test` | Gửi thử thông báo tới Telegram Bot |
| `GET` | `/api/v1/reports/export?format=pdf\|png\|csv` | Tải báo cáo PDF / PNG / CSV |
| `GET` | `/api/v1/health` | Kiểm tra trạng thái DB và cấu hình kênh thông báo |

## Tài liệu bổ sung cho báo cáo môn học
- [Kiến trúc hệ thống & Sơ đồ Mermaid (UML / ER / Sequence)](docs/architecture.md)
- [Hướng dẫn nối dây ESP32 & Kịch bản Demo Hotspot](docs/wiring_and_setup.md)
- [Đặc tả thiết kế chi tiết](docs/design_spec.md)
