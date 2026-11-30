"""
collectors/speedtest.py
=======================
Вимір реальної ємності каналу (F-1.6): тестове завантаження з публічного HTTPS-endpoint.
Ємність = максимальна виміряна швидкість прийому (біт/с). Вимір виконується рідко
(за замовчуванням раз на годину), щоб не створювати постійного навантаження на канал.

Якщо в налаштуваннях задано сервер iperf3 (iperf3_server) і iperf3.exe є в PATH або за iperf3_path,
вимір іде через iperf3 - завантаження й вивантаження (версія 0.4.5); інакше - HTTPS-завантаження.

Сигнали:
    result_ready(dict) - {"bps": float, "upload_bps"?: float, "method": "http" | "iperf3", ...}
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from typing import Optional

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.config.settings import Settings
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
        server = str(Settings.instance().get("iperf3_server", "") or "").strip()
        exe = find_iperf3(str(Settings.instance().get("iperf3_path", "") or ""))
        if server and exe:
            if self._collect_iperf3(exe, server):
                return
            logger.info("Speedtest: iperf3 недоступний, вимір завантаженням файлу")
        self._collect_http()

    def _collect_iperf3(self, exe: str, server: str) -> bool:
        """Вимір iperf3 (F-1.6): завантаження (-R) і вивантаження по 5 с. False - сервер не відповів."""
        try:
            down = run_iperf3(exe, server, reverse=True)
            if not self._running:
                return True
            up = run_iperf3(exe, server, reverse=False)
        except Iperf3Error as exc:
            logger.warning("iperf3: %s", exc)
            self.error_occurred.emit(_("iperf3 measurement failed: {error}").format(error=str(exc)[:80]))
            return False
        if not self._running:
            return True
        logger.info("iperf3: ↓ %.1f Мбіт/с, ↑ %.1f Мбіт/с", down / 1e6, up / 1e6)
        self.result_ready.emit({"bps": down, "upload_bps": up, "method": "iperf3"})
        return True

    def _collect_http(self) -> None:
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
        self.result_ready.emit({"bps": bps, "bytes": total, "seconds": elapsed, "method": "http"})


# ---------------------------------------------------------------------------
# iperf3 (необов'язково): якщо користувач має iperf3.exe і сервер
# ---------------------------------------------------------------------------

class Iperf3Error(Exception):
    pass


def find_iperf3(configured: str = "") -> Optional[str]:
    """Шлях до iperf3.exe: заданий у налаштуваннях або з PATH. Нічого не завантажується."""
    if configured:
        return configured if os.path.isfile(configured) else None
    return shutil.which("iperf3")


def parse_iperf3_json(text: str, reverse: bool) -> float:
    """Швидкість (біт/с) з `iperf3 -J`: при -R - отримане цим ПК, інакше - надіслане."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise Iperf3Error("not JSON") from exc
    if data.get("error"):
        raise Iperf3Error(str(data["error"]))
    end = data.get("end") or {}
    part = end.get("sum_received" if reverse else "sum_sent") or end.get("sum") or {}
    bps = part.get("bits_per_second")
    if not isinstance(bps, (int, float)) or bps <= 0:
        raise Iperf3Error("no result")
    return float(bps)


def run_iperf3(exe: str, server: str, reverse: bool, seconds: int = 5, timeout: float = 30.0) -> float:
    host, _sep, port = server.partition(":")
    cmd = [exe, "-c", host, "-J", "-t", str(seconds)]
    if port.isdigit():
        cmd += ["-p", port]
    if reverse:
        cmd.append("-R")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        raise Iperf3Error(exc.__class__.__name__) from exc
    return parse_iperf3_json(proc.stdout or "{}", reverse)
