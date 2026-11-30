"""
MikroTik RouterOS 7 - офіційний REST API (https://help.mikrotik.com/docs/display/ROS/REST+API).

Потрібна служба www або www-ssl і користувач з правом read. Читаємо:
    /rest/system/resource                       модель, версія
    /rest/ip/dhcp-server/lease                  IP, MAC, host-name
    /rest/interface/bridge/host                 порт моста, де видно MAC (on-interface)
    /rest/interface/wifi/registration-table     Wi-Fi клієнти (RouterOS 7.13+, пакет wifi)
    /rest/interface/wireless/registration-table Wi-Fi клієнти (старий пакет wireless)
    /rest/ip/route + /rest/interface            лічильники WAN (інтерфейс маршруту за замовчуванням)
    /rest/ip/kid-control/device                 трафік кожного пристрою (bytes-down / bytes-up, 0.4.6)
    registration-table «bytes»                  трафік Wi-Fi клієнтів, якщо Kid Control немає
REST повертає всі значення рядками.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from requests.auth import HTTPBasicAuth

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENT_TRAFFIC, CLIENTS, PORTS, WAN_COUNTERS, ClientInfo, DriverAuthError, DriverError,
    RouterDriver, medium_from_name, normalize_mac, to_bytes,
)


class MikrotikDriver(RouterDriver):
    name = "mikrotik"
    title = "MikroTik RouterOS (REST)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS, WAN_COUNTERS, CLIENT_TRAFFIC})

    def detect(self) -> bool:
        resp = self._get("/")
        text = resp.text[:4000].lower() if resp.status_code < 500 else ""
        if "routeros" in text or "mikrotik" in text or "webfig" in text:
            return True
        if self.password:
            try:
                self.login()
                return True
            except DriverError:
                return False
        return False

    def login(self) -> None:
        self.session.auth = HTTPBasicAuth(self.username, self.password)
        data = self._json(self._get("/rest/system/resource"))
        if not isinstance(data, dict) or "version" not in data:
            raise DriverError("not RouterOS REST")
        self.info = {"model": data.get("board-name", ""), "firmware": data.get("version", "")}
        self._logged_in = True

    def _list(self, path: str) -> List[dict]:
        resp = self._get(path)
        if resp.status_code in (400, 404):         # немає такого меню (пакет не встановлено)
            return []
        data = self._json(resp)
        return data if isinstance(data, list) else []

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        by_mac: Dict[str, ClientInfo] = {}
        for lease in self._list("/rest/ip/dhcp-server/lease"):
            mac = normalize_mac(lease.get("mac-address") or lease.get("active-mac-address", ""))
            if not mac:
                continue
            by_mac[mac] = ClientInfo(
                mac=mac, ip=lease.get("active-address") or lease.get("address", ""),
                hostname=lease.get("comment") or lease.get("host-name", ""),
                active=lease.get("status", "bound") == "bound")
        for host in self._list("/rest/interface/bridge/host"):
            mac = normalize_mac(host.get("mac-address", ""))
            if not mac or host.get("local") == "true":
                continue
            port = host.get("on-interface", "")
            c = by_mac.setdefault(mac, ClientInfo(mac=mac))
            c.port_name, c.medium = port, medium_from_name(port)
        for path in ("/rest/interface/wifi/registration-table", "/rest/interface/wireless/registration-table"):
            for reg in self._list(path):
                mac = normalize_mac(reg.get("mac-address", ""))
                if not mac:
                    continue
                c = by_mac.setdefault(mac, ClientInfo(mac=mac))
                c.port_name, c.medium = reg.get("interface", c.port_name), "wifi"
                c.signal_dbm = _dbm(reg.get("signal") or reg.get("signal-strength"))
                # «bytes» - «надіслано клієнту,отримано від клієнта» (з погляду точки доступу)
                sent, received = _pair(reg.get("bytes"))
                if sent is not None:
                    c.rx_bytes, c.tx_bytes = sent, received
        # Kid Control (RouterOS 7): лічильники кожного пристрою мережі, дротового теж
        for dev in self._list("/rest/ip/kid-control/device"):
            mac = normalize_mac(dev.get("mac-address", ""))
            down, up = to_bytes(dev.get("bytes-down")), to_bytes(dev.get("bytes-up"))
            if not mac or down is None:
                continue
            c = by_mac.setdefault(mac, ClientInfo(mac=mac))
            c.rx_bytes, c.tx_bytes = down, up
        return list(by_mac.values())

    def wan_counters(self) -> Optional[Tuple[int, int]]:
        self.ensure_login()
        wan = ""
        for route in self._list("/rest/ip/route"):
            if route.get("dst-address") == "0.0.0.0/0" and route.get("active", "true") == "true":
                gw = route.get("immediate-gw") or route.get("gateway", "")
                if "%" in gw:
                    wan = gw.split("%", 1)[1]
                    break
        if not wan:
            return None
        for iface in self._list("/rest/interface"):
            if iface.get("name") == wan:
                try:
                    return int(iface.get("rx-byte", 0)), int(iface.get("tx-byte", 0))
                except (TypeError, ValueError):
                    return None
        return None


def _pair(value) -> Tuple[Optional[int], Optional[int]]:
    """'52428800,10485760' -> (52428800, 10485760); інше -> (None, None)."""
    parts = str(value or "").split(",")
    if len(parts) != 2:
        return None, None
    return to_bytes(parts[0]), to_bytes(parts[1])


def _dbm(value) -> Optional[int]:
    """'-60@6Mbps' / '-55' -> -60 / -55."""
    if value in (None, ""):
        return None
    try:
        return int(str(value).split("@", 1)[0])
    except ValueError:
        return None


__all__ = ["MikrotikDriver", "DriverAuthError"]
