"""
Keenetic (KeeneticOS / NDMS) - RCI, REST-обгортка над командами CLI.

Вхід (challenge-response): GET /auth -> 401 із заголовками X-NDM-Realm і X-NDM-Challenge,
POST /auth {"login", "password": sha256(challenge + md5(login:realm:password))}.
Читаємо:
    /rci/show/version          модель і версія
    /rci/show/ip/hotspot       зареєстровані хости: MAC, IP, hostname, name, active/link, ssid, rssi, port
    /rci/show/interface/stat   лічильники WAN (інтерфейс ISP або GigabitEthernet1)
"""

from __future__ import annotations

import hashlib
from typing import List, Optional, Tuple

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENT_TRAFFIC, CLIENTS, PORTS, WAN_COUNTERS, ClientInfo, DriverAuthError, DriverError,
    RouterDriver, normalize_mac, to_bytes,
)


def keenetic_password_hash(login: str, password: str, realm: str, challenge: str) -> str:
    md5 = hashlib.md5(f"{login}:{realm}:{password}".encode()).hexdigest()
    return hashlib.sha256((challenge + md5).encode()).hexdigest()


class KeeneticDriver(RouterDriver):
    name = "keenetic"
    title = "Keenetic (RCI)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS, WAN_COUNTERS, CLIENT_TRAFFIC})

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        if not self.username:
            self.username = "admin"

    def detect(self) -> bool:
        resp = self._get("/auth")
        return "X-NDM-Realm" in resp.headers or (resp.status_code == 200 and "ndm" in resp.text[:500].lower())

    def login(self) -> None:
        resp = self._get("/auth")
        if resp.status_code == 401:
            realm = resp.headers.get("X-NDM-Realm", "")
            challenge = resp.headers.get("X-NDM-Challenge", "")
            if not challenge:
                raise DriverError("no X-NDM-Challenge")
            answer = self._post("/auth", json={
                "login": self.username,
                "password": keenetic_password_hash(self.username, self.password, realm, challenge)})
            if answer.status_code != 200:
                raise DriverAuthError(f"HTTP {answer.status_code}")
        elif resp.status_code != 200:
            raise DriverError(f"HTTP {resp.status_code}")
        version = self._json(self._get("/rci/show/version"))
        if isinstance(version, dict):
            self.info = {"model": version.get("model") or version.get("description", ""),
                         "firmware": version.get("title") or version.get("release", "")}
        self._logged_in = True

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        data = self._json(self._get("/rci/show/ip/hotspot"))
        hosts = data.get("host", []) if isinstance(data, dict) else []
        result = []
        for h in hosts:
            mac = normalize_mac(h.get("mac", ""))
            if not mac:
                continue
            active = h.get("active")
            if active is None:                          # KeeneticOS 2.x/3.x: лише link
                active = h.get("link") == "up"
            if h.get("ssid"):
                port, medium = h.get("ssid", ""), "wifi"
            elif h.get("port"):
                port, medium = f"LAN {h['port']}", "wired"
            else:
                port, medium = "", "unknown"
            rssi = h.get("rssi")
            result.append(ClientInfo(
                mac=mac, ip=h.get("ip", "") if h.get("ip") != "0.0.0.0" else "",
                hostname=h.get("name") or h.get("hostname", ""), port_name=port, medium=medium,
                active=bool(active), signal_dbm=int(rssi) if isinstance(rssi, (int, float)) else None,
                # rxbytes / txbytes - з погляду роутера: txbytes (надіслано) = завантажено клієнтом
                rx_bytes=to_bytes(h.get("txbytes")), tx_bytes=to_bytes(h.get("rxbytes"))))
        return result

    def wan_counters(self) -> Optional[Tuple[int, int]]:
        self.ensure_login()
        for name in ("ISP", "GigabitEthernet1"):
            resp = self._get("/rci/show/interface/stat", params={"name": name})
            if resp.status_code == 404:
                continue
            data = self._json(resp)
            if isinstance(data, dict) and "rxbytes" in data:
                return int(data["rxbytes"]), int(data.get("txbytes", 0))
        return None
