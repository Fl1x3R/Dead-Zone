"""
tests/test_gui_tabs.py
======================
Тести для графічних компонентів та вкладок інтерфейсу (PySide6).
Перевіряє коректну ініціалізацію, підключення тулбарів, сигналів/слотів та оновлення сцени.
"""

import sys
import pytest
from PySide6.QtWidgets import QApplication

from netops.core.database import Database
from netops.core.models import Node, NodeType, NodeState
from netops.analysis.graph import NetworkGraph
from netops.gui.dashboard import DashboardTab
from netops.gui.topology import TopologyTab
from netops.gui.events import EventsTab
from netops.gui.recommendations import RecommendationsTab


@pytest.fixture(scope="session")
def qapp():
    """Фікстура для єдиного екземпляра QApplication під час тестів."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    yield app


@pytest.fixture
def db(tmp_path):
    """Тимчасова база даних SQLite."""
    db_file = tmp_path / "test_gui.db"
    database = Database(db_file)
    database.open()
    yield database
    database.close()


@pytest.fixture
def graph():
    """Тестовий граф мережі."""
    g = NetworkGraph()
    g.set_gateway("192.168.1.1")
    return g


class TestGuiTabs:
    """Тести ініціалізації та функціонування вкладок інтерфейсу."""

    def test_dashboard_tab_init(self, qapp, db, graph):
        tab = DashboardTab(db, graph)
        assert tab is not None
        assert tab._kpi_rx is not None
        assert tab._kpi_tx is not None
        assert tab._kpi_rtt is not None
        assert tab._kpi_jitter is not None
        assert tab._kpi_loss is not None
        assert tab._kpi_dev is not None
        assert tab._source_combo is not None

    def test_topology_tab_init_and_toolbar(self, qapp, graph):
        tab = TopologyTab(graph)
        assert tab is not None
        assert tab._view is not None
        assert tab._scene is not None
        assert tab._lbl_count is not None

    def test_topology_tab_on_devices_found(self, qapp, graph):
        tab = TopologyTab(graph)
        nodes = [
            Node(id="192.168.1.10", node_type=NodeType.PC, ip="192.168.1.10", state=NodeState.ONLINE),
            Node(id="192.168.1.20", node_type=NodeType.PHONE, ip="192.168.1.20", state=NodeState.ONLINE),
        ]
        tab.on_devices_found(nodes)
        # Перевіряємо, що вузли з'явилися на сцені
        assert "192.168.1.10" in tab._scene._node_items
        assert "192.168.1.20" in tab._scene._node_items

    def test_topology_tab_on_hops_found(self, qapp, graph):
        tab = TopologyTab(graph)
        hops = [
            Node(id="192.168.1.1", node_type=NodeType.ROUTER, ip="192.168.1.1", state=NodeState.ONLINE),
            Node(id="10.0.0.1", node_type=NodeType.HOP, ip="10.0.0.1", state=NodeState.ONLINE),
            Node(id="8.8.8.8", node_type=NodeType.INTERNET, ip="8.8.8.8", state=NodeState.ONLINE),
        ]
        tab.on_hops_found(hops)
        assert "10.0.0.1" in tab._scene._node_items
        assert "8.8.8.8" in tab._scene._node_items

    def test_events_tab_init(self, qapp, db):
        tab = EventsTab(db)
        assert tab is not None
        assert tab._table is not None

    def test_recommendations_tab_init(self, qapp, graph):
        tab = RecommendationsTab(graph)
        assert tab is not None
        assert tab._engine is not None
