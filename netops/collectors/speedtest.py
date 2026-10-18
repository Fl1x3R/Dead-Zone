"""
collectors/speedtest.py
=======================
Вимір реальної ємності каналу (F-1.6). Заглушка. Тиждень 2.
"""
from __future__ import annotations

import logging
from PySide6.QtCore import Signal
from netops.collectors.base import BaseCollector

logger = logging.getLogger(__name__)


class SpeedtestCollector(BaseCollector):
    """Вимір download/upload через speedtest-cli."""

    result_ready: Signal = Signal(object)  # dict

    def __init__(self, interval_s: float = 3600.0, parent=None) -> None:
        super().__init__(interval_s=interval_s, parent=parent)

    def collect(self) -> None:
        # TODO: тиждень 2
        logger.debug("SpeedtestCollector: placeholder (тиждень 2)")
