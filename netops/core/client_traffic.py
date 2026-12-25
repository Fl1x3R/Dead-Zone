"""
core/client_traffic.py
======================
Трафік окремих пристроїв мережі (F-3.6, F-1.2; версія 0.4.6) з наростаючих лічильників роутера.

Драйвер роутера з можливістю CLIENT_TRAFFIC віддає для кожного клієнта байти «завантажено / вивантажено»
від моменту підключення. Трекер рахує прирости між опитуваннями (перший вимір лише запам'ятовується -
не відомо, скільки з цього було до запуску програми), швидкість зараз і пише прирости в БД погодинно.
Лічильник, що зменшився, - скинутий (клієнт перепідключився): приростом вважається нове значення.

Деякі роутери (Tenda) дають лише швидкість у мить опитування. Тоді обсяг - це швидкість, помножена на час
від попереднього опитування: оцінка, а не точний лічильник (короткий сплеск між опитуваннями не видно).
"""

from __future__ import annotations

import time
from typing import Dict, Iterable, List, Optional, Tuple


_MAX_GAP_S = 600.0        # довша перерва (пауза, сон ПК): швидкість зараз нічого не каже про весь цей час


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
            rx, tx = c.get("rx_bytes"), c.get("tx_bytes") or 0
            prev = self._last.get(mac)
            speed = None
            if rx is None and c.get("rx_bps") is not None:
                speed = (float(c["rx_bps"]), float(c.get("tx_bps") or 0.0))
                gap = now - prev[2] if prev else 0.0
                gap = gap if 0 < gap <= _MAX_GAP_S else 0.0
                rx, tx = ((prev[i] if prev else 0) + speed[i] * gap / 8 for i in (0, 1))
            if not mac or rx is None:
                continue
            self.available = True
            self._last[mac] = (int(rx), int(tx), now)
            if speed is not None:
                self.rates[mac] = speed
            if prev is None:
                continue
            drx = int(rx) - prev[0] if rx >= prev[0] else int(rx)
            dtx = int(tx) - prev[1] if tx >= prev[1] else int(tx)
            dt = now - prev[2]
            if dt > 0 and speed is None:
                self.rates[mac] = (drx * 8 / dt, dtx * 8 / dt)
            deltas[mac] = (drx, dtx)
            if self._db is not None and (drx or dtx):
                self._db.add_client_traffic(mac, now, drx, dtx)
        return deltas

    def reset(self) -> None:
        """Інший роутер: його лічильники починаються зі свого значення, різниця зі старими нічого не означає."""
        self._last.clear()
        self.rates.clear()
        self.available = False

    def rate(self, mac: str, now: Optional[float] = None, max_age_s: float = 300.0) -> Optional[Tuple[float, float]]:
        """Швидкість пристрою зараз (rx, tx) біт/с; None - роутер її не дає або давно не оновлював."""
        last = self._last.get(mac)
        if last is None or (time.time() if now is None else now) - last[2] > max_age_s:
            return None
        return self.rates.get(mac)

    def totals(self, since_ts: float, until_ts: Optional[float] = None) -> Dict[str, Tuple[int, int]]:
        if self._db is None:
            return {}
        return self._db.client_traffic_totals(since_ts, until_ts)

    def top(self, since_ts: float, limit: int = 10, until_ts: Optional[float] = None) -> List[Tuple[str, int, int]]:
        """[(mac, rx, tx)] найбільших споживачів за проміжок (за сумою rx + tx)."""
        rows = [(mac, rx, tx) for mac, (rx, tx) in self.totals(since_ts, until_ts).items() if rx + tx > 0]
        rows.sort(key=lambda r: r[1] + r[2], reverse=True)
        return rows[:limit]
