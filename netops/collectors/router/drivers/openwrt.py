"""
OpenWrt - ubus JSON-RPC через uhttpd (https://openwrt.org/docs/techref/ubus#access_to_ubus_over_http).

Вхід: session.login (користувач root або окремий з ACL на читання). Читаємо:
    luci-rpc getDHCPLeases            IP, MAC, ім'я (оренди dnsmasq/odhcpd)
    luci-rpc getHostHints             імена й адреси, відомі LuCI
    iwinfo devices + iwinfo assoclist Wi-Fi клієнти та сигнал (wlan0 у 21.02, phy0-ap0 у 23.05)
    network.interface.wan status      l3_device інтерфейсу WAN
    network.device status             лічильники rx_bytes / tx_bytes
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENT_TRAFFIC, CLIENTS, PORTS, WAN_COUNTERS, ClientInfo, DriverAuthError, DriverError,
    RouterDriver, normalize_mac, to_bytes,
)

_NULL_SESSION = "0" * 32
_ACCESS_DENIED = 6       # UBUS_STATUS_PERMISSION_DENIED
_NOT_FOUND = (4, 5)      # METHOD_NOT_FOUND / NOT_FOUND


class OpenWrtDriver(RouterDriver):
    name = "openwrt"
    title = "OpenWrt (ubus)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS, WAN_COUNTERS, CLIENT_TRAFFIC})

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self._sid = _NULL_SESSION
        if not self.username:
            self.username = "root"

    def _rpc(self, obj: str, method: str, args: Optional[dict] = None, sid: Optional[str] = None) -> Any:
        payload = {"jsonrpc": "2.0", "id": 1, "method": "call",
                   "params": [sid or self._sid, obj, method, args or {}]}
        data = self._json(self._post("/ubus", json=payload))
        if isinstance(data, list):
            data = data[0] if data else {}
        if "error" in data:
            code = data["error"].get("code")
            if code == -32002:                         # Access denied: сесія завершилась
                self._logged_in = False
                raise DriverAuthError("ubus access denied")
            raise DriverError(f"ubus error {code}")
        result = data.get("result") or [None]
        status = result[0]
        if status == _ACCESS_DENIED:
            self._logged_in = False
            raise DriverAuthError("ubus permission denied")
        if status in _NOT_FOUND:
            return None
        if status != 0:
            raise DriverError(f"ubus status {status}")
        return result[1] if len(result) > 1 else {}

    def detect(self) -> bool:
        payload = {"jsonrpc": "2.0", "id": 1, "method": "list", "params": [_NULL_SESSION, "session"]}
        resp = self._post("/ubus", json=payload)
        if resp.status_code >= 400 and resp.status_code not in (401, 403):
            return False
        try:
            data = resp.json()
        except ValueError:
            return False
        if isinstance(data, list):
            data = data[0] if data else {}
        return isinstance(data, dict) and data.get("jsonrpc") == "2.0"

    def login(self) -> None:
        result = self._rpc("session", "login", {"username": self.username, "password": self.password},
                           sid=_NULL_SESSION)
        sid = (result or {}).get("ubus_rpc_session")
        if not sid:
            raise DriverAuthError("ubus login failed")
        self._sid = sid
        board = self._rpc("system", "board") or {}
        release = board.get("release") or {}
        self.info = {"model": board.get("model", ""), "firmware": release.get("description", "")}
        self._logged_in = True

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        by_mac: Dict[str, ClientInfo] = {}
        leases = self._rpc("luci-rpc", "getDHCPLeases") or {}
        for lease in leases.get("dhcp_leases", []):
            mac = normalize_mac(lease.get("macaddr", ""))
            if mac:
                by_mac[mac] = ClientInfo(mac=mac, ip=lease.get("ipaddr", ""), hostname=lease.get("hostname", ""))
        hints = self._rpc("luci-rpc", "getHostHints") or {}
        for raw_mac, hint in hints.items():
            mac = normalize_mac(raw_mac)
            if not mac:
                continue
            c = by_mac.setdefault(mac, ClientInfo(mac=mac))
            c.hostname = c.hostname or hint.get("name", "")
            c.ip = c.ip or next(iter(hint.get("ipaddrs") or []), "")
        devices = (self._rpc("iwinfo", "devices") or {}).get("devices", [])
        for dev in devices:
            assoc = self._rpc("iwinfo", "assoclist", {"device": dev}) or {}
            for sta in assoc.get("results", []):
                mac = normalize_mac(sta.get("mac", ""))
                if not mac:
                    continue
                c = by_mac.setdefault(mac, ClientInfo(mac=mac))
                c.port_name, c.medium = dev, "wifi"
                c.signal_dbm = sta.get("signal")
                # rx/tx.bytes - з погляду точки доступу: tx (надіслано) = завантажено клієнтом
                sent = to_bytes((sta.get("tx") or {}).get("bytes"))
                received = to_bytes((sta.get("rx") or {}).get("bytes"))
                if sent is not None:
                    c.rx_bytes, c.tx_bytes = sent, received
        return list(by_mac.values())

    def wan_counters(self) -> Optional[Tuple[int, int]]:
        self.ensure_login()
        wan = self._rpc("network.interface.wan", "status") or {}
        dev = wan.get("l3_device") or wan.get("device")
        if not dev:
            return None
        stats = (self._rpc("network.device", "status", {"name": dev}) or {}).get("statistics") or {}
        if "rx_bytes" not in stats:
            return None
        return int(stats["rx_bytes"]), int(stats.get("tx_bytes", 0))
