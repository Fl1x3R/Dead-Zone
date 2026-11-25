"""Розміщення вузлів: перетягнутий користувачем вузол не повертається при оновленні графа."""
import sys

import pytest
from PySide6.QtWidgets import QApplication

from netops.analysis.graph import NetworkGraph
from netops.core.models import Node, NodeState, NodeType
from netops.gui.topology import TopologyTab


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


def _nodes():
    return [Node(id=f"10.0.0.{i}", node_type=NodeType.PC, ip=f"10.0.0.{i}", state=NodeState.ONLINE)
            for i in range(2, 8)]


def test_moved_node_stays_after_graph_refresh(qapp):
    graph = NetworkGraph()
    tab = TopologyTab(graph)
    nodes = _nodes()
    for n in nodes:
        graph.update_node(n)
    tab.on_devices_found(nodes)              # перше розміщення нових вузлів
    item = tab._scene._node_items["10.0.0.5"]
    item.setPos(item.pos().x() + 150, item.pos().y() + 80)   # користувач перетягнув вузол
    moved = item.pos()

    tab._refresh_from_graph()                # таймер оновлення (раз на 5 с)
    tab.on_devices_found(nodes)              # сканування LAN
    tab._refresh_from_graph()

    assert item.pos() == moved


def test_new_node_is_placed_without_moving_others(qapp):
    graph = NetworkGraph()
    tab = TopologyTab(graph)
    nodes = _nodes()
    for n in nodes:
        graph.update_node(n)
    tab.on_devices_found(nodes)
    before = {nid: it.pos() for nid, it in tab._scene._node_items.items()}

    extra = Node(id="10.0.0.99", node_type=NodeType.PC, ip="10.0.0.99", state=NodeState.ONLINE)
    graph.update_node(extra)
    tab.on_devices_found(nodes + [extra])

    for nid, pos in before.items():
        assert tab._scene._node_items[nid].pos() == pos
    assert "10.0.0.99" in tab._scene._node_items
