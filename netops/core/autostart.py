"""
core/autostart.py
=================
Автозапуск Dead Zone разом з Windows (версія 0.4.4) - лише за згодою користувача.

Значення «DeadZone» у HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run (без прав адміністратора):
шлях до exe з параметром --minimized (програма стартує в треї). Джерело правди - сам реєстр, а не
settings.json: якщо користувач вимкне автозапуск у «Диспетчері завдань», налаштування це побачить.

Доступно лише для зібраного exe: для запуску з .venv шлях до python.exe + модуль - крихкий варіант,
тож прапорець у налаштуваннях вимкнено з поясненням.
"""
from __future__ import annotations

import logging
import sys
from typing import Dict, Optional, Set

logger = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# Тут Windows запам'ятовує вимкнене в «Диспетчері завдань»; сам запис у Run при цьому лишається
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = "DeadZone"
MINIMIZED_ARG = "--minimized"


class WinRegistry:
    """Доступ до HKCU\\...\\Run через winreg."""

    def get(self, name: str) -> Optional[str]:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
                value, _kind = winreg.QueryValueEx(key, name)
                return str(value)
        except OSError:
            return None

    def set(self, name: str, value: str) -> None:
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    def delete(self, name: str) -> None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            pass

    def is_blocked(self, name: str) -> bool:
        """Чи вимкнено запис у «Диспетчері завдань» або «Параметрах» Windows (непарний перший байт)."""
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY, 0, winreg.KEY_READ) as key:
                value, _kind = winreg.QueryValueEx(key, name)
                return isinstance(value, bytes) and bool(value) and bool(value[0] & 1)
        except OSError:
            return False

    def unblock(self, name: str) -> None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            pass


class MemoryRegistry:
    """Підміна реєстру для тестів."""

    def __init__(self) -> None:
        self.values: Dict[str, str] = {}
        self.blocked: Set[str] = set()

    def get(self, name: str) -> Optional[str]:
        return self.values.get(name)

    def set(self, name: str, value: str) -> None:
        self.values[name] = value

    def delete(self, name: str) -> None:
        self.values.pop(name, None)

    def is_blocked(self, name: str) -> bool:
        return name in self.blocked

    def unblock(self, name: str) -> None:
        self.blocked.discard(name)


_registry = WinRegistry()


def is_supported() -> bool:
    """Автозапуск можливий лише для зібраного exe на Windows."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def command() -> str:
    """Командний рядок для запуску: "<exe>" --minimized."""
    return f'"{sys.executable}" {MINIMIZED_ARG}'


def is_enabled() -> bool:
    """True, якщо в реєстрі є запис саме для цього exe і його не вимкнено у Windows."""
    value = _registry.get(VALUE_NAME)
    return bool(value) and value.strip().lower() == command().lower() and not _registry.is_blocked(VALUE_NAME)


def set_enabled(enabled: bool) -> bool:
    """Увімкнути/вимкнути автозапуск. False - не вдалося (немає підтримки або помилка реєстру)."""
    if enabled and not is_supported():
        return False
    try:
        if enabled:
            _registry.set(VALUE_NAME, command())
            _registry.unblock(VALUE_NAME)
        else:
            _registry.delete(VALUE_NAME)
        return True
    except OSError as exc:
        logger.warning("autostart: не вдалося змінити реєстр: %s", exc)
        return False


def take_over() -> None:
    """Перевести наявний автозапуск старої версії на цей exe; вимкнений у Windows лишається вимкненим."""
    try:
        if _registry.get(VALUE_NAME):
            _registry.set(VALUE_NAME, command())
    except OSError as exc:
        logger.warning("autostart: не вдалося змінити реєстр: %s", exc)
