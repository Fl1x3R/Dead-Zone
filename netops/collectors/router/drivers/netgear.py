"""
NETGEAR - SOAP API «Genie» (той, яким користується застосунок NETGEAR). ЕКСПЕРИМЕНТАЛЬНО.

    GET  /currentsetting.htm                               без входу: Firmware=..., Model=...
    POST /soap/server_sa/  DeviceConfig:1#SOAPLogin        вхід (нові прошивки);
                           ParentalControl:1#Authenticate  вхід (старі прошивки)
    POST /soap/server_sa/  DeviceInfo:1#GetAttachDevice    «N@1;ip;name;mac;wired|wireless;rate;signal;...@2;...»
Порт API - 5000 або 80 залежно від моделі; драйвер пробує обидва.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import List

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, PORTS, ClientInfo, DriverAuthError, DriverError, RouterDriver, normalize_mac,
)

_NS = "urn:NETGEAR-ROUTER:service:"
_SESSION_ID = "A7D88AE69687E58D9A00"   # фіксований SessionID, як у застосунку


class NetgearDriver(RouterDriver):
    name = "netgear"
    title = "NETGEAR (Genie SOAP)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS})
    experimental = True

    def __init__(self, *args, **kw) -> None:
        explicit = kw.get("base_url")
        super().__init__(*args, **kw)
        self._bases = [self.base_url] if explicit else [f"http://{self.host}:5000", f"http://{self.host}"]
        if not self.username:
            self.username = "admin"

    def detect(self) -> bool:
        for base in self._bases:
            self.base_url = base
            try:
                resp = self._get("/currentsetting.htm")
            except DriverError:
                continue
            if resp.status_code == 200 and "Firmware=" in resp.text and "Model=" in resp.text:
                fields = dict(re.findall(r"(\w+)=([^\r\n]*)", resp.text))
                self.info = {"model": fields.get("Model", ""), "firmware": fields.get("Firmware", "")}
                return True
        return False

    def _soap(self, service: str, action: str, params: str = "") -> str:
        body = ('<?xml version="1.0" encoding="utf-8" ?>'
                '<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/">'
                f'<SOAP-ENV:Header><SessionID>{_SESSION_ID}</SessionID></SOAP-ENV:Header>'
                f'<SOAP-ENV:Body><M1:{action} xmlns:M1="{_NS}{service}:1">{params}</M1:{action}>'
                '</SOAP-ENV:Body></SOAP-ENV:Envelope>')
        resp = self._post("/soap/server_sa/", data=body.encode(), headers={
            "SOAPAction": f"{_NS}{service}:1#{action}", "Content-Type": "text/xml; charset=utf-8"})
        if resp.status_code >= 400:
            raise DriverError(f"HTTP {resp.status_code}")
        code = re.search(r"<ResponseCode>\s*(\d+)\s*</ResponseCode>", resp.text)
        if code and code.group(1) in ("401", "001"):
            raise DriverAuthError(f"NETGEAR code {code.group(1)}")
        if code and code.group(1) != "000":
            raise DriverError(f"NETGEAR code {code.group(1)}")
        return resp.text

    def login(self) -> None:
        creds = f"<Username>{_xml(self.username)}</Username><Password>{_xml(self.password)}</Password>"
        try:
            self._soap("DeviceConfig", "SOAPLogin", creds)
        except DriverAuthError:
            raise
        except DriverError:
            self._soap("ParentalControl", "Authenticate",
                       f"<NewUsername>{_xml(self.username)}</NewUsername><NewPassword>{_xml(self.password)}</NewPassword>")
        self._logged_in = True

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        text = self._soap("DeviceInfo", "GetAttachDevice")
        try:
            root = ET.fromstring(text.encode())
        except ET.ParseError as exc:
            raise DriverError("bad SOAP answer") from exc
        raw = next((el.text or "" for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "NewAttachDevice"), "")
        return parse_attach_device(raw)


def parse_attach_device(raw: str) -> List[ClientInfo]:
    """'2@1;192.168.1.2;phone;AA:..;wireless;72;80@2;...' -> клієнти. '&lt;unknown&gt;' - без імені."""
    result = []
    for entry in raw.split("@")[1:]:
        parts = entry.split(";")
        if len(parts) < 4:
            continue
        mac = normalize_mac(parts[3])
        if not mac:
            continue
        name = parts[2] if parts[2] not in ("<unknown>", "&lt;unknown&gt;", "--") else ""
        kind = parts[4].lower() if len(parts) > 4 else ""
        extra = {}
        if kind == "wireless" and len(parts) > 6 and parts[6].isdigit():
            extra["quality_pct"] = int(parts[6])   # NETGEAR дає якість сигналу у %, а не dBm
        result.append(ClientInfo(mac=mac, ip=parts[1], hostname=name,
                                 port_name="Wi-Fi" if kind == "wireless" else ("LAN" if kind == "wired" else ""),
                                 medium="wifi" if kind == "wireless" else ("wired" if kind == "wired" else "unknown"),
                                 extra=extra))
    return result


def _xml(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
