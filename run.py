"""Entry point for running the IoT Gas Monitoring Flask server."""

from __future__ import annotations

import socket

from app import create_app
from app.config import DevelopmentConfig


def _detect_lan_ips() -> list[str]:
    """Best-effort detection of non-loopback IPv4 addresses for ESP32 hotspot setup."""
    ips: set[str] = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ips.add(sock.getsockname()[0])
    except OSError:
        pass

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            addr = info[4][0]
            if not addr.startswith("127."):
                ips.add(addr)
    except OSError:
        pass

    return sorted(ips)


def main() -> None:
    app = create_app(DevelopmentConfig)
    host = app.config["FLASK_HOST"]
    port = app.config["FLASK_PORT"]
    debug = app.config["FLASK_DEBUG"]

    print("=" * 64)
    print("  IOT AIR QUALITY & GAS SAFETY MONITORING SERVER")
    print("=" * 64)
    print(f"  Dashboard (Local):   http://127.0.0.1:{port}/")
    for ip in _detect_lan_ips():
        print(f"  Dashboard (LAN/WiFi): http://{ip}:{port}/")
        print(f"  ESP32 SERVER_URL:     http://{ip}:{port}/api/v1/readings")
    print("=" * 64)

    app.run(host=host, port=port, debug=debug, use_reloader=debug, threaded=True)


if __name__ == "__main__":
    main()
