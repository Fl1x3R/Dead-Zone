"""
collectors/router/clients.py
============================
Реальний список клієнтів із роутера / керованого свіча / Wi-Fi контролера через SNMP v2c.

Що читаємо (стандартні MIB, підтримуються більшістю керованих пристроїв):
    ARP-таблиця роутера    ipNetToMediaPhysAddress   1.3.6.1.2.1.4.22.1.2
    Таблиця MAC-адрес (FDB) dot1dTpFdbPort           1.3.6.1.2.1.17.4.3.1.2
    Порт моста -> ifIndex  dot1dBasePortIfIndex      1.3.6.1.2.1.17.1.4.1.2
    Назва інтерфейсу       ifDescr                   1.3.6.1.2.1.2.2.1.2

FDB показує, на якому порту (LAN-порт або Wi-Fi-інтерфейс) роутера видно кожен MAC.
Це єдине джерело, яке дає підтверджені (а не припущені) зв'язки клієнтів.

Сигнали:
    clients_ready(dict) - {"router": ip, "source": "snmp", "clients": [
                              {"mac", "ip", "port", "port_name", "medium"}, ...]}
"""

from __future__ import annotations

import asyncio
import logging
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.core.packet_bus import SELF, emit_packet
from netops.i18n import _

logger = logging.getLogger(__name__)

_OID_ARP_MAC   = "1.3.6.1.2.1.4.22.1.2"
_OID_FDB_PORT  = "1.3.6.1.2.1.17.4.3.1.2"
_OID_PORT_IF   = "1.3.6.1.2.1.17.1.4.1.2"
_OID_IF_DESCR  = "1.3.6.1.2.1.2.2.1.2"

_WIFI_HINTS = ("wlan", "wi-fi", "wifi", "wireless", "ssid", "ath", "ra0", "rai", "wl0", "wl1", "wl-")
_MAX_ROWS = 4096


def _mac_from_value(val) -> str:
    """MAC з OctetString (6 байтів) -> AA:BB:CC:DD:EE:FF; "" якщо не 6 байтів."""
    try:
        raw = val.asOctets()
    except AttributeError:
        try:
            raw = bytes(val)
        except Exception:
            return ""
    if len(raw) != 6:
        return ""
    return ":".join(f"{b:02X}" for b in raw)


def _mac_from_suffix(suffix: str) -> str:
    """FDB-індекс: 6 десяткових чисел (байти MAC) -> AA:BB:CC:DD:EE:FF."""
    parts = suffix.split(".")
    if len(parts) != 6:
        return ""
    try:
        return ":".join(f"{int(p):02X}" for p in parts)
    except ValueError:
        return ""


def _medium_for(port_name: str) -> str:
    low = (port_name or "").lower()
    if not low:
        return "unknown"
    if any(h in low for h in _WIFI_HINTS):
        return "wifi"
    return "wired"


class RouterClientsCollector(BaseCollector):
    """
    Опитує роутер (або керований свіч) через SNMP і повертає список клієнтів
    з прив'язкою до порту. Потребує увімкненого SNMP на пристрої.

    Args:
        host:       IP роутера (шлюз).
        community:  SNMP community (зазвичай "public" або задана вами при налаштуванні роутера).
        port:       UDP-порт SNMP (161).
        interval_s: Інтервал опитування.
    """

    clients_ready: Signal = Signal(object)   # dict

    def __init__(
        self,
        host: str,
        community: str = "public",
        port: int = 161,
        interval_s: float = 60.0,
        parent=None,
    ) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.host = host
        self.community = community
        self.port = port

    # ------------------------------------------------------------------
    # BaseCollector interface
    # ------------------------------------------------------------------

    def collect(self) -> None:
        emit_packet(SELF, self.host, "snmp", 120)    # SNMP-запити до роутера (UDP/161)
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(self._async_collect())
        finally:
            loop.close()
        if result is not None:
            emit_packet(self.host, SELF, "snmp", 800)
        if result is None:
            return
        self.clients_ready.emit(result)
        logger.info("RouterClients: %d клієнтів від %s (SNMP)", len(result["clients"]), self.host)

    # ------------------------------------------------------------------
    # SNMP
    # ------------------------------------------------------------------

    async def _async_collect(self) -> Optional[dict]:
        try:
            from pysnmp.hlapi.v3arch.asyncio import (
                CommunityData, ContextData, SnmpEngine, UdpTransportTarget,
            )
        except ImportError:
            self.error_occurred.emit(_("pysnmp is not installed"))
            return None

        engine = SnmpEngine()
        try:
            target = await UdpTransportTarget.create((self.host, self.port), timeout=2.0, retries=1)
            community = CommunityData(self.community, mpModel=1)  # v2c
            ctx = ContextData()

            arp_rows = await self._walk(engine, target, community, ctx, _OID_ARP_MAC)
            fdb_rows = await self._walk(engine, target, community, ctx, _OID_FDB_PORT)
            port_rows = await self._walk(engine, target, community, ctx, _OID_PORT_IF)
            descr_rows = await self._walk(engine, target, community, ctx, _OID_IF_DESCR)
        except Exception as exc:  # noqa: BLE001
            logger.warning("RouterClients: SNMP помилка: %s", exc)
            self.error_occurred.emit(f"SNMP: {exc}")
            return None
        finally:
            engine.close_dispatcher()

        if not fdb_rows and not arp_rows:
            self.error_occurred.emit(_("SNMP: the router did not respond (check the community and that SNMP is enabled)"))
            return None
        return {"router": self.host, "source": "snmp",
                "clients": build_clients(arp_rows, fdb_rows, port_rows, descr_rows)}

    @staticmethod
    async def _walk(engine, target, community, ctx, base_oid: str) -> List[Tuple[str, object]]:
        """Пройти піддерево base_oid. Повертає [(суфікс-індекс, значення)]."""
        from pysnmp.hlapi.v3arch.asyncio import ObjectIdentity, ObjectType, walk_cmd

        rows: List[Tuple[str, object]] = []
        prefix = base_oid + "."
        # walk_cmd (pysnmp 7) — асинхронний генератор, зупиняється на кінці піддерева
        agen = walk_cmd(
            engine, community, target, ctx,
            ObjectType(ObjectIdentity(base_oid)),
        )
        try:
            async for err_ind, err_stat, _idx, var_binds in agen:
                if err_ind or err_stat:
                    break
                finished = False
                for oid, val in var_binds:
                    s = str(oid)
                    if not s.startswith(prefix):
                        finished = True
                        break
                    rows.append((s[len(prefix):], val))
                if finished or len(rows) >= _MAX_ROWS:
                    break
        finally:
            await agen.aclose()  # інакше генератор лишається «висячим» при раннього виході
        return rows


def build_clients(arp_rows, fdb_rows, port_rows, descr_rows) -> List[dict]:
    """Таблиці SNMP -> клієнти. ARP без FDB (роутер без BRIDGE-MIB) дає клієнтів без порту."""
    # ARP: суфікс = ifIndex.a.b.c.d -> IP; значення = MAC
    ip_by_mac: Dict[str, str] = {}
    for suffix, val in arp_rows:
        ip = ".".join(suffix.split(".")[-4:])
        mac = _mac_from_value(val)
        if mac:
            ip_by_mac.setdefault(mac, ip)

    port_to_ifindex = {suffix: int(val) for suffix, val in port_rows if _is_int(val)}
    ifindex_to_name = {suffix: str(val) for suffix, val in descr_rows}

    clients: List[dict] = []
    seen: set = set()
    for suffix, val in fdb_rows:
        mac = _mac_from_suffix(suffix)
        port = int(val) if _is_int(val) else 0
        if not mac or port == 0 or mac in seen:
            continue
        seen.add(mac)
        ifindex = port_to_ifindex.get(str(port))
        port_name = ifindex_to_name.get(str(ifindex), "") if ifindex is not None else ""
        clients.append({
            "mac": mac,
            "ip": ip_by_mac.get(mac, ""),
            "port": port,
            "port_name": port_name,
            "medium": _medium_for(port_name),
        })
        if len(clients) >= _MAX_ROWS:
            return clients
    for mac, ip in ip_by_mac.items():          # видно лише в ARP: клієнт є, порт невідомий
        if mac not in seen and len(clients) < _MAX_ROWS:
            clients.append({"mac": mac, "ip": ip, "port": 0, "port_name": "", "medium": "unknown"})
    return clients


async def snmp_tables(host: str, community: str, port: int = 161, timeout: float = 2.0):
    """Прочитати ARP, FDB, порти моста й назви інтерфейсів. Повертає 4 списки рядків."""
    from pysnmp.hlapi.v3arch.asyncio import CommunityData, ContextData, SnmpEngine, UdpTransportTarget

    engine = SnmpEngine()
    try:
        target = await UdpTransportTarget.create((host, port), timeout=timeout, retries=1)
        comm = CommunityData(community, mpModel=1)  # v2c
        ctx = ContextData()
        walk = RouterClientsCollector._walk
        return (await walk(engine, target, comm, ctx, _OID_ARP_MAC),
                await walk(engine, target, comm, ctx, _OID_FDB_PORT),
                await walk(engine, target, comm, ctx, _OID_PORT_IF),
                await walk(engine, target, comm, ctx, _OID_IF_DESCR))
    finally:
        engine.close_dispatcher()


def _is_int(val) -> bool:
    try:
        int(val)
        return True
    except (TypeError, ValueError):
        return False
