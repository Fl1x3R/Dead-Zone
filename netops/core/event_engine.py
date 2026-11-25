"""
core/event_engine.py
====================
Движок сповіщень: перевіряє поточний стан метрик і каналів,
генерує події Event при перевищенні порогів.

Захист від «брязкоту» (F-4.5): подія спрацьовує лише після
N послідовних вимірів (за замовчуванням N=3), повторне сповіщення
—  лише при зміні рівня.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional

from netops.core.messages import encode_msg

from netops.core.models import (
    Event, EventLevel, EventType,
    Link, LinkState,
    Node,
)

# Порогові значення за замовчуванням (F-4.1, F-4.2)
DEFAULT_WARN_PCT:     float = 70.0
DEFAULT_CRIT_PCT:     float = 90.0
DEFAULT_DEBOUNCE_N:   int   = 3      # кількість послідовних вимірів до спрацювання


# ---------------------------------------------------------------------------
# Внутрішній стан для дебаунсингу одного каналу/вузла
# ---------------------------------------------------------------------------

@dataclass
class _ObjectState:
    """Стан відстеження одного об'єкта (Link або Node)."""
    last_emitted_level: Optional[str] = None   # останній відправлений рівень
    consecutive_count:  int = 0                # кількість послідовних однакових вимірів
    current_level:      Optional[str] = None   # поточний рівень без дебаунсингу


class EventEngine:
    """
    Движок сповіщень.

    Використання::

        engine = EventEngine(on_event=lambda e: db.insert_event(e))
        engine.check_link(link)
        engine.check_node(node)
    """

    def __init__(
        self,
        on_event:    Callable[[Event], None],
        warn_pct:    float = DEFAULT_WARN_PCT,
        crit_pct:    float = DEFAULT_CRIT_PCT,
        debounce_n:  int   = DEFAULT_DEBOUNCE_N,
    ) -> None:
        self._on_event    = on_event
        self.warn_pct     = warn_pct
        self.crit_pct     = crit_pct
        self.debounce_n   = debounce_n

        # Збереження стану: ключ → _ObjectState
        self._states: Dict[str, _ObjectState] = {}

    # ------------------------------------------------------------------
    # Перевірка каналу
    # ------------------------------------------------------------------

    def check_link(self, link: Link) -> None:
        """
        Перевірити завантаженість каналу та згенерувати подію за потреби.
        """
        util = link.utilization
        if util is None:
            return  # ємність невідома — пропустити

        # Визначаємо поточний рівень
        if link.state == LinkState.DOWN:
            level = "down"
        elif util >= self.crit_pct:
            level = "critical"
        elif util >= self.warn_pct:
            level = "warning"
        else:
            level = "ok"

        self._process(
            obj_id=link.id,
            current_level=level,
            make_event=lambda lvl: self._link_event(link, lvl, util),
        )

    # ------------------------------------------------------------------
    # Перевірка вузла
    # ------------------------------------------------------------------

    def check_node(self, node: Node) -> None:
        """
        Перевірити стан вузла та згенерувати подію за потреби.
        """
        level = node.state.value  # "online", "offline", "unknown"
        self._process(
            obj_id=node.id,
            current_level=level,
            make_event=lambda lvl: self._node_event(node, lvl),
        )

    # ------------------------------------------------------------------
    # Оновити пороги (F-4.8)
    # ------------------------------------------------------------------

    def update_thresholds(
        self,
        warn_pct:   Optional[float] = None,
        crit_pct:   Optional[float] = None,
        debounce_n: Optional[int]   = None,
    ) -> None:
        if warn_pct is not None:
            self.warn_pct = warn_pct
        if crit_pct is not None:
            self.crit_pct = crit_pct
        if debounce_n is not None:
            self.debounce_n = debounce_n

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _process(
        self,
        obj_id:        str,
        current_level: str,
        make_event:    Callable[[str], Event],
    ) -> None:
        """
        Загальна логіка дебаунсингу та генерації подій.
        """
        state = self._states.setdefault(obj_id, _ObjectState())

        if state.current_level == current_level:
            state.consecutive_count += 1
        else:
            state.current_level = current_level
            state.consecutive_count = 1

        # Не спрацьовуємо, поки не набрано потрібної кількості
        if state.consecutive_count < self.debounce_n:
            return

        # Не повторювати одинакові рівні
        if state.last_emitted_level == current_level:
            return

        state.last_emitted_level = current_level
        event = make_event(current_level)
        self._on_event(event)

    def _link_event(self, link: Link, level: str, util: float) -> Event:
        level_map = {
            "ok":       (EventLevel.INFO,     EventType.LINK_NORMAL),
            "warning":  (EventLevel.WARNING,  EventType.LINK_WARNING),
            "critical": (EventLevel.CRITICAL, EventType.LINK_CRITICAL),
            "down":     (EventLevel.CRITICAL, EventType.LINK_DOWN),
        }
        ev_level, ev_type = level_map.get(level, (EventLevel.INFO, EventType.SYSTEM))
        util_s = f"{util:.1f}"
        desc_map = {
            "ok":       encode_msg("ev_link_ok", id=link.id, util=util_s),
            "warning":  encode_msg("ev_link_warn", id=link.id, util=util_s, thr=str(self.warn_pct)),
            "critical": encode_msg("ev_link_crit", id=link.id, util=util_s, thr=str(self.crit_pct)),
            "down":     encode_msg("ev_link_down", id=link.id),
        }
        return Event(
            ts=time.time(),
            level=ev_level,
            event_type=ev_type,
            obj_id=link.id,
            description=desc_map.get(level, f"{link.id}: {level}"),
        )

    def _node_event(self, node: Node, level: str) -> Event:
        name = node.display_name()
        desc_map = {
            "online":  encode_msg("ev_node_online", name=name),
            "offline": encode_msg("ev_node_offline", name=name),
            "unknown": encode_msg("ev_node_unknown", name=name),
        }
        level_map = {
            "online":  (EventLevel.INFO,     EventType.NODE_ONLINE),
            "offline": (EventLevel.CRITICAL, EventType.NODE_OFFLINE),
            "unknown": (EventLevel.INFO,     EventType.SYSTEM),
        }
        ev_level, ev_type = level_map.get(level, (EventLevel.INFO, EventType.SYSTEM))
        return Event(
            ts=time.time(),
            level=ev_level,
            event_type=ev_type,
            obj_id=node.id,
            description=desc_map.get(level, f"{node.id}: {level}"),
        )
