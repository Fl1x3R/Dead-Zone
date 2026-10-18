"""
collectors/traceroute.py
========================
Побудова шляху до інтернету (F-1.5). Заглушка. Тиждень 3.
"""
from __future__ import annotations

import logging
from PySide6.QtCore import Signal
from netops.collectors.base import BaseCollector

logger = logging.getLogger(__name__)


class TracerouteCollector(BaseCollector):
    """Трасування маршруту; хопи стають вузлами Node типу HOP."""

    hops_ready: Signal = Signal(object)  # list[Node]

    def __init__(self, target: str = "8.8.8.8", interval_s: float = 300.0, parent=None) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.target = target

    def collect(self) -> None:
        # TODO: тиждень 3
        logger.debug("TracerouteCollector: placeholder (тиждень 3)")
