#pragma once

// Sao chep file nay thanh "secrets.h" cung thu muc va dien thong tin cua ban.
// File "secrets.h" da duoc dua vao .gitignore de tranh lo mat khau Wi-Fi & API key.

#define WIFI_SSID       "TEN_WIFI_CUA_BAN"
#define WIFI_PASSWORD   "MAT_KHAU_WIFI"

// Dia chi IP LAN cua may tinh dang chay Flask (in ra khi chay `python run.py`)
#define SERVER_URL      "http://192.168.1.100:5000/api/v1/readings"
#define API_KEY         "dev-esp32-secret-key"

#define DEVICE_ID       "esp32-gas-01"
#define DEVICE_LOCATION "Phòng thí nghiệm"
