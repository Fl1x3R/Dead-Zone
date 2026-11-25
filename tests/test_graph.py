"""
tests/test_graph.py
===================
Модульні тести для NetworkGraph (analysis/graph.py). Тиждень 3 / v0.3.

Охоплює:
  * Базові операції: add/update/remove вузлів та каналів
  * set_gateway -- автоматичне додавання роутера та інтернет-вузла
  * build_topology_from_lan -- побудова зірки, виявлення нових / офлайн вузлів
  * build_topology_from_hops -- ланцюжок traceroute + зв'язок з інтернетом
  * Аналітика: overloaded_links, articulation_points, bridges, alternative_paths
"""
from __future__ import annotations

import time

import pytest

from netops.analysis.graph import NetworkGraph, _INTERNET_NODE_ID
from netops.core.models import (
    Link, LinkState, LinkType,
    Node, NodeState, NodeType,
)


# ---------------------------------------------------------------------------
# Хелпери
# ---------------------------------------------------------------------------

def _make_node(
    ip: str,
    node_type: NodeType = NodeType.PC,
    state: NodeState = NodeState.ONLINE,
) -> Node:
    return Node(
        id=ip,
        node_type=node_type,
        ip=ip,
        state=state,
        last_seen=time.time(),
    )


def _make_link(src: str, dst: str, capacity_bps: float = 0.0) -> Link:
    return Link(
        id=f"{src}->{dst}",
        src_id=src,
        dst_id=dst,
        link_type=LinkType.ETHERNET,
        capacity_bps=capacity_bps or None,
        state=LinkState.OK,
    )


# ---------------------------------------------------------------------------
# Базові операції графа
# ---------------------------------------------------------------------------

class TestNetworkGraphBasics:
    def test_empty_graph(self):
        g = NetworkGraph()
        assert g.graph.number_of_nodes() == 0
        assert g.graph.number_of_edges() == 0

    def test_update_node_adds_to_graph(self):
        g = NetworkGraph()
        g.update_node(_make_node("10.0.0.1"))
        assert g.graph.has_node("10.0.0.1")

    def test_update_node_returns_true_for_new(self):
        g = NetworkGraph()
        assert g.update_node(_make_node("10.0.0.1")) is True

    def test_update_node_returns_false_for_existing(self):
        g = NetworkGraph()
        node = _make_node("10.0.0.1")
        g.update_node(node)
        assert g.update_node(node) is False

    def test_update_link_adds_edge(self):
        g = NetworkGraph()
        g.update_node(_make_node("10.0.0.1"))
        g.update_node(_make_node("10.0.0.2"))
        g.update_link(_make_link("10.0.0.1", "10.0.0.2"))
        assert g.graph.has_edge("10.0.0.1", "10.0.0.2")

    def test_get_node_returns_node(self):
        g = NetworkGraph()
        g.update_node(_make_node("192.168.1.5"))
        result = g.get_node("192.168.1.5")
        assert result is not None
        assert result.ip == "192.168.1.5"

    def test_get_node_missing_returns_none(self):
        g = NetworkGraph()
        assert g.get_node("999.999.999.999") is None

    def test_get_all_nodes(self):
        g = NetworkGraph()
        g.update_node(_make_node("10.0.0.1"))
        g.update_node(_make_node("10.0.0.2"))
        assert len(g.get_all_nodes()) == 2

    def test_get_all_links(self):
        g = NetworkGraph()
        g.update_node(_make_node("10.0.0.1"))
        g.update_node(_make_node("10.0.0.2"))
        g.update_link(_make_link("10.0.0.1", "10.0.0.2"))
        assert len(g.get_all_links()) == 1

    def test_mark_node_offline(self):
        g = NetworkGraph()
        g.update_node(_make_node("10.0.0.1", state=NodeState.ONLINE))
        g.mark_node_offline("10.0.0.1")
        assert g.get_node("10.0.0.1").state == NodeState.OFFLINE
        assert g.graph.nodes["10.0.0.1"]["state"] == NodeState.OFFLINE.value

    def test_remove_node(self):
        g = NetworkGraph()
        g.update_node(_make_node("10.0.0.1"))
        g.remove_node("10.0.0.1")
        assert not g.graph.has_node("10.0.0.1")
        assert g.get_node("10.0.0.1") is None

    def test_remove_link(self):
        g = NetworkGraph()
        g.update_node(_make_node("10.0.0.1"))
        g.update_node(_make_node("10.0.0.2"))
        g.update_link(_make_link("10.0.0.1", "10.0.0.2"))
        g.remove_link("10.0.0.1", "10.0.0.2")
        assert not g.graph.has_edge("10.0.0.1", "10.0.0.2")


# ---------------------------------------------------------------------------
# set_gateway
# ---------------------------------------------------------------------------

class TestSetGateway:
    def test_set_gateway_adds_router_node(self):
        g = NetworkGraph()
        g.set_gateway("192.168.0.1")
        # Шлюз, відомий лише за IP, має id "ip:<ip>" до появи його MAC
        assert g.graph.has_node("ip:192.168.0.1")
        gw = g.get_node("ip:192.168.0.1")
        assert gw is not None
        assert gw.node_type == NodeType.ROUTER

    def test_set_gateway_adds_internet_node(self):
        g = NetworkGraph()
        g.set_gateway("192.168.0.1")
        assert g.graph.has_node(_INTERNET_NODE_ID)
        inet = g.get_node(_INTERNET_NODE_ID)
        assert inet is not None
        assert inet.node_type == NodeType.INTERNET

    def test_set_gateway_stores_gateway_id(self):
        g = NetworkGraph()
        g.set_gateway("192.168.1.1")
        assert g.gateway_id == "ip:192.168.1.1"
        assert g.gateway_ip == "192.168.1.1"

    def test_set_gateway_idempotent(self):
        """Повторний виклик не дублює вузли."""
        g = NetworkGraph()
        g.set_gateway("192.168.0.1")
        g.set_gateway("192.168.0.1")
        nodes_gw = [n for n in g.get_all_nodes() if n.ip == "192.168.0.1"]
        assert len(nodes_gw) == 1


# ---------------------------------------------------------------------------
# build_topology_from_lan
# ---------------------------------------------------------------------------

class TestBuildTopologyFromLan:
    def test_adds_all_devices(self):
        g = NetworkGraph()
        g.set_gateway("192.168.1.1")
        devices = [_make_node("192.168.1.2"), _make_node("192.168.1.3")]
        g.build_topology_from_lan(devices, gateway_ip="192.168.1.1")
        assert g.graph.has_node("192.168.1.2")
        assert g.graph.has_node("192.168.1.3")

    def test_creates_edges_from_gateway_to_devices(self):
        g = NetworkGraph()
        devices = [_make_node("192.168.1.2")]
        g.build_topology_from_lan(devices, gateway_ip="192.168.1.1")
        assert g.graph.has_edge(g.gateway_id, "192.168.1.2")

    def test_returns_new_ids_on_first_scan(self):
        g = NetworkGraph()
        devices = [_make_node("192.168.1.2"), _make_node("192.168.1.3")]
        new_ids, offline_ids = g.build_topology_from_lan(devices, gateway_ip="192.168.1.1")
        assert "192.168.1.2" in new_ids
        assert "192.168.1.3" in new_ids
        assert offline_ids == []

    def test_existing_node_not_in_new_ids(self):
        g = NetworkGraph()
        devices = [_make_node("192.168.1.2")]
        g.build_topology_from_lan(devices, gateway_ip="192.168.1.1")
        new_ids, _ = g.build_topology_from_lan(devices, gateway_ip="192.168.1.1")
        assert "192.168.1.2" not in new_ids

    def test_missing_device_marked_offline(self):
        g = NetworkGraph()
        device_a = _make_node("192.168.1.2")
        device_b = _make_node("192.168.1.3")
        g.build_topology_from_lan([device_a, device_b], gateway_ip="192.168.1.1")
        # Офлайн лише після OFFLINE_AFTER_MISSES (3) пропущених сканів поспіль
        offline_ids = []
        for _ in range(3):
            _, offline_ids = g.build_topology_from_lan([device_a], gateway_ip="192.168.1.1")
        assert "192.168.1.3" in offline_ids
        assert g.get_node("192.168.1.3").state == NodeState.OFFLINE

    def test_gateway_not_counted_as_new_device(self):
        g = NetworkGraph()
        devices = [_make_node("192.168.1.1", node_type=NodeType.ROUTER)]
        new_ids, _ = g.build_topology_from_lan(devices, gateway_ip="192.168.1.1")
        assert "192.168.1.1" not in new_ids

    def test_empty_devices_list(self):
        g = NetworkGraph()
        g.set_gateway("192.168.1.1")
        new_ids, offline_ids = g.build_topology_from_lan([], gateway_ip="192.168.1.1")
        assert new_ids == []

    def test_gateway_auto_from_stored(self):
        """gateway_ip не передано явно -- використовується збережений."""
        g = NetworkGraph()
        g.set_gateway("10.0.0.1")
        devices = [_make_node("10.0.0.2")]
        g.build_topology_from_lan(devices)
        assert g.graph.has_node("10.0.0.2")

    def test_does_not_count_hops_as_offline(self):
        """Хопи traceroute не повинні позначатися офлайн під час LAN-сканування."""
        g = NetworkGraph()
        g.set_gateway("192.168.1.1")
        hop = _make_node("10.10.10.1", node_type=NodeType.HOP)
        g.update_node(hop)
        devices = [_make_node("192.168.1.2")]
        _, offline_ids = g.build_topology_from_lan(devices, gateway_ip="192.168.1.1")
        assert "10.10.10.1" not in offline_ids


# ---------------------------------------------------------------------------
# build_topology_from_hops
# ---------------------------------------------------------------------------

class TestBuildTopologyFromHops:
    def _make_hop(self, ip: str, hop_n: int) -> Node:
        return Node(
            id=ip,
            node_type=NodeType.ROUTER if hop_n == 1 else NodeType.HOP,
            ip=ip,
            state=NodeState.ONLINE,
            last_seen=time.time(),
            extra={"hop": hop_n, "rtt_ms": float(hop_n * 10)},
        )

    def test_adds_all_hops(self):
        g = NetworkGraph()
        hops = [self._make_hop("192.168.1.1", 1), self._make_hop("10.0.0.1", 2)]
        g.build_topology_from_hops(hops, gateway_ip="192.168.1.1")
        assert g.graph.has_node(g.gateway_id)   # перший хоп збігається з шлюзом
        assert g.graph.has_node("hop:10.0.0.1")

    def test_creates_chain_of_edges(self):
        g = NetworkGraph()
        hops = [
            self._make_hop("192.168.1.1", 1),
            self._make_hop("10.10.10.1", 2),
            self._make_hop("8.8.8.8", 3),
        ]
        g.build_topology_from_hops(hops, gateway_ip="192.168.1.1")
        assert (
            g.graph.has_edge(g.gateway_id, "hop:10.10.10.1")
            and g.graph.has_edge("hop:10.10.10.1", "hop:8.8.8.8")
        )

    def test_last_hop_connects_to_internet(self):
        g = NetworkGraph()
        hops = [self._make_hop("192.168.1.1", 1), self._make_hop("8.8.8.8", 2)]
        g.build_topology_from_hops(hops, gateway_ip="192.168.1.1")
        assert g.graph.has_node(_INTERNET_NODE_ID)

    def test_empty_hops_does_not_crash(self):
        g = NetworkGraph()
        g.set_gateway("192.168.1.1")
        g.build_topology_from_hops([], gateway_ip="192.168.1.1")

    def test_internet_node_added(self):
        g = NetworkGraph()
        hops = [self._make_hop("192.168.1.1", 1)]
        g.build_topology_from_hops(hops, gateway_ip="192.168.1.1")
        assert g.graph.has_node(_INTERNET_NODE_ID)

    def test_hop_types_preserved(self):
        g = NetworkGraph()
        # Публічний IP (приватний за межами LAN стає роутером провайдера, див. graph.py)
        hops = [self._make_hop("192.168.1.1", 1), self._make_hop("8.8.4.4", 2)]
        g.build_topology_from_hops(hops, gateway_ip="192.168.1.1")
        assert g.get_node(g.gateway_id).node_type == NodeType.ROUTER
        assert g.get_node("hop:8.8.4.4").node_type == NodeType.HOP


# ---------------------------------------------------------------------------
# Аналітика
# ---------------------------------------------------------------------------

class TestNetworkGraphAnalysis:
    def test_overloaded_links_detects_overload(self):
        g = NetworkGraph()
        g.update_node(_make_node("A"))
        g.update_node(_make_node("B"))
        link = Link(
            id="A->B", src_id="A", dst_id="B",
            link_type=LinkType.ETHERNET,
            capacity_bps=100e6,
            current_rx_bps=80e6,
            current_tx_bps=10e6,
            state=LinkState.WARNING,
        )
        g.update_link(link)
        overloaded = g.overloaded_links(threshold_pct=70.0)
        assert len(overloaded) == 1
        assert overloaded[0][0] == "A"
        assert overloaded[0][1] == "B"
        assert overloaded[0][2] == pytest.approx(80.0)

    def test_overloaded_links_below_threshold(self):
        g = NetworkGraph()
        g.update_node(_make_node("A"))
        g.update_node(_make_node("B"))
        link = Link(
            id="A->B", src_id="A", dst_id="B",
            link_type=LinkType.ETHERNET,
            capacity_bps=100e6,
            current_rx_bps=50e6,
            state=LinkState.OK,
        )
        g.update_link(link)
        assert g.overloaded_links(threshold_pct=70.0) == []

    def test_overloaded_links_no_capacity(self):
        """Канал без ємності не вважається перевантаженим."""
        g = NetworkGraph()
        g.update_node(_make_node("A"))
        g.update_node(_make_node("B"))
        link = Link(id="A->B", src_id="A", dst_id="B", link_type=LinkType.ETHERNET)
        g.update_link(link)
        assert g.overloaded_links() == []

    def test_articulation_points_simple_chain(self):
        """У ланцюзі A-B-C вузол B є точкою зчленування."""
        g = NetworkGraph()
        for ip in ["A", "B", "C"]:
            g.update_node(_make_node(ip))
        for src, dst in [("A", "B"), ("B", "A"), ("B", "C"), ("C", "B")]:
            g.update_link(_make_link(src, dst))
        assert "B" in g.articulation_points()

    def test_articulation_points_empty_graph(self):
        assert NetworkGraph().articulation_points() == []

    def test_bridges_simple_chain(self):
        """У ланцюзі A-B-C ребро A-B є мостом."""
        g = NetworkGraph()
        for ip in ["A", "B", "C"]:
            g.update_node(_make_node(ip))
        for src, dst in [("A", "B"), ("B", "A"), ("B", "C"), ("C", "B")]:
            g.update_link(_make_link(src, dst))
        assert len(g.bridges()) >= 1

    def test_alternative_paths_exist(self):
        """Два шляхи між A і D у квадраті A-B-D та A-C-D."""
        g = NetworkGraph()
        for ip in ["A", "B", "C", "D"]:
            g.update_node(_make_node(ip))
        for src, dst in [
            ("A", "B"), ("B", "A"), ("A", "C"), ("C", "A"),
            ("B", "D"), ("D", "B"), ("C", "D"), ("D", "C"),
        ]:
            g.update_link(_make_link(src, dst))
        assert len(g.alternative_paths("A", "D")) >= 2

    def test_alternative_paths_no_path(self):
        """Якщо шлях відсутній -- повертає порожній список."""
        g = NetworkGraph()
        g.update_node(_make_node("A"))
        g.update_node(_make_node("B"))
        assert g.alternative_paths("A", "B") == []
