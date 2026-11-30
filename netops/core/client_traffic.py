"""
core/client_traffic.py
======================
Трафік окремих пристроїв мережі (F-3.6, F-1.2; версія 0.4.6) з наростаючих лічильників роутера.

Драйвер роутера з можливістю CLIENT_TRAFFIC віддає для кожного клієнта байти «завантажено / вивантажено»
від моменту підключення. Трекер рахує прирости між опитуваннями (перший вимір лише запам'ятовується -
не відомо, скільки з цього було до запуску програми), швидкість зараз і пише прирости в БД погодинно.
Лічильник, що зменшився, - скинутий (клієнт перепідключився): приростом вважається нове значення.
"""

from __future__ import annotations

import time
from typing import Dict, Iterable, List, Optional, Tuple


class ClientTrafficTracker:
    def __init__(self, db=None) -> None:
        self._db = db
        self._last: Dict[str, Tuple[int, int, float]] = {}
        self.rates: Dict[str, Tuple[float, float]] = {}     # mac -> (rx біт/с, tx біт/с) за останній проміжок
        self.available = False                               # роутер хоч раз дав лічильники клієнтів

    def update(self, clients: Iterable[dict], now: Optional[float] = None) -> Dict[str, Tuple[int, int]]:
        """Нові лічильники клієнтів -> {mac: (приріст rx, приріст tx)} (і запис у БД)."""
        now = time.time() if now is None else now
        deltas: Dict[str, Tuple[int, int]] = {}
        for c in clients:
            mac = str(c.get("mac") or "").upper()
            rx = c.get("rx_bytes")
            if not mac or rx is None:
                continue
            tx = c.get("tx_bytes") or 0
            self.available = True
            prev = self._last.get(mac)
            self._last[mac] = (int(rx), int(tx), now)
            if prev is None:
                continue
            drx = int(rx) - prev[0] if rx >= prev[0] else int(rx)
            dtx = int(tx) - prev[1] if tx >= prev[1] else int(tx)
            dt = now - prev[2]
            if dt > 0:
                self.rates[mac] = (drx * 8 / dt, dtx * 8 / dt)
            deltas[mac] = (drx, dtx)
            if self._db is not None and (drx or dtx):
                self._db.add_client_traffic(mac, now, drx, dtx)
        return deltas

    def totals(self, since_ts: float, until_ts: Optional[float] = None) -> Dict[str, Tuple[int, int]]:
        if self._db is None:
            return {}
        return self._db.client_traffic_totals(since_ts, until_ts)

    def top(self, since_ts: float, limit: int = 10, until_ts: Optional[float] = None) -> List[Tuple[str, int, int]]:
        """[(mac, rx, tx)] найбільших споживачів за проміжок (за сумою rx + tx)."""
        rows = [(mac, rx, tx) for mac, (rx, tx) in self.totals(since_ts, until_ts).items() if rx + tx > 0]
        rows.sort(key=lambda r: r[1] + r[2], reverse=True)
        return rows[:limit]
