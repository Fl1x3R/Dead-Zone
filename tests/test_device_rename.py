"""Власні назви пристроїв: збереження за MAC і редагування з панелі топології."""
import sys

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from netops.analysis.graph import NetworkGraph
from netops.core.database import Database
from netops.core.models import Node, NodeState, NodeType
from netops.gui.device_edit_dialog import DeviceEditDialog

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
    assert graph.get_override(MAC) is None          # порожнє перевизначення не зберігається
    assert db.get_device_override(MAC) is None
    graph.set_gateway("192.168.0.1")                        # з'являється вузол «Інтернет»
    assert graph.set_custom_name("internet", "x") is None
    assert graph.set_custom_name("missing", "x") is None


def _fake_dialog(name="", node_type=None, notes="", trusted=False, accepted=True):
    """Підмінити DeviceEditDialog: без модального вікна, одразу повертає задані значення форми."""
    values = {"name": name, "node_type": node_type, "notes": notes, "trusted": trusted}
    code = QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected
    return (lambda self: code), (lambda self: values)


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

    exec_fn, values_fn = _fake_dialog(name="Планшет")
    monkeypatch.setattr(DeviceEditDialog, "exec", exec_fn)
    monkeypatch.setattr(DeviceEditDialog, "values", values_fn)
    panel._btn_rename.click()
    assert tab._scene._node_items[MAC]._label.toPlainText() == "Планшет"
    assert panel._detail_text.toPlainText().startswith("Планшет")

    exec_fn, values_fn = _fake_dialog(name="інше", accepted=False)
    monkeypatch.setattr(DeviceEditDialog, "exec", exec_fn)
    monkeypatch.setattr(DeviceEditDialog, "values", values_fn)
    panel._btn_rename.click()                               # «Скасувати» нічого не міняє
    assert graph.get_node(MAC).display_name() == "Планшет"


def test_edit_dialog_sets_type_notes_and_trust_together(qapp, db, monkeypatch):
    from netops.gui.topology import TopologyTab

    graph = NetworkGraph(db)
    graph.build_topology_from_lan([_scan()])
    tab = TopologyTab(graph)
    tab._refresh_from_graph()
    tab._detail_panel.show_node(graph.get_node(MAC))

    exec_fn, values_fn = _fake_dialog(name="Планшет", node_type=NodeType.TV, notes="у вітальні", trusted=True)
    monkeypatch.setattr(DeviceEditDialog, "exec", exec_fn)
    monkeypatch.setattr(DeviceEditDialog, "values", values_fn)
    tab._detail_panel._btn_rename.click()

    node = graph.get_node(MAC)
    assert node.display_name() == "Планшет" and node.node_type == NodeType.TV
    assert graph.is_trusted(MAC) is True
    override = graph.get_override(MAC)
    assert override.notes == "у вітальні"

    # Скасування типу вручну (node_type=None) повертає тип, визначений сканером
    exec_fn, values_fn = _fake_dialog(name="Планшет", node_type=None, notes="у вітальні", trusted=True)
    monkeypatch.setattr(DeviceEditDialog, "exec", exec_fn)
    monkeypatch.setattr(DeviceEditDialog, "values", values_fn)
    tab._detail_panel._btn_rename.click()
    assert graph.get_node(MAC).node_type == NodeType.PHONE
