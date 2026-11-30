"""
collectors/speedtest.py
=======================
Вимір реальної ємності каналу (F-1.6): тестове завантаження з публічного HTTPS-endpoint.
Ємність = максимальна виміряна швидкість прийому (біт/с). Вимір виконується рідко
(за замовчуванням раз на годину), щоб не створювати постійного навантаження на канал.

Сигнали:
    result_ready(dict) - {"bps": float, "bytes": int, "seconds": float}
"""
from __future__ import annotations

import logging
import time

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.core.packet_bus import INTERNET, SELF, emit_packet
from netops.i18n import _

logger = logging.getLogger(__name__)

DOWNLOAD_URL = "https://speed.cloudflare.com/__down?bytes={n}"


class SpeedtestCollector(BaseCollector):
    """Тестове завантаження для оцінки ємності WAN-каналу."""

    result_ready: Signal = Signal(object)  # dict

    def __init__(
        self,
        interval_s: float = 3600.0,
        test_bytes: int = 10_000_000,
        max_seconds: float = 25.0,
        parent=None,
    ) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.test_bytes = test_bytes
        self.max_seconds = max_seconds

    def collect(self) -> None:
        import requests

        url = DOWNLOAD_URL.format(n=self.test_bytes)
        started = time.monotonic()
        total = 0
        try:
            with requests.get(url, stream=True, timeout=10,
                              headers={"User-Agent": "NetOpsDashboard/1.0"}) as resp:
                resp.raise_for_status()
                for chunk in resp.iter_content(chunk_size=65536):
                    total += len(chunk)
                    emit_packet(INTERNET, SELF, "https", 1500)  # вхідний потік тестового завантаження
                    if time.monotonic() - started > self.max_seconds or not self._running:
                        break           # не більше max_seconds; лімітне з'єднання / вихід - одразу
        except requests.RequestException as exc:
            logger.warning("Speedtest: %s", exc)
            self.error_occurred.emit(_("Speed test unavailable: {error}").format(error=exc.__class__.__name__))
            return

        elapsed = time.monotonic() - started
        if not self._running:
            return                      # перерваний вимір - не результат
        if total == 0 or elapsed <= 0:
            self.error_occurred.emit(_("Speed test: empty response"))
            return
        bps = total * 8 / elapsed
        logger.info("Speedtest: %.1f Мбіт/с (%d байт за %.1f с)", bps / 1e6, total, elapsed)
        self.result_ready.emit({"bps": bps, "bytes": total, "seconds": elapsed})
