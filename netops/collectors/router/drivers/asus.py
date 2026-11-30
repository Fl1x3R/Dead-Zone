"""
ASUS (Asuswrt / Asuswrt-Merlin) - неофіційний вебінтерфейс. ЕКСПЕРИМЕНТАЛЬНО.

Формат взято з публічних описів вебінтерфейсу Asuswrt (його використовує й мобільний застосунок):
    POST /login.cgi  login_authorization=base64(user:pass)    -> {"asus_token": ...} + cookie
    GET  /appGet.cgi?hook=get_clientlist()                    -> клієнти: mac, ip, name/nickName, isWL, isOnline, rssi
    GET  /appGet.cgi?hook=netdev(appobj)                      -> INTERNET_rx / INTERNET_tx (hex)
"""

from __future__ import annotations

import base64
from typing import List, Optional, Tuple

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENT_TRAFFIC, CLIENTS, PORTS, WAN_COUNTERS, ClientInfo, DriverAuthError, DriverError,
    RouterDriver, normalize_mac, to_bytes,
)

_APP_UA = "asusrouter-Android-DUTUtil-1.0.0.245"   # без нього частина прошивок віддає HTML замість JSON
_WL_BANDS = {"1": "2.4 GHz", "2": "5 GHz", "3": "5 GHz-2", "4": "6 GHz"}


class AsusDriver(RouterDriver):
    name = "asus"
    title = "ASUS (Asuswrt)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS, WAN_COUNTERS, CLIENT_TRAFFIC})
    experimental = True

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self.session.headers["User-Agent"] = _APP_UA
        if not self.username:
            self.username = "admin"

    def detect(self) -> bool:
        resp = self._get("/Main_Login.asp")
        text = resp.text[:6000].lower() if resp.status_code == 200 else ""
        return "asus" in text and ("login_authorization" in text or "asuswrt" in text or "login.cgi" in text)

    def login(self) -> None:
        token = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        resp = self._post("/login.cgi", data={"login_authorization": token},
                          headers={"Referer": f"{self.base_url}/Main_Login.asp"})
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if not data.get("asus_token"):
            raise DriverAuthError("ASUS login failed")
        self.session.cookies.set("asus_token", data["asus_token"])
        self._logged_in = True

    def _hook(self, hook: str) -> dict:
        data = self._json(self._get("/appGet.cgi", params={"hook": hook}))
        if not isinstance(data, dict):
            raise DriverError("unexpected appGet answer")
        return data

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        raw = self._hook("get_clientlist()").get("get_clientlist", {})
        result = []
        for key, c in raw.items():
            if not isinstance(c, dict):
                continue                                  # «maclist» та службові поля
            mac = normalize_mac(c.get("mac") or key)
            if not mac:
                continue
            band = str(c.get("isWL", "0"))
            wifi = band not in ("0", "")
            rssi = c.get("rssi")
            result.append(ClientInfo(
                mac=mac, ip=c.get("ip", ""), hostname=c.get("nickName") or c.get("name", ""),
                port_name=_WL_BANDS.get(band, "Wi-Fi") if wifi else "LAN", medium="wifi" if wifi else "wired",
                active=str(c.get("isOnline", "1")) == "1",
                signal_dbm=int(rssi) if wifi and str(rssi).lstrip("-").isdigit() and int(rssi) != 0 else None,
                # totalRx / totalTx - лише на прошивках з аналізатором трафіку (388+); curRx/curTx - швидкість, не байти
                rx_bytes=to_bytes(c.get("totalRx")), tx_bytes=to_bytes(c.get("totalTx"))))
        return result

    def wan_counters(self) -> Optional[Tuple[int, int]]:
        self.ensure_login()
        dev = self._hook("netdev(appobj)").get("netdev", {})
        rx, tx = dev.get("INTERNET_rx"), dev.get("INTERNET_tx")
        if rx is None or tx is None:
            return None
        return int(str(rx), 16), int(str(tx), 16)
