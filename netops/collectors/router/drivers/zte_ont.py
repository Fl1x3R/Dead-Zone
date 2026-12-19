"""
Абонентські оптичні термінали ZTE (ZXHN F670L, F660, F680, F6640 тощо - їх ставлять провайдери).
ЕКСПЕРИМЕНТАЛЬНО: протокол - за відкритими клієнтами zteScanner (F670L) і zte_tracker; на живому
терміналі не перевірено. LTE-модеми ZTE (MF) - інший драйвер (zte.py).

Вхід:
    GET  /?_type=loginData&_tag=login_entry           -> JSON {"sess_token": ...}
    GET  /?_type=loginData&_tag=login_token&_=<мс>    -> <ajax_response_xml_root>ЧИСЛО</ajax_response_xml_root>
    POST /?_type=loginData&_tag=login_entry           - action=login, Username, Password = sha256(пароль + ЧИСЛО)
                                                        (hex малими), _sessionTOKEN = sess_token
         відповідь JSON: login_need_refresh (успіх), loginErrMsg (помилка); сесія - cookie SID
Дані (XML <ajax_response_xml_root>, записи <Instance> з парами <ParaName>/<ParaValue>):
    GET /?_type=menuView&_tag=localNetStatus&_=<мс>               - відкрити розділ (інакше SessionTimeout)
    GET /?_type=menuData&_tag=accessdev_landevs_lua.lua&_=<мс>   - OBJ_ACCESSDEV_ID: дротові (AliasName - порт LAN)
    GET /?_type=menuData&_tag=wlan_client_stat_lua.lua&_=<мс>    - OBJ_WLAN_AD_ID: Wi-Fi-клієнти
    поля: MACAddress, IPAddress, HostName; IF_ERRORSTR = SessionTimeout - сесія завершилась.
Лише читання.
"""

from __future__ import annotations

import hashlib
import time
import xml.etree.ElementTree as ET
from typing import Dict, List

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, PORTS, ClientInfo, DriverAuthError, DriverError, RouterDriver, normalize_mac,
)

_ENTRY = "/?_type=loginData&_tag=login_entry"


def _ms() -> str:
    return str(int(time.time() * 1000))


def parse_instances(xml_text: str, obj: str) -> List[Dict[str, str]]:
    """Записи <obj><Instance><ParaName/><ParaValue/>...</Instance></obj> -> [{назва: значення}]."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise DriverError("ZTE: answer is not XML") from exc
    error = root.findtext("IF_ERRORSTR") or ""
    if error.strip().lower() == "sessiontimeout":
        raise DriverAuthError("ZTE session expired")
    rows = []
    for inst in root.findall(f"{obj}/Instance"):
        names = [n.text or "" for n in inst.findall("ParaName")]
        values = [v.text or "" for v in inst.findall("ParaValue")]
        rows.append(dict(zip(names, values)))
    return rows


class ZteOntDriver(RouterDriver):
    name = "zte_ont"
    title = "ZTE ONT (F670L, F660)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS})
    experimental = True

    def _session_token(self) -> str:
        data = self._json(self._get(_ENTRY))
        if not isinstance(data, dict) or "sess_token" not in data:
            raise DriverError("ZTE: no sess_token")
        return str(data["sess_token"])

    def detect(self) -> bool:
        try:
            self._session_token()
            return True
        except DriverError:
            return False

    def login(self) -> None:
        sess_token = self._session_token()
        resp = self._get(f"/?_type=loginData&_tag=login_token&_={_ms()}")
        try:
            login_token = (ET.fromstring(resp.content).text or "").strip()
        except ET.ParseError as exc:
            raise DriverError("ZTE: no login token") from exc
        form = {"action": "login", "Username": self.username or "admin", "_sessionTOKEN": sess_token,
                "Password": hashlib.sha256((self.password + login_token).encode()).hexdigest()}
        answer = self._json(self._post(_ENTRY, data=form))
        if not isinstance(answer, dict) or answer.get("loginErrMsg") or not answer.get("login_need_refresh"):
            raise DriverAuthError(f"ZTE login: {(answer or {}).get('loginErrMsg') or 'rejected'}")
        self._logged_in = True

    def _rows(self, tag: str, obj: str) -> List[Dict[str, str]]:
        self._get(f"/?_type=menuView&_tag=localNetStatus&_={_ms()}")
        resp = self._get(f"/?_type=menuData&_tag={tag}&_={_ms()}")
        if resp.status_code >= 400:
            raise DriverError(f"HTTP {resp.status_code}")
        return parse_instances(resp.text or "", obj)

    def _all_rows(self):
        return (self._rows("accessdev_landevs_lua.lua", "OBJ_ACCESSDEV_ID"),
                self._rows("wlan_client_stat_lua.lua", "OBJ_WLAN_AD_ID"))

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        try:
            lan, wlan = self._all_rows()
        except DriverAuthError:
            self._logged_in = False                  # сесія завершилась - один повторний вхід
            self.ensure_login()
            lan, wlan = self._all_rows()
        result: Dict[str, ClientInfo] = {}
        for rows, wired in ((lan, True), (wlan, False)):
            for row in rows:
                mac = normalize_mac(row.get("MACAddress", ""))
                if not mac:
                    continue
                port = (row.get("AliasName") or "LAN") if wired else "Wi-Fi"
                result[mac] = ClientInfo(mac=mac, ip=row.get("IPAddress", ""), hostname=row.get("HostName", ""),
                                         port_name=port, medium="wired" if wired else "wifi")
        return list(result.values())
