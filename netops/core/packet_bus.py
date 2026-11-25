"""
core/packet_bus.py
==================
Спільна шина подій «пакет» для анімації на топології.

Джерела (колектори в окремих потоках) викликають :func:`emit_packet`, GUI підписується на
``bus().packet``. Адреси подій - рядки: IP, або спеціальні значення
``SELF`` (цей ПК), ``INTERNET`` (зовнішня мережа), ``BROADCAST`` (широкомовний запит).

Подія (dict): src, dst, proto, size, real.
    real=True  - справжній пакет (власна проба застосунку або захоплення через Npcap);
    real=False - оцінка потоку за лічильниками інтерфейсу (не окремий пакет).

Щоб анімація не перевантажувала інтерфейс, шина обмежує частоту (token bucket).
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, Signal

SELF = "SELF"
INTERNET = "INTERNET"
BROADCAST = "BROADCAST"

MAX_EVENTS_PER_S = 300.0   # межа подій на секунду (надлишок відкидається та рахується)


class PacketBus(QObject):
    """Шина подій. Сигнал packet(dict) безпечно викликати з будь-якого потоку."""

    packet = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._tokens = MAX_EVENTS_PER_S
        self._stamp = time.monotonic()
        self.dropped = 0          # відкинуто через ліміт
        self.emitted = 0          # передано підписникам
        self.capture_active = False   # True, коли працює справжнє захоплення (flow-оцінка не потрібна)
        self.enabled = False          # True лише коли вкладка топології відкрита (інакше пакети не потрібні)

    def set_enabled(self, on: bool) -> None:
        """Увімкнути або вимкнути випуск подій. Вимкнено - події відкидаються до того, як потраплять у чергу."""
        self.enabled = bool(on)

    def _take_token(self) -> bool:
        with self._lock:
            now = time.monotonic()
            self._tokens = min(MAX_EVENTS_PER_S, self._tokens + (now - self._stamp) * MAX_EVENTS_PER_S)
            self._stamp = now
            if self._tokens < 1.0:
                self.dropped += 1
                return False
            self._tokens -= 1.0
            self.emitted += 1
            return True

    def emit_event(self, event: Dict[str, Any]) -> bool:
        if not self._take_token():
            return False
        self.packet.emit(event)
        return True


_BUS: Optional[PacketBus] = None


def bus() -> PacketBus:
    """Єдина шина застосунку (створюється при першому зверненні)."""
    global _BUS
    if _BUS is None:
        _BUS = PacketBus()
    return _BUS


def emit_packet(src: str, dst: str, proto: str, size: int = 64, real: bool = True,
                from_capture: bool = False) -> bool:
    """
    Повідомити про пакет src -> dst. Повертає False, якщо відкинуто (ліміт або дублікат).

    Коли топологія закрита (шина вимкнена), подія не формується взагалі: нічого не малювати - нічого не рахувати.
    Коли працює справжнє захоплення, події власних проб (ping, ARP, tracert...) пригнічуються:
    ті самі пакети вже приходять із захоплення (from_capture=True), інакше вони малювались би двічі.
    """
    b = bus()
    if not b.enabled:
        return False
    if b.capture_active and not from_capture:
        return False
    return b.emit_event({"src": src, "dst": dst, "proto": proto, "size": int(size), "real": bool(real)})
