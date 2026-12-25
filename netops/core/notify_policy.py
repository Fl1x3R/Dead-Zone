"""
core/notify_policy.py
=====================
Що робити з подією (версія 0.4.4): записати в журнал, показати системне сповіщення, або ні те, ні інше.

Налаштування - блок `notifications` у settings.json:
    modes        {категорія: "popup" | "log" | "off"}
                 popup - журнал + сповіщення; log - лише журнал; off - подія ігнорується
    quiet_hours  {"enabled": bool, "start": "HH:MM", "end": "HH:MM"} - у ці години жодних сповіщень
                 (події однаково пишуться в журнал); інтервал може переходити через північ
    sound        "deadzone" - власні звуки, "windows" - стандартний звук системи, "off" - без звуку
    rtt_warn_ms / rtt_crit_ms / loss_warn_pct / loss_crit_pct - пороги затримки й втрат (EventEngine)

У режимі popup сповіщення спливають для WARNING/CRITICAL, а для категорій пристроїв - і для INFO
(«з'явився новий пристрій»). Відновлення каналу/затримки до норми (INFO) лише пишеться в журнал.
Окреме налаштування `notify_only_unknown_devices` звужує сповіщення про нові й повернені пристрої
до тих, що не позначені «своїми».
"""
from __future__ import annotations

import copy
from datetime import datetime, time as dtime
from typing import Any, Dict, Optional

from netops.core.models import Event, EventLevel, EventType
from netops.i18n import N_

MODE_POPUP = "popup"
MODE_LOG = "log"
MODE_OFF = "off"
MODES = (MODE_POPUP, MODE_LOG, MODE_OFF)

SOUND_DEADZONE = "deadzone"
SOUND_WINDOWS = "windows"
SOUND_OFF = "off"
SOUNDS = (SOUND_DEADZONE, SOUND_WINDOWS, SOUND_OFF)

# Категорії в порядку показу в налаштуваннях
CATEGORIES = ("device_new", "device_online", "device_offline", "device_watch", "link_load", "latency", "loss",
              "data_usage", "anomaly", "speedtest", "system")
_DEVICE_CATEGORIES = {"device_new", "device_online"}

# Назви категорій без двокрапки (фільтр журналу подій, версія 0.4.5)
CATEGORY_TITLES = {
    "device_new":     N_("New device"),
    "device_online":  N_("Device back online"),
    "device_offline": N_("Device lost"),
    "device_watch":   N_("Watched device"),
    "link_load":      N_("Links and failures"),
    "latency":        N_("High latency"),
    "loss":           N_("Packet loss"),
    "data_usage":     N_("Mobile data limit"),
    "anomaly":        N_("Unusual activity"),
    "speedtest":      N_("Capacity measured"),
    "system":         N_("System messages"),
}

_CATEGORY_OF_TYPE: Dict[EventType, str] = {
    EventType.NODE_DISCOVERED: "device_new",
    EventType.NODE_ONLINE:     "device_online",
    EventType.NODE_OFFLINE:    "device_offline",
    EventType.WATCH:           "device_watch",
    EventType.LINK_UP:         "link_load",
    EventType.LINK_DOWN:       "link_load",
    EventType.LINK_WARNING:    "link_load",
    EventType.LINK_CRITICAL:   "link_load",
    EventType.LINK_NORMAL:     "link_load",
    EventType.LATENCY:         "latency",
    EventType.LOSS:            "loss",
    EventType.SPEED_RESULT:    "speedtest",
    EventType.DATA_LIMIT:      "data_usage",
    EventType.ANOMALY:         "anomaly",
    EventType.CONNECTION:      "system",
    EventType.SYSTEM:          "system",
}

# Проблеми й нові незнайомі пристрої - сповіщення, решта - лише журнал (новий пристрій спливає з 0.7.0)
DEFAULT_NOTIFICATIONS: Dict[str, Any] = {
    "modes": {
        "device_new":     MODE_POPUP,
        "device_online":  MODE_LOG,
        "device_offline": MODE_POPUP,
        "device_watch":   MODE_POPUP,
        "link_load":      MODE_POPUP,
        "latency":        MODE_POPUP,
        "loss":           MODE_POPUP,
        "data_usage":     MODE_POPUP,
        "anomaly":        MODE_POPUP,
        "speedtest":      MODE_LOG,
        "system":         MODE_LOG,
    },
    "quiet_hours": {"enabled": False, "start": "23:00", "end": "07:00"},
    "sound": SOUND_DEADZONE,
    "rtt_warn_ms": 150,
    "rtt_crit_ms": 400,
    "loss_warn_pct": 3,
    "loss_crit_pct": 15,
}


def upgrade_modes(modes: Dict[str, str]) -> Dict[str, str]:
    """
    Режими, збережені до 0.7.0 (без "device_watch"). Якщо всі збережені режими
    збігаються з типовими, це означає, що користувач нічого не вибирав: він отримує нове типове значення
    для нових пристроїв. Якщо змінено хоч щось - вибір лишається як є.
    """
    if "device_watch" in modes:
        return modes
    before = {**DEFAULT_NOTIFICATIONS["modes"], "device_new": MODE_LOG}
    del before["device_watch"]
    upgraded = {**modes, "device_watch": MODE_POPUP}
    if all(before.get(key) == mode for key, mode in modes.items()):   # у файлах до 0.5.0 немає "anomaly"
        upgraded["device_new"] = MODE_POPUP
    return upgraded


def category_of(event: Event) -> str:
    return _CATEGORY_OF_TYPE.get(event.event_type, "system")


def merged_config(raw: Optional[dict]) -> Dict[str, Any]:
    """Налаштування користувача поверх типових: відсутні або зіпсовані значення беруться за замовчуванням."""
    cfg = copy.deepcopy(DEFAULT_NOTIFICATIONS)
    if not isinstance(raw, dict):
        return cfg
    modes = raw.get("modes")
    if isinstance(modes, dict):
        for key, value in modes.items():
            if key in cfg["modes"] and value in MODES:
                cfg["modes"][key] = value
    quiet = raw.get("quiet_hours")
    if isinstance(quiet, dict):
        cfg["quiet_hours"]["enabled"] = bool(quiet.get("enabled", False))
        for key in ("start", "end"):
            if _parse_hhmm(quiet.get(key)) is not None:
                cfg["quiet_hours"][key] = quiet[key]
    if raw.get("sound") in SOUNDS:
        cfg["sound"] = raw["sound"]
    for key in ("rtt_warn_ms", "rtt_crit_ms", "loss_warn_pct", "loss_crit_pct"):
        try:
            value = float(raw.get(key, cfg[key]))
            if value > 0:
                cfg[key] = value
        except (TypeError, ValueError):
            pass
    return cfg


def _parse_hhmm(text: Any) -> Optional[dtime]:
    try:
        hours, minutes = str(text).split(":")
        return dtime(int(hours), int(minutes))
    except (ValueError, AttributeError):
        return None


def in_quiet_hours(cfg: Dict[str, Any], now: datetime) -> bool:
    quiet = cfg["quiet_hours"]
    if not quiet.get("enabled"):
        return False
    start, end = _parse_hhmm(quiet["start"]), _parse_hhmm(quiet["end"])
    if start is None or end is None or start == end:
        return False
    current = now.time()
    if start < end:
        return start <= current < end
    return current >= start or current < end   # через північ, напр. 23:00-07:00


class NotificationPolicy:
    """Рішення для однієї події за налаштуваннями."""

    def __init__(self, raw_config: Optional[dict], only_unknown_devices: bool = False) -> None:
        self.config = merged_config(raw_config)
        self.only_unknown_devices = bool(only_unknown_devices)

    def mode(self, category: str) -> str:
        return self.config["modes"].get(category, MODE_LOG)

    def should_log(self, event: Event) -> bool:
        return self.mode(category_of(event)) != MODE_OFF

    def should_popup(self, event: Event, trusted: bool = False, now: Optional[datetime] = None) -> bool:
        category = category_of(event)
        if self.mode(category) != MODE_POPUP:
            return False
        if in_quiet_hours(self.config, now or datetime.now()):
            return False
        if category == "device_watch":
            return True                    # і «зник», і «знову відповідає»: за ним просили стежити
        if category in _DEVICE_CATEGORIES:
            return not (self.only_unknown_devices and trusted)
        return event.level in (EventLevel.WARNING, EventLevel.CRITICAL)
