"""
collectors/router/upnp.py
=========================
Колектор трафіку роутера через UPnP IGD (чистий Python, без miniupnpc).

Використовує SOAP-дії WANCommonInterfaceConfig::GetTotalBytesReceived
та GetTotalBytesSent для отримання лічильників WAN-трафіку.

Сигнали:
    data_ready(Metric) — метрика з rx_bps / tx_bps
"""

from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET
from typing import Optional

import requests
from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.core.models import Metric
from netops.core.packet_bus import SELF, emit_packet

logger = logging.getLogger(__name__)

# UPnP service type для лічильників
_SVC_WAN_COMMON = "urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1"


class UpnpCollector(BaseCollector):
    """
    Колектор трафіку через UPnP IGD SOAP.

    Args:
        control_url: SOAP control URL (з ProbeResult.details['control_url']).
        host:        IP роутера (для логів).
        interval_s:  Інтервал опитування.
    """

    data_ready: Signal = Signal(object)   # Metric

    def __init__(
        self,
        control_url: str,
        host:        str = "",
        interval_s:  float = 5.0,
        parent=None,
    ) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.control_url = control_url
        self.host        = host

        self._prev_rx:  Optional[int]   = None
        self._prev_tx:  Optional[int]   = None
        self._prev_ts:  Optional[float] = None

    # ------------------------------------------------------------------
    # BaseCollector interface
    # ------------------------------------------------------------------

    def collect(self) -> None:
        rx_bytes = self._soap_get_bytes("GetTotalBytesReceived")
        tx_bytes = self._soap_get_bytes("GetTotalBytesSent")

        if self.host:                      # два SOAP-запити (прийом/передача) і відповіді
            for _ in range(2):
                emit_packet(SELF, self.host, "upnp", 420)
                emit_packet(self.host, SELF, "upnp", 520)

        if rx_bytes is None or tx_bytes is None:
            return

        now = time.time()
        if self._prev_rx is None:
            self._prev_rx, self._prev_tx, self._prev_ts = rx_bytes, tx_bytes, now
            return

        dt = now - self._prev_ts
        if dt <= 0:
            return

        rx_bps = (rx_bytes - self._prev_rx) * 8 / dt
        tx_bps = (tx_bytes - self._prev_tx) * 8 / dt

        self._prev_rx, self._prev_tx, self._prev_ts = rx_bytes, tx_bytes, now

        metric = Metric(
            id=f"router:{self.host}:wan",
            ts=now,
            rx_bps=max(rx_bps, 0),
            tx_bps=max(tx_bps, 0),
        )
        self.data_ready.emit(metric)
        logger.debug("UPnP metric: rx=%.0f bps, tx=%.0f bps", rx_bps, tx_bps)

    # ------------------------------------------------------------------
    # SOAP
    # ------------------------------------------------------------------

    def _soap_get_bytes(self, action: str) -> Optional[int]:
        """Надіслати SOAP-запит та повернути значення лічильника."""
        body = (
            '<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            f'<s:Body>'
            f'<u:{action} xmlns:u="{_SVC_WAN_COMMON}"/>'
            f'</s:Body>'
            '</s:Envelope>'
        )
        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{_SVC_WAN_COMMON}#{action}"',
        }
        try:
            resp = requests.post(
                self.control_url, data=body, headers=headers, timeout=5.0
            )
            resp.raise_for_status()
            return self._parse_soap_int(resp.text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("UPnP SOAP %s: %s", action, exc)
            self.error_occurred.emit(str(exc))
            return None

    @staticmethod
    def _parse_soap_int(xml_text: str) -> Optional[int]:
        """Витягти перше ціле число з SOAP-відповіді."""
        try:
            root = ET.fromstring(xml_text)
            for el in root.iter():
                if el.text and el.text.strip().isdigit():
                    return int(el.text.strip())
        except ET.ParseError:
            pass
        return None
