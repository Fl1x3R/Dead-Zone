"""Власні назви пристроїв: збереження за MAC і перейменування з панелі топології."""
import sys

import pytest
from PySide6.QtWidgets import QApplication, QInputDialog

from netops.analysis.graph import NetworkGraph
from netops.core.database import Database
from netops.core.models import Node, NodeState, NodeType

MAC = "AA:00:00:00:00:01"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "names.db") as database:
        yield database


def _scan(**changes):
    data = dict(id=MAC, node_type=NodeType.PHONE, ip="192.168.0.5", mac=MAC, vendor="Private address",
                state=NodeState.ONLINE, extra={})
    data.update(changes)
    return Node(**data)


def test_name_survives_rescan_ip_change_and_restart(db):
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([_scan()])
    graph.set_custom_name(MAC, "  Мамин   телефон ")
    graph.build_topology_from_lan([_scan(ip="192.168.0.77", hostname="android-123")])
    node = graph.get_node(MAC)
    assert node.display_name() == "Мамин телефон" and node.hostname == "android-123"
    db.upsert_node(node)                                    # як main_window після скану

    restarted = NetworkGraph(db)
    restarted.restore_from_db()
    assert restarted.get_node(MAC).display_name() == "Мамин телефон"


def test_empty_name_returns_detected_one_and_virtual_nodes_cannot_be_renamed(db):
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([_scan(hostname="android-123")])
    graph.set_custom_name(MAC, "Телефон")
    assert graph.set_custom_name(MAC, "   ").display_name() == "android-123"
    assert "custom_name" not in db.get_node(MAC).extra
    graph.set_gateway("192.168.0.1")                        # з'являється вузол «Інтернет»
    assert graph.set_custom_name("internet", "x") is None
    assert graph.set_custom_name("missing", "x") is None


def test_rename_button_updates_diagram_and_panel(qapp, db, monkeypatch):
    from netops.gui.topology import TopologyTab

    graph = NetworkGraph(db)
    graph.build_topology_from_lan([_scan()])
    tab = TopologyTab(graph)
    tab._refresh_from_graph()
    panel = tab._detail_panel
    assert panel._btn_rename.isHidden()
    panel.show_node(graph.get_node(MAC))
    assert not panel._btn_rename.isHidden()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Планшет", True))
    panel._btn_rename.click()
    assert tab._scene._node_items[MAC]._label.toPlainText() == "Планшет"
    assert panel._detail_text.toPlainText().startswith("Планшет")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("інше", False))
    panel._btn_rename.click()                               # «Скасувати» нічого не міняє
    assert graph.get_node(MAC).display_name() == "Планшет"
