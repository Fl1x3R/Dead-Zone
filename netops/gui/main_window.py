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
import time
from typing import Optional

from PySide6.QtCore import QTimer, Qt, Slot, QThread, Signal, QEvent, QPoint, QRect, QSize
from PySide6.QtGui import QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QStatusBar,
    QTabWidget, QVBoxLayout, QWidget, QPushButton,
    QFrame,
)

from netops.core.database import Database
from netops.core.netutil import detect_physical_gateway
from netops.core.event_engine import EventEngine
from netops.core.models import VENDOR_UNKNOWN, Event, EventLevel, EventType
from netops.config.settings import Settings
from netops.analysis.graph import NetworkGraph
from netops.collectors.interfaces import InterfaceCollector
from netops.collectors.ping import PingCollector
from netops.collectors.lan_scan import LanScanCollector
from netops.collectors.traceroute import TracerouteCollector
from netops.collectors.speedtest import SpeedtestCollector
from netops.collectors.capture import PacketCaptureCollector, capture_available
from netops.core.packet_bus import INTERNET, SELF, bus, emit_packet
from PySide6.QtWidgets import QSystemTrayIcon
from netops.collectors.router.clients import RouterClientsCollector

from netops.gui.dashboard import DashboardTab
from netops.gui.topology import TopologyTab
from netops.gui.devices_tab import DevicesTab
from netops.gui.events import EventsTab
from netops.gui.recommendations import RecommendationsTab
from netops.gui.settings_tab import SettingsTab
from netops.gui.setup_screen import SetupScreen
from netops.core.messages import encode_msg, render_msg
from netops.i18n import N_, _, current_language, set_language
from netops.gui.theme import Fonts, Icons, LOGO_PATH, APP_ICON_PATH, themed_icon
from netops.gui.side_menu import SideMenu, BurgerButton

logger = logging.getLogger(__name__)


class _ProbeThread(QThread):
    """Фоновий потік для зондування роутера."""
    probe_finished = Signal(object)  # ProbeResult або None

    def __init__(self, gateway_ip: str, saved_method: Optional[str] = None, parent=None) -> None:
        super().__init__(parent)
        self._gw = gateway_ip
        self._saved = saved_method   # метод, що працював раніше: перевіряється першим

    def run(self) -> None:
        # Лише читання налаштувань. Запис router_method робить головний потік у _on_probe_finished.
        result = None
        try:
            from netops.collectors.router.probe import RouterProbe
            settings = Settings.instance()
            probe = RouterProbe(
                gateway_ip=self._gw,
                snmp_community=settings.get_secret("snmp_community", "public"),
                http_username=settings.get_secret("router_username", "admin"),
                http_password=settings.get_secret("router_password", ""),
            )
            result = probe.run(saved_method=self._saved)
            logger.info("Probe result:\n%s", result.summary)
        except Exception:
            logger.exception("Router probe failed")
        finally:
            self.probe_finished.emit(result)


class MainWindow(QMainWindow):
    """Головне вікно Dead Zone."""

    startup_ready = Signal()
    startup_progress = Signal(str)
    # Етапи запуску (порядок) і підписи для екрана завантаження (msgid)
    _STARTUP_ORDER = ("traffic", "ping", "lan", "traceroute", "probe", "graphs")
    _STARTUP_LABELS = {
        "traffic": N_("Collecting network traffic data…"),
        "ping": N_("Measuring RTT, jitter and packet loss…"),
        "lan": N_("Scanning the local network and building the topology…"),
        "traceroute": N_("Building the route to the internet…"),
        "probe": N_("Probing the router…"),
        "graphs": N_("Starting and arranging charts…"),
    }

    def __init__(self) -> None:
        super().__init__()
        self._settings = Settings.instance()
        set_language(self._settings.get("language", "uk"))   # віджети, створені далі, одразу мають правильну мову

        # Ядро
        self._db    = Database(self._settings.get("db_path", "data/netops.db"))
        self._db.open()
        self._graph = NetworkGraph(db=self._db)
        self._graph.restore_from_db()
        bus()                      # шина пакетів створюється в потоці GUI (до запуску колекторів)
        self._capture = None       # PacketCaptureCollector (етап 2), створюється за потреби
        self._warn_pct = float(self._settings.get("warn_pct", 70.0))
        self._crit_pct = float(self._settings.get("crit_pct", 90.0))
        self._event_engine = EventEngine(
            on_event=self._on_event,
            warn_pct=self._warn_pct,
            crit_pct=self._crit_pct,
            debounce_n=int(self._settings.get("debounce_n", 3)),
        )

        # Визначення фізичного шлюзу
        self._gateway_ip = (
            self._settings.get("router_ip") or self._detect_physical_gateway()
        )
        self._startup_stages = {
            "graphs": False,
            "traffic": False,
            "ping": False,
            "lan": False,
            "traceroute": False,
            "probe": not bool(self._gateway_ip),
        }
        self._startup_ready_emitted = False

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
            extra_networks=self._settings.get("extra_subnets", []) or [],
            dns_server=self._settings.get("dns_server", "") or self._gateway_ip or "",
            arp_retries=int(self._settings.get("arp_retries", 3)),
        )

        # Клієнти з роутера (SNMP FDB): підтверджені порти замість припущення «зірка»
        self._router_clients_collector = None
        if self._gateway_ip and self._settings.get("snmp_enabled", True):
            self._router_clients_collector = RouterClientsCollector(
                host=self._gateway_ip,
                community=self._settings.get_secret("snmp_community", "public"),
                port=int(self._settings.get("snmp_port", 161)),
                interval_s=float(self._settings.get("interval_router_clients_s", 60.0)),
            )
            self._router_clients_collector.clients_ready.connect(self._on_router_clients)
            self._router_clients_collector.error_occurred.connect(self._on_collector_error)

        # Traceroute-колектор (тиждень 3)
        tracert_interval = self._settings.get("interval_traceroute_s") or self._settings.get("interval_tracert_s", 300.0)
        self._traceroute_collector = TracerouteCollector(
            target=self._settings.get("traceroute_target", "8.8.8.8"),
            interval_s=float(tracert_interval),
            db_path=self._db.path,
        )

        # Вимір ємності каналу (F-1.6): тестове завантаження раз на інтервал
        self._last_speedtest_bps = 0.0
        self._speedtest_collector = None
        if self._settings.get("speedtest_enabled", True):
            self._speedtest_collector = SpeedtestCollector(
                interval_s=float(self._settings.get("interval_speedtest_s", 3600.0)),
            )
            self._speedtest_collector.result_ready.connect(self._on_speedtest_result)
            self._speedtest_collector.error_occurred.connect(self._on_collector_error)

        self._setup_ui()
        self._apply_dark_theme()
        self._connect_signals()
        self._setup_tray()
        self._start_collectors()
        self._sync_packet_capture()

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

    # ------------------------------------------------------------------
    # UI Setup
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        self.setWindowTitle("Dead Zone")
        self.setMinimumSize(1200, 750)
        self.resize(1400, 850)

        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ── Лівий сайдбар (Варіант 2) ──────────────────────────────────
        self._sidebar_frame = self._build_sidebar()
        root_layout.addWidget(self._sidebar_frame)

        # ── Права контентна зона ───────────────────────────────────────
        self._content_container = QWidget()
        content_layout = QVBoxLayout(self._content_container)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        # Верхній Top bar для контенту
        self._content_topbar = self._build_content_topbar()
        content_layout.addWidget(self._content_topbar)

        # Вкладки
        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(True)
        self._tabs.setMovable(False)
        self._tabs.tabBar().hide()

        self._tab_dashboard       = DashboardTab(self._db, self._graph)
        self._tab_topology        = TopologyTab(self._graph)
        self._tab_devices         = DevicesTab(self._graph)
        self._tab_events          = EventsTab(self._db)
        self._tab_recommendations = RecommendationsTab(
            self._graph, db=self._db, warn_pct=self._warn_pct, crit_pct=self._crit_pct,
        )
        self._tab_devices.node_activated.connect(self._on_device_activated)

        self._tabs.addTab(self._tab_dashboard,       _(" Dashboard"))
        self._tabs.addTab(self._tab_topology,        _(" Topology"))
        self._tabs.addTab(self._tab_devices,         _(" Devices"))
        self._tabs.addTab(self._tab_events,          _(" Events"))
        self._tabs.addTab(self._tab_recommendations, _(" Recommendations"))

        # Налаштування - ще одна сторінка в цьому ж просторі (без власного пункту меню; відкривається кнопкою ⚙)
        self._tab_settings = SettingsTab(self._gateway_ip)
        self._tab_settings.language_changed.connect(self.set_language)
        self._tab_settings.probe_requested.connect(self._on_probe_router)
        self._tab_settings.saved.connect(self._apply_runtime_settings)
        self._tabs.addTab(self._tab_settings, _(" Settings"))
        self._settings_return_index = 0   # вкладка, на яку повертає повторне натискання ⚙
        self._tabs.currentChanged.connect(self._on_tab_changed)

        content_layout.addWidget(self._tabs, stretch=1)
        root_layout.addWidget(self._content_container, stretch=1)

        # Статусний рядок
        self._status_bar = QStatusBar()
        self.setStatusBar(self._status_bar)
        self._lbl_status = QLabel(_(" Initializing"))
        self._lbl_time   = QLabel()
        self._status_bar.addWidget(self._lbl_status, 1)
        self._status_bar.addPermanentWidget(self._lbl_time)

        # ── Анімоване виїзне меню (SideMenu) ──
        self._side_menu = SideMenu(
            central,
            ["Dashboard", "Topology", "Devices", "Events", "Recommendations"],
            top=0,
            bg="#252627",
            accent="#8A0F0F",
        )
        self._side_menu.item_clicked.connect(self._on_side_menu_item_clicked)
        self._side_menu.open_changed.connect(self._btn_toggle_topbar.set_open)

        # Встановлення іконки вікна
        icon_path = APP_ICON_PATH
        if not icon_path.exists():
            icon_path = LOGO_PATH
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        # Глобальний перехоплювач кліків для закриття сайдбару при кліку зовні (в режимі auto)
        app_inst = QApplication.instance()
        if app_inst:
            app_inst.installEventFilter(self)

        # Статичний сайдбар прихований, меню викликається через SideMenu
        self._sidebar_frame.hide()

        # Сумісність з тестами
        self._lbl_title = self._lbl_title_sidebar
        self._btn_lang_ua = QPushButton("UA")
        self._btn_lang_en = QPushButton("EN")
        self._btn_lang_ua.clicked.connect(lambda: self.set_language("uk"))
        self._btn_lang_en.clicked.connect(lambda: self.set_language("en"))
        self._btn_probe = QPushButton(_(" Probe Router"))
        self._btn_probe.clicked.connect(self._on_probe_router)

        # Застосувати локалізацію
        self.set_language(current_language())

    @staticmethod
    def _get_logo_pixmap(size: int = 76) -> Optional[QPixmap]:
        """Отримати масштабований QPixmap логотипу."""
        p = LOGO_PATH
        if p.exists():
            pix = QPixmap(str(p))
            if not pix.isNull():
                return pix.scaled(
                    size, size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
        return None

    def _build_sidebar(self) -> QFrame:
        """Бічна панель навігації для Варіанту 2 та режиму Auto."""
        sidebar = QFrame()
        sidebar.setFixedWidth(280)
        sidebar.setObjectName("sidebarFrame")

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(6, 18, 10, 18)
        layout.setSpacing(10)

        # Логотип по центру над назвою програми (лише коли відкритий сайдбар)
        lbl_logo = QLabel()
        lbl_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_logo.setObjectName("sidebarLogo")
        lbl_logo.setStyleSheet("background: transparent; border: none;")
        pix = self._get_logo_pixmap(76)
        if pix:
            lbl_logo.setPixmap(pix)
        layout.addWidget(lbl_logo, alignment=Qt.AlignmentFlag.AlignCenter)

        # Назва програми під логотипом (збільшена на +4 пункти)
        self._lbl_title_sidebar = QLabel("DEAD ZONE")
        self._lbl_title_sidebar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_title_sidebar.setFont(QFont(Fonts.DISPLAY, 22, QFont.Weight.ExtraBold))
        self._lbl_title_sidebar.setObjectName("sidebarTitle")
        layout.addWidget(self._lbl_title_sidebar, alignment=Qt.AlignmentFlag.AlignCenter)

        layout.addSpacing(12)

        # Вертикальне навігаційне меню (зміщене ліворуч)
        self._sidebar_buttons = []
        tab_names = [
            ("DASHBOARD", 0),
            ("TOPOLOGY", 1),
            ("DEVICES", 2),
            ("EVENTS", 3),
            ("RECOMMENDATIONS", 4),
        ]
        for name, idx in tab_names:
            btn = QPushButton(name)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setObjectName("sidebarNavBtn")
            btn.clicked.connect(lambda _checked, i=idx: self._on_sidebar_btn_clicked(i))
            layout.addWidget(btn)
            self._sidebar_buttons.append(btn)

        layout.addStretch()

        # ── Інформаційна панель (нижня частина сайдбару) ──────────────
        info_frame = QFrame()
        info_frame.setObjectName("sidebarInfoFrame")
        info_frame.setStyleSheet(
            "QFrame#sidebarInfoFrame {"
            "  background-color: rgba(138, 15, 15, 20);"
            "  border: 1px solid rgba(150, 150, 150, 77);"
            "  border-radius: 8px;"
            "}"
        )
        info_layout = QVBoxLayout(info_frame)
        info_layout.setContentsMargins(10, 8, 10, 8)
        info_layout.setSpacing(4)

        self._info_key_labels: list = []   # (QLabel, msgid підпису) для перемикання мови

        def _info_row(icon: str, label: str, value_lbl_name: str) -> QLabel:
            row = QHBoxLayout()
            row.setSpacing(6)
            lbl_icon = QLabel(icon)
            lbl_icon.setFixedWidth(16)
            lbl_icon.setStyleSheet("color: #969696; background: transparent; border: none; font-size: 11px;")
            row.addWidget(lbl_icon)
            lbl_key = QLabel(_(label))
            self._info_key_labels.append((lbl_key, label))
            lbl_key.setStyleSheet("color: #737373; background: transparent; border: none; font-size: 10px;")
            row.addWidget(lbl_key)
            row.addStretch()
            lbl_val = QLabel("—")
            lbl_val.setObjectName(value_lbl_name)
            lbl_val.setStyleSheet("color: #CAC9C9; background: transparent; border: none; font-size: 10px; font-weight: 700;")
            lbl_val.setAlignment(Qt.AlignmentFlag.AlignRight)
            row.addWidget(lbl_val)
            container = QWidget()
            container.setStyleSheet("background: transparent;")
            container.setLayout(row)
            info_layout.addWidget(container)
            return lbl_val

        # Заголовок панелі
        lbl_info_title = QLabel("⬡  SYSTEM INFO")
        lbl_info_title.setStyleSheet(
            "color: #969696; font-size: 10px; font-weight: 800; "
            "letter-spacing: 1px; background: transparent; border: none;"
        )
        info_layout.addWidget(lbl_info_title)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: rgba(150, 150, 150, 64); background: rgba(150, 150, 150, 64); border: none; max-height: 1px;")
        info_layout.addWidget(sep)

        self._info_gateway   = _info_row("⌖", N_("Gateway:"), "infoGateway")
        self._info_method    = _info_row("⚡", N_("Method:"), "infoMethod")
        self._info_iface     = _info_row("⬡", N_("Interface:"), "infoIface")
        self._info_uptime    = _info_row("⏱", N_("Uptime:"), "infoUptime")
        self._info_devices   = _info_row("⬢", N_("Devices:"), "infoDevices")

        # Заповнити початкові значення
        self._info_gateway.setText(self._gateway_ip or "—")
        self._info_method.setText(self._settings.get("router_method", "—"))
        self._info_devices.setText("0")
        self._sidebar_uptime_start = time.time()

        layout.addWidget(info_frame)
        return sidebar

    def _build_content_topbar(self) -> QWidget:
        """Верхня смуга контентної зони."""
        frame = QFrame()
        frame.setFixedHeight(46)
        frame.setObjectName("contentTopBar")

        layout = QHBoxLayout(frame)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(10)

        # Кнопка гамбургер для відкриття меню SideMenu
        self._btn_toggle_topbar = BurgerButton()
        self._btn_toggle_topbar.setFixedSize(30, 30)
        self._btn_toggle_topbar.setObjectName("burgerBtn")
        self._btn_toggle_topbar.setToolTip(_("Open navigation menu"))
        self._btn_toggle_topbar.clicked.connect(self._toggle_sidebar)
        layout.addWidget(self._btn_toggle_topbar)

        # Назва активної вкладки
        self._lbl_active_title = QLabel("DASHBOARD")
        self._lbl_active_title.setFont(QFont(Fonts.DISPLAY, 15, QFont.Weight.ExtraBold))
        self._lbl_active_title.setObjectName("activeTabTitle")
        layout.addWidget(self._lbl_active_title)

        layout.addStretch()

        # Статус роутера / API
        self._lbl_conn_topbar = QLabel(".HTTP_API")
        self._lbl_conn_topbar.setObjectName("badgeApi")
        layout.addWidget(self._lbl_conn_topbar)

        # Кнопка налаштувань ⚙
        self._btn_settings_topbar = QPushButton()
        self._btn_settings_topbar.setIcon(themed_icon(Icons.SETTINGS))
        self._btn_settings_topbar.setIconSize(QSize(20, 20))
        self._btn_settings_topbar.setFixedSize(34, 34)
        self._btn_settings_topbar.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_settings_topbar.setObjectName("btnSettings")
        self._btn_settings_topbar.setToolTip(_("Settings"))
        self._btn_settings_topbar.clicked.connect(self._open_settings)
        layout.addWidget(self._btn_settings_topbar)

        return frame


    def _close_sidebar(self) -> None:
        """Закрити виїзне меню."""
        if hasattr(self, "_side_menu"):
            self._side_menu.close_menu()

    def _toggle_sidebar(self) -> None:
        """Перемкнути стан виїзного меню за кнопкою гамбургера."""
        if hasattr(self, "_side_menu"):
            self._side_menu.toggle()

    def _on_side_menu_item_clicked(self, idx: int) -> None:
        """Обробка натискання пункту анімованого меню."""
        self._tabs.setCurrentIndex(idx)

    def _on_sidebar_btn_clicked(self, idx: int) -> None:
        """Обробка вибору вкладки у сайдбарі."""
        self._tabs.setCurrentIndex(idx)

    def _on_device_activated(self, node_id: str) -> None:
        """Подвійний клік по рядку в «Пристроях» -> показати вузол на топології."""
        self._tabs.setCurrentWidget(self._tab_topology)
        self._tab_topology.focus_node(node_id)

    def eventFilter(self, watched, event) -> bool:
        """Закриття меню при кліку за його межами (в режимі auto)."""
        if event.type() == QEvent.Type.MouseButtonPress:
            if (
                getattr(self, "_current_layout_mode", "auto") == "auto"
                and hasattr(self, "_side_menu")
                and self._side_menu.is_open
            ):
                click_pos = event.globalPosition().toPoint()
                # Перевірити чи клік всередині панелі меню (ширина PANEL_W)
                menu_tl = self._side_menu.mapToGlobal(QPoint(0, 0))
                menu_rect = QRect(menu_tl, QSize(self._side_menu.PANEL_W, self._side_menu.height()))

                # Виключити кнопку гамбургера
                btn_rect = QRect()
                if hasattr(self, "_btn_toggle_topbar") and self._btn_toggle_topbar.isVisible():
                    tl = self._btn_toggle_topbar.mapToGlobal(QPoint(0, 0))
                    btn_rect = QRect(tl, self._btn_toggle_topbar.size())

                if not menu_rect.contains(click_pos) and not btn_rect.contains(click_pos):
                    self._close_sidebar()
        return super().eventFilter(watched, event)

    def _on_tab_changed(self, idx: int) -> None:
        """Оновити активний стан кнопок сайдбару та заголовок."""
        # Заголовок за віджетом, а не за індексом: нова вкладка не зсуває підписи інших
        titles = {
            self._tab_dashboard:       "DASHBOARD",
            self._tab_topology:        "TOPOLOGY",
            self._tab_devices:         "DEVICES",
            self._tab_events:          "EVENTS",
            self._tab_recommendations: "RECOMMENDATIONS",
            self._tab_settings:        "SETTINGS",
        }
        title = titles.get(self._tabs.widget(idx))
        if title:
            self._lbl_active_title.setText(title)
        self._update_sidebar_nav_style(idx)
        if hasattr(self, "_side_menu"):
            self._side_menu.set_active_index(idx)

    def _update_sidebar_nav_style(self, active_idx: int) -> None:
        """Підсвітити активну кнопку сайдбару (зміщені ліворуч)."""
        if not hasattr(self, "_sidebar_buttons"):
            return
        active_style = (
            "background-color: rgba(138, 15, 15, 51); color: #CAC9C9; "
            "font-family: 'Montserrat', sans-serif; font-weight: 800; font-size: 13px; "
            "border: none; border-left: 3px solid #8A0F0F; border-radius: 4px; "
            "padding: 10px 8px; text-align: left;"
        )
        inactive_style = (
            "background-color: transparent; color: #969696; "
            "font-family: 'Montserrat', sans-serif; font-weight: 700; font-size: 13px; "
            "border: none; border-left: 3px solid transparent; border-radius: 4px; "
            "padding: 10px 8px; text-align: left;"
        )
        for i, btn in enumerate(self._sidebar_buttons):
            btn.setStyleSheet(active_style if i == active_idx else inactive_style)

    def _open_settings(self) -> None:
        """Кнопка ⚙: показати сторінку налаштувань; повторне натискання повертає на попередню вкладку."""
        self._close_sidebar()
        if self._tabs.currentWidget() is self._tab_settings:
            self._tabs.setCurrentIndex(self._settings_return_index)
            return
        self._settings_return_index = self._tabs.currentIndex()
        self._tab_settings.set_gateway_ip(self._gateway_ip)
        self._tabs.setCurrentWidget(self._tab_settings)

    def maybe_show_setup_screen(self) -> Optional[SetupScreen]:
        """Показати екран вибору мови, лише якщо його ще не пройдено (перший запуск або скидання)."""
        if self._settings.get("setup_completed", False):
            return None
        return self.show_setup_screen()

    def show_setup_screen(self) -> SetupScreen:
        """Екран після завантаження: мова та показ пакетів на топології."""
        screen = SetupScreen(self)
        screen.language_chosen.connect(self.set_language)
        screen.confirmed.connect(self._apply_runtime_settings)
        screen.confirmed.connect(lambda: self.centralWidget().setEnabled(True))
        self.centralWidget().setEnabled(False)   # клавіатура не потрапляє в програму під екраном
        screen.show()
        screen.raise_()
        screen.setFocus()
        self._setup_screen = screen
        return screen

    def set_language(self, lang: str) -> None:
        """Перемкнути активну мову інтерфейсу (uk / en)."""
        set_language(lang)   # далі _() видає цю мову
        self._settings.set("language", lang)
        self._settings.save()
        # Статус підключення роутера (якщо це текст, а не назва методу)
        conn_msgid = getattr(self, "_conn_msgid", None)
        if conn_msgid:
            self._set_conn_status(conn_msgid)
        # Бічна панель, підказки верхньої смуги
        for lbl, msgid in getattr(self, "_info_key_labels", []):
            lbl.setText(_(msgid))
        if hasattr(self, "_btn_toggle_topbar"):
            self._btn_toggle_topbar.setToolTip(_("Open navigation menu"))
        if hasattr(self, "_btn_settings_topbar"):
            self._btn_settings_topbar.setToolTip(_("Settings"))
        # Оновити заголовки вкладок
        if hasattr(self, "_tabs"):
            self._tabs.setTabText(0, _(" Dashboard"))
            self._tabs.setTabText(1, _(" Topology"))
            self._tabs.setTabText(2, _(" Devices"))
            self._tabs.setTabText(3, _(" Events"))
            self._tabs.setTabText(4, _(" Recommendations"))
            self._tabs.setTabText(5, _(" Settings"))

        # Оновити статусний рядок
        if hasattr(self, "_lbl_status"):
            self._lbl_status.setText(_(" Initializing"))
        if hasattr(self, "_btn_probe"):
            self._btn_probe.setText(_(" Probe Router"))

        # Оновити дочірні вкладки
        for name in ("_tab_dashboard", "_tab_topology", "_tab_devices", "_tab_events",
                    "_tab_recommendations", "_tab_settings"):
            tab = getattr(self, name, None)
            if tab is not None:
                tab.retranslate_ui()

    # ------------------------------------------------------------------
    # Dark theme
    # ------------------------------------------------------------------

    def _apply_dark_theme(self) -> None:
        """Темна тема Carbon Black (#252627) з акцентним стилем (#8A0F0F / #969696)."""
        self.setStyleSheet("""
            /* ── Основний фон ─────────────────────────────── */
            QMainWindow, QWidget {
                background-color: #252627;
                color: #CAC9C9;
                font-family: "Montserrat", "Segoe UI", sans-serif;
                font-size: 13px;
                font-weight: 600;
            }

            QLabel {
                background-color: transparent;
            }

            /* ── Сайдбар (Варіант 2) ──────────────────────── */
            QFrame#sidebarFrame {
                background-color: #252627;
                border-right: 1px solid #969696;
            }
            QLabel#sidebarTitle {
                color: #8A0F0F;
                font-family: "MuseoModerno", "Montserrat", sans-serif;
                font-size: 24px;
                font-weight: 800;
                letter-spacing: 2px;
                background: transparent;
                border: none;
            }

            /* ── Шапка (Варіант 1) ────────────────────────── */
            QFrame#headerCompact {
                background-color: #252627;
                border-bottom: 1px solid #969696;
            }
            QLabel#headerTitle {
                color: #8A0F0F;
                font-family: "MuseoModerno", "Montserrat", sans-serif;
                font-size: 28px;
                font-weight: 800;
                letter-spacing: 2px;
                background: transparent;
                border: none;
                padding-left: 4px;
            }

            /* ── Top Bar контенту (Варіант 2) ─────────────── */
            QFrame#contentTopBar {
                background-color: #252627;
                border-bottom: 1px solid #969696;
            }
            QLabel#activeTabTitle {
                color: #8A0F0F;
                font-family: "MuseoModerno", "Montserrat", sans-serif;
                font-size: 16px;
                font-weight: 800;
                letter-spacing: 1.5px;
                background: transparent;
                border: none;
            }

            /* ── Кнопка гамбургер (☰) ─────────────────────── */
            QPushButton#burgerBtn {
                background-color: transparent;
                color: #969696;
                border: none;
                font-size: 20px;
                font-weight: bold;
                padding: 0;
            }
            QPushButton#burgerBtn:hover {
                color: #CAC9C9;
                background-color: rgba(138, 15, 15, 51);
                border-radius: 4px;
            }

            /* ── Бейдж статусу API (.HTTP_API) ─────────────── */
            QLabel#badgeApi {
                color: #CAC9C9;
                font-family: "Montserrat", sans-serif;
                font-size: 11px;
                font-weight: 800;
                background-color: rgba(138, 15, 15, 31);
                border: 1px solid #8A0F0F;
                border-radius: 12px;
                padding: 4px 12px;
            }

            /* ── Кнопка налаштувань (⚙) ───────────────────── */
            QPushButton#btnSettings {
                background-color: transparent;
                color: #969696;
                border: 1px solid #969696;
                border-radius: 8px;
                font-size: 16px;
                padding: 0;
            }
            QPushButton#btnSettings:hover {
                background-color: #a62121;
                border-color: #a62121;
                color: #CAC9C9;
            }

            /* ── Загальні кнопки ──────────────────────────── */
            QPushButton {
                background-color: #252627;
                color: #CAC9C9;
                border: 1px solid #969696;
                border-radius: 6px;
                padding: 5px 14px;
                font-family: "Montserrat", sans-serif;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #a62121;
                border-color: #a62121;
                color: #CAC9C9;
            }
            QPushButton:pressed {
                background-color: #5c0a0a;
                color: #CAC9C9;
            }

            /* ── Вкладки QTabBar (Горизонтальний макет) ── */
            QTabWidget::pane {
                border: none;
                background-color: #252627;
            }
            QTabBar::tab {
                background-color: transparent;
                color: #737373;
                padding: 10px 24px;
                border: none;
                border-bottom: 3px solid transparent;
                font-family: "Montserrat", sans-serif;
                font-size: 13px;
                font-weight: 700;
                margin-right: 4px;
            }
            QTabBar::tab:selected {
                color: #CAC9C9;
                border-bottom: 3px solid #8A0F0F;
                background-color: rgba(138, 15, 15, 30);
                font-weight: 800;
            }
            QTabBar::tab:hover {
                color: #CAC9C9;
                background-color: rgba(138, 15, 15, 51);
                border-bottom: 3px solid rgba(138, 15, 15, 120);
            }

            /* ── Статусний рядок ──────────────────────────── */
            QStatusBar {
                background-color: #252627;
                border-top: 1px solid #969696;
                color: #737373;
                font-family: "Montserrat", sans-serif;
                font-weight: 600;
            }
        """)

    # ------------------------------------------------------------------
    # Signals & Slots
    # ------------------------------------------------------------------

    def _connect_signals(self) -> None:
        self._tab_dashboard.startup_graphs_ready.connect(self._on_startup_graphs_ready)
        self._iface_collector.data_ready.connect(self._tab_dashboard.on_iface_metrics)
        self._iface_collector.data_ready.connect(self._on_iface_metrics_sidebar)
        self._iface_collector.data_ready.connect(self._on_iface_metrics_alerts)
        self._iface_collector.error_occurred.connect(self._on_collector_error)
        self._iface_collector.initial_cycle_finished.connect(self._on_iface_cycle_finished)
        self._ping_collector.data_ready.connect(self._tab_dashboard.on_ping_metric)
        self._ping_collector.error_occurred.connect(self._on_collector_error)
        self._ping_collector.initial_cycle_finished.connect(self._on_ping_cycle_finished)

        # LAN scan → TopologyTab + NetworkGraph + Dashboard device count
        self._lan_scan_collector.devices_partial.connect(self._on_devices_partial)
        self._lan_scan_collector.devices_found.connect(self._on_devices_found)
        self._lan_scan_collector.error_occurred.connect(self._on_collector_error)
        self._lan_scan_collector.initial_cycle_finished.connect(self._on_lan_cycle_finished)

        # Traceroute → TopologyTab + NetworkGraph
        self._traceroute_collector.paths_ready.connect(self._on_paths_found)
        self._traceroute_collector.error_occurred.connect(self._on_collector_error)
        self._traceroute_collector.initial_cycle_finished.connect(self._on_traceroute_cycle_finished)

        # Ручне оновлення топології з екраном завантаження
        self._tab_topology.refresh_requested.connect(self._on_topology_refresh_requested)

    @Slot()
    def _on_iface_cycle_finished(self) -> None:
        self._mark_startup_stage("traffic")

    @Slot()
    def _on_ping_cycle_finished(self) -> None:
        self._mark_startup_stage("ping")

    @Slot()
    def _on_lan_cycle_finished(self) -> None:
        self._mark_startup_stage("lan")

    @Slot()
    def _on_traceroute_cycle_finished(self) -> None:
        self._mark_startup_stage("traceroute")

    @Slot()
    def _on_startup_graphs_ready(self) -> None:
        self._mark_startup_stage("graphs")

    @Slot()
    def _on_topology_refresh_requested(self) -> None:
        """Кнопка «Оновити» у топології: запустити LAN-скан і traceroute одразу (новий метод виявлення)."""
        self._topology_refresh_pending = {"lan", "wan"}
        self._lbl_status.setText(_("Scanning network…"))
        self._lan_scan_collector.trigger_now()
        self._traceroute_collector.trigger_now()
        # Страховка: якщо колектор не відповів, лоадер не висить вічно
        QTimer.singleShot(90_000, self._force_finish_topology_refresh)

    def _topology_step_done(self, step: str) -> None:
        pending = getattr(self, "_topology_refresh_pending", set())
        pending.discard(step)
        if not pending:
            self._tab_topology.hide_loading_overlay()

    def _force_finish_topology_refresh(self) -> None:
        if getattr(self, "_topology_refresh_pending", None):
            self._topology_refresh_pending = set()
            self._tab_topology.hide_loading_overlay()

    def _mark_startup_stage(self, stage: str) -> None:
        self._startup_stages[stage] = True
        if not self._startup_ready_emitted and all(self._startup_stages.values()):
            self._startup_ready_emitted = True
            self.startup_progress.emit(_("Loading complete"))
            self.startup_ready.emit()
            return
        self.startup_progress.emit(self.startup_status_text())

    def startup_status_text(self) -> str:
        """Describe the next outstanding startup task for the loading overlay."""
        for stage in self._STARTUP_ORDER:
            if not self._startup_stages[stage]:
                return _(self._STARTUP_LABELS[stage])
        return _("Loading complete")

    def _set_conn_status(self, msgid: str) -> None:
        """Показати перекладений статус підключення роутера (запам'ятовується для зміни мови)."""
        self._conn_msgid = msgid
        self._update_conn_labels(_(msgid))

    def _update_conn_labels(self, text: str) -> None:
        """Оновити статус підключення роутера в обох шапках."""
        if hasattr(self, "_lbl_conn_header"):
            self._lbl_conn_header.setText(text)
        if hasattr(self, "_lbl_conn_topbar"):
            self._lbl_conn_topbar.setText(text)

    @Slot()
    def _on_probe_router(self) -> None:
        """Запустити зонд роутера у фоновому потоці."""
        gw = self._gateway_ip
        if not gw:
            gw = self._detect_physical_gateway()
            if gw:
                self._gateway_ip = gw
            else:
                self._set_conn_status(N_("Gateway not found"))
                return

        self._set_conn_status(N_("Probing…"))

        # Ручний запуск - повний зонд (без збереженого методу): користувач хоче перевірити все заново
        self._probe_thread = _ProbeThread(gw, None, self)
        self._probe_thread.probe_finished.connect(self._on_probe_finished)
        self._probe_thread.start()

    def _auto_probe_router(self) -> None:
        """Автоматичне зондування роутера при запуску: спершу збережений метод (швидкий шлях)."""
        self._set_conn_status(N_("Probing…"))
        saved = self._settings.get("router_method", None)
        self._probe_thread = _ProbeThread(self._gateway_ip, saved, self)
        self._probe_thread.probe_finished.connect(self._on_probe_finished)
        self._probe_thread.start()

    @Slot(object)
    def _on_probe_finished(self, result) -> None:
        """Обробка результату зондування роутера (у головному потоці)."""
        self._mark_startup_stage("probe")
        # результат видно на сторінці налаштувань
        self._tab_settings.set_probe_result("none" if result is None else result.method)
        if result is None or result.method == "none":
            self._set_conn_status(N_("Method not found"))
            logger.warning("Router probe: no method found")
            return

        # Запам'ятати метод, що працює (наступний запуск спробує його першим)
        self._settings.set("router_method", result.method)
        self._settings.save()

        method = result.method.upper()
        self._conn_msgid = None   # далі показується назва методу, а не перекладений статус
        self._update_conn_labels(f".{method}")
        # Оновити метод у сайдбарі одразу
        if hasattr(self, "_info_method"):
            self._info_method.setText(method)

        # Створити та запустити колектор роутера (період - як у трафіку ПК)
        collector = result.make_collector(
            interval_s=float(self._settings.get("interval_traffic_s", 1.0)))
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
        self._router_collector.data_ready.connect(self._on_router_metric_alerts)
        self._router_collector.error_occurred.connect(self._on_collector_error)
        self._router_collector.start_collecting()
        self._lbl_status.setText(_("Router collector active"))

    @Slot(str)
    def _on_collector_error(self, msg: str) -> None:
        logger.warning("Collector error: %s", msg)
        self._lbl_status.setText(msg)

    @Slot(object)
    def _on_iface_metrics_sidebar(self, metrics) -> None:
        """РћРЅРѕРІРёС‚Рё РЅР°Р·РІСѓ Р°РєС‚РёРІРЅРѕРіРѕ С–РЅС‚РµСЂС„РµР№СЃСѓ РІ СЃР°Р№РґР±Р°СЂС–."""
        if not hasattr(self, "_info_iface"):
            return
        try:
            iface_name = getattr(metrics, "interface", None) or getattr(metrics, "name", None)
            if not iface_name and isinstance(metrics, dict):
                iface_name = metrics.get("interface") or metrics.get("name")
            if iface_name:
                short = iface_name[:12] + "..." if len(str(iface_name)) > 12 else str(iface_name)
                self._info_iface.setText(short)
        except Exception:
            pass

    def _on_iface_metrics_alerts(self, metrics) -> None:
        """
        Навантаження ПК (найзайнятіший адаптер) -> канал «шлюз → цей ПК» у графі, топологія
        і движок сповіщень: 70 % - попередження, 90 % - критично (F-2.3, F-2.4, F-4.1, F-4.2).
        """
        if metrics and not bus().capture_active:
            self._emit_flow_estimate(metrics)
        if not metrics:
            return
        iface, metric = max(metrics.items(), key=lambda kv: (kv[1].rx_bps or 0) + (kv[1].tx_bps or 0))
        speed = self._iface_collector.get_link_speed(iface)
        if speed:
            self._tab_dashboard.set_link_capacity("local", speed)   # ємність для графіка утилізації
        if self._graph.gateway_id is None:
            return
        self_id = self._self_node_id()
        if self_id is None:
            return
        link_id = f"lan:{self._graph.gateway_id}->{self_id}"
        if speed:
            self._graph.set_link_capacity(link_id, speed)
        self._graph.set_link_load(link_id, metric.rx_bps or 0, metric.tx_bps or 0, self._warn_pct, self._crit_pct)
        link = self._graph.get_link(link_id)
        if link is not None:
            self._event_engine.check_link(link)

    def _emit_flow_estimate(self, metrics) -> None:
        """
        Оцінка потоку за лічильниками інтерфейсів (не окремі пакети): до 6 порожніх кіл на секунду
        в кожен бік. Коли працює справжнє захоплення, оцінка не потрібна.
        """
        total_rx = sum(m.rx_bps or 0 for m in metrics.values())
        total_tx = sum(m.tx_bps or 0 for m in metrics.values())
        for bps, src, dst in ((total_tx, SELF, INTERNET), (total_rx, INTERNET, SELF)):
            n = min(6, int(bps / 200_000) + (1 if bps > 30_000 else 0))
            for _i in range(n):
                emit_packet(src, dst, "flow", 1500, real=False)

    def _sync_packet_capture(self) -> None:
        """Увімкнути/вимкнути справжнє захоплення пакетів (етап 2) згідно з налаштуванням."""
        want = bool(self._settings.get("packet_capture_enabled", False))
        running = self._capture is not None and self._capture.isRunning()
        if want and not running:
            ok, message = capture_available()
            if not ok:
                self._lbl_status.setText(message)
                return
            self._capture = PacketCaptureCollector()
            self._capture.status_changed.connect(self._on_capture_status)
            self._capture.start_capture()
        elif not want and running:
            self._capture.stop_capture()
            self._capture = None
            self._lbl_status.setText(_("Packet capture disabled"))

    @Slot(str)
    def _on_capture_status(self, text: str) -> None:
        logger.info("Capture: %s", text)
        self._lbl_status.setText(text)

    def _on_router_metric_alerts(self, metric) -> None:
        """Навантаження WAN з роутера -> канал «до інтернету» і сповіщення про перевантаження."""
        link_id = self._graph.wan_link_id()
        if link_id is None:
            return
        self._apply_wan_capacity()
        self._graph.set_link_load(link_id, metric.rx_bps or 0, metric.tx_bps or 0, self._warn_pct, self._crit_pct)
        link = self._graph.get_link(link_id)
        if link is not None:
            self._event_engine.check_link(link)

    def _on_speedtest_result(self, result: dict) -> None:
        """Результат speedtest -> ємність WAN (якщо вона не задана вручну) і подія у журналі."""
        from netops.core.models import EventType

        bps = float(result.get("bps", 0) or 0)
        if bps <= 0:
            return
        self._last_speedtest_bps = bps
        self._apply_wan_capacity()
        self._on_event(Event(
            level=EventLevel.INFO,
            event_type=EventType.SPEED_RESULT,
            obj_id="wan",
            description=encode_msg("ev_speed", mbps=f"{bps / 1e6:.1f}"),
        ))

    def _apply_wan_capacity(self) -> None:
        """Ємність WAN: вказана вручну має пріоритет над виміром speedtest."""
        manual = float(self._settings.get("wan_capacity_mbps", 0) or 0)
        if manual > 0:
            capacity = manual * 1e6
        else:
            capacity = float(self._last_speedtest_bps or 0)
        if capacity > 0:
            self._tab_dashboard.set_link_capacity("router", capacity)   # ємність для графіка утилізації WAN
        link_id = self._graph.wan_link_id()
        if link_id is not None and capacity > 0:
            self._graph.set_link_capacity(link_id, capacity)

    def _self_node_id(self) -> Optional[str]:
        for node in self._graph.get_all_nodes():
            if (node.extra or {}).get("is_self"):
                return node.id
        return None

    def _apply_runtime_settings(self) -> None:
        """Застосувати пороги сповіщень і ємність WAN одразу після закриття налаштувань (F-4.8)."""
        self._warn_pct = float(self._settings.get("warn_pct", 70.0))
        self._crit_pct = float(self._settings.get("crit_pct", 90.0))
        self._event_engine.update_thresholds(
            warn_pct=self._warn_pct,
            crit_pct=self._crit_pct,
            debounce_n=int(self._settings.get("debounce_n", 3)),
        )
        self._apply_wan_capacity()
        self._sync_packet_capture()
        from netops.gui.topology import initial_percent
        self._tab_topology.set_packet_percent(initial_percent(self._settings))
        self._tab_topology.set_auto(bool(self._settings.get("packet_auto_fps", False)))

    def _setup_tray(self) -> None:
        """Системні повідомлення Windows (F-4.7) через піктограму в треї."""
        self._tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self)
        tray.setIcon(self.windowIcon())
        tray.setToolTip("Dead Zone")
        tray.show()
        self._tray = tray

    def _notify_tray(self, event: Event) -> None:
        tray = getattr(self, "_tray", None)
        if tray is None:
            return
        # Нові/повернені пристрої - за замовчуванням INFO і без спливаючого вікна (як і раніше).
        # Налаштування «лише про незнайомі» вмикає його додатково, але тільки для недовірених пристроїв:
        # подія однаково пишеться в журнал, спливає лише сповіщення.
        extra_notify = (
            event.event_type in (EventType.NODE_DISCOVERED, EventType.NODE_ONLINE)
            and bool(self._settings.get("notify_only_unknown_devices", False))
            and not self._graph.is_trusted(event.obj_id)
        )
        if event.level not in (EventLevel.WARNING, EventLevel.CRITICAL) and not extra_notify:
            return
        if event.level == EventLevel.CRITICAL:
            icon = QSystemTrayIcon.MessageIcon.Critical
        elif event.level == EventLevel.WARNING:
            icon = QSystemTrayIcon.MessageIcon.Warning
        else:
            icon = QSystemTrayIcon.MessageIcon.Information
        tray.showMessage("Dead Zone", render_msg(event.description), icon, 6000)

    def _on_event(self, event: Event) -> None:
        """Callback з EventEngine -> зберегти в БД, оновити вкладку подій і системне повідомлення."""
        self._db.insert_event(event)
        self._tab_events.add_event(event)
        if event.level in (EventLevel.WARNING, EventLevel.CRITICAL):
            self._lbl_status.setText(render_msg(event.description))
        # Рішення, чи спливати, - у _notify_tray (у т.ч. INFO-події про незнайомі пристрої)
        self._notify_tray(event)

    @Slot(object)
    def _on_devices_found(self, nodes: list) -> None:
        """
        LAN-пристрої виявлено -> оновити граф, топологію, дашборд.
        Генерує події NODE_DISCOVERED для нових та NODE_OFFLINE для зниклих.
        """
        from netops.core.models import Event, EventLevel, EventType

        previously_offline = {
            node.id for node in self._graph.get_all_nodes()
            if node.state.value == "offline"
        }
        # Побудувати топологію через NetworkGraph (виявить нових та офлайн)
        new_ids, offline_ids = self._graph.build_topology_from_lan(
            nodes, gateway_ip=self._gateway_ip
        )

        # Зберегти у БД об'єднані вузли графа (давніша модель тощо), але без перевизначень користувача:
        # ті живуть лише в device_overrides
        for node in nodes:
            self._db.upsert_node(self._graph.get_node_for_storage(node.id) or node)

        # Report recovery transitions separately from first discovery.
        current_ids = {node.id for node in nodes}
        for node_id in previously_offline & current_ids:
            node = self._graph.get_node(node_id)
            if node:
                self._on_event(Event(
                    level=EventLevel.INFO,
                    event_type=EventType.NODE_ONLINE,
                    obj_id=node_id,
                    description=encode_msg("ev_device_back", name=node.display_name()),
                ))

        # Генерувати події для нових пристроїв
        for node_id in new_ids:
            node = self._graph.get_node(node_id)
            if node:
                name = node.display_name()
                match_id = self._graph.possible_match(node_id)
                match_node = self._graph.get_node(match_id) if match_id else None
                if match_node is not None:
                    description = encode_msg("ev_device_new_hint", name=name, vendor=node.vendor or VENDOR_UNKNOWN,
                                             match=match_node.display_name())
                else:
                    description = encode_msg("ev_device_new", name=name, vendor=node.vendor or VENDOR_UNKNOWN)
                evt = Event(
                    level=EventLevel.INFO,
                    event_type=EventType.NODE_DISCOVERED,
                    obj_id=node_id,
                    description=description,
                )
                self._on_event(evt)

        # Генерувати події для зниклих пристроїв
        for node_id in offline_ids:
            node = self._graph.get_node(node_id)
            if node:
                # Persist the state transition as well as the event so the
                # database does not keep showing this node as online.
                self._db.upsert_node(self._graph.get_node_for_storage(node_id) or node)
                name = node.display_name()
                evt = Event(
                    level=EventLevel.WARNING,
                    event_type=EventType.NODE_OFFLINE,
                    obj_id=node_id,
                    description=encode_msg("ev_device_lost", name=name),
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
            _("Found {n} devices on the LAN").format(n=len(nodes))
            + (_(" (+{n} new)").format(n=len(new_ids)) if new_ids else "")
            + (_(" ({n} offline)").format(n=len(offline_ids)) if offline_ids else "")
        )
        self._topology_step_done("lan")

    @Slot(object)
    def _on_router_clients(self, data: dict) -> None:
        """Клієнти з роутера (SNMP) -> підтверджені зв'язки у графі, БД і топології."""
        clients = data.get("clients", [])
        self._graph.apply_router_clients(clients, source=data.get("source", "snmp"))
        for c in clients:
            node = self._graph.get_node_for_storage(str(c.get("mac", "")).upper())
            if node is not None:
                self._db.upsert_node(node)
        self._tab_topology.on_devices_found(self._graph.get_all_nodes())
        self._lbl_status.setText(_("Router (SNMP): {n} clients with ports").format(n=len(clients)))

    @Slot(object)
    def _on_devices_partial(self, nodes: list) -> None:
        """Швидкий результат ARP (MAC + виробник) -> граф і топологія без лічильника пропусків."""
        self._graph.build_topology_from_lan(nodes, gateway_ip=self._gateway_ip, count_misses=False)
        self._tab_topology.on_devices_found(self._graph.get_all_nodes())

    @Slot(object)
    def _on_paths_found(self, paths: dict) -> None:
        """Traceroute до кількох цілей -> дерево WAN у графі, БД і топологія."""
        self._graph.build_topology_from_paths(paths, gateway_ip=self._gateway_ip)
        self._apply_wan_capacity()

        # Зберегти реальні хопи у БД (id у графі: "hop:<ip>")
        hops = [hop for path in paths.values() for hop in path]
        for hop in hops:
            node = self._graph.get_node(f"hop:{hop.ip}") if hop.ip else None
            if node is not None:  # тільки вузли графа, без дублів за IP
                self._db.upsert_node(node)

        self._tab_topology.on_hops_found(hops)
        self._lbl_status.setText(_("Traceroute: {paths} targets, {hops} nodes").format(paths=len(paths), hops=len(hops)))
        self._topology_step_done("wan")

    # ------------------------------------------------------------------
    # Status update
    # ------------------------------------------------------------------

    @Slot()
    def _update_status(self) -> None:
        self._lbl_time.setText(
            time.strftime("  %H:%M:%S  ", time.localtime())
        )
        # Оновити аптайм у сайдбарі
        if hasattr(self, "_info_uptime") and hasattr(self, "_sidebar_uptime_start"):
            elapsed = int(time.time() - self._sidebar_uptime_start)
            h, rem = divmod(elapsed, 3600)
            m, s = divmod(rem, 60)
            self._info_uptime.setText(f"{h:02d}:{m:02d}:{s:02d}")
        # Оновити метод роутера
        if hasattr(self, "_info_method"):
            method = self._settings.get("router_method", "—") or "—"
            self._info_method.setText(method.upper() if method != "—" else "—")
        # Оновити кількість пристроїв
        if hasattr(self, "_info_devices"):
            count = len(self._graph.get_all_nodes())
            self._info_devices.setText(str(count))

    # ------------------------------------------------------------------
    # Collectors
    # ------------------------------------------------------------------

    def _start_collectors(self) -> None:
        self._iface_collector.start_collecting()
        self._ping_collector.start_collecting()
        self._lan_scan_collector.start_collecting()
        self._traceroute_collector.start_collecting()
        if self._router_clients_collector is not None:
            self._router_clients_collector.start_collecting()
        if self._speedtest_collector is not None:
            self._speedtest_collector.start_collecting()
        self._lbl_status.setText(_("Collectors running"))

    def _stop_collectors(self) -> None:
        self._iface_collector.stop_collecting()
        self._ping_collector.stop_collecting()
        self._lan_scan_collector.stop_collecting()
        self._traceroute_collector.stop_collecting()
        if self._router_clients_collector is not None:
            self._router_clients_collector.stop_collecting()
        if self._speedtest_collector is not None:
            self._speedtest_collector.stop_collecting()
        if self._capture is not None:
            self._capture.stop_capture()
        if self._router_collector is not None:
            self._router_collector.stop_collecting()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:
        self._status_timer.stop()
        self._tab_dashboard.close_chart_windows()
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
        """IP фізичного шлюзу (спільна реалізація в core.netutil)."""
        return detect_physical_gateway() or ""
