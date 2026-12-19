"""
Huawei WiFi AX / WS (домашні Wi-Fi-роутери, не LTE: WiFi AX3 / AX3 Pro (WS7100, WS7200, WS7206), Mesh 3/7,
AC2200; WiFi AX2 і WS5200 - імовірно, на тому самому вебінтерфейсі).
ЕКСПЕРИМЕНТАЛЬНО: протокол - за відкритою інтеграцією huawei_mesh_router; на живому роутері не перевірено.
Деякі моделі (WS5280, WS5281, WS7290) за її даними блокують такі запити.

Вхід (JSON, усі POST мають {"csrf": {"csrf_param", "csrf_token"}, "data": {...}}):
    GET  /html/index.html                    - <meta name="csrf_param"> і <meta name="csrf_token">
    POST /api/system/user_login_nonce        - data: username, firstnonce (64 hex) -> servernonce, salt, iterations
    POST /api/system/user_login_proof        - data: clientproof, finalnonce = servernonce
    Доказ (точно як у вебінтерфейсі Huawei, порядок аргументів HMAC - не як у стандартному SCRAM):
        salted    = PBKDF2-SHA256(пароль, salt, iterations, 32)
        auth_msg  = firstnonce + "," + servernonce + "," + servernonce
        client    = HMAC-SHA256(ключ = "Client Key", повідомлення = salted)
        stored    = SHA256(client)
        signature = HMAC-SHA256(ключ = auth_msg, повідомлення = stored)
        proof     = hex(client XOR signature)
    Кожна відповідь може дати нову пару csrf_param / csrf_token - її треба надсилати далі.
    Сесія - cookie SessionID_R3.
Клієнти: GET /api/system/HostInfo - список: MACAddress, IPAddress, HostName, ActualName, Active, IsGuest,
InterfaceType, rssi. Модель: GET /api/system/deviceinfo - custinfo.CustDeviceName, SoftwareVersion.
Лише читання.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from typing import Any, Dict, List, Tuple

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, PORTS, ClientInfo, DriverAuthError, DriverError, RouterDriver, normalize_mac,
)

_PARAM_RE = re.compile(r"""<meta\s+name=["']csrf_param["']\s+content=["']([^"']+)["']""", re.I)
_TOKEN_RE = re.compile(r"""<meta\s+name=["']csrf_token["']\s+content=["']([^"']+)["']""", re.I)


def client_proof(password: str, salt_hex: str, iterations: int, first_nonce: str, server_nonce: str) -> str:
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), iterations, 32)
    auth_msg = f"{first_nonce},{server_nonce},{server_nonce}"
    client_key = hmac.new(b"Client Key", salted, hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    signature = hmac.new(auth_msg.encode(), stored_key, hashlib.sha256).digest()
    return bytes(a ^ b for a, b in zip(client_key, signature)).hex()


def _interface(row: Dict[str, Any]) -> Tuple[str, str]:
    kind = str(row.get("InterfaceType") or row.get("ConnectType") or row.get("Frequency") or "").lower()
    guest = " guest" if row.get("IsGuest") in (True, "true", 1, "1") else ""
    if "2.4" in kind or "2g" in kind:
        return "2.4 GHz" + guest, "wifi"
    if "5g" in kind or "5 g" in kind or "5.0" in kind:
        return "5 GHz" + guest, "wifi"
    if any(w in kind for w in ("eth", "lan", "wired", "cable")):
        return "LAN", "wired"
    if "wi" in kind or "wlan" in kind or row.get("rssi") not in (None, "", 0, "0"):
        return "Wi-Fi" + guest, "wifi"
    return "", "unknown"


class HuaweiWifiDriver(RouterDriver):
    name = "huawei_wifi"
    title = "Huawei WiFi AX / WS"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS})
    experimental = True

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self._csrf: Dict[str, str] = {}

    def _read_csrf(self) -> bool:
        resp = self._get("/html/index.html")
        page = (resp.text or "") if resp.status_code == 200 else ""
        param, token = _PARAM_RE.search(page), _TOKEN_RE.search(page)
        if not (param and token):
            return False
        self._csrf = {"csrf_param": param.group(1), "csrf_token": token.group(1)}
        return True

    def _post_json(self, path: str, data: Dict[str, Any]) -> Dict[str, Any]:
        answer = self._json(self._post(path, json={"csrf": dict(self._csrf), "data": data}))
        if not isinstance(answer, dict):
            raise DriverError("Huawei: unexpected answer")
        if answer.get("csrf_param") and answer.get("csrf_token"):
            self._csrf = {"csrf_param": answer["csrf_param"], "csrf_token": answer["csrf_token"]}
        if str(answer.get("errcode", answer.get("err", 0)) or 0) != "0":
            category = str(answer.get("errorCategory", ""))
            if category in ("user_pass_err", "Too_Many_user") or path.endswith("login_proof"):
                raise DriverAuthError(f"Huawei login: {category or answer.get('errcode') or answer.get('err')}")
            raise DriverError(f"Huawei: {category or 'error'}")
        return answer

    # --- розпізнавання й вхід -----------------------------------------------------------------------
    def detect(self) -> bool:
        try:
            return self._read_csrf()
        except DriverError:
            return False

    def login(self) -> None:
        if not self._read_csrf():
            raise DriverError("Huawei: no csrf token")
        username = self.username or "admin"
        first_nonce = os.urandom(32).hex()
        nonce = self._post_json("/api/system/user_login_nonce", {"username": username, "firstnonce": first_nonce})
        server_nonce, salt = str(nonce.get("servernonce", "")), str(nonce.get("salt", ""))
        if not server_nonce or not salt:
            raise DriverError("Huawei: no login nonce")
        proof = client_proof(self.password, salt, int(nonce.get("iterations") or 1000), first_nonce, server_nonce)
        self._post_json("/api/system/user_login_proof", {"clientproof": proof, "finalnonce": server_nonce})
        self._logged_in = True
        self._read_info()

    def _read_info(self) -> None:
        try:
            info = self._json(self._get("/api/system/deviceinfo"))
        except DriverError:
            return
        if isinstance(info, dict):
            model = str((info.get("custinfo") or {}).get("CustDeviceName") or info.get("FriendlyName") or "")
            if model:
                self.info = {"model": model, "firmware": str(info.get("SoftwareVersion") or "")}

    # --- клієнти ------------------------------------------------------------------------------------
    def _hosts(self) -> List[Dict[str, Any]]:
        data = self._json(self._get("/api/system/HostInfo"))
        if isinstance(data, dict) and str(data.get("errcode", "0")) != "0":
            self._logged_in = False
            raise DriverAuthError("Huawei session expired")
        if not isinstance(data, list):
            raise DriverError("Huawei: HostInfo is not a list")
        return data

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        try:
            rows = self._hosts()
        except DriverAuthError:
            self._logged_in = False                  # сесія завершилась - один повторний вхід
            self.ensure_login()
            rows = self._hosts()
        result: Dict[str, ClientInfo] = {}
        for row in rows:
            if not isinstance(row, dict) or row.get("Active") in (False, "false", 0, "0"):
                continue
            mac = normalize_mac(str(row.get("MACAddress", "")))
            if not mac:
                continue
            port, medium = _interface(row)
            rssi = row.get("rssi")
            result[mac] = ClientInfo(mac=mac, ip=str(row.get("IPAddress") or ""),
                                     hostname=str(row.get("ActualName") or row.get("HostName") or ""),
                                     port_name=port, medium=medium,
                                     signal_dbm=int(rssi) if isinstance(rssi, int) and rssi < 0 else None)
        return list(result.values())
