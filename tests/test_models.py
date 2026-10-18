"""
tests/test_models.py
====================
Модульні тести для core/models.py (тиждень 1).
"""

import time
import pytest
from netops.core.models import (
    Event, EventLevel, EventType,
    Link, LinkState, LinkType,
    Metric,
    Node, NodeState, NodeType,
)


# ── Node ──────────────────────────────────────────────────────────────

class TestNode:
    def test_defaults(self):
        node = Node(id="192.168.1.1")
        assert node.node_type == NodeType.UNKNOWN
        assert node.state == NodeState.UNKNOWN
        assert node.is_virtual is False

    def test_display_name_hostname(self):
        node = Node(id="x", hostname="router.local", ip="192.168.1.1")
        assert node.display_name() == "router.local"

    def test_display_name_ip(self):
        node = Node(id="x", ip="192.168.1.1")
        assert node.display_name() == "192.168.1.1"

    def test_display_name_mac(self):
        node = Node(id="x", mac="aa:bb:cc:dd:ee:ff")
        assert node.display_name() == "aa:bb:cc:dd:ee:ff"

    def test_display_name_fallback(self):
        node = Node(id="fallback-id")
        assert node.display_name() == "fallback-id"


# ── Link ──────────────────────────────────────────────────────────────

class TestLink:
    def test_utilization_none_when_no_capacity(self):
        link = Link(id="l1", src_id="a", dst_id="b", capacity_bps=None)
        assert link.utilization is None

    def test_utilization_zero(self):
        link = Link(id="l1", src_id="a", dst_id="b",
                    capacity_bps=100_000_000,
                    current_rx_bps=0, current_tx_bps=0)
        assert link.utilization == pytest.approx(0.0)

    def test_utilization_50pct(self):
        link = Link(id="l1", src_id="a", dst_id="b",
                    capacity_bps=100_000_000,
                    current_rx_bps=50_000_000, current_tx_bps=0)
        assert link.utilization == pytest.approx(50.0)

    def test_utilization_capped_at_100(self):
        link = Link(id="l1", src_id="a", dst_id="b",
                    capacity_bps=100_000_000,
                    current_rx_bps=200_000_000, current_tx_bps=0)
        assert link.utilization == pytest.approx(100.0)

    def test_utilization_uses_max_rx_tx(self):
        link = Link(id="l1", src_id="a", dst_id="b",
                    capacity_bps=100_000_000,
                    current_rx_bps=30_000_000, current_tx_bps=80_000_000)
        assert link.utilization == pytest.approx(80.0)


# ── Metric ────────────────────────────────────────────────────────────

class TestMetric:
    def test_defaults(self):
        m = Metric(id="iface:eth0")
        assert m.rx_bps is None
        assert m.tx_bps is None
        assert m.rtt_ms is None
        assert m.ts <= time.time()


# ── Event ─────────────────────────────────────────────────────────────

class TestEvent:
    def test_defaults(self):
        e = Event()
        assert e.level == EventLevel.INFO
        assert e.event_type == EventType.SYSTEM
        assert e.obj_id == ""

    def test_custom_event(self):
        e = Event(
            level=EventLevel.CRITICAL,
            event_type=EventType.NODE_OFFLINE,
            obj_id="192.168.1.50",
            description="Вузол недоступний",
        )
        assert e.level == EventLevel.CRITICAL
        assert e.description == "Вузол недоступний"
