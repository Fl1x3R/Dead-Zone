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
from typing import Dict, Optional

logger = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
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


class MemoryRegistry:
    """Підміна реєстру для тестів."""

    def __init__(self) -> None:
        self.values: Dict[str, str] = {}

    def get(self, name: str) -> Optional[str]:
        return self.values.get(name)

    def set(self, name: str, value: str) -> None:
        self.values[name] = value

    def delete(self, name: str) -> None:
        self.values.pop(name, None)


_registry = WinRegistry()


def is_supported() -> bool:
    """Автозапуск можливий лише для зібраного exe на Windows."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def command() -> str:
    """Командний рядок для запуску: "<exe>" --minimized."""
    return f'"{sys.executable}" {MINIMIZED_ARG}'


def is_enabled() -> bool:
    """True, якщо в реєстрі є запис саме для цього exe."""
    value = _registry.get(VALUE_NAME)
    return bool(value) and value.strip().lower() == command().lower()


def set_enabled(enabled: bool) -> bool:
    """Увімкнути/вимкнути автозапуск. False - не вдалося (немає підтримки або помилка реєстру)."""
    if enabled and not is_supported():
        return False
    try:
        if enabled:
            _registry.set(VALUE_NAME, command())
        else:
            _registry.delete(VALUE_NAME)
        return True
    except OSError as exc:
        logger.warning("autostart: не вдалося змінити реєстр: %s", exc)
        return False
