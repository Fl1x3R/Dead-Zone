"""
collectors/router/probe.py
==========================
Авто-зонд роутера: визначає доступний метод збору лічильників
(SNMP → UPnP → HTTP API) і повертає відповідний об'єкт колектора.

Завдання тижня 1 (ТЗ, п. 3.6): «Спосіб отримання лічильників
(SNMP / UPnP / HTTP API) визначається на етапі 1.»

Використання
------------
    from netops.collectors.router.probe import RouterProbe

    probe = RouterProbe(gateway_ip="192.168.1.1")
    result = probe.run()
    print(result.method)       # "snmp" | "upnp" | "http_api" | "none"
    print(result.summary)      # Людиночитаний звіт
    collector = result.make_collector()  # або None
"""

from __future__ import annotations

import logging
import socket
import time
from dataclasses import dataclass, field
from ipaddress import ip_address
from typing import Optional

import requests

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Результат зондування
# ---------------------------------------------------------------------------

@dataclass
class ProbeResult:
    """Підсумок зондування роутера."""
    gateway_ip: str
    method:     str            = "none"   # snmp | upnp | http_api | none
    details:    dict           = field(default_factory=dict)
    errors:     list[str]      = field(default_factory=list)
    duration_s: float          = 0.0

    @property
    def summary(self) -> str:
        lines = [
            f"═══ Зонд роутера {self.gateway_ip} ═══",
            f"  Метод:    {self.method.upper() if self.method != 'none' else '⚠ Не знайдено'}",
            f"  Деталі:   {self.details}",
            f"  Час:      {self.duration_s:.2f} с",
        ]
        if self.errors:
            lines.append("  Помилки:")
            for e in self.errors:
                lines.append(f"    • {e}")
        return "\n".join(lines)

    def make_collector(self):
        """
        Повернути налаштований колектор для знайденого методу.
        Повертає None, якщо метод не знайдено.
        """
        if self.method == "snmp":
            from netops.collectors.router.snmp import SnmpCollector
            return SnmpCollector(
                host=self.gateway_ip,
                community=self.details.get("community", "public"),
            )
        if self.method == "upnp":
            from netops.collectors.router.upnp import UpnpCollector
            return UpnpCollector(
                control_url=self.details.get("control_url", ""),
                host=self.gateway_ip,
            )
        if self.method == "http_api":
            from netops.collectors.router.http_api import HttpApiCollector
            return HttpApiCollector(
                base_url=self.details.get("base_url", f"http://{self.gateway_ip}"),
                username=self.details.get("username", "admin"),
                password=self.details.get("password", ""),
            )
        return None


# ---------------------------------------------------------------------------
# Зонд
# ---------------------------------------------------------------------------

class RouterProbe:
    """
    Послідовно пробує SNMP → UPnP IGD → HTTP API.

    Args:
        gateway_ip:      IP шлюзу роутера.
        snmp_community:  SNMP community string (за замовчуванням 'public').
        snmp_port:       UDP-порт SNMP (за замовчуванням 161).
        http_username:   Логін для HTTP API.
        http_password:   Пароль для HTTP API.
        timeout:         Тайм-аут кожного зонду в секундах.
    """

    def __init__(
        self,
        gateway_ip:     str,
        snmp_community: str = "public",
        snmp_port:      int = 161,
        http_username:  str = "admin",
        http_password:  str = "",
        timeout:        float = 3.0,
    ) -> None:
        self.gateway_ip     = gateway_ip
        self.snmp_community = snmp_community
        self.snmp_port      = snmp_port
        self.http_username  = http_username
        self.http_password  = http_password
        self.timeout        = timeout

    def run(self) -> ProbeResult:
        """
        Запустити зондування.

        Порядок перевірки:
        1. SNMP GET (OID sysDescr  1.3.6.1.2.1.1.1.0)
        2. UPnP IGD SSDP + WANIPConnection control
        3. HTTP API (ряд відомих URL роутерів)

        Повертає перший успішний метод.
        """
        t0 = time.monotonic()
        result = ProbeResult(gateway_ip=self.gateway_ip)

        # 1. SNMP
        snmp_ok, snmp_info, snmp_err = self._probe_snmp()
        if snmp_ok:
            result.method  = "snmp"
            result.details = snmp_info
            result.duration_s = time.monotonic() - t0
            logger.info("RouterProbe: SNMP OK → %s", snmp_info)
            return result
        result.errors.append(f"SNMP: {snmp_err}")

        # 2. UPnP IGD
        upnp_ok, upnp_info, upnp_err = self._probe_upnp()
        if upnp_ok:
            result.method  = "upnp"
            result.details = upnp_info
            result.duration_s = time.monotonic() - t0
            logger.info("RouterProbe: UPnP OK → %s", upnp_info)
            return result
        result.errors.append(f"UPnP: {upnp_err}")

        # 3. HTTP API
        http_ok, http_info, http_err = self._probe_http_api()
        if http_ok:
            result.method  = "http_api"
            result.details = http_info
            result.duration_s = time.monotonic() - t0
            logger.info("RouterProbe: HTTP API OK → %s", http_info)
            return result
        result.errors.append(f"HTTP API: {http_err}")

        result.duration_s = time.monotonic() - t0
        logger.warning("RouterProbe: no method found for %s", self.gateway_ip)
        return result

    # ------------------------------------------------------------------
    # Внутрішні зонди
    # ------------------------------------------------------------------

    def _probe_snmp(self) -> tuple[bool, dict, str]:
        """
        Перевірка SNMP через pysnmp.
        GET OID: sysDescr (1.3.6.1.2.1.1.1.0)
        """
        try:
            from pysnmp.hlapi.v3arch.asyncio import (  # type: ignore
                CommunityData, ContextData, ObjectIdentity, ObjectType,
                SnmpEngine, UdpTransportTarget, getCmd,
            )
            import asyncio

            async def _get():
                engine = SnmpEngine()
                target = await UdpTransportTarget.create(
                    (self.gateway_ip, self.snmp_port),
                    timeout=self.timeout,
                    retries=1,
                )
                error_indication, error_status, error_index, var_binds = await getCmd(
                    engine,
                    CommunityData(self.snmp_community),
                    target,
                    ContextData(),
                    ObjectType(ObjectIdentity("1.3.6.1.2.1.1.1.0")),
                )
                engine.closeDispatcher()
                return error_indication, error_status, var_binds

            loop = asyncio.new_event_loop()
            try:
                err_ind, err_stat, var_binds = loop.run_until_complete(_get())
            finally:
                loop.close()

            if err_ind:
                return False, {}, str(err_ind)
            if err_stat:
                return False, {}, str(err_stat)

            sys_descr = str(var_binds[0][1]) if var_binds else ""
            return True, {
                "community": self.snmp_community,
                "port":      self.snmp_port,
                "sysDescr":  sys_descr,
            }, ""

        except ImportError:
            return False, {}, "pysnmp не встановлено"
        except Exception as exc:  # noqa: BLE001
            return False, {}, str(exc)

    def _probe_upnp(self) -> tuple[bool, dict, str]:
        """
        Перевірка UPnP IGD через SSDP (чистий Python/socket).
        Шукає WANIPConnection або WANPPPConnection.
        """
        SSDP_ADDR = "239.255.255.250"
        SSDP_PORT = 1900
        SSDP_MX   = 2
        SSDP_ST   = "urn:schemas-upnp-org:device:InternetGatewayDevice:1"

        request = (
            f"M-SEARCH * HTTP/1.1\r\n"
            f"HOST: {SSDP_ADDR}:{SSDP_PORT}\r\n"
            f"MAN: \"ssdp:discover\"\r\n"
            f"MX: {SSDP_MX}\r\n"
            f"ST: {SSDP_ST}\r\n"
            f"\r\n"
        ).encode()

        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.settimeout(self.timeout)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            sock.sendto(request, (SSDP_ADDR, SSDP_PORT))

            data, addr = sock.recvfrom(65507)
            sock.close()

            response = data.decode(errors="ignore")
            location = None
            for line in response.splitlines():
                if line.upper().startswith("LOCATION:"):
                    location = line.split(":", 1)[1].strip()
                    break

            if not location:
                return False, {}, "SSDP: немає LOCATION у відповіді"

            # Отримати XML-дескриптор та знайти control URL
            xml_resp = requests.get(location, timeout=self.timeout)
            xml_resp.raise_for_status()

            control_url = self._parse_upnp_control_url(xml_resp.text, location)
            if not control_url:
                return False, {}, "Не знайдено WANIPConnection/WANPPPConnection"

            # Перевірити GetStatusInfo
            soap_ok, soap_err = self._upnp_get_status(control_url)
            if not soap_ok:
                return False, {}, f"SOAP GetStatusInfo: {soap_err}"

            return True, {
                "location":    location,
                "control_url": control_url,
            }, ""

        except socket.timeout:
            return False, {}, f"SSDP timeout ({self.timeout}s)"
        except Exception as exc:  # noqa: BLE001
            return False, {}, str(exc)

    def _parse_upnp_control_url(self, xml_text: str, location: str) -> Optional[str]:
        """Витягти control URL з UPnP XML-дескриптора."""
        import urllib.parse
        import xml.etree.ElementTree as ET

        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return None

        ns = {"upnp": "urn:schemas-upnp-org:device-1-0"}
        base = "/".join(location.split("/")[:3])  # http://host[:port]

        for stype in ("WANCommonInterfaceConfig:1", "WANCommonInterfaceConfig",
                      "WANIPConnection:1", "WANPPPConnection:1",
                      "WANIPConnection:2"):
            for svc in root.iter():
                # ET не завжди розбирає ns, шукаємо по тексту
                tag = svc.tag.split("}")[-1] if "}" in svc.tag else svc.tag
                if tag == "service":
                    st_el = svc.find(".//{urn:schemas-upnp-org:device-1-0}serviceType")
                    cu_el = svc.find(".//{urn:schemas-upnp-org:device-1-0}controlURL")
                    if st_el is None or cu_el is None:
                        continue
                    if stype in (st_el.text or ""):
                        url = (cu_el.text or "").strip()
                        if not url.startswith("http"):
                            url = base + ("" if url.startswith("/") else "/") + url
                        return url
        return None

    def _upnp_get_status(self, control_url: str) -> tuple[bool, str]:
        """Перевірити працездатність SOAP endpoint."""
        body_bytes = (
            '<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            '<s:Body>'
            '<u:GetTotalBytesReceived xmlns:u="urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1"/>'
            '</s:Body>'
            '</s:Envelope>'
        )
        headers_bytes = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": '"urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1#GetTotalBytesReceived"',
        }
        try:
            resp = requests.post(
                control_url, data=body_bytes, headers=headers_bytes, timeout=self.timeout
            )
            if resp.status_code in (200, 500):
                return True, ""
        except Exception:
            pass

        body = (
            '<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            '<s:Body>'
            '<u:GetStatusInfo xmlns:u="urn:schemas-upnp-org:service:WANIPConnection:1"/>'
            '</s:Body>'
            '</s:Envelope>'
        )
        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": '"urn:schemas-upnp-org:service:WANIPConnection:1#GetStatusInfo"',
        }
        try:
            resp = requests.post(
                control_url, data=body, headers=headers, timeout=self.timeout
            )
            if resp.status_code in (200, 500):
                # 500 може бути UPnP-помилкою, але означає, що роутер відповідає
                return True, ""
            return False, f"HTTP {resp.status_code}"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)

    def _probe_http_api(self) -> tuple[bool, dict, str]:
        """
        Спроба доступу до HTTP-адмінки роутера.
        Перевіряє відомі URL для популярних моделей (TP-Link, ASUS, MikroTik, Keenetic).
        """
        candidates = [
            # Keenetic
            f"http://{self.gateway_ip}/rci/",
            # TP-Link Archer (старий)
            f"http://{self.gateway_ip}/",
            # ASUS
            f"http://{self.gateway_ip}/appGet.cgi",
            # MikroTik REST
            f"http://{self.gateway_ip}/rest/",
            # OpenWrt / LuCI
            f"http://{self.gateway_ip}/cgi-bin/luci/",
        ]
        session = requests.Session()
        if self.http_username and self.http_password:
            session.auth = (self.http_username, self.http_password)

        for url in candidates:
            try:
                resp = session.get(url, timeout=self.timeout, allow_redirects=True)
                if resp.status_code in (200, 401, 403):
                    # 401/403 означає, що сервер відповідає (потрібні креди)
                    return True, {
                        "base_url": f"http://{self.gateway_ip}",
                        "probe_url": url,
                        "status_code": resp.status_code,
                        "username": self.http_username,
                        "password": self.http_password,
                    }, ""
            except requests.exceptions.ConnectionError:
                continue
            except Exception as exc:  # noqa: BLE001
                logger.debug("HTTP probe %s: %s", url, exc)
                continue

        return False, {}, "Жоден з відомих HTTP API URL не відповів"


# ---------------------------------------------------------------------------
# CLI-запуск зонду
# ---------------------------------------------------------------------------

def _detect_gateway() -> Optional[str]:
    """Визначити IP шлюзу через psutil."""
    try:
        import psutil
        gws = psutil.net_if_stats()
        # Шукаємо через socket
    except Exception:
        pass

    try:
        import subprocess
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        out = subprocess.check_output(
            ["ipconfig"], text=True, encoding="cp866", errors="ignore",
            creationflags=flags,
        )
        for line in out.splitlines():
            if "шлюз" in line.lower() or "gateway" in line.lower():
                parts = line.split(":")
                if len(parts) == 2:
                    gw = parts[1].strip()
                    try:
                        ip_address(gw)
                        return gw
                    except ValueError:
                        continue
    except Exception:
        pass

    return None


if __name__ == "__main__":
    import sys
    import logging
    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(message)s")

    gw = sys.argv[1] if len(sys.argv) > 1 else _detect_gateway()
    if not gw:
        print("Не вдалося визначити шлюз. Вкажіть IP як аргумент.")
        sys.exit(1)

    print(f"Зондуємо {gw} …")
    probe = RouterProbe(
        gateway_ip=gw,
        snmp_community=sys.argv[2] if len(sys.argv) > 2 else "public",
    )
    result = probe.run()
    print(result.summary)
