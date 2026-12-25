"""
core/models.py
==============
Спільні dataclass-моделі, що фіксують інтерфейс між модулями.
Визначено на тижні 1 згідно з ТЗ, розділ 6 «Основні сутності даних».
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

# Службові значення, що зберігаються в базі. Мовою інтерфейсу вони показуються через core.labels.
VENDOR_UNKNOWN = "Unknown"            # виробника за MAC не знайдено
VENDOR_PRIVATE = "Private address"    # рандомізований (приватний) MAC
INTERNET_NAME = "Internet"            # ім'я вузла «Інтернет»
ISP_ROUTER_CGNAT = "ISP router / CGNAT"           # роутер провайдера за адресою CGNAT (100.64/10)
ISP_ROUTER_DOUBLE_NAT = "ISP router (double NAT)"  # роутер провайдера (подвійний NAT)
HOP_NO_RESPONSE = "Hop {n}: no response"          # заглушка хопа traceroute без відповіді


# ---------------------------------------------------------------------------
# Перелічення
# ---------------------------------------------------------------------------

class NodeType(str, Enum):
    """Тип вузла мережі."""
    PC       = "pc"
    ROUTER   = "router"
    SWITCH   = "switch"
    PHONE    = "phone"
    TV       = "tv"
    IOT      = "iot"
    HOP      = "hop"        # транзитний вузол traceroute
    INTERNET = "internet"
    UNKNOWN  = "unknown"


class LinkType(str, Enum):
    """Тип каналу зв'язку."""
    ETHERNET = "ethernet"
    WIFI     = "wifi"
    WAN      = "wan"
    VIRTUAL  = "virtual"    # для режиму what-if
    UNKNOWN  = "unknown"


class NodeState(str, Enum):
    """Стан вузла."""
    ONLINE  = "online"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


class LinkState(str, Enum):
    """Стан каналу."""
    OK       = "ok"
    WARNING  = "warning"    # > 70 % завантаження
    CRITICAL = "critical"   # > 90 % завантаження
    DOWN     = "down"
    UNKNOWN  = "unknown"


class EventLevel(str, Enum):
    """Рівень критичності події."""
    INFO     = "INFO"
    WARNING  = "WARNING"
    CRITICAL = "CRITICAL"


class EventType(str, Enum):
    """Тип події."""
    LINK_UP          = "link_up"
    LINK_DOWN        = "link_down"
    LINK_WARNING     = "link_warning"
    LINK_CRITICAL    = "link_critical"
    LINK_NORMAL      = "link_normal"
    NODE_ONLINE      = "node_online"
    NODE_OFFLINE     = "node_offline"
    NODE_DISCOVERED  = "node_discovered"
    SPEED_RESULT     = "speed_result"
    LATENCY          = "latency"        # RTT вище порога / повернувся до норми (0.4.4)
    LOSS             = "loss"           # втрати пакетів вище порога / норма (0.4.4)
    DATA_LIMIT       = "data_limit"     # мобільні дані за місяць наближаються до ліміту / вичерпано (0.4.4)
    CONNECTION       = "connection"     # лімітне з'єднання, IPv4 недоступний тощо (0.4.4)
    WATCH            = "watch"          # пристрій під наглядом зник / повернувся (0.7.0)
    ANOMALY          = "anomaly"        # незвичні затримка / втрати / трафік для цієї години (0.5.0)
    SYSTEM           = "system"


# ---------------------------------------------------------------------------
# Node
# ---------------------------------------------------------------------------

@dataclass
class Node:
    """
    Вузол мережі.

    Attributes:
        id:           Унікальний рядковий ідентифікатор (IP або MAC).
        node_type:    Тип вузла (NodeType).
        ip:           IP-адреса (може бути None для деяких вузлів).
        mac:          MAC-адреса (може бути None).
        vendor:       Виробник за OUI-базою.
        hostname:     DNS/NetBIOS ім'я (якщо вдалося визначити).
        state:        Поточний стан (NodeState).
        last_seen:    Unix timestamp останнього виявлення.
        is_virtual:   True — вузол доданий вручну в режимі what-if.
        extra:        Довільні додаткові атрибути.
    """
    id:          str
    node_type:   NodeType  = NodeType.UNKNOWN
    ip:          Optional[str] = None
    mac:         Optional[str] = None
    vendor:      Optional[str] = None
    hostname:    Optional[str] = None
    state:       NodeState = NodeState.UNKNOWN
    last_seen:   float     = field(default_factory=time.time)
    is_virtual:  bool      = False
    extra:       dict      = field(default_factory=dict)

    def known_name(self) -> Optional[str]:
        """Назва, задана користувачем, інакше виявлене ім'я; None - немає жодної."""
        return (self.extra or {}).get("custom_name") or self.hostname

    def display_name(self) -> str:
        """Зрозуміле для людини ім'я вузла."""
        return self.known_name() or self.ip or self.mac or self.id


# ---------------------------------------------------------------------------
# Link
# ---------------------------------------------------------------------------

@dataclass
class DeviceOverride:
    """
    Налаштування користувача для одного пристрою LAN, окремо від того, що знаходить сканер.
    Ключ - MAC, тому вони переживають зміну IP пристрою та повторне сканування (версія 0.4.3).

    Attributes:
        mac:         MAC-адреса пристрою (первинний ключ).
        custom_name: Назва, задана користувачем; None - показувати виявлене ім'я.
        custom_type: Тип, заданий користувачем; None - показувати тип, визначений сканером.
        notes:       Довільні нотатки користувача.
        trusted:     True - користувач позначив пристрій як «свій».
        updated_at:  Unix timestamp останньої зміни.
        watched:     True - за пристроєм стежать: частий ping і окреме сповіщення (версія 0.7.0).
        watch_rtt_ms, watch_loss_pct: власні пороги; None - спільні пороги з налаштувань.
    """
    mac:         str
    custom_name: Optional[str] = None
    custom_type: Optional[NodeType] = None
    notes:       str = ""
    trusted:     bool = False
    updated_at:  float = field(default_factory=time.time)
    watched:     bool = False
    watch_rtt_ms:   Optional[float] = None
    watch_loss_pct: Optional[float] = None

    def is_empty(self) -> bool:
        """True, якщо жодне поле не задано (запис можна не зберігати в БД)."""
        return (not self.custom_name and self.custom_type is None and not self.notes and not self.trusted
                and not self.watched and self.watch_rtt_ms is None and self.watch_loss_pct is None)


# ---------------------------------------------------------------------------
# Link
# ---------------------------------------------------------------------------

@dataclass
class Link:
    """
    Канал між двома вузлами.

    Attributes:
        id:           Унікальний рядковий ідентифікатор.
        src_id:       id вузла-джерела.
        dst_id:       id вузла-призначення.
        link_type:    Тип каналу (LinkType).
        capacity_bps: Пропускна здатність, біт/с (None = невідома).
        current_rx_bps: Поточне завантаження на прийом, біт/с.
        current_tx_bps: Поточне завантаження на передачу, біт/с.
        state:        Стан каналу (LinkState).
        is_virtual:   True — канал доданий у режимі what-if.
        extra:        Довільні додаткові атрибути.
    """
    id:              str
    src_id:          str
    dst_id:          str
    link_type:       LinkType  = LinkType.UNKNOWN
    capacity_bps:    Optional[float] = None
    current_rx_bps:  float = 0.0
    current_tx_bps:  float = 0.0
    state:           LinkState = LinkState.UNKNOWN
    is_virtual:      bool  = False
    extra:           dict  = field(default_factory=dict)

    @property
    def utilization(self) -> Optional[float]:
        """Завантаженість каналу у відсотках (None якщо ємність невідома)."""
        if not self.capacity_bps:
            return None
        peak = max(self.current_rx_bps, self.current_tx_bps)
        return min(peak / self.capacity_bps * 100, 100.0)


# ---------------------------------------------------------------------------
# Metric
# ---------------------------------------------------------------------------

@dataclass
class Metric:
    """
    Одиниця метрики, зібраної колектором.

    Attributes:
        id:        Ідентифікатор вузла або каналу.
        ts:        Unix timestamp виміру.
        rx_bps:    Швидкість прийому, біт/с.
        tx_bps:    Швидкість передачі, біт/с.
        rtt_ms:    Затримка, мс.
        jitter_ms: Джитер, мс.
        loss_pct:  Відсоток втрат пакетів (0–100).
    """
    id:         str
    ts:         float = field(default_factory=time.time)
    rx_bps:     Optional[float] = None
    tx_bps:     Optional[float] = None
    rtt_ms:     Optional[float] = None
    jitter_ms:  Optional[float] = None
    loss_pct:   Optional[float] = None


# ---------------------------------------------------------------------------
# Event
# ---------------------------------------------------------------------------

@dataclass
class Event:
    """
    Подія в системі сповіщень.

    Attributes:
        ts:          Unix timestamp події.
        level:       Рівень критичності (EventLevel).
        event_type:  Тип події (EventType).
        obj_id:      Ідентифікатор об'єкта (вузла/каналу).
        description: Текстовий опис для відображення в UI.
    """
    ts:          float      = field(default_factory=time.time)
    level:       EventLevel = EventLevel.INFO
    event_type:  EventType  = EventType.SYSTEM
    obj_id:      str        = ""
    description: str        = ""
