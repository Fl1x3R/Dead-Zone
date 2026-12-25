"""
Етап 3 переробки інтерфейсу: «Пристрої» (пошук без підсвітки, відступи списків, рівні стрілки сортування,
стовпці під ширину вікна) і «Топологія» (нескінченне полотно без смуг прокрутки, F - вписати,
деталі вузла з повними роздільниками, пояснення, чому вузол не редагується).
"""
import sys

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from netops.analysis.graph import NetworkGraph
from netops.core.models import Node, NodeState, NodeType
from netops.gui.devices_tab import DevicesTab
from netops.gui.topology import NodeDetailPanel, TopologyTab

MAC = "AA:00:00:00:00:01"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def _graph():
    g = NetworkGraph()
    g.update_node(Node(id=MAC, mac=MAC, ip="192.168.0.10", hostname="Redmi", node_type=NodeType.PHONE,
                       vendor="Xiaomi Communications Co., Ltd.", state=NodeState.ONLINE))
    g.update_node(Node(id="hop:10.0.0.1", ip="10.0.0.1", node_type=NodeType.HOP, state=NodeState.ONLINE))
    g.update_node(Node(id="internet", node_type=NodeType.INTERNET, state=NodeState.ONLINE))
    return g


# --- Пристрої --------------------------------------------------------------------------------------
def test_devices_styles(qapp):
    tab = DevicesTab(_graph())
    assert "QLineEdit:focus" in tab._txt_search.styleSheet()
    for combo in (tab._cmb_type, tab._cmb_state, tab._cmb_trust):
        assert "padding-left: 12px" in combo.styleSheet()
    css = tab._table.styleSheet()
    assert "QHeaderView::up-arrow" in css and "scroll_up.png" in css and "scroll_down.png" in css


@pytest.mark.parametrize("width", [1100, 1700])
def test_columns_fill_the_window_width(qapp, width):
    tab = DevicesTab(_graph())
    tab.resize(width, 400)
    tab.show()
    qapp.processEvents()
    tab.refresh()
    qapp.processEvents()
    header = tab._table.horizontalHeader()
    total = sum(header.sectionSize(i) for i in range(header.count()))
    assert abs(total - tab._table.viewport().width()) <= 2
    assert header.sectionSize(0) >= 100
    tab.resize(width + 200, 400)                              # зміна вікна - стовпці підлаштовуються
    qapp.processEvents()
    total = sum(header.sectionSize(i) for i in range(header.count()))
    assert abs(total - tab._table.viewport().width()) <= 2
    tab.close()


# --- Топологія -------------------------------------------------------------------------------------
@pytest.fixture
def topo(qapp):
    tab = TopologyTab(_graph())
    tab.resize(900, 600)
    tab.show()
    qapp.processEvents()
    tab._refresh_from_graph()
    qapp.processEvents()
    yield tab
    tab.close()


def test_canvas_is_endless_without_scrollbars(topo):
    view = topo._view
    off = Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert view.horizontalScrollBarPolicy() == off and view.verticalScrollBarPolicy() == off
    assert view.sceneRect().width() >= 100_000
    assert view.dragMode() == view.DragMode.ScrollHandDrag
    start = view.mapToScene(view.viewport().rect().center())
    view.horizontalScrollBar().setValue(view.horizontalScrollBar().value() + 3000)   # як перетягування мишкою
    assert view.mapToScene(view.viewport().rect().center()).x() - start.x() > 1000   # далеко за межі вузлів


def test_f_key_fits_the_diagram(topo, qapp):
    assert topo._fit_shortcut.key() == QKeySequence("F")
    topo._view.centerOn(QPointF(50_000, 50_000))
    topo._fit_shortcut.activated.emit()
    QTest.qWait(900)                                    # схема під'їжджає плавно
    visible = topo._view.mapToScene(topo._view.viewport().rect()).boundingRect()
    assert visible.contains(topo._scene.itemsBoundingRect().center())


def test_detail_panel_dividers_and_frame(qapp):
    panel = NodeDetailPanel()
    assert "QFrame#nodeDetail" in panel.styleSheet() and "QFrame {" not in panel.styleSheet()
    panel.show_node(Node(id=MAC, mac=MAC, hostname="Redmi", node_type=NodeType.PHONE, extra={"hop": 1}))
    assert panel._detail_text.toHtml().count("<hr") >= 2
    assert "─" not in panel._detail_text.toPlainText()
    assert panel._detail_text.toPlainText().startswith("Redmi")


@pytest.mark.parametrize("node, word", [
    (Node(id="hop:10.0.0.1", ip="10.0.0.1", node_type=NodeType.HOP), "провайдер"),
    (Node(id="internet", node_type=NodeType.INTERNET), "Інтернет"),
    (Node(id="whatif:1", node_type=NodeType.ROUTER, is_virtual=True), "уявний"),
    (Node(id="10.0.0.9", ip="10.0.0.9", node_type=NodeType.PC), "MAC-адреса"),
])
def test_blocked_edit_explains_why(topo, node, word):
    shown = []
    topo.show_edit_blocked = shown.append
    topo._detail_panel.show_node(node)
    assert not topo._detail_panel._btn_rename.isHidden()
    topo._detail_panel._btn_rename.click()
    assert len(shown) == 1 and word in shown[0]


def test_lan_device_is_editable(topo):
    assert topo.edit_block_reason(topo._graph.get_node(MAC)) == ""
