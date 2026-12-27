# System Architecture & UML Diagrams

## 1. High-Level System Architecture

```mermaid
flowchart LR
    ESP["ESP32 D1 R32<br/>MQ-2 / MQ-9 / MQ-135 (+ PM2.5)"] -->|"HTTP POST /api/v1/readings<br/>X-API-Key (1s)"| API["Flask REST API<br/>app/api/telemetry_routes.py"]
    SIM["tools/simulator.py<br/>(Live Demo Simulator)"] -->|"HTTP POST /api/v1/readings"| API
    API --> TS["TelemetryService"]
    TS --> REPO["Repositories<br/>(SQLAlchemy 2.x)"]
    REPO --> DB[("SQLite WAL<br/>(PostgreSQL-ready)")]
    TS --> AE["AlertEngine<br/>(Hysteresis + Spike)"]
    TS -->|"Dispatch after commit"| DISP["NotificationDispatcher"]
    DISP --> TG["TelegramNotifier"]
    WEB["Vietnamese Dark Dashboard<br/>Plotly.react + uirevision"] <-->|"GET /latest, /analytics,<br/>/incidents, /thresholds"| API
    WEB -->|"GET /reports/export"| REP["ReportService<br/>matplotlib DejaVu Sans<br/>PDF / PNG / CSV"]
```

## 2. Telemetry Ingestion Sequence

```mermaid
sequenceDiagram
    participant Node as ESP32 / Simulator
    participant API as Flask POST /api/v1/readings
    participant TS as TelemetryService
    participant DB as SQLite (WAL)
    participant AE as AlertEngine
    participant Thread as Daemon Thread (Telegram)

    Node->>API: POST JSON + X-API-Key
    API->>API: @require_api_key validation
    API->>TS: ingest(payload, async_notify=True)
    TS->>DB: Upsert Device & auto-register unknown SensorType
    TS->>DB: Batch insert SensorReading rows
    TS->>AE: Evaluate only newer samples per device and channel
    alt Danger / Escalation / Spike
        AE->>DB: Open or update AlertIncident
        AE-->>TS: Queue notification with incident ID
    else Safe (< 90% warning x2)
        AE->>DB: Resolve OPEN incident
    end
    TS->>DB: Commit transaction
    opt Notification allowed by cooldown or severity escalation
        TS-->>Thread: Start delivery after commit
        Note over Thread: Telegram POST with 3 second timeout
    end
    API-->>Node: HTTP 201 Created
    opt Confirmed delivery
        Thread->>DB: Record successful channel in a separate session
    end
```

## 3. Database ER Schema

```mermaid
erDiagram
    DEVICES ||--o{ SENSOR_READINGS : "emits"
    DEVICES ||--o{ ALERT_INCIDENTS : "triggers"
    SENSOR_TYPES ||--o{ SENSOR_READINGS : "classifies"
    SENSOR_TYPES ||--|| ALERT_RULES : "governed by"
    SENSOR_TYPES ||--o{ ALERT_INCIDENTS : "measured in"

    DEVICES {
        int id PK
        string device_uid UK
        string name
        string location
        datetime last_seen_at
        datetime created_at
    }
    SENSOR_TYPES {
        int id PK
        string code UK
        string display_name
        string unit
        string axis_group
        string color
        float r0_calibrated
    }
    SENSOR_READINGS {
        int id PK
        int device_id FK
        int sensor_type_id FK
        float value
        float raw_voltage
        datetime recorded_at
    }
    ALERT_RULES {
        int id PK
        int sensor_type_id FK
        float warning_threshold
        float danger_threshold
        float spike_delta_threshold
        int cooldown_seconds
        bool enabled
    }
    ALERT_INCIDENTS {
        int id PK
        int device_id FK
        int sensor_type_id FK
        string severity
        string status
        datetime started_at
        datetime ended_at
        float peak_value
        float threshold_at_trigger
        string notified_channels
        string message
    }
```

## 4. OOP Service & Notifier Class Diagram

```mermaid
classDiagram
    class BaseNotifier {
        <<abstract>>
        +string channel_name
        +is_configured() bool
        +send(title, body, severity) DeliveryResult
    }
    class TelegramNotifier {
        +string bot_token
        +string chat_id
        +send(title, body, severity) DeliveryResult
    }
    class NotificationDispatcher {
        +list~BaseNotifier~ notifiers
        +bool async_default
        +dispatch(...) tuple
        +send_test() list~DeliveryResult~
    }
    class AlertEngine {
        +evaluate(device, sensor_type, value, recorded_at) list
    }
    class TelemetryService {
        +ingest(payload, recorded_at, notify, async_notify) IngestResult
    }
    class AnalyticsService {
        +compute_analytics(start_utc, end_utc, device_uid, range_key) dict
    }
    class ChartService {
        +build_live_figure(...) dict
        +build_historical_figure(...) dict
    }
    class ReportService {
        +generate_pdf(...) bytes
        +generate_png(...) bytes
        +generate_csv(...) bytes
    }

    BaseNotifier <|-- TelegramNotifier
    NotificationDispatcher o-- BaseNotifier
    AlertEngine --> NotificationDispatcher
    TelemetryService --> AlertEngine
```
