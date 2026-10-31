"""
gui/main_window.py
==================
Головне вікно застосунку Dead Zone.

Версія 0.3 (Тиждень 3):
  • Виявлення пристроїв LAN (LanScanCollector)
  • Побудова шляху до інтернету (TracerouteCollector)
  • Повна інтеграція з NetworkGraph (set_gateway, build_topology_from_lan/hops)
  • Генерація подій NODE_DISCOVERED / NODE_OFFLINE
  • Автоматичне розміщення вузлів на TopologyTab

Структура:
    ┌─────────────────────────────────┐
    │  Заголовок + панель статусу     │
    ├─────────────────────────────────┤
    │  QTabWidget:                    │
    │    • Дашборд                    │
    │    • Топологія                  │
    │    • Події                      │
    │    • Рекомендації               │
    ├─────────────────────────────────┤
    │  Статусний рядок                │
    └─────────────────────────────────┘
"""

from __future__ import annotations

import logging
import re
import subprocess
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QTimer, Qt, Slot, QThread, Signal
from PySide6.QtGui import QFont, QIcon, QPalette, QColor, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMainWindow, QStatusBar,
    QTabWidget, QVBoxLayout, QWidget, QPushButton,
    QFrame, QSizePolicy,
)

from netops.core.database import Database
from netops.core.event_engine import EventEngine
from netops.core.models import Event, EventLevel
from netops.config.settings import Settings
from netops.analysis.graph import NetworkGraph
from netops.collectors.interfaces import InterfaceCollector
from netops.collectors.ping import PingCollector
from netops.collectors.lan_scan import LanScanCollector
from netops.collectors.traceroute import TracerouteCollector

from netops.gui.dashboard import DashboardTab
from netops.gui.topology import TopologyTab
from netops.gui.events import EventsTab
from netops.gui.recommendations import RecommendationsTab
from netops.gui.i18n import tr

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Віртуальні адаптери, які ігноруються при пошуку шлюзу
# ---------------------------------------------------------------------------
_VIRTUAL_KEYWORDS = (
    "radmin", "hyper-v", "vethernet", "vmware", "virtualbox",
    "docker", "wsl", "loopback", "bluetooth", "teredo", "isatap",
)


class _ProbeThread(QThread):
    """Фоновий потік для зондування роутера."""
    probe_finished = Signal(object)  # ProbeResult або None

    def __init__(self, gateway_ip: str, parent=None) -> None:
        super().__init__(parent)
        self._gw = gateway_ip

    def run(self) -> None:
        from netops.collectors.router.probe import RouterProbe
        settings = Settings.instance()
        probe = RouterProbe(
            gateway_ip=self._gw,
            snmp_community=settings.get_secret("snmp_community", "public"),
            http_username=settings.get_secret("router_username", "admin"),
            http_password=settings.get_secret("router_password", ""),
        )
        result = probe.run()
        logger.info("Probe result:\n%s", result.summary)
        settings.set("router_method", result.method)
        settings.save()
        self.probe_finished.emit(result)


class MainWindow(QMainWindow):
    """Головне вікно Dead Zone."""

    def __init__(self) -> None:
        super().__init__()
        self._settings = Settings.instance()
        self._current_lang = self._settings.get("language", "uk")

        # Ядро
        self._db    = Database(self._settings.get("db_path", "data/netops.db"))
        self._db.open()
        self._graph = NetworkGraph()
        self._event_engine = EventEngine(on_event=self._on_event)

        # Визначення фізичного шлюзу
        self._gateway_ip = (
            self._settings.get("router_ip") or self._detect_physical_gateway()
        )

        # Ініціалізуємо граф із шлюзом (тиждень 3)
        if self._gateway_ip:
            self._graph.set_gateway(self._gateway_ip)

        # Колектори
        self._iface_collector = InterfaceCollector(
            interval_s=float(self._settings.get("interval_traffic_s", 1.0)),
            filter_virtual=True,
        )

        # Мульти-цільовий PingCollector
        ping_targets = {}
        if self._gateway_ip:
            ping_targets["gateway"] = self._gateway_ip
        ping_targets["dns"] = "1.1.1.1"
        ping_targets["external"] = "8.8.8.8"

        self._ping_collector = PingCollector(
            targets=ping_targets,
            count=4,
            interval_s=float(self._settings.get("interval_ping_s", 5.0)),
        )

        # Колектор роутера (буде створений після зондування)
        self._router_collector = None
        self._probe_thread: Optional[_ProbeThread] = None

        # LAN-сканер (тиждень 3)
        self._lan_scan_collector = LanScanCollector(
            interval_s=float(self._settings.get("interval_lan_scan_s", 60.0)),
        )

        # Traceroute-колектор (тиждень 3)
        tracert_interval = self._settings.get("interval_traceroute_s") or self._settings.get("interval_tracert_s", 300.0)
        self._traceroute_collector = TracerouteCollector(
            target=self._settings.get("traceroute_target", "8.8.8.8"),
            interval_s=float(tracert_interval),
        )

        self._setup_ui()
        self._apply_dark_theme()
        self._connect_signals()
        self._start_collectors()

        # Таймер оновлення статусного рядка (щосекунди)
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._update_status)
        self._status_timer.start(1000)

        # Автоматичне зондування роутера при старті
        if self._gateway_ip:
            self._auto_probe_router()

    # ------------------------------------------------------------------
    # UI Setup
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        self.setWindowTitle("Dead Zone")
        self.setMinimumSize(1200, 750)
        self.resize(1400, 850)

        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # Шапка
        root_layout.addWidget(self._build_header())

        # Вкладки
        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(True)
        self._tabs.setMovable(False)

        self._tab_dashboard      = DashboardTab(self._db, self._graph)
        self._tab_topology       = TopologyTab(self._graph)
        self._tab_events         = EventsTab(self._db)
        self._tab_recommendations = RecommendationsTab(self._graph)

        self._tabs.addTab(self._tab_dashboard,       tr("tab_dashboard", self._current_lang))
        self._tabs.addTab(self._tab_topology,        tr("tab_topology", self._current_lang))
        self._tabs.addTab(self._tab_events,          tr("tab_events", self._current_lang))
        self._tabs.addTab(self._tab_recommendations, tr("tab_recommendations", self._current_lang))

        root_layout.addWidget(self._tabs, stretch=1)

        # Статусний рядок
        self._status_bar = QStatusBar()
        self.setStatusBar(self._status_bar)
        self._lbl_status = QLabel(tr("status_init", self._current_lang))
        self._lbl_time   = QLabel()
        self._status_bar.addWidget(self._lbl_status, 1)
        self._status_bar.addPermanentWidget(self._lbl_time)

        # Застосувати локалізацію до всіх компонентів
        self.set_language(self._current_lang)

    def _build_header(self) -> QWidget:
        """Верхня панель із назвою, статусом роутера, перемикачем мови та швидкими кнопками."""
        frame = QFrame()
        frame.setFixedHeight(56)
        frame.setObjectName("header")

        layout = QHBoxLayout(frame)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(10)

        # 1. Логотип / назва (максимальний акцент, без темного квадрата)
        self._lbl_title = QLabel("DEAD ZONE")
        self._lbl_title.setFont(QFont("Montserrat", 18, QFont.Weight.Black))
        self._lbl_title.setObjectName("headerTitle")
        layout.addWidget(self._lbl_title)

        # 2. Статус підключення роутера (наприклад ● UPNP)
        self._lbl_conn = QLabel("● " + tr("status_init", self._current_lang))
        self._lbl_conn.setObjectName("connStatus")
        layout.addWidget(self._lbl_conn)

        # 3. Перемикач мови одразу після статусу роутера (UA / EN)
        lang_frame = QFrame()
        lang_layout = QHBoxLayout(lang_frame)
        lang_layout.setContentsMargins(0, 0, 0, 0)
        lang_layout.setSpacing(3)

        self._btn_lang_ua = QPushButton("UA")
        self._btn_lang_ua.setFixedSize(36, 26)
        self._btn_lang_ua.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_lang_ua.clicked.connect(lambda: self.set_language("uk"))

        self._btn_lang_en = QPushButton("EN")
        self._btn_lang_en.setFixedSize(36, 26)
        self._btn_lang_en.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_lang_en.clicked.connect(lambda: self.set_language("en"))

        lang_layout.addWidget(self._btn_lang_ua)
        lang_layout.addWidget(self._btn_lang_en)
        layout.addWidget(lang_frame)

        layout.addStretch()

        # Інформація про шлюз
        gw_text = f"🌐 {self._gateway_ip}" if self._gateway_ip else f"⚠ {tr('gateway_not_found', self._current_lang)}"
        self._lbl_gateway = QLabel(gw_text)
        self._lbl_gateway.setStyleSheet("color: #8b949e; font-size: 12px; padding: 0 12px;")
        layout.addWidget(self._lbl_gateway)

        # Кнопка зонду роутера
        self._btn_probe = QPushButton(tr("btn_probe", self._current_lang))
        self._btn_probe.setObjectName("btnProbe")
        self._btn_probe.clicked.connect(self._on_probe_router)
        layout.addWidget(self._btn_probe)

        return frame

    def set_language(self, lang: str) -> None:
        """Перемкнути активну мову інтерфейсу (uk / en)."""
        self._current_lang = lang
        self._settings.set("language", lang)
        self._settings.save()

        # Оновити кнопки вибору мови
        self._update_lang_switcher_style()

        # Оновити заголовки вкладок
        if hasattr(self, "_tabs"):
            self._tabs.setTabText(0, tr("tab_dashboard", lang))
            self._tabs.setTabText(1, tr("tab_topology", lang))
            self._tabs.setTabText(2, tr("tab_events", lang))
            self._tabs.setTabText(3, tr("tab_recommendations", lang))

        # Оновити елементи шапки
        if hasattr(self, "_btn_probe"):
            self._btn_probe.setText(tr("btn_probe", lang))
        if hasattr(self, "_lbl_gateway"):
            if self._gateway_ip:
                self._lbl_gateway.setText(f"🌐 {self._gateway_ip}")
            else:
                self._lbl_gateway.setText(f"⚠ {tr('gateway_not_found', lang)}")

        # Оновити дочірні вкладки
        if hasattr(self, "_tab_dashboard") and hasattr(self._tab_dashboard, "retranslate_ui"):
            self._tab_dashboard.retranslate_ui(lang)
        if hasattr(self, "_tab_topology") and hasattr(self._tab_topology, "retranslate_ui"):
            self._tab_topology.retranslate_ui(lang)
        if hasattr(self, "_tab_events") and hasattr(self._tab_events, "retranslate_ui"):
            self._tab_events.retranslate_ui(lang)
        if hasattr(self, "_tab_recommendations") and hasattr(self._tab_recommendations, "retranslate_ui"):
            self._tab_recommendations.retranslate_ui(lang)

    def _update_lang_switcher_style(self) -> None:
        """Оновити підсвічування активної мови (UA/EN)."""
        if not hasattr(self, "_btn_lang_ua") or not hasattr(self, "_btn_lang_en"):
            return
        active_style = (
            "QPushButton {"
            "  background-color: #1f6feb;"
            "  color: #ffffff;"
            "  font-family: 'Montserrat', sans-serif;"
            "  font-weight: 800;"
            "  font-size: 11px;"
            "  border: 1px solid #388bfd;"
            "  border-radius: 4px;"
            "  padding: 0px;"
            "}"
        )
        inactive_style = (
            "QPushButton {"
            "  background-color: #21262d;"
            "  color: #8b949e;"
            "  font-family: 'Montserrat', sans-serif;"
            "  font-weight: 700;"
            "  font-size: 11px;"
            "  border: 1px solid #30363d;"
            "  border-radius: 4px;"
            "  padding: 0px;"
            "}"
            "QPushButton:hover {"
            "  background-color: #30363d;"
            "  color: #c9d1d9;"
            "  border-color: #58a6ff;"
            "}"
        )
        if self._current_lang == "uk":
            self._btn_lang_ua.setStyleSheet(active_style)
            self._btn_lang_en.setStyleSheet(inactive_style)
        else:
            self._btn_lang_ua.setStyleSheet(inactive_style)
            self._btn_lang_en.setStyleSheet(active_style)

    # ------------------------------------------------------------------
    # Dark theme
    # ------------------------------------------------------------------

    def _apply_dark_theme(self) -> None:
        """Темна тема у стилі glassmorphism із акцентним шрифтом Montserrat."""
        self.setStyleSheet("""
            /* ── Основний фон ─────────────────────────────── */
            QMainWindow, QWidget {
                background-color: #0d1117;
                color: #e6edf3;
                font-family: "Montserrat", "Segoe UI", sans-serif;
                font-size: 13px;
                font-weight: 600;
            }

            /* ── Шапка ────────────────────────────────────── */
            QFrame#header {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 #161b22, stop:1 #1f2937);
                border-bottom: 1px solid #30363d;
            }
            QLabel#headerTitle {
                color: #58a6ff;
                font-family: "Montserrat", sans-serif;
                font-size: 20px;
                font-weight: 900;
                letter-spacing: 1.5px;
                padding-right: 12px;
            }
            QLabel#connStatus {
                color: #3fb950;
                font-family: "Montserrat", sans-serif;
                font-size: 11px;
                font-weight: 800;
                background-color: #161b22;
                border: 1px solid #30363d;
                border-radius: 12px;
                padding: 4px 10px;
            }

            /* ── Кнопки ───────────────────────────────────── */
            QPushButton {
                background-color: #21262d;
                color: #c9d1d9;
                border: 1px solid #30363d;
                border-radius: 6px;
                padding: 5px 14px;
                font-family: "Montserrat", sans-serif;
                font-weight: 700;
            }
            QPushButton:hover  { background-color: #30363d; border-color: #58a6ff; }
            QPushButton:pressed { background-color: #1f6feb; color: #fff; }

            QPushButton#btnProbe {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 #1f6feb, stop:1 #388bfd);
                color: #fff;
                border: none;
                font-weight: 800;
            }
            QPushButton#btnProbe:hover { background: #388bfd; }

            /* ── Вкладки ──────────────────────────────────── */
            QTabWidget::pane {
                border: none;
                background: #0d1117;
            }
            QTabBar::tab {
                background: #161b22;
                color: #8b949e;
                padding: 10px 20px;
                border: none;
                border-bottom: 2px solid transparent;
                font-family: "Montserrat", sans-serif;
                font-size: 13px;
                font-weight: 700;
            }
            QTabBar::tab:selected {
                color: #58a6ff;
                border-bottom: 2px solid #58a6ff;
                background: #0d1117;
                font-weight: 800;
            }
            QTabBar::tab:hover { color: #c9d1d9; background: #21262d; }

            /* ── Статусний рядок ──────────────────────────── */
            QStatusBar {
                background: #161b22;
                border-top: 1px solid #30363d;
                color: #8b949e;
                font-family: "Montserrat", sans-serif;
                font-weight: 600;
            }

            /* ── Скролбари ────────────────────────────────── */
            QScrollBar:vertical {
                background: #161b22;
                width: 8px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: #30363d;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover { background: #58a6ff; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }

            /* ── Таблиці ──────────────────────────────────── */
            QTableWidget {
                background: #161b22;
                border: 1px solid #30363d;
                border-radius: 8px;
                gridline-color: #21262d;
                font-family: "Montserrat", sans-serif;
            }
            QTableWidget::item:selected { background: #1f6feb; color: #fff; }
            QHeaderView::section {
                background: #21262d;
                color: #8b949e;
                border: none;
                padding: 6px;
                font-family: "Montserrat", sans-serif;
                font-weight: 800;
            }

            /* ── GroupBox ─────────────────────────────────── */
            QGroupBox {
                border: 1px solid #30363d;
                border-radius: 8px;
                margin-top: 16px;
                padding-top: 8px;
                color: #8b949e;
                font-family: "Montserrat", sans-serif;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 4px;
                color: #58a6ff;
                font-family: "Montserrat", sans-serif;
                font-weight: 800;
            }

            /* ── Лейбли ───────────────────────────────────── */
            QLabel {
                color: #c9d1d9;
                font-family: "Montserrat", sans-serif;
            }
        """)

    # ------------------------------------------------------------------
    # Signals & Slots
    # ------------------------------------------------------------------

    def _connect_signals(self) -> None:
        self._iface_collector.data_ready.connect(self._tab_dashboard.on_iface_metrics)
        self._iface_collector.error_occurred.connect(self._on_collector_error)
        self._ping_collector.data_ready.connect(self._tab_dashboard.on_ping_metric)
        self._ping_collector.error_occurred.connect(self._on_collector_error)

        # LAN scan → TopologyTab + NetworkGraph + Dashboard device count
        self._lan_scan_collector.devices_found.connect(self._on_devices_found)
        self._lan_scan_collector.error_occurred.connect(self._on_collector_error)

        # Traceroute → TopologyTab + NetworkGraph
        self._traceroute_collector.hops_ready.connect(self._on_hops_found)
        self._traceroute_collector.error_occurred.connect(self._on_collector_error)

    @Slot()
    def _on_probe_router(self) -> None:
        """Запустити зонд роутера у фоновому потоці."""
        gw = self._gateway_ip
        if not gw:
            gw = self._detect_physical_gateway()
            if gw:
                self._gateway_ip = gw
                self._lbl_gateway.setText(f"🌐 {gw}")
            else:
                self._lbl_conn.setText(f"⚠ {tr('gateway_not_found', self._current_lang)}")
                return

        self._btn_probe.setEnabled(False)
        self._lbl_conn.setText(tr("status_probing", self._current_lang))

        self._probe_thread = _ProbeThread(gw, self)
        self._probe_thread.probe_finished.connect(self._on_probe_finished)
        self._probe_thread.start()

    def _auto_probe_router(self) -> None:
        """Автоматичне зондування роутера при запуску."""
        self._lbl_conn.setText(tr("status_probing", self._current_lang))
        self._btn_probe.setEnabled(False)
        self._probe_thread = _ProbeThread(self._gateway_ip, self)
        self._probe_thread.probe_finished.connect(self._on_probe_finished)
        self._probe_thread.start()

    @Slot(object)
    def _on_probe_finished(self, result) -> None:
        """Обробка результату зондування роутера."""
        self._btn_probe.setEnabled(True)

        if result is None or result.method == "none":
            self._lbl_conn.setText(tr("status_no_method", self._current_lang))
            logger.warning("Router probe: no method found")
            return

        method = result.method.upper()
        self._lbl_conn.setText(f"● {method}")

        # Створити та запустити колектор роутера
        collector = result.make_collector()
        if collector:
            self._start_router_collector(collector)
            logger.info(
                "Router collector started: method=%s, ip=%s",
                result.method, result.gateway_ip,
            )

    def _start_router_collector(self, collector) -> None:
        """Запустити колектор WAN-трафіку роутера."""
        # Зупинити попередній, якщо був
        if self._router_collector is not None:
            self._router_collector.stop_collecting()

        self._router_collector = collector
        self._router_collector.data_ready.connect(self._tab_dashboard.on_router_metric)
        self._router_collector.error_occurred.connect(self._on_collector_error)
        self._router_collector.start_collecting()
        self._lbl_status.setText("Колектор роутера запущений")

    @Slot(str)
    def _on_collector_error(self, msg: str) -> None:
        logger.warning("Collector error: %s", msg)
        self._lbl_status.setText(f"⚠ {msg}")

    def _on_event(self, event: Event) -> None:
        """Callback з EventEngine → зберегти в БД + оновити вкладку подій."""
        self._db.insert_event(event)
        self._tab_events.add_event(event)
        if event.level in (EventLevel.WARNING, EventLevel.CRITICAL):
            self._lbl_status.setText(f"🔔 {event.description}")

    @Slot(object)
    def _on_devices_found(self, nodes: list) -> None:
        """
        LAN-пристрої виявлено → оновити граф, топологію, дашборд.
        Генерує події NODE_DISCOVERED для нових та NODE_OFFLINE для зниклих.
        """
        from netops.core.models import Event, EventLevel, EventType

        # Побудувати топологію через NetworkGraph (виявить нових та офлайн)
        new_ids, offline_ids = self._graph.build_topology_from_lan(
            nodes, gateway_ip=self._gateway_ip
        )

        # Зберегти у БД
        for node in nodes:
            self._db.upsert_node(node)

        # Генерувати події для нових пристроїв
        for node_id in new_ids:
            node = self._graph.get_node(node_id)
            if node:
                name = node.hostname or node.ip or node.id
                evt = Event(
                    level=EventLevel.INFO,
                    event_type=EventType.NODE_DISCOVERED,
                    obj_id=node_id,
                    description=f"Виявлено новий пристрій: {name} ({node.vendor or 'Невідомий виробник'})",
                )
                self._on_event(evt)

        # Генерувати події для зниклих пристроїв
        for node_id in offline_ids:
            node = self._graph.get_node(node_id)
            if node:
                name = node.hostname or node.ip or node.id
                evt = Event(
                    level=EventLevel.WARNING,
                    event_type=EventType.NODE_OFFLINE,
                    obj_id=node_id,
                    description=f"Пристрій не відповідає: {name}",
                )
                self._on_event(evt)

        # Оновити UI
        all_nodes = self._graph.get_all_nodes()
        self._tab_topology.on_devices_found(all_nodes)
        online_count = sum(1 for n in all_nodes
                           if n.state.value == "online"
                           and n.node_type.value not in ("hop", "internet", "router"))
        self._tab_dashboard.set_device_count(online_count)
        self._lbl_status.setText(
            f"🔍 Знайдено {len(nodes)} пристроїв у LAN"
            + (f" (+{len(new_ids)} нових)" if new_ids else "")
            + (f" ({len(offline_ids)} офлайн)" if offline_ids else "")
        )

    @Slot(object)
    def _on_hops_found(self, hops: list) -> None:
        """Хопи traceroute → оновити граф і топологію."""
        # Побудувати ланцюжок через NetworkGraph
        self._graph.build_topology_from_hops(hops, gateway_ip=self._gateway_ip)

        # Зберегти у БД
        for hop in hops:
            self._db.upsert_node(hop)

        # Оновити топологію (відображаємо всі вузли, включаючи хопи)
        all_nodes = self._graph.get_all_nodes()
        self._tab_topology.on_hops_found(hops)
        self._lbl_status.setText(f"🛤 Traceroute: {len(hops)} хопів до інтернету")

    # ------------------------------------------------------------------
    # Status update
    # ------------------------------------------------------------------

    @Slot()
    def _update_status(self) -> None:
        self._lbl_time.setText(
            time.strftime("  %H:%M:%S  ", time.localtime())
        )

    # ------------------------------------------------------------------
    # Collectors
    # ------------------------------------------------------------------

    def _start_collectors(self) -> None:
        self._iface_collector.start_collecting()
        self._ping_collector.start_collecting()
        self._lan_scan_collector.start_collecting()
        self._traceroute_collector.start_collecting()
        self._lbl_status.setText("Колектори запущені")

    def _stop_collectors(self) -> None:
        self._iface_collector.stop_collecting()
        self._ping_collector.stop_collecting()
        self._lan_scan_collector.stop_collecting()
        self._traceroute_collector.stop_collecting()
        if self._router_collector is not None:
            self._router_collector.stop_collecting()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:
        self._status_timer.stop()
        self._stop_collectors()
        if self._probe_thread is not None and self._probe_thread.isRunning():
            self._probe_thread.quit()
            self._probe_thread.wait(2000)
        self._db.close()
        self._settings.save()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Gateway detection (з фільтрацією віртуальних адаптерів)
    # ------------------------------------------------------------------

    @staticmethod
    def _detect_physical_gateway() -> str:
        """
        Визначити IP фізичного шлюзу, ігноруючи віртуальні адаптери
        (Radmin VPN, Hyper-V, vEthernet тощо).
        """
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            out = subprocess.check_output(
                ["ipconfig", "/all"],
                text=True, encoding="cp866", errors="ignore",
                creationflags=flags,
                timeout=10,
            )
        except Exception:
            return ""

        current_adapter = ""
        is_virtual = False
        for line in out.splitlines():
            stripped = line.strip()

            # Початок нового блоку адаптера
            if line and not line[0].isspace() and ":" in line:
                current_adapter = line
                lower = current_adapter.lower()
                is_virtual = any(kw in lower for kw in _VIRTUAL_KEYWORDS)

            # Шлюз
            if "шлюз" in stripped.lower() or "gateway" in stripped.lower():
                if is_virtual:
                    continue
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)", stripped)
                if m:
                    gw = m.group(1)
                    # Ігноруємо 26.x.x.x (Radmin) та 0.0.0.0
                    if not gw.startswith("26.") and gw != "0.0.0.0":
                        return gw

        return ""
