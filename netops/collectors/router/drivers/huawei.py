"""
Huawei HiLink (LTE-роутери B310/B315/B525/B535, модеми E3372/E8372) - XML API вебінтерфейсу.
ЕКСПЕРИМЕНТАЛЬНО: API неофіційне; формат - за відкритою бібліотекою huawei-lte-api (без неї: requests).

    GET  /api/webserver/SesTokInfo      -> <SesInfo>SessionID=...</SesInfo><TokInfo>...</TokInfo> (без входу)
    GET  /api/user/state-login          -> <State>-1|0</State><password_type>4</password_type>
    POST /api/user/login                (password_type 4: base64(sha256(user + base64(sha256(pwd)) + token)))
    GET  /api/device/signal             -> rsrp, rsrq, sinr, rssi, band
    GET  /api/monitoring/status         -> CurrentNetworkType(Ex), SignalIcon, RoamingStatus, ConnectionStatus
    GET  /api/net/current-plmn          -> FullName / ShortName
    GET  /api/monitoring/traffic-statistics, /api/monitoring/month_statistics
    GET  /api/lan/HostInfo (нові) або /api/wlan/host-list (старі) -> клієнти

Помилка - <error><code>N</code></error>: 100002 - не підтримується, 100003 - потрібен вхід,
108006/108007 - невірний пароль / забагато спроб, 108003 - уже увійшли. Лише читання.
"""

from __future__ import annotations

import base64
import hashlib
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional

from requests.cookies import remove_cookie_by_name

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, MOBILE_SIGNAL, PORTS, ClientInfo, DriverAuthError, DriverError, MobileSignal,
    RouterDriver, normalize_mac, parse_number,
)

NOT_SUPPORTED = "100002"
NO_RIGHTS = "100003"
_AUTH_ERRORS = {"108001", "108002", "108006", "108007", "108010"}
_ALREADY_LOGGED_IN = "108003"

# CurrentNetworkTypeEx / CurrentNetworkType -> назва (huawei-lte-api, enums/net.py)
_NET_TYPE_EX = {"1": "GSM", "2": "GPRS", "3": "EDGE", "41": "WCDMA", "42": "HSDPA", "43": "HSUPA",
                "44": "HSPA", "45": "HSPA+", "46": "DC-HSPA+", "61": "TD-SCDMA", "101": "LTE",
                "1011": "LTE+", "111": "5G NSA", "112": "5G SA"}
_NET_TYPE = {"1": "GSM", "2": "GPRS", "3": "EDGE", "4": "WCDMA", "5": "HSDPA", "6": "HSUPA", "7": "HSPA",
             "9": "HSPA+", "19": "LTE"}


class HuaweiError(DriverError):
    def __init__(self, code: str) -> None:
        super().__init__(f"Huawei error {code}")
        self.code = code


def hilink_password(username: str, password: str, token: str) -> str:
    """Хеш пароля для password_type 4."""
    inner = base64.b64encode(hashlib.sha256(password.encode()).hexdigest().encode()).decode()
    return base64.b64encode(hashlib.sha256((username + inner + token).encode()).hexdigest().encode()).decode()


def _fields(elem: ET.Element) -> Dict[str, str]:
    return {child.tag: (child.text or "").strip() for child in elem}


class HuaweiHilinkDriver(RouterDriver):
    name = "huawei_hilink"
    title = "Huawei HiLink (LTE)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS, MOBILE_SIGNAL})
    experimental = True
    requires_login = False        # сигнал і оператор на багатьох прошивках видно без входу

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self._token = ""

    # --- запити -----------------------------------------------------------------------------------
    def _refresh_token(self) -> None:
        root = self._xml("/api/webserver/SesTokInfo", auth=False)
        values = _fields(root)
        sess = values.get("SesInfo", "")
        if sess.startswith("SessionID=") and not self._logged_in:
            self._set_session(sess.split("=", 1)[1])
        self._token = values.get("TokInfo", "")

    def _set_session(self, value: str) -> None:
        """Одна cookie SessionID: інакше разом з новою (після входу) пішла б і стара, анонімна."""
        remove_cookie_by_name(self.session.cookies, "SessionID")
        self.session.cookies.set("SessionID", value)

    def _xml(self, path: str, auth: bool = True, retry: bool = True) -> ET.Element:
        headers = {"__RequestVerificationToken": self._token} if self._token else {}
        resp = self._get(path, headers=headers)
        if resp.status_code >= 400:
            raise DriverError(f"HTTP {resp.status_code}")
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as exc:
            raise DriverError("not XML") from exc
        if root.tag == "error":
            code = (root.findtext("code") or "").strip()
            if code == NO_RIGHTS and auth and retry and self.password:
                self._logged_in = False
                self.login()
                return self._xml(path, auth, retry=False)
            raise HuaweiError(code)
        return root

    def _optional(self, path: str) -> Dict[str, str]:
        """Поля відповіді або {} - якщо прошивка цього не має чи не дає без входу."""
        try:
            return _fields(self._xml(path))
        except HuaweiError:
            return {}

    # --- розпізнавання й вхід ---------------------------------------------------------------------
    def detect(self) -> bool:
        try:
            self._refresh_token()
        except DriverError:
            return False
        if not self._token and "SessionID" not in self.session.cookies:
            return False
        basic = self._optional("/api/device/basic_information")
        self.info = {"model": basic.get("devicename") or basic.get("DeviceName", ""),
                     "firmware": basic.get("SoftwareVersion", "")}
        return True

    def login(self) -> None:
        if not self.password:
            self._logged_in = True        # без пароля - те, що видно без входу
            return
        state = self._optional("/api/user/state-login")
        if state.get("State") == "0":
            self._logged_in = True
            return
        self._refresh_token()
        username = self.username or "admin"
        ptype = state.get("password_type", "4")
        password = hilink_password(username, self.password, self._token) if ptype == "4" \
            else base64.b64encode(self.password.encode()).decode()
        body = ('<?xml version="1.0" encoding="UTF-8"?><request>'
                f"<Username>{username}</Username><Password>{password}</Password>"
                f"<password_type>{ptype}</password_type></request>")
        resp = self._post("/api/user/login", data=body.encode(),
                          headers={"__RequestVerificationToken": self._token,
                                   "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as exc:
            raise DriverError("not XML") from exc
        if root.tag == "error":
            code = (root.findtext("code") or "").strip()
            if code != _ALREADY_LOGGED_IN:
                raise DriverAuthError(f"Huawei error {code}") if code in _AUTH_ERRORS else HuaweiError(code)
        token = resp.headers.get("__RequestVerificationTokenone") or resp.headers.get("__RequestVerificationToken")
        if token:
            self._token = token.split("#")[0]
        sid = resp.cookies.get("SessionID")
        if sid:
            self._set_session(sid)
        self._logged_in = True

    # --- клієнти ----------------------------------------------------------------------------------
    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        for path in ("/api/lan/HostInfo", "/api/wlan/host-list"):
            try:
                root = self._xml(path)
            except HuaweiError as exc:
                if exc.code == NOT_SUPPORTED:
                    continue
                if exc.code == NO_RIGHTS:
                    if self.password:
                        raise DriverAuthError("Huawei error 100003") from exc
                    return []         # без пароля клієнтів не видно - сигнал однаково працює
                raise
            return [c for c in (_client(_fields(h)) for h in root.iter("Host")) if c]
        return []                     # модем без Wi-Fi/LAN (E3372): клієнт лише цей ПК

    # --- мобільна мережа --------------------------------------------------------------------------
    def mobile_signal(self) -> Optional[MobileSignal]:
        self.ensure_login()
        sig = self._optional("/api/device/signal")
        status = self._optional("/api/monitoring/status")
        plmn = self._optional("/api/net/current-plmn")
        traffic = self._optional("/api/monitoring/traffic-statistics")
        month = self._optional("/api/monitoring/month_statistics")
        net = _NET_TYPE_EX.get(status.get("CurrentNetworkTypeEx", "")) or \
            _NET_TYPE.get(status.get("CurrentNetworkType", ""), "")
        icon = parse_number(status.get("SignalIcon"))
        band = sig.get("band", "")
        result = MobileSignal(
            operator=plmn.get("FullName") or plmn.get("ShortName", ""),
            network_type=net,
            rsrp=parse_number(sig.get("rsrp")), rsrq=parse_number(sig.get("rsrq")),
            sinr=parse_number(sig.get("sinr")), rssi=parse_number(sig.get("rssi")),
            band=f"B{band}" if band and band.isdigit() else band,
            signal_pct=int(icon * 20) if icon is not None else None,
            roaming=status.get("RoamingStatus") == "1",
            connected=status.get("ConnectionStatus") == "901" if status.get("ConnectionStatus") else None,
            data_session=_sum(traffic, "CurrentDownload", "CurrentUpload"),
            data_month=_sum(month, "CurrentMonthDownload", "CurrentMonthUpload"),
            source=self.name,
        )
        return None if result.empty else result


def _sum(values: Dict[str, str], *keys: str) -> Optional[int]:
    nums = [parse_number(values.get(k)) for k in keys]
    if all(n is None for n in nums):
        return None
    return int(sum(n for n in nums if n is not None))


def _client(row: Dict[str, str]) -> Optional[ClientInfo]:
    mac = normalize_mac(row.get("MacAddress", ""))
    if not mac:
        return None
    kind = row.get("InterfaceType", "").lower()
    if kind.startswith("ether") or kind == "lan":
        medium, port = "wired", "LAN"
    elif "wireless" in kind or "wifi" in kind or row.get("AssociatedSsid") or row.get("Frequency"):
        medium = "wifi"
        port = row.get("Frequency") or row.get("AssociatedSsid") or "Wi-Fi"
    else:
        medium, port = "unknown", ""
    ip = row.get("IpAddress", "").split(";")[0]        # кілька адрес через «;» (IPv4;IPv6)
    return ClientInfo(mac=mac, ip=ip, hostname=row.get("ActualName") or row.get("HostName", ""),
                      port_name=port, medium=medium, active=row.get("Active", "1") != "0")
