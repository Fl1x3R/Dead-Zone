"""
tests/test_gui_tabs.py
======================
Тести для графічних компонентів та вкладок інтерфейсу (PySide6).
Перевіряє коректну ініціалізацію, підключення тулбарів, подвійні смуги KPI-карток,
з'єднання топології та динамічну локалізацію (UA/EN).
"""

import sys
from pathlib import Path
import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFontDatabase

from netops.core.database import Database
from netops.core.models import Node, NodeType, NodeState
from netops.analysis.graph import NetworkGraph
from netops.gui.dashboard import DashboardTab, _KpiCard
from netops.gui.topology import TopologyTab
from netops.gui.events import EventsTab
from netops.gui.recommendations import RecommendationsTab
from netops.gui.main_window import MainWindow
from netops.i18n import current_language, set_language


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

    def test_montserrat_font_bundled(self, qapp):
        """Перевіряємо наявність завантаженого файлу Montserrat."""
        font_path = Path("netops/assets/fonts/Montserrat.ttf")
        assert font_path.exists(), "Файл Montserrat.ttf повинен бути присутнім у netops/assets/fonts/"
        font_id = QFontDatabase.addApplicationFont(str(font_path.resolve()))
        assert font_id != -1, "Шрифт Montserrat повинен успішно реєструватися у QFontDatabase"

    def test_kpi_card_double_colored_borders(self, qapp):
        """Вимога 2: перевіряємо, що у KPI-картки є ідентичні смуги зліва та справа."""
        card = _KpiCard("Прийом", "#3fb950")
        qss = card.styleSheet()
        assert "border-left: 4px solid #3fb950;" in qss
        assert "border-right: 4px solid #3fb950;" in qss

    def test_dashboard_tab_init_and_i18n(self, qapp, db, graph):
        tab = DashboardTab(db, graph)
        assert tab is not None
        assert tab._kpi_rx is not None
        assert tab._kpi_tx is not None
        assert tab._kpi_rtt is not None
        assert tab._kpi_jitter is not None
        assert tab._kpi_loss is not None
        assert tab._kpi_dev is not None
        assert tab._source_combo is not None

        # Перевірка ретрансляції дашборду
        set_language("en")
        tab.retranslate_ui()
        assert "Download" in tab._kpi_rx._title_lbl.text()
        assert "Upload" in tab._kpi_tx._title_lbl.text()
        set_language("uk")
        tab.retranslate_ui()
        assert "Прийом" in tab._kpi_rx._title_lbl.text()

    def test_topology_tab_init_and_toolbar(self, qapp, graph):
        tab = TopologyTab(graph)
        assert tab is not None
        assert tab._view is not None
        assert tab._scene is not None
        assert tab._lbl_count is not None

    def test_topology_tab_connections_rendered(self, qapp, graph):
        """Вимога 3: робимо з'єднання між усіма вузлами, якщо з'єднання присутні."""
        tab = TopologyTab(graph)
        # Додаємо вузли у граф
        gw = Node(id="192.168.1.1", node_type=NodeType.ROUTER, ip="192.168.1.1", state=NodeState.ONLINE)
        pc = Node(id="192.168.1.10", node_type=NodeType.PC, ip="192.168.1.10", state=NodeState.ONLINE)
        phone = Node(id="192.168.1.20", node_type=NodeType.PHONE, ip="192.168.1.20", state=NodeState.ONLINE)
        graph.update_node(gw)
        graph.update_node(pc)
        graph.update_node(phone)

        tab.on_devices_found([pc, phone])

        # Перевіряємо, що вузли з'явилися на сцені
        assert "192.168.1.10" in tab._scene._node_items
        assert "192.168.1.20" in tab._scene._node_items

        # Перевіряємо наявність ребер/ліній з'єднання
        assert len(tab._scene._edge_items) >= 2, "Всі клієнтські вузли повинні мати з'єднання з роутером"

    def test_topology_tab_on_hops_found(self, qapp, graph):
        tab = TopologyTab(graph)
        hops = [
            Node(id="192.168.1.1", node_type=NodeType.ROUTER, ip="192.168.1.1", state=NodeState.ONLINE),
            Node(id="10.0.0.1", node_type=NodeType.HOP, ip="10.0.0.1", state=NodeState.ONLINE),
            Node(id="8.8.8.8", node_type=NodeType.INTERNET, ip="8.8.8.8", state=NodeState.ONLINE),
        ]
        graph.build_topology_from_hops(hops, gateway_ip="192.168.1.1")
        tab.on_hops_found(hops)
        # Хопи беремо з графа (id "hop:<ip>"), без дубліката з сирим IP
        assert "hop:10.0.0.1" in tab._scene._node_items
        assert "10.0.0.1" not in tab._scene._node_items
        assert "hop:8.8.8.8" in tab._scene._node_items or "internet" in tab._scene._node_items
        assert len(tab._scene._edge_items) >= 2, "Хопи повинні бути з'єднані ланцюжком"

    def test_events_tab_init_and_i18n(self, qapp, db):
        tab = EventsTab(db)
        assert tab is not None
        assert tab._table is not None
        set_language("en")
        tab.retranslate_ui()
        assert tab._btn_clear.text().strip() == "Clear Log"
        set_language("uk")
        tab.retranslate_ui()
        assert tab._btn_clear.text().strip() == "Очистити журнал"

    def test_recommendations_tab_init_and_i18n(self, qapp, graph):
        tab = RecommendationsTab(graph)
        assert tab is not None
        assert tab._engine is not None
        set_language("en")
        tab.retranslate_ui()
        assert tab._btn_analyze.text().strip() == "Analyze Network"
        set_language("uk")
        tab.retranslate_ui()
        assert tab._btn_analyze.text().strip() == "Аналізувати мережу"

    def test_main_window_header_and_language_toggle(self, qapp):
        """Вимоги 4 та 5: назва DEAD ZONE (без темного квадрата) та перемикач мови UA/EN."""
        win = MainWindow()
        # Перевірка назви
        assert win._lbl_title.text() == "DEAD ZONE"
        assert "🌐" not in win._lbl_title.text(), "Не повинно бути емодзі/символів, що створюють темний квадрат"

        # Перевірка розташування та кнопок перемикача мови
        assert hasattr(win, "_btn_lang_ua")
        assert hasattr(win, "_btn_lang_en")
        assert win._btn_lang_ua.text() == "UA"
        assert win._btn_lang_en.text() == "EN"

        # Тест перемикання на англійську
        win.set_language("en")
        assert current_language() == "en"
        assert win._tabs.tabText(0).strip() == "Dashboard"
        assert win._tabs.tabText(1).strip() == "Topology"
        assert win._tabs.tabText(2).strip() == "Devices"
        assert win._tabs.tabText(3).strip() == "Events"
        assert win._tabs.tabText(4).strip() == "Recommendations"
        assert win._btn_probe.text().strip() == "Probe Router"

        # Тест перемикання назад на українську
        win.set_language("uk")
        assert current_language() == "uk"
        assert win._tabs.tabText(0).strip() == "Дашборд"
        assert win._tabs.tabText(1).strip() == "Топологія"
        assert win._tabs.tabText(2).strip() == "Пристрої"
        assert win._tabs.tabText(3).strip() == "Події"
        assert win._tabs.tabText(4).strip() == "Рекомендації"
        assert win._btn_probe.text().strip() == "Зондувати роутер"

        win.close()
