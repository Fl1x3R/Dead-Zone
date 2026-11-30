"""
TR-064 (Broadband Forum) - FRITZ!Box, частина Zyxel/Speedport. SOAP на порту 49000, вхід HTTP Digest.

    /tr64desc.xml                                опис пристрою: модель, прошивка, controlURL сервісів
    Hosts:1  X_AVM-DE_GetHostListPath            FRITZ!OS 7+: шлях до XML зі всіма хостами одним запитом
    Hosts:1  GetHostNumberOfEntries +
             GetGenericHostEntry(NewIndex)       стандарт TR-064: по одному хосту (старіші прошивки)
    WANCommonInterfaceConfig:1
             GetTotalBytesReceived / Sent        лічильники WAN (32-біт; на FRITZ!Box - GetAddonInfos 64-біт)
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

from requests.auth import HTTPDigestAuth

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, PORTS, WAN_COUNTERS, ClientInfo, DriverAuthError, DriverError, RouterDriver,
    normalize_mac,
)

_HOSTS = "urn:dslforum-org:service:Hosts:1"
_WAN_COMMON = "urn:dslforum-org:service:WANCommonInterfaceConfig:1"
_MAX_HOSTS = 512


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(el: ET.Element) -> Dict[str, str]:
    return {_local(c.tag): (c.text or "").strip() for c in el}


class Tr064Driver(RouterDriver):
    name = "tr064"
    title = "TR-064 (FRITZ!Box)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS, WAN_COUNTERS})
    default_port = 49000

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self._control: Dict[str, str] = {}

    def detect(self) -> bool:
        resp = self._get("/tr64desc.xml")
        if resp.status_code != 200 or "dslforum-org" not in resp.text:
            return False
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError:
            return False
        for el in root.iter():
            tag = _local(el.tag)
            if tag == "modelName" and not self.info.get("model"):
                self.info["model"] = (el.text or "").strip()
            elif tag == "Display" and el.text:
                self.info["firmware"] = el.text.strip()
            elif tag == "service":
                svc = _children(el)
                if svc.get("serviceType") and svc.get("controlURL"):
                    self._control[svc["serviceType"]] = svc["controlURL"]
        return _HOSTS in self._control or _WAN_COMMON in self._control

    def login(self) -> None:
        if not self._control and not self.detect():
            raise DriverError("TR-064 not found")
        self.session.auth = HTTPDigestAuth(self.username, self.password)
        self._soap(_HOSTS, "GetHostNumberOfEntries")      # перевірка логіну
        self._logged_in = True

    def _soap(self, service: str, action: str, **args) -> Dict[str, str]:
        url = self._control.get(service)
        if not url:
            raise DriverError(f"no service {service}")
        params = "".join(f"<{k}>{v}</{k}>" for k, v in args.items())
        body = ('<?xml version="1.0" encoding="utf-8"?>'
                '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                f'<u:{action} xmlns:u="{service}">{params}</u:{action}></s:Body></s:Envelope>')
        resp = self._post(url, data=body.encode(), headers={
            "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{service}#{action}"'})
        if resp.status_code == 401:
            raise DriverAuthError("HTTP 401")
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as exc:
            raise DriverError("bad SOAP answer") from exc
        for el in root.iter():
            if _local(el.tag) == "UPnPError":
                code = _children(el).get("errorCode", "")
                raise _SoapFault(code)
            if _local(el.tag) == f"{action}Response":
                return _children(el)
        raise DriverError(f"HTTP {resp.status_code}")

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        try:
            path = self._soap(_HOSTS, "X_AVM-DE_GetHostListPath").get("NewX_AVM-DE_HostListPath", "")
        except _SoapFault:
            path = ""                                    # стандартний TR-064 без розширення AVM
        if path:
            return self._clients_from_list(path)
        count = int(self._soap(_HOSTS, "GetHostNumberOfEntries").get("NewHostNumberOfEntries", "0") or 0)
        result = []
        for idx in range(min(count, _MAX_HOSTS)):
            h = self._soap(_HOSTS, "GetGenericHostEntry", NewIndex=idx)
            client = _client(h.get("NewMACAddress"), h.get("NewIPAddress"), h.get("NewHostName"),
                             h.get("NewInterfaceType"), h.get("NewActive"), "")
            if client:
                result.append(client)
        return result

    def _clients_from_list(self, path: str) -> List[ClientInfo]:
        resp = self._get(path)
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as exc:
            raise DriverError("bad host list") from exc
        result = []
        for item in root.iter("Item"):
            h = _children(item)
            client = _client(h.get("MACAddress"), h.get("IPAddress"), h.get("HostName"),
                             h.get("InterfaceType"), h.get("Active"), h.get("X_AVM-DE_Port", ""))
            if client:
                result.append(client)
        return result

    def wan_counters(self) -> Optional[Tuple[int, int]]:
        if _WAN_COMMON not in self._control:
            return None
        self.ensure_login()
        try:
            rx = self._soap(_WAN_COMMON, "GetTotalBytesReceived").get("NewTotalBytesReceived")
            tx = self._soap(_WAN_COMMON, "GetTotalBytesSent").get("NewTotalBytesSent")
        except _SoapFault:
            return None
        if rx is None or tx is None:
            return None
        return int(rx), int(tx)


class _SoapFault(DriverError):
    pass


def _client(mac, ip, hostname, iface_type, active, port) -> Optional[ClientInfo]:
    mac = normalize_mac(mac or "")
    if not mac:
        return None
    iface = (iface_type or "").lower()
    medium = "wifi" if "802.11" in iface or "wlan" in iface else ("wired" if "ethernet" in iface else "unknown")
    port_name = f"LAN {port}" if port and port != "0" else ("Wi-Fi" if medium == "wifi" else "")
    return ClientInfo(mac=mac, ip=ip or "", hostname=hostname or "", port_name=port_name, medium=medium,
                      active=str(active or "1") == "1")
