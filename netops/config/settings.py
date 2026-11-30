"""
config/settings.py
==================
Завантаження та збереження налаштувань застосунку (NF-6).

Налаштування зберігаються:
    config/settings.json   — загальні (не секретні)
    Credential Manager     — облікові дані (версія 0.4.4, через config/secret_store.py)
    config/secrets.json    — лише якщо Credential Manager недоступний; старий файл
                             переноситься в Credential Manager і видаляється при запуску

Доступ через синглтон Settings.instance().
"""

from __future__ import annotations

import copy
import json
import logging
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from netops.config.secret_store import SecretStore, default_store
from netops.core.notify_policy import DEFAULT_NOTIFICATIONS, MODE_POPUP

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
    # Драйвер роутера для клієнтів/імен/портів (0.4.4): auto | off | ім'я драйвера
    "router_driver_mode":  "auto",
    "router_driver":       "",          # драйвер, що працював минулого разу (перевіряється першим)
    "router_drivers_experimental": False,   # неофіційні вебінтерфейси (ASUS, NETGEAR, Tenda)
    "interval_router_clients_s": 60.0,
    # Пасивний DHCP: імена й ОС пристроїв з широкомовних DHCP-запитів (потрібен Npcap)
    "dhcp_sniff_enabled":  True,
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
    # Типи подій (сповіщення / лише журнал / вимкнено), тихі години, пороги RTT і втрат (0.4.4)
    "notifications":       copy.deepcopy(DEFAULT_NOTIFICATIONS),
    # Трей (0.4.4): закриття вікна ховає програму в трей, моніторинг триває
    "close_to_tray":       False,
    # Історія доступності пристроїв (таблиця presence), діб
    "presence_retention_days": 90,
    # Ємність WAN, Мбіт/с (0 = взяти з виміру speedtest)
    "wan_capacity_mbps":   0,
    # Вимір ємності каналу (F-1.6)
    "speedtest_enabled":   True,
    # Розумний аналіз (0.5.0)
    "anomaly_enabled":     True,        # незвичні затримка, втрати, трафік для цієї години
    "anomaly_samples":     5,           # вимірів поспіль вище звичайної межі
    "wifi_scan_enabled":   True,        # огляд Wi-Fi (netsh), сигнал ПК
    "dns_check_enabled":   True,        # порівняння DNS роутера з 1.1.1.1 / 8.8.8.8
    # iperf3 (необов'язково, 0.4.5): сервер "host" або "host:port"; шлях до iperf3.exe (порожньо - з PATH)
    "iperf3_server":       "",
    "iperf3_path":         "",
    # Лімітне (мобільне) з'єднання (0.4.4): auto - як каже Windows (телефон / модем - лімітне), on, off
    "metered_mode":        "auto",
    "metered_save_traffic": True,       # на лімітному: без speedtest, traceroute у metered_traceroute_factor раз рідше
    "metered_traceroute_factor": 4,
    "mobile_data_limit_mb": 0,          # місячний ліміт мобільних даних (0 - без ліміту)
    "mobile_data_warn_pct": 80,
    "interval_connection_s": 30.0,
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
    # Фабрика сховища секретів; тести підмінюють її на MemoryStore
    _store_factory: Callable[[], SecretStore] = staticmethod(default_store)

    def __init__(self) -> None:
        self._data: dict[str, Any] = copy.deepcopy(_DEFAULTS)
        self._secrets: dict[str, Any] = {}       # кеш прочитаних/заданих секретів
        self._dirty_secrets: set[str] = set()    # змінені, ще не записані в сховище
        self._store: SecretStore = type(self)._store_factory()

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

    @property
    def secrets_in_credential_manager(self) -> bool:
        """True - секрети в Windows Credential Manager; False - запасний файл secrets.json."""
        return bool(self._store.available)

    def get_secret(self, key: str, default: str = "") -> str:
        if key not in self._secrets and self._store.available:
            value = self._store.get(key)
            if value is not None:
                self._secrets[key] = value
        return self._secrets.get(key, default)

    def set_secret(self, key: str, value: str) -> None:
        self._secrets[key] = value
        self._dirty_secrets.add(key)

    def reset_to_defaults(self) -> None:
        """Повернути початкові налаштування й зберегти. Логін і пароль роутера (secrets) не чіпаються,
        SNMP community повертається до "public"."""
        self._data = copy.deepcopy(_DEFAULTS)
        self.set_secret("snmp_community", "public")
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
                    stored = json.load(f)
                self._data.update(stored)
                self._upgrade_notifications(stored)
            except Exception as exc:
                logger.warning("Не вдалося завантажити settings.json: %s", exc)

        if _SECRETS_FILE.exists():
            try:
                with _SECRETS_FILE.open(encoding="utf-8") as f:
                    file_secrets = json.load(f)
            except Exception as exc:
                logger.warning("Не вдалося завантажити secrets.json: %s", exc)
                file_secrets = {}
            if self._store.available:
                self._migrate_secrets_file(file_secrets)
            else:
                self._secrets.update(file_secrets)

    def _upgrade_notifications(self, stored: dict) -> None:
        """
        До 0.4.4 прапорець «лише про незнайомі пристрої» сам вмикав сповіщення про нові/повернені
        пристрої. Тепер це окремі режими - тож для такого користувача вони стають «сповіщення».
        """
        if "notifications" in stored or not stored.get("notify_only_unknown_devices"):
            return
        modes = self._data["notifications"]["modes"]
        modes["device_new"] = MODE_POPUP
        modes["device_online"] = MODE_POPUP

    def _migrate_secrets_file(self, file_secrets: dict) -> None:
        """
        Старий config/secrets.json -> Credential Manager. Файл видаляється лише тоді, коли всі значення
        записано; інакше в ньому лишаються ті, що записати не вдалося.
        """
        left: dict[str, Any] = {}
        for key, value in file_secrets.items():
            try:
                self._store.set(key, str(value))
                self._secrets[key] = str(value)
            except Exception as exc:   # noqa: BLE001
                logger.warning("Секрет %s не перенесено в Credential Manager: %s", key, exc)
                left[key] = value
        try:
            if left:
                self._write_secrets_file(left)
            else:
                _SECRETS_FILE.unlink()
                logger.info("Секрети перенесено в Windows Credential Manager, secrets.json видалено")
        except OSError as exc:
            logger.warning("Не вдалося оновити secrets.json після перенесення: %s", exc)

    @staticmethod
    def _write_secrets_file(secrets: dict) -> None:
        with _SECRETS_FILE.open("w", encoding="utf-8") as f:
            json.dump(secrets, f, ensure_ascii=False, indent=2)

    def save(self) -> None:
        """Зберегти налаштування у файл, а змінені секрети - у Credential Manager (або secrets.json)."""
        _SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        try:
            with _SETTINGS_FILE.open("w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.error("Не вдалося зберегти settings.json: %s", exc)

        if self._store.available:
            for key in sorted(self._dirty_secrets):
                try:
                    self._store.set(key, str(self._secrets.get(key, "")))
                    self._dirty_secrets.discard(key)
                except Exception as exc:   # noqa: BLE001
                    logger.error("Не вдалося зберегти секрет %s у Credential Manager: %s", key, exc)
            return
        try:
            self._write_secrets_file(self._secrets)
            self._dirty_secrets.clear()
        except Exception as exc:
            logger.error("Не вдалося зберегти secrets.json: %s", exc)
