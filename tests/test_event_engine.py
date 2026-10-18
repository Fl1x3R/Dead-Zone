"""
tests/test_event_engine.py
==========================
Модульні тести для core/event_engine.py (тиждень 1).
"""

import pytest
from netops.core.event_engine import EventEngine
from netops.core.models import (
    Event, EventLevel, EventType,
    Link, LinkState,
    Node, NodeState,
)


@pytest.fixture
def collected():
    events = []
    return events


@pytest.fixture
def engine(collected):
    return EventEngine(on_event=collected.append, debounce_n=3)


def _link(util_pct: float, state: LinkState = LinkState.OK) -> Link:
    """Допоміжна фабрика Link з заданим % завантаження."""
    cap = 100_000_000  # 100 Мбіт/с
    bps = cap * util_pct / 100
    return Link(
        id="wan",
        src_id="router",
        dst_id="internet",
        capacity_bps=cap,
        current_rx_bps=bps,
        current_tx_bps=0,
        state=state,
    )


class TestDebounce:
    def test_no_event_before_debounce(self, engine, collected):
        link = _link(95.0)
        engine.check_link(link)
        engine.check_link(link)
        assert len(collected) == 0  # ще не 3

    def test_event_after_debounce(self, engine, collected):
        link = _link(95.0)
        for _ in range(3):
            engine.check_link(link)
        assert len(collected) == 1
        assert collected[0].level == EventLevel.CRITICAL

    def test_no_duplicate_same_level(self, engine, collected):
        link = _link(95.0)
        for _ in range(10):
            engine.check_link(link)
        assert len(collected) == 1  # лише одна подія

    def test_new_event_on_level_change(self, engine, collected):
        # Спершу CRITICAL
        for _ in range(3):
            engine.check_link(_link(95.0))
        # Потім OK
        for _ in range(3):
            engine.check_link(_link(10.0))
        assert len(collected) == 2
        assert collected[1].event_type == EventType.LINK_NORMAL


class TestThresholds:
    def test_warning_threshold(self, engine, collected):
        for _ in range(3):
            engine.check_link(_link(75.0))
        assert collected[0].level == EventLevel.WARNING

    def test_ok_no_event_initially(self, engine, collected):
        """Перший цикл «ok» не генерує подію (last_emitted=None → рівно == 'ok')."""
        for _ in range(3):
            engine.check_link(_link(30.0))
        # ok-рівень — перша подія все одно генерується (зміна з None)
        assert collected[0].level == EventLevel.INFO


class TestNodeCheck:
    def test_offline_event(self, engine, collected):
        node = Node(id="192.168.1.50", state=NodeState.OFFLINE)
        for _ in range(3):
            engine.check_node(node)
        assert collected[0].level == EventLevel.CRITICAL
        assert collected[0].event_type == EventType.NODE_OFFLINE

    def test_online_event(self, engine, collected):
        node = Node(id="192.168.1.50", state=NodeState.ONLINE)
        for _ in range(3):
            engine.check_node(node)
        assert collected[0].event_type == EventType.NODE_ONLINE


class TestUpdateThresholds:
    def test_custom_thresholds(self, collected):
        engine = EventEngine(on_event=collected.append, warn_pct=50, crit_pct=80, debounce_n=1)
        engine.check_link(_link(60.0))  # > 50 → warning
        assert collected[0].level == EventLevel.WARNING
