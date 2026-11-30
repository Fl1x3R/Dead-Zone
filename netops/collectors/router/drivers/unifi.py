"""
UniFi Network - API контролера.

Два варіанти:
    класичний контролер (порт 8443)  POST /api/login,       GET /api/s/<site>/stat/sta
    UniFi OS (UDM, UCG, Cloud Key 2) POST /api/auth/login,  GET /proxy/network/api/s/<site>/stat/sta
                                     (+ заголовок X-CSRF-Token з відповіді на вхід)
Ознака без входу: GET /status або /proxy/network/status -> {"meta": {"rc": "ok", "server_version": ...}}.
Лише читання; бажано окремий локальний обліковий запис з роллю «тільки перегляд».
"""

from __future__ import annotations

from typing import List, Optional

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENT_TRAFFIC, CLIENTS, PORTS, ClientInfo, DriverAuthError, DriverError, RouterDriver,
    normalize_mac, to_bytes,
)


class UnifiDriver(RouterDriver):
    name = "unifi"
    title = "UniFi Network"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS, CLIENT_TRAFFIC})
    default_scheme = "https"

    def __init__(self, *args, site: str = "default", **kw) -> None:
        explicit = kw.get("base_url")
        super().__init__(*args, **kw)
        self.site = site
        self._prefix: Optional[str] = None        # "" (класичний) або "/proxy/network" (UniFi OS)
        # Без явної адреси пробуємо і консоль UniFi OS (443), і класичний контролер (8443)
        self._bases = [self.base_url] if explicit else [f"https://{self.host}", f"https://{self.host}:8443"]

    def detect(self) -> bool:
        for base in self._bases:
            self.base_url = base
            for prefix in ("/proxy/network", ""):
                try:
                    resp = self._get(f"{prefix}/status")
                except DriverError:
                    break                              # порт закритий - наступна адреса
                if resp.status_code != 200:
                    continue
                try:
                    meta = resp.json().get("meta", {})
                except (ValueError, AttributeError):
                    continue
                if "server_version" in meta or meta.get("rc") == "ok":
                    self._prefix = prefix
                    self.info = {"firmware": meta.get("server_version", "")}
                    return True
        return False

    def login(self) -> None:
        if self._prefix is None and not self.detect():
            raise DriverError("UniFi controller not found")
        path = "/api/auth/login" if self._prefix else "/api/login"
        resp = self._post(path, json={"username": self.username, "password": self.password})
        if resp.status_code in (400, 401, 403):
            raise DriverAuthError(f"HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise DriverError(f"HTTP {resp.status_code}")
        token = resp.headers.get("X-CSRF-Token") or resp.headers.get("x-csrf-token")
        if token:
            self.session.headers["X-CSRF-Token"] = token
        self._logged_in = True

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        data = self._json(self._get(f"{self._prefix}/api/s/{self.site}/stat/sta"))
        if not isinstance(data, dict) or data.get("meta", {}).get("rc") != "ok":
            raise DriverError("unexpected stat/sta answer")
        result = []
        for sta in data.get("data", []):
            mac = normalize_mac(sta.get("mac", ""))
            if not mac:
                continue
            wired = bool(sta.get("is_wired"))
            if wired:
                port = f"{sta.get('last_uplink_name') or 'switch'} #{sta['sw_port']}" if sta.get("sw_port") \
                    else (sta.get("last_uplink_name") or "")
            else:
                port = sta.get("essid", "")
            signal = sta.get("signal")
            result.append(ClientInfo(
                mac=mac, ip=sta.get("ip", ""), hostname=sta.get("name") or sta.get("hostname", ""),
                port_name=port, medium="wired" if wired else "wifi",
                signal_dbm=int(signal) if isinstance(signal, (int, float)) and not wired else None,
                # tx_bytes / rx_bytes - з погляду точки доступу: tx (надіслано) = завантажено клієнтом
                rx_bytes=to_bytes(sta.get("tx_bytes")), tx_bytes=to_bytes(sta.get("rx_bytes"))))
        return result
