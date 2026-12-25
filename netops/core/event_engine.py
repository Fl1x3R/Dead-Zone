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
    Metric,
    Node,
)

# Порогові значення за замовчуванням (F-4.1, F-4.2)
DEFAULT_WARN_PCT:     float = 70.0
DEFAULT_CRIT_PCT:     float = 90.0
DEFAULT_DEBOUNCE_N:   int   = 3      # кількість послідовних вимірів до спрацювання
# Пороги затримки й втрат (версія 0.4.4; налаштовуються в блоці notifications)
DEFAULT_RTT_WARN_MS:   float = 150.0
DEFAULT_RTT_CRIT_MS:   float = 400.0
DEFAULT_LOSS_WARN_PCT: float = 3.0
DEFAULT_LOSS_CRIT_PCT: float = 15.0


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
        rtt_warn_ms:   float = DEFAULT_RTT_WARN_MS,
        rtt_crit_ms:   float = DEFAULT_RTT_CRIT_MS,
        loss_warn_pct: float = DEFAULT_LOSS_WARN_PCT,
        loss_crit_pct: float = DEFAULT_LOSS_CRIT_PCT,
    ) -> None:
        self._on_event    = on_event
        self.warn_pct     = warn_pct
        self.crit_pct     = crit_pct
        self.debounce_n   = debounce_n
        self.rtt_warn_ms   = rtt_warn_ms
        self.rtt_crit_ms   = rtt_crit_ms
        self.loss_warn_pct = loss_warn_pct
        self.loss_crit_pct = loss_crit_pct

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

        # Відмову каналу повідомляє check_reachability (за ping) - тут лише навантаження
        if link.state == LinkState.DOWN:
            return
        if util >= self.crit_pct:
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
    # Перевірка затримки й втрат (ping, версія 0.4.4)
    # ------------------------------------------------------------------

    def check_metric(self, metric: Metric, name: str = "", obj_id: str = "",
                     rtt_warn_ms: Optional[float] = None, loss_warn_pct: Optional[float] = None) -> None:
        """
        RTT і втрати однієї цілі ping (metric.id = "ping:<ціль>"). Кожна величина має власний стан
        дебаунсингу. Початковий стан «норма» не створює події - лише перехід з проблеми назад.
        Ціль, що не відповіла взагалі (100 % втрат, RTT None), оцінюється лише за втратами.

        Для пристрою під наглядом (0.7.0): name і obj_id - назва в тексті й об'єкт події, а власний поріг
        замінює обидва спільні: вище нього - попередження (критичного рівня в такого порога немає).
        """
        target = name or (metric.id.split(":", 1)[1] if ":" in metric.id else metric.id)
        event_obj = obj_id or metric.id
        rtt_warn, rtt_crit = (rtt_warn_ms, float("inf")) if rtt_warn_ms else (self.rtt_warn_ms, self.rtt_crit_ms)
        loss_warn, loss_crit = ((loss_warn_pct, float("inf")) if loss_warn_pct
                                else (self.loss_warn_pct, self.loss_crit_pct))
        if metric.rtt_ms is not None:
            level = self._grade(metric.rtt_ms, rtt_warn, rtt_crit)
            self._process(
                obj_id=f"{metric.id}:rtt", current_level=level, quiet_initial_ok=True,
                make_event=lambda lvl, m=metric: self._metric_event(
                    event_obj, EventType.LATENCY, lvl, "rtt", target, m.rtt_ms,
                    rtt_warn if lvl == "warning" else rtt_crit),
            )
        if metric.loss_pct is not None:
            level = self._grade(metric.loss_pct, loss_warn, loss_crit)
            self._process(
                obj_id=f"{metric.id}:loss", current_level=level, quiet_initial_ok=True,
                make_event=lambda lvl, m=metric: self._metric_event(
                    event_obj, EventType.LOSS, lvl, "loss", target, m.loss_pct,
                    loss_warn if lvl == "warning" else loss_crit),
            )

    # ------------------------------------------------------------------
    # Відмова / відновлення каналу (F-4.3, F-4.4, версія 0.4.5)
    # ------------------------------------------------------------------

    def check_reachability(self, obj_id: str, reachable: bool,
                           make_event: Callable[[bool], Event]) -> Optional[bool]:
        """
        Чи є зв'язок через канал (шлюз відповідає / інтернет відповідає). Відмова - після debounce_n
        вимірів поспіль, відновлення - так само; початковий стан «є зв'язок» події не створює.
        Повертає усталений стан: True - зв'язок є, False - відмова, None - ще не усталився.
        """
        key = f"{obj_id}:reach"
        self._process(obj_id=key, current_level="up" if reachable else "down", quiet_initial_ok=True,
                      ok_level="up", make_event=lambda lvl: make_event(lvl == "up"))
        state = self._states[key].last_emitted_level
        return None if state is None else state == "up"

    def reachability(self, obj_id: str) -> Optional[bool]:
        state = self._states.get(f"{obj_id}:reach")
        if state is None or state.last_emitted_level is None:
            return None
        return state.last_emitted_level == "up"

    def forget(self, *obj_ids: str) -> None:
        """Забути стан об'єктів: стеження вимкнено або адресу роутера змінено - відлік починається заново."""
        for obj_id in obj_ids:
            for suffix in ("", ":reach", ":rtt", ":loss"):
                self._states.pop(obj_id + suffix, None)

    @staticmethod
    def _grade(value: float, warn: float, crit: float) -> str:
        if value >= crit:
            return "critical"
        if value >= warn:
            return "warning"
        return "ok"

    # ------------------------------------------------------------------
    # Оновити пороги (F-4.8)
    # ------------------------------------------------------------------

    def update_thresholds(
        self,
        warn_pct:   Optional[float] = None,
        crit_pct:   Optional[float] = None,
        debounce_n: Optional[int]   = None,
        rtt_warn_ms:   Optional[float] = None,
        rtt_crit_ms:   Optional[float] = None,
        loss_warn_pct: Optional[float] = None,
        loss_crit_pct: Optional[float] = None,
    ) -> None:
        if warn_pct is not None:
            self.warn_pct = warn_pct
        if crit_pct is not None:
            self.crit_pct = crit_pct
        if debounce_n is not None:
            self.debounce_n = debounce_n
        if rtt_warn_ms is not None:
            self.rtt_warn_ms = rtt_warn_ms
        if rtt_crit_ms is not None:
            self.rtt_crit_ms = rtt_crit_ms
        if loss_warn_pct is not None:
            self.loss_warn_pct = loss_warn_pct
        if loss_crit_pct is not None:
            self.loss_crit_pct = loss_crit_pct

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _process(
        self,
        obj_id:        str,
        current_level: str,
        make_event:    Callable[[str], Event],
        quiet_initial_ok: bool = False,
        ok_level: str = "ok",
    ) -> None:
        """
        Загальна логіка дебаунсингу та генерації подій.
        quiet_initial_ok - перший стабільний стан ok_level запам'ятати без події (нема з чого «повертатись»).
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

        first = state.last_emitted_level is None
        state.last_emitted_level = current_level
        if quiet_initial_ok and first and current_level == ok_level:
            return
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

    @staticmethod
    def _metric_event(obj_id: str, ev_type: EventType, level: str, kind: str,
                      target: str, value: float, thr: float) -> Event:
        ev_level = {"warning": EventLevel.WARNING, "critical": EventLevel.CRITICAL}.get(level, EventLevel.INFO)
        code = {"warning": f"ev_{kind}_warn", "critical": f"ev_{kind}_crit"}.get(level, f"ev_{kind}_ok")
        params = {"target": target, kind: f"{value:.0f}" if kind == "rtt" else f"{value:.1f}"}
        if level != "ok":
            params["thr"] = f"{thr:g}"
        return Event(ts=time.time(), level=ev_level, event_type=ev_type, obj_id=obj_id,
                     description=encode_msg(code, **params))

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
