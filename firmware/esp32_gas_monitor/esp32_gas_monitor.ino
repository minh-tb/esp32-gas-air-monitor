#include <WiFi.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <math.h>
#include "secrets.h"

// ============================================================================
// CAU HINH CHAN CAM BIEN (ESP32 UNO R3 / D1 R32)
// Giu nguyen chan va he so hieu chuan tu prototype test.ino
// ============================================================================
#define PIN_MQ2   35  // Chan A2
#define PIN_MQ9   34  // Chan A3
#define PIN_MQ135 36  // Chan A4

// Bat cam bien bui min GP2Y1010AU0F tuy chon (0 = Tat, 1 = Bat)
#define ENABLE_PM25_SENSOR 0
#define PIN_PM25_LED       26  // Chan dieu khien LED IRED
#define PIN_PM25_VO        39  // ADC1_CH3 (SVN) - an toan khi dung chung Wi-Fi

const float DIVIDER_RATIO = 1.5; // Cau phan ap 3 dien tro 1k
const float VCC           = 5.0;

// He so R0 da hieu chuan theo mach thuc te
const float R0_MQ2   = 1.06;
const float R0_MQ9   = 1.08;
const float R0_MQ135 = 3.81;

const unsigned long PUSH_INTERVAL_MS        = 1000;
const unsigned long WIFI_RETRY_MS           = 10000;
const unsigned long WIFI_STARTUP_TIMEOUT_MS = 15000;
const float ADC_FAULT_LOW_MV                = 10.0;
const float ADC_FAULT_HIGH_MV               = 3250.0;

WebServer server(80);
unsigned long lastPushTime      = 0;
unsigned long lastWifiCheckTime = 0;
unsigned long postSuccessCount  = 0;
unsigned long postFailCount     = 0;

float readSensorVoltage(int pin) {
  long sumMv = 0;
  for (int i = 0; i < 10; i++) {
    sumMv += analogReadMilliVolts(pin);
    delay(2);
  }
  float avgMv = sumMv / 10.0;
  if (avgMv < ADC_FAULT_LOW_MV || avgMv > ADC_FAULT_HIGH_MV) {
    Serial.printf("[WARN] ADC pin %d ngoai dai binh thuong (%.1f mV) - kiem tra day cam bien!\n",
                  pin, avgMv);
  }
  float volt = (avgMv * DIVIDER_RATIO) / 1000.0;
  if (volt < 0.02) volt = 0.02;
  if (volt > 4.95) volt = 4.95;
  return volt;
}

float calculateRs(float volt) {
  return (VCC - volt) / volt;
}

float safeFloat(float val) {
  if (isnan(val) || isinf(val) || val < 0.0) return 0.0;
  return val;
}

float getMQ2_LPG_PPM(float volt) {
  return safeFloat(pow(10.0, (log10(calculateRs(volt) / R0_MQ2) - 1.272) / -0.464));
}

float getMQ9_CO_PPM(float volt) {
  return safeFloat(pow(10.0, (log10(calculateRs(volt) / R0_MQ9) - 1.341) / -0.483));
}

float getMQ135_CO2_PPM(float volt) {
  return safeFloat(400.0 + 116.602 * pow(calculateRs(volt) / R0_MQ135, -2.769));
}

#if ENABLE_PM25_SENSOR
float readPM25_Voltage() {
  digitalWrite(PIN_PM25_LED, LOW); // Bat LED hong ngoai (active LOW tren GP2Y1010)
  delayMicroseconds(280);
  uint32_t mv = analogReadMilliVolts(PIN_PM25_VO);
  delayMicroseconds(40);
  digitalWrite(PIN_PM25_LED, HIGH);
  delayMicroseconds(9680);
  float volt = (mv * DIVIDER_RATIO) / 1000.0;
  if (volt < 0.0) volt = 0.0;
  return volt;
}

float getPM25_ugm3(float volt) {
  // Cong thuc chuan GP2Y1010AU0F: dustDensity (mg/m3) = 0.17 * V - 0.1
  return safeFloat((0.17 * volt - 0.1) * 1000.0);
}
#endif

String buildTelemetryJson(
  float v2, float ppm2,
  float v9, float ppm9,
  float v135, float ppm135
#if ENABLE_PM25_SENSOR
  , float vPm25, float pm25
#endif
) {
  String json = "{";
  json += "\"device_id\":\"" + String(DEVICE_ID) + "\",";
  json += "\"location\":\"" + String(DEVICE_LOCATION) + "\",";
  json += "\"readings\":{";
  json += "\"mq2\":{\"value\":" + String(ppm2, 2) + ",\"voltage\":" + String(v2, 3) + "},";
  json += "\"mq9\":{\"value\":" + String(ppm9, 2) + ",\"voltage\":" + String(v9, 3) + "},";
  json += "\"mq135\":{\"value\":" + String(ppm135, 2) + ",\"voltage\":" + String(v135, 3) + "}";
#if ENABLE_PM25_SENSOR
  json += ",\"pm25\":{\"value\":" + String(pm25, 2) + ",\"voltage\":" + String(vPm25, 3) + "}";
#endif
  json += "}}";
  return json;
}

// Endpoint chan doan nhe /data giu lai de kiem tra nhanh tren mang noi bo
void handleDiagnosticData() {
  float v2   = readSensorVoltage(PIN_MQ2);
  float v9   = readSensorVoltage(PIN_MQ9);
  float v135 = readSensorVoltage(PIN_MQ135);
#if ENABLE_PM25_SENSOR
  float vPm  = readPM25_Voltage();
  String json = buildTelemetryJson(
    v2, getMQ2_LPG_PPM(v2),
    v9, getMQ9_CO_PPM(v9),
    v135, getMQ135_CO2_PPM(v135),
    vPm, getPM25_ugm3(vPm)
  );
#else
  String json = buildTelemetryJson(
    v2, getMQ2_LPG_PPM(v2),
    v9, getMQ9_CO_PPM(v9),
    v135, getMQ135_CO2_PPM(v135)
  );
#endif
  server.send(200, "application/json", json);
}

void ensureWifiConnected() {
  if (WiFi.status() == WL_CONNECTED) return;
  unsigned long now = millis();
  if (now - lastWifiCheckTime < WIFI_RETRY_MS) return;
  lastWifiCheckTime = now;
  Serial.println("[WiFi] Mat ket noi, dang thu ket noi lai...");
  WiFi.disconnect();
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
}

void pushReadingToServer() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[HTTP] Bo qua gui vi chua co Wi-Fi.");
    return;
  }

  float v2   = readSensorVoltage(PIN_MQ2);
  float v9   = readSensorVoltage(PIN_MQ9);
  float v135 = readSensorVoltage(PIN_MQ135);
  float ppm2   = getMQ2_LPG_PPM(v2);
  float ppm9   = getMQ9_CO_PPM(v9);
  float ppm135 = getMQ135_CO2_PPM(v135);

#if ENABLE_PM25_SENSOR
  float vPm  = readPM25_Voltage();
  float pm25 = getPM25_ugm3(vPm);
  String payload = buildTelemetryJson(v2, ppm2, v9, ppm9, v135, ppm135, vPm, pm25);
#else
  String payload = buildTelemetryJson(v2, ppm2, v9, ppm9, v135, ppm135);
#endif

  HTTPClient http;
  http.setTimeout(3000);
  if (!http.begin(SERVER_URL)) {
    Serial.println("[HTTP] Khong the khoi tao ket noi toi SERVER_URL.");
    postFailCount++;
    return;
  }

  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-API-Key", API_KEY);

  int httpCode = http.POST(payload);
  if (httpCode >= 200 && httpCode < 300) {
    postSuccessCount++;
    Serial.printf("[HTTP %d] OK #%lu | MQ2=%.1f MQ9=%.1f MQ135=%.1f\n",
                  httpCode, postSuccessCount, ppm2, ppm9, ppm135);
  } else if (httpCode > 0) {
    postFailCount++;
    String errBody = http.getString();
    Serial.printf("[HTTP %d] FAIL #%lu | %s\n",
                  httpCode, postFailCount, errBody.c_str());
  } else {
    postFailCount++;
    Serial.printf("[HTTP ERR] (%s) Fail #%lu\n",
                  http.errorToString(httpCode).c_str(), postFailCount);
  }
  http.end();
}

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
#if ENABLE_PM25_SENSOR
  pinMode(PIN_PM25_LED, OUTPUT);
  digitalWrite(PIN_PM25_LED, HIGH);
#endif
  delay(400);

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Dang ket noi WiFi");
  unsigned long wifiStart = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - wifiStart) < WIFI_STARTUP_TIMEOUT_MS) {
    delay(500);
    Serial.print(".");
  }
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("\n[WARN] WiFi startup timeout - tiep tuc chay va se tu ket noi lai.");
  }

  Serial.println("\n==========================================");
  Serial.print("ESP32 IP (Chan doan /data): http://");
  Serial.print(WiFi.localIP());
  Serial.println("/data");
  Serial.print("Dang day du lieu ve Flask: ");
  Serial.println(SERVER_URL);
  Serial.println("==========================================");

  server.on("/data", handleDiagnosticData);
  server.begin();
}

void loop() {
  server.handleClient();
  ensureWifiConnected();

  unsigned long now = millis();
  if (now - lastPushTime >= PUSH_INTERVAL_MS) {
    lastPushTime = now;
    pushReadingToServer();
  }
}
