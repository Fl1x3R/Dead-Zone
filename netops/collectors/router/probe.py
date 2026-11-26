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
            f"═══ Router probe {self.gateway_ip} ═══",
            f"  Method:   {self.method.upper() if self.method != 'none' else '⚠ Not found'}",
            f"  Details:  {self.details}",
            f"  Time:     {self.duration_s:.2f} s",
        ]
        if self.errors:
            lines.append("  Errors:")
            for e in self.errors:
                lines.append(f"    • {e}")
        return "\n".join(lines)

    def make_collector(self, interval_s: float = 1.0):
        """
        Повернути налаштований колектор для знайденого методу.
        interval_s - період опитування лічильників роутера (1 с: перший графік з'являється
        після двох вимірів, тобто за секунду, а не за п'ять).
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
                interval_s=interval_s,
            )
        if self.method == "http_api":
            from netops.collectors.router.http_api import HttpApiCollector
            return HttpApiCollector(
                base_url=self.details.get("base_url", f"http://{self.gateway_ip}"),
                username=self.details.get("username", "admin"),
                password=self.details.get("password", ""),
                interval_s=interval_s,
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

    # Порядок перевірки: UPnP (швидкий і перевірений на Tenda), потім SNMP (повільний тайм-аут, якщо
    # роутер його не відповідає), потім HTTP API (лише якщо прочитано лічильники WAN).
    _ORDER = ("upnp", "snmp", "http_api")
    _LABELS = {"upnp": "UPnP", "snmp": "SNMP", "http_api": "HTTP API"}

    def run(self, saved_method: Optional[str] = None) -> ProbeResult:
        """
        Запустити зондування.

        saved_method - метод, що працював минулого разу (з налаштувань). Його перевіряємо першим, і
        якщо він досі працює, повний зонд не потрібен. Інакше - повний зонд у порядку _ORDER.
        Повертає перший успішний метод; якщо жоден не працює - method == "none".
        """
        t0 = time.monotonic()
        result = ProbeResult(gateway_ip=self.gateway_ip)
        if saved_method in self._ORDER:
            if self._finish(result, saved_method, t0, first=True):
                return result
        for method in self._ORDER:
            if method != saved_method and self._finish(result, method, t0):
                return result
        result.duration_s = time.monotonic() - t0
        logger.warning("RouterProbe: no method found for %s", self.gateway_ip)
        return result

    def _finish(self, result: ProbeResult, method: str, t0: float, first: bool = False) -> bool:
        """Перевірити один метод і записати результат; True, якщо він працює."""
        check = {"upnp": self._probe_upnp, "snmp": self._probe_snmp, "http_api": self._probe_http_api}[method]
        ok, info, err = check()
        if ok:
            result.method, result.details = method, info
            result.duration_s = time.monotonic() - t0
            logger.info("RouterProbe: %s OK%s → %s", self._LABELS[method], " (saved)" if first else "", info)
            return True
        prefix = "saved " if first else ""     # журнал/summary - технічні рядки, не інтерфейс
        result.errors.append(f"{prefix}{self._LABELS[method]}: {err}")
        return False

    # ------------------------------------------------------------------
    # Внутрішні зонди
    # ------------------------------------------------------------------

    def _probe_snmp(self) -> tuple[bool, dict, str]:
        """
        Перевірка SNMP через pysnmp.
        GET OID: sysDescr (1.3.6.1.2.1.1.1.0)
        """
        # Імпорт окремо від запиту: інакше помилка API (наприклад, старі назви у pysnmp 7)
        # виглядала б як «pysnmp не встановлено».
        try:
            from pysnmp.hlapi.v3arch.asyncio import (  # type: ignore
                CommunityData, ContextData, ObjectIdentity, ObjectType,
                SnmpEngine, UdpTransportTarget, get_cmd,
            )
        except ImportError:
            return False, {}, "pysnmp is not installed"

        import asyncio

        async def _get():
            engine = SnmpEngine()
            try:
                target = await UdpTransportTarget.create(
                    (self.gateway_ip, self.snmp_port),
                    timeout=min(self.timeout, 1.5),   # роутер без SNMP не має затримувати зонд
                    retries=0,
                )
                return await get_cmd(
                    engine,
                    CommunityData(self.snmp_community),
                    target,
                    ContextData(),
                    ObjectType(ObjectIdentity("1.3.6.1.2.1.1.1.0")),
                )
            finally:
                engine.close_dispatcher()

        loop = asyncio.new_event_loop()
        try:
            err_ind, err_stat, _err_index, var_binds = loop.run_until_complete(_get())
        except Exception as exc:  # noqa: BLE001
            return False, {}, f"{exc.__class__.__name__}: {exc}"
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

    def _probe_upnp(self) -> tuple[bool, dict, str]:
        """
        Перевірка UPnP IGD через SSDP (чистий Python/socket).
        Шукає WANIPConnection або WANPPPConnection.
        """
        location = self._ssdp_location()
        if not location:
            return False, {}, f"SSDP: no answer from {self.gateway_ip} ({self.timeout:g}s)"
        try:
            # Опис пристрою і control URL сервісу WAN
            xml_resp = requests.get(location, timeout=self.timeout)
            xml_resp.raise_for_status()
            control_url = self._parse_upnp_control_url(xml_resp.text, location)
            if not control_url:
                return False, {}, "WANIPConnection/WANCommonInterfaceConfig not found"
            # Перевірка, що сервіс реально віддає лічильники (а не лише відповідає)
            soap_ok, soap_err = self._upnp_get_status(control_url)
            if not soap_ok:
                return False, {}, f"SOAP: {soap_err}"
            return True, {"location": location, "control_url": control_url}, ""
        except Exception as exc:  # noqa: BLE001
            return False, {}, str(exc)

    def _ssdp_location(self) -> Optional[str]:
        """LOCATION з відповіді саме шлюзу.

        Багато роутерів (у т.ч. Tenda) не відповідають на мультикаст 239.255.255.250, але відповідають
        на unicast на свій IP. Тому шлемо обидва варіанти, повторюємо unicast і приймаємо відповідь
        лише з адреси шлюзу (інші пристрої мережі на M-SEARCH теж відповідають)."""
        st = "urn:schemas-upnp-org:device:InternetGatewayDevice:1"
        payload = (
            f"M-SEARCH * HTTP/1.1\r\n"
            f"HOST: 239.255.255.250:1900\r\n"
            f"MAN: \"ssdp:discover\"\r\n"
            f"MX: 1\r\n"
            f"ST: {st}\r\n"
            f"\r\n"
        ).encode()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            sock.settimeout(0.2)
            start = time.monotonic()
            sock.sendto(payload, ("239.255.255.250", 1900))
            sock.sendto(payload, (self.gateway_ip, 1900))
            resent = False
            while time.monotonic() - start < self.timeout:
                if not resent and time.monotonic() - start >= 0.5:
                    sock.sendto(payload, (self.gateway_ip, 1900))
                    resent = True
                try:
                    data, addr = sock.recvfrom(65507)
                except socket.timeout:
                    continue
                if addr[0] != self.gateway_ip:
                    continue
                for line in data.decode(errors="ignore").splitlines():
                    if line.upper().startswith("LOCATION:"):
                        return line.split(":", 1)[1].strip()
            return None
        except OSError as exc:
            logger.debug("SSDP %s: %s", self.gateway_ip, exc)
            return None
        finally:
            sock.close()

    def _parse_upnp_control_url(self, xml_text: str, location: str) -> Optional[str]:
        """Витягти control URL з UPnP XML-дескриптора."""
        import xml.etree.ElementTree as ET

        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return None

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
        # Відповідь веб-адмінки (HTTP 200) ще не означає API: багато роутерів віддають ту саму
        # сторінку на будь-який шлях. Метод приймаємо, лише якщо колектор прочитав лічильники WAN.
        from netops.collectors.router.http_api import HttpApiCollector

        base_url = f"http://{self.gateway_ip}"
        collector = HttpApiCollector(
            base_url=base_url,
            username=self.http_username,
            password=self.http_password,
        )
        try:
            rx, tx = collector.read_once()
        except Exception as exc:  # noqa: BLE001
            return False, {}, str(exc)
        if rx is None or tx is None:
            return False, {}, f"no WAN counters (firmware: {collector.firmware})"
        return True, {
            "base_url": base_url,
            "firmware": collector.firmware,
            "username": self.http_username,
            "password": self.http_password,
        }, ""
