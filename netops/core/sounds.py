"""
core/sounds.py
==============
Власні звуки: попередження, критична подія і запитання про незбережені зміни (assets/sounds/*.wav).

Звук грає winsound зі стандартної бібліотеки, асинхронно. Кілька подій поспіль дають один сигнал,
але критична подія чутна й одразу після попередження. Подія рівня INFO звуку не має.
"""
from __future__ import annotations

import ctypes
import logging
import os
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
QUESTION_FILE = SOUNDS_DIR / "question.wav"
# Звук, який Windows бере для звичайного сповіщення, - у схемі звуків користувача
_WINDOWS_SOUND_KEY = r"AppEvents\Schemes\Apps\.Default\Notification.Default\.Current"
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


def _windows_sound_path() -> Optional[Path]:
    """Файл стандартного звуку сповіщень Windows; None - у схемі звуків вибрано «(Немає)»."""
    try:
        import winreg
        value = winreg.QueryValue(winreg.HKEY_CURRENT_USER, _WINDOWS_SOUND_KEY)
    except (ImportError, OSError):
        return None
    path = Path(os.path.expandvars(value)) if value else None
    return path if path is not None and path.is_file() else None


def preview(level: EventLevel) -> bool:
    """Програти звук рівня одразу (кнопки в налаштуваннях)."""
    return _play(SOUND_FILES.get(level))


def preview_windows() -> bool:
    """Програти стандартний звук сповіщень Windows (кнопки в налаштуваннях)."""
    return _play(_windows_sound_path())


def play_question() -> bool:
    """Звук меню «Незбережені зміни»."""
    return _play(QUESTION_FILE)


def _play(path: Optional[Path]) -> bool:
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
