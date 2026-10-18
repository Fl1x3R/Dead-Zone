"""
collectors/interfaces.py
========================
Колектор мережевих інтерфейсів локального ПК (psutil).
F-1.1: Збір швидкості приймання/передавання по інтерфейсах.

Тиждень 2: повна реалізація з фільтрацією віртуальних адаптерів,
збагаченням метрик (тип підключення, швидкість лінка) та агрегацією.
"""

from __future__ import annotations

import logging
import time
from typing import Dict, Optional, Set

import psutil
from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.core.models import Metric

logger = logging.getLogger(__name__)

# Ключові слова для ідентифікації віртуальних адаптерів
_VIRTUAL_KEYWORDS = frozenset({
    "radmin", "hyper-v", "vethernet", "vmware", "virtualbox",
    "docker", "wsl", "loopback", "bluetooth", "teredo", "isatap",
    "pseudo", "tunnel", "6to4",
})


def _is_virtual(name: str) -> bool:
    """Перевірити, чи адаптер є віртуальним."""
    lower = name.lower()
    return any(kw in lower for kw in _VIRTUAL_KEYWORDS)


def _get_link_speed_bps(iface_name: str) -> Optional[float]:
    """
    Спроба отримати швидкість лінка адаптера (біт/с).
    psutil.net_if_stats() повертає speed у Мбіт/с.
    """
    try:
        stats = psutil.net_if_stats()
        if iface_name in stats:
            speed_mbps = stats[iface_name].speed
            if speed_mbps > 0:
                return speed_mbps * 1_000_000
    except Exception:
        pass
    return None


class InterfaceCollector(BaseCollector):
    """
    Збирає rx/tx по всіх (або вибраних) мережевих адаптерах ПК через psutil.

    Фільтрує віртуальні адаптери (VPN, Hyper-V, Docker тощо)
    і надає збагачені метрики з інформацією про тип підключення.

    Сигнали:
        data_ready({iface: Metric}) — словник метрик по інтерфейсах
    """

    data_ready: Signal = Signal(object)   # dict[str, Metric]

    def __init__(
        self,
        interval_s: float = 1.0,
        filter_virtual: bool = True,
        parent=None,
    ) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self._prev: dict = {}
        self._filter_virtual = filter_virtual
        self._link_speeds: Dict[str, Optional[float]] = {}
        self._active_ifaces: Set[str] = set()

    def start_collecting(self) -> None:
        """Перед стартом — зібрати інформацію про адаптери."""
        self._refresh_link_speeds()
        super().start_collecting()

    def _refresh_link_speeds(self) -> None:
        """Оновити кеш швидкостей лінка для всіх адаптерів."""
        try:
            stats = psutil.net_if_stats()
            for iface, st in stats.items():
                if st.isup and st.speed > 0:
                    self._link_speeds[iface] = st.speed * 1_000_000
        except Exception:
            pass

    def collect(self) -> None:
        counters = psutil.net_io_counters(pernic=True)
        now = time.time()
        result: Dict[str, Metric] = {}

        for iface, stats in counters.items():
            # Фільтрація віртуальних адаптерів
            if self._filter_virtual and _is_virtual(iface):
                continue

            prev = self._prev.get(iface)
            if prev:
                dt = now - prev["ts"]
                if dt > 0:
                    rx_bps = (stats.bytes_recv - prev["rx"]) * 8 / dt
                    tx_bps = (stats.bytes_sent - prev["tx"]) * 8 / dt

                    # Ігноруємо адаптери без трафіку (не активні)
                    if rx_bps == 0 and tx_bps == 0 and iface not in self._active_ifaces:
                        self._prev[iface] = {
                            "ts": now, "rx": stats.bytes_recv, "tx": stats.bytes_sent,
                        }
                        continue

                    if rx_bps > 0 or tx_bps > 0:
                        self._active_ifaces.add(iface)

                    result[iface] = Metric(
                        id=f"iface:{iface}",
                        ts=now,
                        rx_bps=max(rx_bps, 0),
                        tx_bps=max(tx_bps, 0),
                    )

            self._prev[iface] = {
                "ts": now,
                "rx": stats.bytes_recv,
                "tx": stats.bytes_sent,
            }

        if result:
            self.data_ready.emit(result)
            logger.debug("InterfaceCollector: %d ifaces", len(result))

    def get_link_speed(self, iface: str) -> Optional[float]:
        """Повернути швидкість лінка адаптера (біт/с) або None."""
        return self._link_speeds.get(iface)
