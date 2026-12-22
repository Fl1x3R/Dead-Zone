"""
core/sounds.py
==============
Власні звуки сповіщень: попередження і критична подія (assets/sounds/*.wav).

Звук грає winsound зі стандартної бібліотеки, асинхронно. Кілька подій поспіль дають один сигнал,
але критична подія чутна й одразу після попередження. Подія рівня INFO звуку не має.
"""
from __future__ import annotations

import ctypes
import logging
import time
from pathlib import Path
from typing import Callable, Optional

from netops.core.models import EventLevel

logger = logging.getLogger(__name__)

SOUNDS_DIR = Path(__file__).resolve().parents[1] / "assets" / "sounds"
SOUND_FILES = {
    EventLevel.WARNING:  SOUNDS_DIR / "warning.wav",
    EventLevel.CRITICAL: SOUNDS_DIR / "critical.wav",
}
_RANK = {EventLevel.WARNING: 1, EventLevel.CRITICAL: 2}
MIN_INTERVAL_S = 5.0

# SHQueryUserNotificationState: стани, у яких Windows показує сповіщення (звичайний і застосунок із Store).
# У решті (гра чи відео на весь екран, презентація, заблокований екран) сповіщення не видно - мовчить і звук.
_STATES_WITH_SOUND = (5, 7)


def _play_file(path: Path) -> None:
    import winsound
    winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


def _user_state() -> Optional[int]:
    state = ctypes.c_int()
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0:
            return state.value
    except (AttributeError, OSError):
        pass
    return None


def preview(level: EventLevel) -> bool:
    """Програти звук рівня одразу (кнопки в налаштуваннях)."""
    path = SOUND_FILES.get(level)
    if path is None:
        return False
    try:
        _play_file(path)
    except (ImportError, OSError, RuntimeError) as exc:      # немає аудіопристрою або файлу
        logger.warning("Alert sound failed: %s", exc)
        return False
    return True


class AlertSound:
    """Звук сповіщення з обмеженням частоти."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._last_ts: Optional[float] = None
        self._last_rank = 0

    def play(self, level: EventLevel) -> bool:
        rank = _RANK.get(level, 0)
        if not rank:
            return False
        now = self._clock()
        recent = self._last_ts is not None and now - self._last_ts < MIN_INTERVAL_S
        if recent and rank <= self._last_rank:
            return False
        state = _user_state()
        if state is not None and state not in _STATES_WITH_SOUND:
            return False
        self._last_ts, self._last_rank = now, rank
        return preview(level)
