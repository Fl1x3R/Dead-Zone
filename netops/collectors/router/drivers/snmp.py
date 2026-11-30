"""SNMP v2c (стандартні MIB): ARP-таблиця, FDB (BRIDGE-MIB), назви портів. Бізнес-роутери, MikroTik,
OpenWrt зі snmpd, керовані свічі. Логін не потрібен - лише community."""

from __future__ import annotations

import asyncio
from typing import List

from netops.collectors.router.drivers.base import (
    CLIENTS, PORTS, ClientInfo, DriverAuthError, DriverError, RouterDriver,
)


class SnmpDriver(RouterDriver):
    name = "snmp"
    title = "SNMP"
    capabilities = frozenset({CLIENTS, PORTS})
    requires_login = False

    def detect(self) -> bool:
        try:
            from pysnmp.hlapi.v3arch.asyncio import (  # noqa: F401
                CommunityData, ContextData, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd,
            )
        except ImportError:
            return False

        async def _get():
            engine = SnmpEngine()
            try:
                target = await UdpTransportTarget.create((self.host, 161), timeout=min(self.timeout, 1.5), retries=0)
                return await get_cmd(engine, CommunityData(self.community, mpModel=1), target, ContextData(),
                                     ObjectType(ObjectIdentity("1.3.6.1.2.1.1.1.0")))
            finally:
                engine.close_dispatcher()

        try:
            err_ind, err_stat, _i, binds = _run(_get())
        except Exception:  # noqa: BLE001
            return False
        if err_ind or err_stat or not binds:
            return False
        self.info["model"] = str(binds[0][1])[:120]
        return True

    def clients(self) -> List[ClientInfo]:
        from netops.collectors.router.clients import build_clients, snmp_tables

        try:
            arp, fdb, ports, descr = _run(snmp_tables(self.host, self.community, timeout=min(self.timeout, 2.0)))
        except Exception as exc:  # noqa: BLE001
            raise DriverError(f"SNMP: {exc.__class__.__name__}") from exc
        if not arp and not fdb:
            raise DriverAuthError("SNMP: no answer (community?)")
        return [ClientInfo(mac=c["mac"], ip=c["ip"], port_name=c["port_name"], medium=c["medium"])
                for c in build_clients(arp, fdb, ports, descr)]


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()
