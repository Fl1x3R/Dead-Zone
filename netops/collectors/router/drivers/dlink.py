"""
D-Link з HNAP (Home Network Administration Protocol): DIR-842, DIR-825, DIR-878, DIR-882, DIR-1960 тощо.
ЕКСПЕРИМЕНТАЛЬНО: протокол - за відкритим клієнтом python-hnap; список клієнтів GetClientInfo на живому
роутері не перевірено.

Усі запити - POST /HNAP1/ з SOAP-конвертом і заголовком SOAPAction: "http://purenetworks.com/HNAP1/<Дія>".
Вхід у два кроки (дія Login):
    1) Action=request            -> Challenge, Cookie, PublicKey
       PrivateKey    = HMAC-MD5(ключ = PublicKey + пароль, повідомлення = Challenge), hex ВЕЛИКИМИ
    2) Action=login, LoginPassword = HMAC-MD5(ключ = PrivateKey, повідомлення = Challenge), hex ВЕЛИКИМИ
       -> LoginResult = success
Кожен наступний запит підписується:
    HNAP_AUTH = HMAC-MD5(PrivateKey, <unix-секунди> + '"<SOAPAction>"') ВЕЛИКИМИ + " " + <unix-секунди>
    Cookie: uid=<Cookie з кроку 1>
Клієнти: GetClientInfo -> ClientInfoLists/ClientInfo: MacAddress, IPv4Address, Type (OFFLINE - не в мережі;
WiFi_2.4G / WiFi_5G / LAN), DeviceName, NickName.
Розпізнавання без входу: GET /HNAP1/ повертає опис пристрою з простором імен purenetworks.com/HNAP1.
Лише читання.
"""

from __future__ import annotations

import hashlib
import hmac
import time
import xml.etree.ElementTree as ET
from typing import Dict, List
from xml.sax.saxutils import escape

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, PORTS, ClientInfo, DriverAuthError, DriverError, RouterDriver, normalize_mac,
)

XMLNS = "http://purenetworks.com/HNAP1/"


def hmac_md5_upper(key: str, message: str) -> str:
    return hmac.new(key.encode(), message.encode(), hashlib.md5).hexdigest().upper()


def envelope(method: str, **params: str) -> str:
    body = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in params.items())
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
            f'<soap:Body><{method} xmlns="{XMLNS}">{body}</{method}></soap:Body></soap:Envelope>')


def _fields(element: ET.Element) -> Dict[str, str]:
    """Дочірні елементи без простору імен -> {назва: текст}."""
    return {child.tag.split("}")[-1]: (child.text or "").strip() for child in element}


def _find_all(root: ET.Element, name: str) -> List[ET.Element]:
    return [el for el in root.iter() if el.tag.split("}")[-1] == name]


class DlinkHnapDriver(RouterDriver):
    name = "dlink"
    title = "D-Link (HNAP)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS})
    experimental = True

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self._private_key = ""
        self._cookie = ""

    # --- SOAP --------------------------------------------------------------------------------------
    def _soap(self, method: str, signed: bool = True, **params: str) -> ET.Element:
        action = f'"{XMLNS}{method}"'
        headers = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": action}
        if signed:
            stamp = str(int(time.time()))
            headers["HNAP_AUTH"] = f"{hmac_md5_upper(self._private_key, stamp + action)} {stamp}"
            headers["Cookie"] = f"uid={self._cookie}"
        resp = self._post("/HNAP1/", data=envelope(method, **params).encode(), headers=headers)
        if resp.status_code in (401, 403):
            self._logged_in = False
            raise DriverAuthError(f"HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise DriverError(f"HTTP {resp.status_code}")
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as exc:
            raise DriverError("D-Link: answer is not XML") from exc
        answer = _find_all(root, f"{method}Response")
        if not answer:
            raise DriverError(f"D-Link: no {method}Response")
        return answer[0]

    # --- розпізнавання й вхід -----------------------------------------------------------------------
    def detect(self) -> bool:
        try:
            resp = self._get("/HNAP1/")
        except DriverError:
            return False
        if resp.status_code != 200 or "purenetworks.com/HNAP1" not in (resp.text or ""):
            return False
        try:
            info = _fields(_find_all(ET.fromstring(resp.content), "GetDeviceSettingsResponse")[0])
            if info.get("ModelName"):
                self.info = {"model": info["ModelName"], "firmware": info.get("FirmwareVersion", "")}
        except (ET.ParseError, IndexError):
            pass
        return True

    def login(self) -> None:
        username = self.username or "admin"
        first = _fields(self._soap("Login", signed=False, Action="request", Username=username,
                                   LoginPassword="", Captcha=""))
        challenge, public_key, cookie = first.get("Challenge"), first.get("PublicKey"), first.get("Cookie")
        if not (challenge and public_key and cookie):
            raise DriverError("D-Link: no login challenge")
        self._private_key = hmac_md5_upper(public_key + self.password, challenge)
        self._cookie = cookie
        result = _fields(self._soap("Login", Action="login", Username=username,
                                    LoginPassword=hmac_md5_upper(self._private_key, challenge), Captcha=""))
        if result.get("LoginResult", "").lower() != "success":
            raise DriverAuthError(f"D-Link login: {result.get('LoginResult') or 'rejected'}")
        self._logged_in = True

    # --- клієнти ------------------------------------------------------------------------------------
    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        try:
            answer = self._soap("GetClientInfo")
        except DriverAuthError:
            self._logged_in = False                 # сесія завершилась - один повторний вхід
            self.ensure_login()
            answer = self._soap("GetClientInfo")
        result: Dict[str, ClientInfo] = {}
        for item in _find_all(answer, "ClientInfo"):
            row = _fields(item)
            mac = normalize_mac(row.get("MacAddress", ""))
            kind = row.get("Type", "").upper()
            if not mac or kind == "OFFLINE":
                continue
            if "2.4" in kind or "24G" in kind:
                port, medium = "2.4 GHz", "wifi"
            elif "5G" in kind or "5.0" in kind:
                port, medium = "5 GHz", "wifi"
            elif "WIFI" in kind or "WLAN" in kind:
                port, medium = "Wi-Fi", "wifi"
            elif kind:
                port, medium = "LAN", "wired"
            else:
                port, medium = "", "unknown"
            result[mac] = ClientInfo(mac=mac, ip=row.get("IPv4Address", ""),
                                     hostname=row.get("NickName") or row.get("DeviceName", ""),
                                     port_name=port, medium=medium)
        return list(result.values())
