"""
collectors/lan_scan.py
======================
Виявлення пристроїв LAN (F-1.4). Заглушка. Реалізується на тижні 3.
"""
from __future__ import annotations

import logging
from PySide6.QtCore import Signal
from netops.collectors.base import BaseCollector

logger = logging.getLogger(__name__)


class LanScanCollector(BaseCollector):
    """
    ARP-скан + ping-sweep + визначення виробника за MAC/OUI.

    Сигнали:
        devices_found(list[Node]) — список виявлених вузлів
    """

    devices_found: Signal = Signal(object)  # list[Node]

    def __init__(self, network: str = "", interval_s: float = 60.0, parent=None) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.network = network

    def collect(self) -> None:
        # TODO: тиждень 3
        logger.debug("LanScanCollector: placeholder (тиждень 3)")
