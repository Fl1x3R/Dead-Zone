"""
Tenda - неофіційний вебінтерфейс. ЕКСПЕРИМЕНТАЛЬНО.

Дві родини прошивок:

1. Нові (RX2 Pro, RX/TX серії, mesh Nova - Vue-інтерфейс; перевірено на RX2 Pro V1.0):
       GET  /goform/loginInfo                         без входу: {"loginInfo": {...}} - ознака нової прошивки
       POST /login/Auth  {"userName": "admin", "password": MD5(пароль) ВЕЛИКИМИ}
            -> {"errCode": 0, "stok": ..., "sign": ...}   (4 - невірний пароль)
       GET  /;stok=<stok>/goform/getModules?modules=deviceList
            -> {"data": base64(AES-128-CBC(JSON, key=sign, iv="EU5H62G9ICGRNI43", PKCS#7))}
            JSON: {"deviceList": [{"nodeName", "onlineList": [...], "offlineList": [...], "guestList": [...]}]}
            клієнт: mac, ip, hostname, connectType ("2.4G" | "5G" | "wire" | "unknow"), rssi, accessNode,
            downSpeed, upSpeed - швидкість зараз, КБ/с (вебінтерфейс ділить на 128 і підписує «Mbps»);
            лічильників байтів немає
2. Старі (AC10/AC15 тощо):
       POST /login/Auth  username=admin&password=<md5(пароль)>
       GET  /goform/getQos?modules=onlineList -> {"onlineList": [{"qosListHostname", "qosListMac", ...}]}

Тут немає лічильників WAN - їх дає UPnP, який на Tenda працює. Лише читання.
"""

from __future__ import annotations

import base64
import hashlib
import json
import random
import time
from typing import List

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENT_TRAFFIC, CLIENTS, PORTS, ClientInfo, DriverAuthError, DriverError, RouterDriver,
    normalize_mac, parse_number,
)

_IV = b"EU5H62G9ICGRNI43"     # фіксований IV з вебінтерфейсу Tenda (chunk-common.js)


class TendaDriver(RouterDriver):
    name = "tenda"
    title = "Tenda"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS, CLIENT_TRAFFIC})     # трафік - лише нові прошивки
    experimental = True
    requires_login = False         # на старих Tenda пароль адміністратора буває порожнім

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self._modern = False
        self._stok = ""
        self._sign = ""

    # --- розпізнавання ----------------------------------------------------------------------------
    def detect(self) -> bool:
        try:
            info = self._get("/goform/loginInfo", params={"rand": random.random()})
            if info.status_code == 200 and '"loginInfo"' in info.text:
                self._modern = True
                return True
        except DriverError:
            pass
        for path in ("/login.html", "/"):
            try:
                resp = self._get(path)
            except DriverError:
                continue                          # RX2 Pro відхиляє з'єднання на «/», але віддає /login.html
            if resp.status_code == 200 and "tenda" in resp.text[:8000].lower():
                return True
        return False

    # --- вхід -------------------------------------------------------------------------------------
    def login(self) -> None:
        if self._modern:
            self._login_modern()
            return
        if not self.password:
            self._logged_in = True
            return
        resp = self._post("/login/Auth", data={
            "username": self.username or "admin",
            "password": hashlib.md5(self.password.encode()).hexdigest()}, allow_redirects=False)
        if resp.status_code >= 400:
            raise DriverAuthError(f"HTTP {resp.status_code}")
        if "login.html" in resp.headers.get("Location", "") and not self.session.cookies:
            raise DriverAuthError("Tenda login rejected")
        self._logged_in = True

    def _login_modern(self) -> None:
        if not self.password:
            raise DriverAuthError("no credentials")
        payload = {"userName": "admin", "password": hashlib.md5(self.password.encode()).hexdigest().upper()}
        data = None
        for attempt in range(2):          # на надто частий повторний вхід роутер інколи віддає порожню відповідь
            resp = self._post("/login/Auth", json=payload)
            try:
                data = resp.json()
                break
            except ValueError:
                if attempt == 0:
                    time.sleep(1.5)
        if not isinstance(data, dict):
            raise DriverError("Tenda: unexpected login answer")
        code = str(data.get("errCode"))
        if code != "0":
            # 4 - невірний пароль; 5 - вхід заблоковано після кількох невдалих спроб
            raise DriverAuthError(f"Tenda errCode {code}")
        self._stok, self._sign = str(data.get("stok", "")), str(data.get("sign", ""))
        self._logged_in = True

    # --- клієнти ----------------------------------------------------------------------------------
    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        if self._modern:
            try:
                return self._clients_modern()
            except DriverAuthError:
                self._logged_in = False           # сесія завершилась - один повторний вхід
                self.ensure_login()
                return self._clients_modern()
        return self._clients_legacy()

    def _modules(self, modules: str) -> dict:
        prefix = f"/;stok={self._stok}" if self._stok else ""
        resp = self._get(f"{prefix}/goform/getModules", params={"modules": modules, "rand": random.random()})
        if "<!DOCTYPE html>" in resp.text[:200]:   # вебінтерфейс так само перезавантажує сторінку входу
            raise DriverAuthError("Tenda session expired")
        data = self._json(resp)
        if isinstance(data, dict) and isinstance(data.get("data"), str) and self._sign:
            data = json.loads(decrypt_payload(data["data"], self._sign))
        if not isinstance(data, dict):
            raise DriverError("unexpected getModules answer")
        return data

    def _clients_modern(self) -> List[ClientInfo]:
        nodes = self._modules("deviceList").get("deviceList")
        if not isinstance(nodes, list):
            raise DriverError("no deviceList")
        if nodes:
            first = nodes[0]
            self.info = {"model": str(first.get("devModel", "")), "firmware": ""}
        mesh = len(nodes) > 1
        result: List[ClientInfo] = []
        for node in nodes:
            node_name = str(node.get("nodeName") or "")
            for key, active in (("onlineList", True), ("guestList", True), ("offlineList", False)):
                for row in node.get(key) or []:
                    client = _modern_client(row, active, node_name if mesh else "", key == "guestList")
                    if client:
                        result.append(client)
        return result

    def _clients_legacy(self) -> List[ClientInfo]:
        resp = self._get("/goform/getQos", params={"modules": "onlineList"}, allow_redirects=False)
        if resp.status_code in (301, 302) or "login" in resp.headers.get("Location", ""):
            self._logged_in = False
            raise DriverAuthError("Tenda session expired")
        data = self._json(resp)
        rows = data.get("onlineList") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise DriverError("unexpected getQos answer")
        result = []
        for row in rows:
            mac = normalize_mac(row.get("qosListMac", ""))
            if not mac:
                continue
            kind = str(row.get("qosListConnectType", "")).lower()
            wifi = "wifi" in kind or "wireless" in kind or kind.startswith("wl")
            wired = not wifi and kind.startswith("wire")     # «wires» / «wired»
            result.append(ClientInfo(
                mac=mac, ip=row.get("qosListIP", ""),
                hostname=row.get("qosListRemark") or row.get("qosListHostname", ""),
                port_name="Wi-Fi" if wifi else ("LAN" if wired else ""),
                medium="wifi" if wifi else ("wired" if wired else "unknown")))
        return result


def decrypt_payload(b64: str, sign: str) -> str:
    """Відповідь нових прошивок Tenda: base64(AES-128-CBC) з ключем сесії sign."""
    from netops.core.aes import cbc_decrypt

    try:
        return cbc_decrypt(base64.b64decode(b64), sign.encode(), _IV).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise DriverError("Tenda: cannot decrypt answer") from exc


def _modern_client(row: dict, active: bool, node_name: str, guest: bool):
    mac = normalize_mac(row.get("mac", ""))
    if not mac:
        return None
    kind = str(row.get("connectType", "")).lower()
    if kind in ("wire", "wired", "lan"):
        medium, band = "wired", "LAN"
    elif "g" in kind and kind[0].isdigit():               # «2.4G», «5G», «6G»
        medium, band = "wifi", kind.upper().replace("G", " GHz")
    else:
        medium, band = "unknown", ""
    if guest and band:
        band += " guest"
    port = " ".join(p for p in (node_name, band) if p)
    ip = str(row.get("ip") or "")
    try:
        rssi = int(str(row.get("rssi", "0")))
    except ValueError:
        rssi = 0
    hostname = str(row.get("hostname") or "")
    if normalize_mac(hostname) == mac:                    # імені немає - роутер підставляє MAC
        hostname = ""
    active = active and not row.get("offline")
    down, up = (parse_number(row.get(key)) if active else None for key in ("downSpeed", "upSpeed"))
    return ClientInfo(mac=mac, ip="" if ip == "0.0.0.0" else ip, hostname=hostname,
                      port_name=port, medium=medium, active=active,
                      rx_bps=None if down is None else down * 8192, tx_bps=None if up is None else up * 8192,
                      signal_dbm=rssi if rssi < 0 else None,
                      extra={"manufacturer": row.get("manufacturer", "")} if row.get("manufacturer") not in
                      (None, "", "unknown") else {})
