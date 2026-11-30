"""
core/data_usage.py
==================
Лічильник трафіку ПК на лімітному з'єднанні (версія 0.4.4): за добу і за календарний місяць,
з порогом. Лічиться лише поки з'єднання лімітне - тобто саме мобільні дані.

Швидкості (біт/с) з InterfaceCollector перетворюються на байти; у БД (таблиця data_usage) пишеться
раз на ``flush_every_s`` і при зупинці, щоб не смикати SQLite щосекунди.
"""

from __future__ import annotations

import time
from datetime import date, datetime
from typing import Dict, Optional, Tuple

from netops.i18n import N_, _

WARN = "warn"
OVER = "over"


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def month_bounds(ts: float) -> Tuple[str, str]:
    d = datetime.fromtimestamp(ts).date()
    first = d.replace(day=1)
    nxt = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    last = date.fromordinal(nxt.toordinal() - 1)
    return first.isoformat(), last.isoformat()


class DataUsageMeter:
    def __init__(self, db, limit_mb: float = 0.0, warn_pct: float = 80.0, flush_every_s: float = 60.0) -> None:
        self._db = db
        self.limit_mb = float(limit_mb or 0)
        self.warn_pct = float(warn_pct or 80)
        self.flush_every_s = flush_every_s
        self._pending: Dict[str, list] = {}           # day -> [rx, tx] ще не записані
        self._last_ts: Optional[float] = None
        self._last_flush = time.time()
        self._notified: Dict[str, str] = {}           # місяць -> найвищий уже показаний рівень

    def reset_clock(self) -> None:
        """Пауза в підрахунку (з'єднання стало безлімітним): наступний виклик не додає проміжок."""
        self._last_ts = None

    def add_rates(self, rx_bps: float, tx_bps: float, now: Optional[float] = None) -> None:
        """Додати трафік за час від попереднього виклику (не більше 5 с - після сну/паузи не вигадуємо)."""
        now = time.time() if now is None else now
        prev, self._last_ts = self._last_ts, now
        if prev is None:
            return
        dt = min(max(now - prev, 0.0), 5.0)
        if dt <= 0:
            return
        bucket = self._pending.setdefault(_day(now), [0.0, 0.0])
        bucket[0] += max(rx_bps, 0) * dt / 8
        bucket[1] += max(tx_bps, 0) * dt / 8
        if now - self._last_flush >= self.flush_every_s:
            self.flush(now)

    def flush(self, now: Optional[float] = None) -> None:
        self._last_flush = time.time() if now is None else now
        pending, self._pending = self._pending, {}
        for day, (rx, tx) in pending.items():
            if self._db is not None:
                self._db.add_data_usage(day, int(rx), int(tx))

    def _with_pending(self, first: str, last: str) -> Tuple[int, int]:
        rx, tx = self._db.data_usage(first, last) if self._db is not None else (0, 0)
        for day, (prx, ptx) in self._pending.items():
            if first <= day <= last:
                rx += int(prx)
                tx += int(ptx)
        return rx, tx

    def totals(self, now: Optional[float] = None) -> Dict[str, int]:
        """{"today": байти, "month": байти} (прийом + передача)."""
        now = time.time() if now is None else now
        today = _day(now)
        first, last = month_bounds(now)
        return {"today": sum(self._with_pending(today, today)), "month": sum(self._with_pending(first, last))}

    def check_limit(self, now: Optional[float] = None) -> Optional[str]:
        """WARN / OVER - один раз за місяць для кожного рівня; None - нічого нового."""
        if self.limit_mb <= 0:
            return None
        now = time.time() if now is None else now
        month = month_bounds(now)[0][:7]
        used_mb = self.totals(now)["month"] / 1e6
        level = OVER if used_mb >= self.limit_mb else (WARN if used_mb >= self.limit_mb * self.warn_pct / 100
                                                       else None)
        if level is None:
            return None
        shown = self._notified.get(month)
        if shown == OVER or shown == level:
            return None
        self._notified[month] = level
        return level


_UNITS = ((N_("GB"), 1e9), (N_("MB"), 1e6), (N_("KB"), 1e3))


def format_bytes(n: float) -> str:
    """'734 KB', '12.4 MB', '1.27 GB' активною мовою (десяткові одиниці - як рахують оператори)."""
    n = float(n or 0)
    for unit, size in _UNITS:
        if n >= size:
            value = n / size
            digits = 2 if size == 1e9 else (1 if value < 100 else 0)
            return f"{value:.{digits}f} {_(unit)}"
    return f"{n:.0f} {_('B')}"
