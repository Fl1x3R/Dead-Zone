"""
config/settings.py
==================
Завантаження та збереження налаштувань застосунку (NF-6).

Налаштування зберігаються у двох файлах:
    config/settings.json — загальні (не секретні)
    config/secrets.json  — облікові дані (у .gitignore)

Доступ через синглтон Settings.instance().
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

if getattr(sys, "frozen", False):
    exe_dir = Path(sys.executable).parent
    # Спершу батьківська папка: exe збирається в <проєкт>\dist, а config лежить у проєкті
    if (exe_dir.parent / "config" / "settings.json").exists():
        _PROJECT_ROOT = exe_dir.parent
    elif (exe_dir / "config" / "settings.json").exists():
        _PROJECT_ROOT = exe_dir
    elif (Path.cwd() / "config" / "settings.json").exists():
        _PROJECT_ROOT = Path.cwd()
    else:
        _PROJECT_ROOT = exe_dir
else:
    _PROJECT_ROOT = Path(__file__).parent.parent.parent

_SETTINGS_FILE = _PROJECT_ROOT / "config" / "settings.json"
_SECRETS_FILE  = _PROJECT_ROOT / "config" / "secrets.json"

# Налаштування за замовчуванням
_DEFAULTS: dict[str, Any] = {
    # Роутер
    "router_ip":           "",          # авто-визначення якщо порожньо
    "router_method":       "auto",      # auto | snmp | upnp | http_api
    "snmp_port":           161,
    # Інтервали опитування (секунди)
    "interval_traffic_s":  1.0,
    "interval_ping_s":     1.0,
    "interval_lan_scan_s": 60.0,
    "interval_tracert_s":  300.0,
    "interval_speedtest_s": 3600.0,
    # Пороги сповіщень
    "warn_pct":            70.0,
    "crit_pct":            90.0,
    "debounce_n":          3,
    # Системне сповіщення (трей) лише про нові/повернені пристрої, не позначені як «свої» (F-1.4)
    "notify_only_unknown_devices": False,
    # Ємність WAN, Мбіт/с (0 = взяти з виміру speedtest)
    "wan_capacity_mbps":   0,
    # Вимір ємності каналу (F-1.6)
    "speedtest_enabled":   True,
    # Справжнє захоплення пакетів цього ПК для анімації (потрібні scapy і Npcap)
    "packet_capture_enabled": False,
    # Зберігання
    "db_path":             "data/netops.db",
    # UI
    "language":            "uk",
    "theme":               "dark",
    "layout_mode":         "auto",
    # Екран вибору мови після завантаження вже пройдено (скидається кнопкою ✕ у налаштуваннях)
    "setup_completed":     False,
}


class Settings:
    """Синглтон-сховище налаштувань."""

    _instance: Optional["Settings"] = None

    def __init__(self) -> None:
        self._data: dict[str, Any] = dict(_DEFAULTS)
        self._secrets: dict[str, Any] = {}

    @classmethod
    def instance(cls) -> "Settings":
        if cls._instance is None:
            cls._instance = Settings()
            cls._instance.load()
        return cls._instance

    # ------------------------------------------------------------------
    # Getter / Setter
    # ------------------------------------------------------------------

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value

    def get_secret(self, key: str, default: str = "") -> str:
        return self._secrets.get(key, default)

    def set_secret(self, key: str, value: str) -> None:
        self._secrets[key] = value

    def reset_to_defaults(self) -> None:
        """Повернути початкові налаштування й зберегти. Логін і пароль роутера (secrets) не чіпаються,
        SNMP community повертається до "public"."""
        self._data = dict(_DEFAULTS)
        self._secrets["snmp_community"] = "public"
        self.save()

    # Зручний доступ через атрибути
    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return self._data.get(name)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def load(self) -> None:
        """Завантажити налаштування з файлів."""
        if _SETTINGS_FILE.exists():
            try:
                with _SETTINGS_FILE.open(encoding="utf-8") as f:
                    self._data.update(json.load(f))
            except Exception as exc:
                logger.warning("Не вдалося завантажити settings.json: %s", exc)

        if _SECRETS_FILE.exists():
            try:
                with _SECRETS_FILE.open(encoding="utf-8") as f:
                    self._secrets.update(json.load(f))
            except Exception as exc:
                logger.warning("Не вдалося завантажити secrets.json: %s", exc)

    def save(self) -> None:
        """Зберегти налаштування у файли."""
        _SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        try:
            with _SETTINGS_FILE.open("w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.error("Не вдалося зберегти settings.json: %s", exc)

        try:
            with _SECRETS_FILE.open("w", encoding="utf-8") as f:
                json.dump(self._secrets, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.error("Не вдалося зберегти secrets.json: %s", exc)
