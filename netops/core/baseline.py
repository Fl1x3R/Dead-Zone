"""
core/baseline.py
================
Базова лінія й аномалії (версія 0.5.0).

Метрики зберігаються лише 7 діб, тому раз на годину кожна повна година згортається в таблицю
``metric_hourly`` (медіана, 95-й перцентиль, максимум). «Звичайне» значення для моменту часу - це
години з тією самою годиною доби (і тим самим днем тижня, якщо таких даних досить) за останні 28 діб.
Аномалія - значення вище звичайної межі кілька вимірів поспіль; поки значення не повернеться в норму,
повторно не повідомляється.
"""

from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional, Tuple

BASELINE_DAYS = 28
MIN_SLOT_SAMPLES = 3          # годин історії для однієї години доби
MIN_TOTAL_HOURS = 24          # годин історії всього, щоб узагалі щось стверджувати
# Мінімальне відхилення від медіани, щоб не повідомляти про дрібниці
FLOORS = {"rtt": 20.0, "bps": 5e6, "loss": 5.0}
# вид -> (стовпець «звичайне», стовпець «верх»); для втрат є лише середнє за годину
_COLUMNS = {"rtt": ("rtt_median", "rtt_p95"), "bps": ("bps_median", "bps_p95"),
            "loss": ("loss_mean", "loss_mean")}


def quantile(values: List[float], q: float) -> float:
    """Квантиль з лінійною інтерполяцією (values не порожній)."""
    data = sorted(values)
    pos = (len(data) - 1) * q
    low = int(pos)
    high = min(low + 1, len(data) - 1)
    return data[low] + (data[high] - data[low]) * (pos - low)


class Baseline:
    """Звичайні значення метрик з ``Database.hourly_rows``."""

    def __init__(self, db, days: int = BASELINE_DAYS) -> None:
        self._db = db
        self.days = days
        self._cache: Dict[Tuple[str, str, int], Optional[Tuple[float, float]]] = {}

    def invalidate(self) -> None:
        self._cache.clear()

    def usual(self, metric_id: str, kind: str, ts: Optional[float] = None) -> Optional[Tuple[float, float]]:
        """
        (медіана, верхня межа) для години доби, що містить ts; None - даних замало.
        kind: "rtt" (мс), "bps" (біт/с, більше з прийому та передачі) або "loss" (%).
        """
        ts = time.time() if ts is None else ts
        hour_key = int(ts // 3600)
        key = (metric_id, kind, hour_key)
        if key in self._cache:
            return self._cache[key]
        rows = self._db.hourly_rows(metric_id, ts - self.days * 86400, int(ts // 3600) * 3600)
        med_col, p95_col = _COLUMNS[kind]
        rows = [r for r in rows if r[med_col] is not None and r[p95_col] is not None]
        result = None
        if len(rows) >= MIN_TOTAL_HOURS:
            lt = time.localtime(ts)
            same_hour = [r for r in rows if time.localtime(r["hour"]).tm_hour == lt.tm_hour]
            same_day = [r for r in same_hour if time.localtime(r["hour"]).tm_wday == lt.tm_wday]
            slot = same_day if len(same_day) >= MIN_SLOT_SAMPLES else same_hour
            if len(slot) >= MIN_SLOT_SAMPLES:
                median = quantile([r[med_col] for r in slot], 0.5)
                upper = max(quantile([r[p95_col] for r in slot], 0.95), median + FLOORS[kind], median * 1.5)
                result = (median, upper)
        self._cache[key] = result
        return result


class AnomalyDetector:
    """
    Значення вище звичайної межі samples вимірів поспіль -> один виклик on_anomaly(ключ, значення, медіана).
    Після повернення в норму на стільки ж вимірів лічильник готовий повідомити знову.
    """

    def __init__(self, baseline: Baseline, on_anomaly: Callable[[str, str, float, float], None],
                 samples: int = 5) -> None:
        self.baseline = baseline
        self.on_anomaly = on_anomaly
        self.samples = max(1, int(samples))
        self._state: Dict[Tuple[str, str], list] = {}       # ключ -> [high_count, low_count, active]

    def check(self, metric_id: str, kind: str, value: Optional[float], ts: Optional[float] = None) -> None:
        if value is None:
            return
        usual = self.baseline.usual(metric_id, kind, ts)
        if usual is None:
            return
        median, upper = usual
        state = self._state.setdefault((metric_id, kind), [0, 0, False])
        if value > upper:
            state[0] += 1
            state[1] = 0
            if state[0] >= self.samples and not state[2]:
                state[2] = True
                self.on_anomaly(metric_id, kind, float(value), median)
        else:
            state[1] += 1
            state[0] = 0
            if state[1] >= self.samples:
                state[2] = False
