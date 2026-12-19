"""
Абонентські оптичні термінали Huawei (HG8245H, HG8145V5, EG8145V5 тощо - їх ставлять провайдери).
ЕКСПЕРИМЕНТАЛЬНО: протокол - за відкритими скриптами для Huawei ONT (перевірені авторами на HG8145V5);
на живому терміналі не перевірено. Логін за замовчуванням у провайдерських прошивках різний (root,
telecomadmin, admin) - його треба ввести в налаштуваннях.

Вхід:
    POST /asp/GetRandCount.asp   -> токен (текст, може починатися з UTF-8 BOM)
    POST /login.cgi              - UserName, PassWord = base64(пароль), Language=english, x.X_HW_Token=<токен>;
                                   успіх - у відповіді є «index.asp»
    Частина прошивок приймає логін лише в cookie «Cookie=UserName:<логін>:PassWord:<base64>:Language:english:id=-1»
    з тілом x.X_HW_Token=<токен> - це друга й остання спроба.
Клієнти: POST /html/bbsp/common/GetLanUserDevInfo.asp - JavaScript
    new Array(new USERDevice("domain","IP","MAC","порт","...","...","Online",...,"ім'я",...),...,null);
    поле 1 - IP, 2 - MAC, 3 - порт (SSID1.. - Wi-Fi, LAN1.. - кабель), 6 - стан (Online), 9 - ім'я.
    Рядки JavaScript можуть містити \\xNN (наприклад «192\\x2e168...») - вони розкодовуються.
Лише читання.
"""

from __future__ import annotations

import base64
import re
from typing import Dict, List

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, PORTS, ClientInfo, DriverAuthError, DriverError, RouterDriver, normalize_mac,
)

_START_RE = re.compile(r"new\s+USERDevice\s*\(")
_TOKEN_RE = re.compile(r"^[0-9A-Za-z]{4,128}$")


def _js_unescape(text: str) -> str:
    text = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), text)
    return text.replace('\\"', '"').replace("\\'", "'").replace("\\\\", "\\")


def _args(js: str, pos: int) -> List[str]:
    """Аргументи виклику від позиції після «(» до парної «)»: рядки в лапках і прості значення."""
    args, current, quote, i = [], "", "", pos
    while i < len(js):
        ch = js[i]
        if quote:
            if ch == "\\" and i + 1 < len(js):
                current += js[i:i + 2]
                i += 2
                continue
            if ch == quote:
                quote = ""
            else:
                current += ch
        elif ch in "\"'":
            quote = ch
        elif ch in ",)":
            args.append(_js_unescape(current.strip()))
            current = ""
            if ch == ")":
                return args
        else:
            current += ch
        i += 1
    return args


def parse_user_devices(js: str) -> List[List[str]]:
    """Усі виклики new USERDevice(...) -> списки аргументів (рядки)."""
    return [_args(js, m.end()) for m in _START_RE.finditer(js)]


class HuaweiOntDriver(RouterDriver):
    name = "huawei_ont"
    title = "Huawei ONT (HG8245, HG8145)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS})
    experimental = True

    def _token(self) -> str:
        resp = self._post("/asp/GetRandCount.asp")
        token = resp.content.decode("utf-8-sig", errors="replace").strip() if resp.status_code == 200 else ""
        if not _TOKEN_RE.match(token):
            raise DriverError("Huawei ONT: no token")
        return token

    def detect(self) -> bool:
        try:
            self._token()
            return True
        except DriverError:
            return False

    def login(self) -> None:
        username = self.username or "root"
        encoded = base64.b64encode(self.password.encode()).decode()
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        resp = self._post("/login.cgi", data={"UserName": username, "PassWord": encoded, "Language": "english",
                                              "x.X_HW_Token": self._token()}, headers=headers)
        if "index.asp" not in (resp.text or ""):
            cookie = f"Cookie=UserName:{username}:PassWord:{encoded}:Language:english:id=-1"
            resp = self._post("/login.cgi", data={"x.X_HW_Token": self._token()},
                              headers={**headers, "Cookie": cookie})
            if "index.asp" not in (resp.text or ""):
                raise DriverAuthError("Huawei ONT login rejected")
        self._logged_in = True

    def _devices(self) -> List[List[str]]:
        resp = self._post("/html/bbsp/common/GetLanUserDevInfo.asp")
        text = resp.text or ""
        if resp.status_code in (401, 403) or "USERDevice" not in text and "login" in text.lower():
            self._logged_in = False
            raise DriverAuthError("Huawei ONT session expired")
        if resp.status_code >= 400:
            raise DriverError(f"HTTP {resp.status_code}")
        return parse_user_devices(text)

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        try:
            records = self._devices()
        except DriverAuthError:
            self._logged_in = False                  # сесія завершилась - один повторний вхід
            self.ensure_login()
            records = self._devices()
        result: Dict[str, ClientInfo] = {}
        for rec in records:
            if len(rec) < 10 or rec[6].lower() != "online":
                continue
            mac = normalize_mac(rec[2])
            if not mac:
                continue
            port = rec[3]
            medium = "wifi" if port.upper().startswith("SSID") else "wired" if port else "unknown"
            name = rec[9] if rec[9] not in ("--", "") else ""
            result[mac] = ClientInfo(mac=mac, ip=rec[1], hostname=name, port_name=port, medium=medium)
        return list(result.values())
