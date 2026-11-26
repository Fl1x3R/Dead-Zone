"""
collectors/router/http_api.py
==============================
Колектор трафіку роутера через HTTP API / парсинг адмінки.

Підтримує наступні прошивки (автовизначення):
    • Keenetic OS   — REST API /rci/
    • TP-Link (старий)  — HTTP API з сесіями
    • ASUS Merlin   — appGet.cgi
    • OpenWrt/LuCI  — JSON API

Сигнали:
    data_ready(Metric) — метрика з rx_bps / tx_bps
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Optional

import requests
from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.core.models import Metric

logger = logging.getLogger(__name__)


class HttpApiCollector(BaseCollector):
    """
    Колектор трафіку через HTTP API роутера.

    Args:
        base_url:   Базова URL (напр. 'http://192.168.1.1').
        username:   Логін (за замовчуванням 'admin').
        password:   Пароль.
        interval_s: Інтервал опитування.
    """

    data_ready: Signal = Signal(object)   # Metric

    def __init__(
        self,
        base_url:   str,
        username:   str   = "admin",
        password:   str   = "",
        interval_s: float = 5.0,
        parent=None,
    ) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password

        self._session   = requests.Session()
        self._firmware  = "unknown"
        self._prev_rx:  Optional[int]   = None
        self._prev_tx:  Optional[int]   = None
        self._prev_ts:  Optional[float] = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start_collecting(self) -> None:
        self._detect_firmware()
        super().start_collecting()

    # ------------------------------------------------------------------
    # BaseCollector interface
    # ------------------------------------------------------------------

    def collect(self) -> None:
        rx_bytes, tx_bytes = self._get_wan_bytes()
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
            id=f"router:{self.base_url}:wan",
            ts=now,
            rx_bps=max(rx_bps, 0),
            tx_bps=max(tx_bps, 0),
        )
        self.data_ready.emit(metric)
        logger.debug("HTTP API [%s] metric: rx=%.0f, tx=%.0f", self._firmware, rx_bps, tx_bps)

    @property
    def firmware(self) -> str:
        return self._firmware

    def read_once(self) -> tuple[Optional[int], Optional[int]]:
        """Разова перевірка для зонду: розпізнати прошивку і прочитати лічильники WAN.
        Повертає (None, None), якщо прошивку не розпізнано або лічильників немає - такий роутер
        зонд не має обирати як робочий."""
        if self._firmware == "unknown":
            self._detect_firmware()
        if self._firmware == "generic":
            return None, None
        return self._get_wan_bytes()

    # ------------------------------------------------------------------
    # Firmware detection
    # ------------------------------------------------------------------

    def _detect_firmware(self) -> None:
        """Визначити прошивку за відповіддю кількох URL."""
        checks = [
            ("/rci/",                   "keenetic"),
            ("/cgi-bin/luci/",          "openwrt"),
            ("/appGet.cgi",             "asus"),
        ]
        for path, fw in checks:
            try:
                r = self._session.get(
                    f"{self.base_url}{path}",
                    timeout=3.0,
                    auth=(self.username, self.password) if self.password else None,
                )
                if r.status_code in (200, 401, 403):
                    self._firmware = fw
                    logger.info("HTTP API: firmware=%s", fw)
                    if r.status_code == 200:
                        self._authenticate(fw)
                    return
            except Exception:
                continue
        logger.warning("HTTP API: firmware невизначено, використовуємо generic")
        self._firmware = "generic"

    def _authenticate(self, firmware: str) -> None:
        """Авторизація для конкретної прошивки."""
        try:
            if firmware == "keenetic":
                self._auth_keenetic()
            elif firmware == "asus":
                self._auth_asus()
        except Exception as exc:
            logger.warning("HTTP API auth error: %s", exc)

    def _auth_keenetic(self) -> None:
        """Keenetic: MD5 challenge-response."""
        r = self._session.get(f"{self.base_url}/auth", timeout=3.0)
        if r.status_code == 401:
            realm   = r.headers.get("X-NDM-Realm", "")
            challenge = r.headers.get("X-NDM-Challenge", "")
            ha1 = hashlib.md5(f"{self.username}:{realm}:{self.password}".encode()).hexdigest()
            ha2 = hashlib.sha256((challenge + ha1).encode()).hexdigest()
            self._session.post(
                f"{self.base_url}/auth",
                json={"login": self.username, "password": ha2},
                timeout=3.0,
            )

    def _auth_asus(self) -> None:
        """ASUS: base64 login."""
        import base64
        token = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        self._session.post(
            f"{self.base_url}/login.cgi",
            data={"login_authorization": token},
            timeout=3.0,
        )

    # ------------------------------------------------------------------
    # WAN bytes retrieval (per firmware)
    # ------------------------------------------------------------------

    def _get_wan_bytes(self) -> tuple[Optional[int], Optional[int]]:
        dispatch = {
            "keenetic": self._get_keenetic,
            "openwrt":  self._get_openwrt,
            "asus":     self._get_asus,
            "generic":  self._get_generic,
        }
        fn = dispatch.get(self._firmware, self._get_generic)
        try:
            return fn()
        except Exception as exc:
            logger.warning("HTTP API get_wan_bytes: %s", exc)
            self.error_occurred.emit(str(exc))
            return None, None

    def _get_keenetic(self) -> tuple[Optional[int], Optional[int]]:
        """Keenetic RCI: /rci/show/interface/ISP"""
        r = self._session.get(f"{self.base_url}/rci/show/interface/ISP", timeout=5.0)
        r.raise_for_status()
        data = r.json()
        rx = data.get("rxbytes") or data.get("stat", {}).get("rxbytes")
        tx = data.get("txbytes") or data.get("stat", {}).get("txbytes")
        return (int(rx) if rx else None, int(tx) if tx else None)

    def _get_openwrt(self) -> tuple[Optional[int], Optional[int]]:
        """OpenWrt ubus: network.device status"""
        r = self._session.post(
            f"{self.base_url}/ubus",
            json=[{"jsonrpc": "2.0", "id": 1, "method": "call",
                   "params": ["00000000000000000000000000000000",
                               "network.device", "status", {"name": "eth1"}]}],
            timeout=5.0,
        )
        r.raise_for_status()
        result = r.json()
        if isinstance(result, list):
            result = result[0]
        stats = result.get("result", [None, {}])[1].get("statistics", {})
        return stats.get("rx_bytes"), stats.get("tx_bytes")

    def _get_asus(self) -> tuple[Optional[int], Optional[int]]:
        """ASUS: appGet.cgi?hook=get_wan_unit()"""
        r = self._session.get(
            f"{self.base_url}/appGet.cgi?hook=netdev(appobj)",
            timeout=5.0,
        )
        r.raise_for_status()
        # ASUS повертає JS-об'єкт, парсимо наближено
        text = r.text
        rx = self._parse_asus_val(text, "rx_bytes")
        tx = self._parse_asus_val(text, "tx_bytes")
        return rx, tx

    @staticmethod
    def _parse_asus_val(text: str, key: str) -> Optional[int]:
        import re
        m = re.search(rf'"{key}":"?(\d+)"?', text)
        return int(m.group(1)) if m else None

    def _get_generic(self) -> tuple[Optional[int], Optional[int]]:
        """Заглушка для невідомих прошивок — повертає None."""
        logger.warning("HTTP API: generic firmware, WAN bytes unavailable")
        return None, None
