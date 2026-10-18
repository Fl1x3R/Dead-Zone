"""
collectors/router/snmp.py
=========================
Колектор трафіку роутера через SNMP v2c.

OID-и WAN-інтерфейсу:
    ifInOctets  (1.3.6.1.2.1.2.2.1.10.<ifIndex>)  — прийнятих байт
    ifOutOctets (1.3.6.1.2.1.2.2.1.16.<ifIndex>)  — переданих байт
    ifDescr     (1.3.6.1.2.1.2.2.1.2.<ifIndex>)   — назва інтерфейсу

Сигнали:
    data_ready(Metric) — метрика з rx_bps/tx_bps
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.core.models import Metric

logger = logging.getLogger(__name__)

# Стандартні OID для лічильників інтерфейсу
_OID_IF_IN_OCTETS   = "1.3.6.1.2.1.2.2.1.10"
_OID_IF_OUT_OCTETS  = "1.3.6.1.2.1.2.2.1.16"
_OID_IF_DESCR       = "1.3.6.1.2.1.2.2.1.2"
_OID_SYS_DESCR      = "1.3.6.1.2.1.1.1.0"
# 64-bit лічильники (HC — High Capacity)
_OID_IF_HC_IN       = "1.3.6.1.2.1.31.1.1.1.6"
_OID_IF_HC_OUT      = "1.3.6.1.2.1.31.1.1.1.10"


class SnmpCollector(BaseCollector):
    """
    Колектор трафіку роутера через SNMP v2c (pysnmp).

    Args:
        host:       IP-адреса роутера.
        community:  SNMP community string.
        port:       UDP-порт (за замовчуванням 161).
        if_index:   Індекс WAN-інтерфейсу (0 = авто-пошук).
        interval_s: Інтервал опитування.
    """

    data_ready: Signal = Signal(object)   # Metric

    def __init__(
        self,
        host:       str,
        community:  str = "public",
        port:       int = 161,
        if_index:   int = 0,
        interval_s: float = 5.0,
        parent=None,
    ) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.host      = host
        self.community = community
        self.port      = port
        self.if_index  = if_index  # 0 = авто

        self._prev_in:   Optional[int]   = None
        self._prev_out:  Optional[int]   = None
        self._prev_ts:   Optional[float] = None
        self._wan_index: Optional[int]   = None
        self._use_hc:    bool            = True   # спробувати HC-лічильники

    # ------------------------------------------------------------------
    # BaseCollector interface
    # ------------------------------------------------------------------

    def collect(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(self._async_collect())
        finally:
            loop.close()

    async def _async_collect(self) -> None:
        try:
            from pysnmp.hlapi.v3arch.asyncio import (
                CommunityData, ContextData, ObjectIdentity, ObjectType,
                SnmpEngine, UdpTransportTarget, getCmd, nextCmd,
            )
        except ImportError:
            self.error_occurred.emit("pysnmp не встановлено")
            return

        engine = SnmpEngine()
        target = await UdpTransportTarget.create(
            (self.host, self.port),
            timeout=3.0,
            retries=1,
        )
        community_data = CommunityData(self.community, mpModel=1)  # v2c
        ctx = ContextData()

        # Авто-пошук WAN-інтерфейсу (якщо not set)
        if self._wan_index is None:
            self._wan_index = await self._find_wan_if(
                engine, target, community_data, ctx
            )
            if self._wan_index is None:
                logger.warning("SNMP: WAN-інтерфейс не знайдено, використовуємо ifIndex=1")
                self._wan_index = 1

        idx = self._wan_index
        oid_in  = f"{_OID_IF_HC_IN}.{idx}"  if self._use_hc else f"{_OID_IF_IN_OCTETS}.{idx}"
        oid_out = f"{_OID_IF_HC_OUT}.{idx}" if self._use_hc else f"{_OID_IF_OUT_OCTETS}.{idx}"

        err_ind, err_stat, _, var_binds = await getCmd(
            engine, community_data, target, ctx,
            ObjectType(ObjectIdentity(oid_in)),
            ObjectType(ObjectIdentity(oid_out)),
        )
        engine.closeDispatcher()

        if err_ind or err_stat:
            if self._use_hc:
                # HC лічильники не підтримуються — перейти на 32-bit
                self._use_hc = False
                logger.info("SNMP: HC OID не підтримується, перехід на 32-bit")
            else:
                self.error_occurred.emit(str(err_ind or err_stat))
            return

        in_octets  = int(var_binds[0][1])
        out_octets = int(var_binds[1][1])
        now = time.time()

        # Перший вимір — зберігаємо базу
        if self._prev_in is None:
            self._prev_in, self._prev_out, self._prev_ts = in_octets, out_octets, now
            return

        dt = now - self._prev_ts
        if dt <= 0:
            return

        rx_bps = (in_octets  - self._prev_in)  * 8 / dt
        tx_bps = (out_octets - self._prev_out) * 8 / dt

        # Захист від перетікання лічильника (32-bit = 2^32)
        if rx_bps < 0 and not self._use_hc:
            rx_bps += (2**32) * 8 / dt
        if tx_bps < 0 and not self._use_hc:
            tx_bps += (2**32) * 8 / dt

        self._prev_in, self._prev_out, self._prev_ts = in_octets, out_octets, now

        metric = Metric(
            id=f"router:{self.host}:wan",
            ts=now,
            rx_bps=max(rx_bps, 0),
            tx_bps=max(tx_bps, 0),
        )
        self.data_ready.emit(metric)
        logger.debug("SNMP metric: rx=%.0f bps, tx=%.0f bps", rx_bps, tx_bps)

    async def _find_wan_if(self, engine, target, community_data, ctx) -> Optional[int]:
        """
        Знайти ifIndex WAN-інтерфейсу за ifDescr.
        Шукає 'wan', 'ppp', 'eth0' (зовнішній).
        """
        try:
            from pysnmp.hlapi.v3arch.asyncio import (
                ObjectIdentity, ObjectType, nextCmd,
            )
            WAN_KEYWORDS = ("wan", "ppp", "pppoe", "eth0", "internet")
            async for err_ind, err_stat, _, var_binds in nextCmd(
                engine, community_data, target, ctx,
                ObjectType(ObjectIdentity(_OID_IF_DESCR)),
                lexicographicMode=False,
            ):
                if err_ind or err_stat:
                    break
                for oid, val in var_binds:
                    descr = str(val).lower()
                    if any(kw in descr for kw in WAN_KEYWORDS):
                        # OID закінчується на .ifIndex
                        idx = int(str(oid).split(".")[-1])
                        logger.info("SNMP: WAN ifIndex=%d (%s)", idx, descr)
                        return idx
        except Exception as exc:
            logger.debug("_find_wan_if error: %s", exc)
        return None
