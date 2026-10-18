"""
tests/test_database.py
======================
Модульні тести для core/database.py (тиждень 1).
"""

import time
import tempfile
from pathlib import Path

import pytest

from netops.core.database import Database
from netops.core.models import (
    Event, EventLevel, EventType,
    Link, LinkState, LinkType,
    Metric,
    Node, NodeState, NodeType,
)


@pytest.fixture
def db(tmp_path):
    """Тимчасова база для кожного тесту."""
    path = tmp_path / "test_netops.db"
    d = Database(path)
    d.open()
    yield d
    d.close()


class TestNodeCRUD:
    def test_upsert_and_get(self, db):
        node = Node(id="192.168.1.1", node_type=NodeType.ROUTER, ip="192.168.1.1")
        db.upsert_node(node)
        fetched = db.get_node("192.168.1.1")
        assert fetched is not None
        assert fetched.node_type == NodeType.ROUTER
        assert fetched.ip == "192.168.1.1"

    def test_upsert_updates_existing(self, db):
        node = Node(id="n1", state=NodeState.UNKNOWN)
        db.upsert_node(node)
        node.state = NodeState.ONLINE
        db.upsert_node(node)
        fetched = db.get_node("n1")
        assert fetched.state == NodeState.ONLINE

    def test_get_all_nodes(self, db):
        for i in range(3):
            db.upsert_node(Node(id=f"n{i}", ip=f"192.168.1.{i+1}"))
        assert len(db.get_all_nodes()) == 3

    def test_delete_node(self, db):
        db.upsert_node(Node(id="del-me"))
        db.delete_node("del-me")
        assert db.get_node("del-me") is None

    def test_get_nonexistent(self, db):
        assert db.get_node("nonexistent") is None


class TestLinkCRUD:
    def _make_nodes(self, db):
        db.upsert_node(Node(id="a"))
        db.upsert_node(Node(id="b"))

    def test_upsert_and_get_all(self, db):
        self._make_nodes(db)
        link = Link(id="l1", src_id="a", dst_id="b",
                    link_type=LinkType.ETHERNET,
                    capacity_bps=1_000_000_000)
        db.upsert_link(link)
        links = db.get_all_links()
        assert len(links) == 1
        assert links[0].capacity_bps == 1_000_000_000

    def test_upsert_updates_state(self, db):
        self._make_nodes(db)
        link = Link(id="l1", src_id="a", dst_id="b", state=LinkState.OK)
        db.upsert_link(link)
        link.state = LinkState.CRITICAL
        db.upsert_link(link)
        assert db.get_all_links()[0].state == LinkState.CRITICAL


class TestMetrics:
    def test_insert_and_get(self, db):
        m = Metric(id="iface:eth0", ts=time.time(), rx_bps=1000, tx_bps=500)
        db.insert_metric(m)
        fetched = db.get_metrics("iface:eth0", since_ts=time.time() - 10)
        assert len(fetched) == 1
        assert fetched[0].rx_bps == pytest.approx(1000)

    def test_get_empty_range(self, db):
        m = Metric(id="iface:eth0", ts=time.time() - 1000)
        db.insert_metric(m)
        # Запит на майбутнє — немає даних
        fetched = db.get_metrics("iface:eth0", since_ts=time.time() + 3600)
        assert len(fetched) == 0

    def test_aggregated_metrics(self, db):
        now = time.time()
        for i in range(5):
            db.insert_metric(Metric(id="x", ts=now - i, rx_bps=float(i * 100)))
        agg = db.get_aggregated_metrics("x", since_ts=now - 100, bucket_s=60)
        assert len(agg) >= 1
        assert "avg_rx" in agg[0]


class TestEvents:
    def test_insert_and_get(self, db):
        e = Event(
            ts=time.time(),
            level=EventLevel.WARNING,
            event_type=EventType.LINK_WARNING,
            obj_id="link1",
            description="Тест",
        )
        db.insert_event(e)
        events = db.get_events(since_ts=time.time() - 10)
        assert len(events) == 1
        assert events[0].level == EventLevel.WARNING

    def test_filter_by_level(self, db):
        db.insert_event(Event(level=EventLevel.INFO, ts=time.time()))
        db.insert_event(Event(level=EventLevel.CRITICAL, ts=time.time()))
        crits = db.get_events(since_ts=0, level=EventLevel.CRITICAL)
        assert all(e.level == EventLevel.CRITICAL for e in crits)

    def test_cleanup_old_data(self, db):
        old_ts = time.time() - 8 * 24 * 3600  # 8 діб тому
        db.insert_metric(Metric(id="old", ts=old_ts))
        db.cleanup_old_data()
        fetched = db.get_metrics("old", since_ts=0)
        assert len(fetched) == 0
