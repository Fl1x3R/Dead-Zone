"""
core/protocol_stats.py
======================
Трафік цього ПК за протоколами (розширення ТЗ, версія 0.4.6): HTTPS, QUIC, DNS, HTTP, ігри, інше.

Категорія визначається за транспортом і портами заголовка пакета (вміст не читається). Порти ігор -
поширені (Xbox Live / Call of Duty 3074, Steam / Valve 27000-27100, PlayStation 3478-3480, Fortnite
9000-9100); це наближення: та сама категорія може містити й інший трафік на цих портах.

Пакети рахує PacketCaptureCollector (потрібні scapy і Npcap). Захоплення працює, поки відкрита топологія
(анімація) або вікно «Трафік за протоколами» на дашборді (``wanted``).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Deque, Dict, Optional, Tuple

from netops.i18n import N_

HTTPS, QUIC, DNS, HTTP, GAMES, OTHER = "https", "quic", "dns", "http", "games", "other"
CATEGORIES = (HTTPS, QUIC, DNS, HTTP, GAMES, OTHER)
CATEGORY_TITLES = {
    HTTPS: N_("HTTPS (web)"),
    QUIC: N_("QUIC (video, Google)"),
    DNS: N_("DNS"),
    HTTP: N_("HTTP"),
    GAMES: N_("Games"),
    OTHER: N_("Other"),
}

_GAME_PORTS = {3074, 3478, 3479, 3480} | set(range(27000, 27101)) | set(range(9000, 9101))


def classify(transport: str, sport: int, dport: int) -> str:
    """Категорія пакета за транспортом ('tcp' / 'udp' / інше) і портами."""
    ports = {sport, dport}
    if ports & {53, 853, 5353}:
        return DNS
    if transport == "udp" and 443 in ports:
        return QUIC
    if transport == "tcp" and 443 in ports:
        return HTTPS
    if transport == "tcp" and ports & {80, 8080}:
        return HTTP
    if ports & _GAME_PORTS:
        return GAMES
    return OTHER


class ProtocolStats:
    """Байти за категоріями: за останні window_s секунд (по секундних кошиках) і від запуску."""

    def __init__(self, window_s: int = 600) -> None:
        self._lock = threading.Lock()
        self._window = window_s
        self._buckets: Deque[Tuple[int, Dict[str, int]]] = deque()
        self._total: Dict[str, int] = {c: 0 for c in CATEGORIES}
        self.wanted = False            # дашборд показує вікно протоколів - захоплення має працювати
        self.last_packet_ts: Optional[float] = None

    def add(self, category: str, size: int, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        second = int(now)
        with self._lock:
            if not self._buckets or self._buckets[-1][0] != second:
                self._buckets.append((second, {}))
                while self._buckets and self._buckets[0][0] < second - self._window:
                    self._buckets.popleft()
            bucket = self._buckets[-1][1]
            bucket[category] = bucket.get(category, 0) + int(size)
            self._total[category] = self._total.get(category, 0) + int(size)
            self.last_packet_ts = now

    def recent(self, seconds: Optional[int] = None, now: Optional[float] = None) -> Dict[str, int]:
        """Байти за категоріями за останні seconds (типово - усе вікно)."""
        now = time.time() if now is None else now
        since = int(now) - (seconds or self._window)
        result = {c: 0 for c in CATEGORIES}
        with self._lock:
            for second, bucket in self._buckets:
                if second > since:
                    for cat, size in bucket.items():
                        result[cat] = result.get(cat, 0) + size
        return result

    def total(self) -> Dict[str, int]:
        with self._lock:
            return dict(self._total)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._total = {c: 0 for c in CATEGORIES}
            self.last_packet_ts = None


_STATS: Optional[ProtocolStats] = None


def protocol_stats() -> ProtocolStats:
    global _STATS
    if _STATS is None:
        _STATS = ProtocolStats()
    return _STATS
