"""Вкладка «Пристрої»: таблиця, пошук і фільтри, подвійний клік, масове «позначити своїми», редагування."""
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from netops.analysis.graph import NetworkGraph
from netops.core.database import Database
from netops.core.models import Node, NodeState, NodeType
from netops.gui.device_edit_dialog import DeviceEditDialog
from netops.gui.devices_tab import DevicesTab
from netops.i18n import set_language


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "devices.db") as database:
        yield database


def _node(id_, ip, **changes):
    data = dict(id=id_, node_type=NodeType.PHONE, ip=ip, mac=id_, vendor="Samsung",
                hostname=f"host-{id_}", state=NodeState.ONLINE, extra={})
    data.update(changes)
    return Node(**data)


MAC_A = "AA:00:00:00:00:A1"
MAC_B = "AA:00:00:00:00:B2"


@pytest.fixture
def graph_with_devices(db):
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([
        _node(MAC_A, "192.168.0.11", node_type=NodeType.PHONE, hostname="phone-a", vendor="Private address"),
        _node(MAC_B, "192.168.0.12", node_type=NodeType.TV, hostname="tv-b", vendor="Sony"),
    ])
    return graph


def _visible_ids(tab: DevicesTab) -> set:
    return {tab._model.node_at(tab._proxy.mapToSource(tab._proxy.index(r, 0)).row()).id
            for r in range(tab._proxy.rowCount())}


def test_table_excludes_internet_node_but_keeps_gateway_stub(qapp, graph_with_devices):
    graph_with_devices.set_gateway("192.168.0.254")   # IP, що не збігається з жодним із пристроїв вище
    tab = DevicesTab(graph_with_devices)
    visible = _visible_ids(tab)
    assert visible == {MAC_A, MAC_B, "ip:192.168.0.254"}
    assert "internet" not in visible


def test_search_filters_by_name_ip_mac_and_vendor(qapp, graph_with_devices):
    tab = DevicesTab(graph_with_devices)
    tab._txt_search.setText("sony")
    assert _visible_ids(tab) == {MAC_B}
    tab._txt_search.setText("")
    assert _visible_ids(tab) == {MAC_A, MAC_B}
    tab._txt_search.setText(MAC_A.lower())
    assert _visible_ids(tab) == {MAC_A}


def test_type_state_and_trust_filters(qapp, graph_with_devices):
    graph_with_devices.set_trusted(MAC_B, True)
    tab = DevicesTab(graph_with_devices)

    idx = tab._cmb_type.findData(NodeType.TV)
    tab._cmb_type.setCurrentIndex(idx)
    assert _visible_ids(tab) == {MAC_B}
    tab._cmb_type.setCurrentIndex(0)

    idx = tab._cmb_trust.findData(True)
    tab._cmb_trust.setCurrentIndex(idx)
    assert _visible_ids(tab) == {MAC_B}
    idx = tab._cmb_trust.findData(False)
    tab._cmb_trust.setCurrentIndex(idx)
    assert _visible_ids(tab) == {MAC_A}


def test_private_mac_only_checkbox(qapp, graph_with_devices):
    tab = DevicesTab(graph_with_devices)
    tab._chk_private.setChecked(True)
    assert _visible_ids(tab) == {MAC_A}
    tab._chk_private.setChecked(False)
    assert _visible_ids(tab) == {MAC_A, MAC_B}


def test_double_click_emits_node_activated(qapp, graph_with_devices):
    tab = DevicesTab(graph_with_devices)
    activated = []
    tab.node_activated.connect(activated.append)
    tab._table.selectRow(0)
    index = tab._table.currentIndex()
    tab._on_row_activated(index)
    node_id = tab._model.node_at(tab._proxy.mapToSource(index).row()).id
    assert activated == [node_id]


def test_mark_all_as_own_button(qapp, graph_with_devices, monkeypatch):
    tab = DevicesTab(graph_with_devices)
    asked = []
    monkeypatch.setattr(tab, "_confirm_trust_all", lambda count: asked.append(count) or True)
    assert graph_with_devices.is_trusted(MAC_A) is False
    tab._btn_trust_all.click()
    assert asked == [2]
    assert graph_with_devices.is_trusted(MAC_A) is True and graph_with_devices.is_trusted(MAC_B) is True


def test_mark_all_as_own_cancelled_changes_nothing(qapp, graph_with_devices, monkeypatch):
    tab = DevicesTab(graph_with_devices)
    monkeypatch.setattr(tab, "_confirm_trust_all", lambda count: False)
    tab._btn_trust_all.click()
    assert graph_with_devices.is_trusted(MAC_A) is False and graph_with_devices.is_trusted(MAC_B) is False


def test_device_count_follows_search_immediately(qapp, graph_with_devices):
    tab = DevicesTab(graph_with_devices)
    total = tab._proxy.rowCount()
    tab._txt_search.setText("sony")
    assert tab._lbl_count.text().endswith("1")
    tab._txt_search.setText("")
    assert tab._lbl_count.text().endswith(str(total))


def test_edit_node_opens_dialog_and_applies_changes(qapp, graph_with_devices, monkeypatch):
    tab = DevicesTab(graph_with_devices)
    monkeypatch.setattr(DeviceEditDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(DeviceEditDialog, "values",
                        lambda self: {"name": "Моя", "node_type": None, "notes": "", "trusted": True})
    tab.edit_node(MAC_A)
    assert graph_with_devices.get_node(MAC_A).display_name() == "Моя"
    assert graph_with_devices.is_trusted(MAC_A) is True


def test_retranslate_keeps_current_filter_selection(qapp, graph_with_devices):
    tab = DevicesTab(graph_with_devices)
    idx = tab._cmb_type.findData(NodeType.TV)
    tab._cmb_type.setCurrentIndex(idx)
    set_language("en")
    tab.retranslate_ui()
    assert tab._cmb_type.currentData() == NodeType.TV
    set_language("uk")
