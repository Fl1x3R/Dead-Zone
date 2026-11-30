"""
analysis/forecast.py
====================
Прогноз заповнення каналу WAN (версія 0.5.0): лінійна регресія по добових максимумах завантаження.

Дані - погодинні підсумки (``metric_hourly``). Прогноз є лише тоді, коли є щонайменше MIN_DAYS різних діб
і тренд зростає; далекий (понад два роки) прогноз не показується - він нічого не означає.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np

MIN_DAYS = 7
TARGET_PCT = 90.0
MAX_WEEKS = 104
HISTORY_DAYS = 90
WAN_METRIC = "router:wan"


@dataclass
class Forecast:
    weeks: float          # за скільки тижнів тренд досягне TARGET_PCT (0 - вже там)
    current_pct: float    # значення тренду сьогодні, %
    slope_pct_week: float # зростання, відсоткових пунктів на тиждень
    days: int             # скільки діб даних


def daily_peaks(rows: List[dict], capacity_bps: float) -> List[Tuple[int, float]]:
    """[(номер доби, найбільше завантаження за добу у %)] з погодинних рядків."""
    peaks: dict = {}
    for r in rows:
        if r.get("bps_max") is None:
            continue
        lt = time.localtime(r["hour"])
        day = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, 0, 0, -1)) // 86400)
        pct = min(r["bps_max"] / capacity_bps * 100.0, 100.0)
        peaks[day] = max(pct, peaks.get(day, 0.0))
    return sorted(peaks.items())


def forecast_from_peaks(peaks: List[Tuple[int, float]], today: Optional[int] = None) -> Optional[Forecast]:
    if len(peaks) < MIN_DAYS:
        return None
    x = np.array([d for d, _p in peaks], dtype=float)
    y = np.array([p for _d, p in peaks], dtype=float)
    today = int(x[-1]) if today is None else today
    slope, intercept = np.polyfit(x - x[0], y, 1)
    current = float(slope * (today - x[0]) + intercept)
    if current >= TARGET_PCT:
        return Forecast(0.0, current, float(slope) * 7, len(peaks))
    if slope <= 1e-6:
        return None
    weeks = (TARGET_PCT - current) / slope / 7.0
    if weeks > MAX_WEEKS:
        return None
    return Forecast(float(weeks), current, float(slope) * 7, len(peaks))


def wan_forecast(db, capacity_bps: float, now: Optional[float] = None,
                 metric_id: str = WAN_METRIC) -> Optional[Forecast]:
    if not capacity_bps or capacity_bps <= 0:
        return None
    now = time.time() if now is None else now
    rows = db.hourly_rows(metric_id, now - HISTORY_DAYS * 86400, now)
    return forecast_from_peaks(daily_peaks(rows, capacity_bps))


def forecast_text(result: Forecast) -> str:
    from netops.i18n import _

    if result.weeks <= 0:
        return _("The internet link is already filled to {pct}% at its daily peaks. Consider a faster plan "
                 "or moving heavy downloads to the night.").format(pct=f"{result.current_pct:.0f}")
    return _("At the current growth the internet link will reach {target}% at daily peaks in about {weeks} "
             "weeks (now {pct}%, +{slope} points a week, based on {days} days).").format(
        target=f"{TARGET_PCT:.0f}", weeks=max(1, round(result.weeks)), pct=f"{result.current_pct:.0f}",
        slope=f"{result.slope_pct_week:.1f}", days=result.days)
