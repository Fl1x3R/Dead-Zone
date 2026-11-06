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
from typing import Optional

from PySide6.QtCore import QTimer, Qt, Slot, QThread, Signal, QEvent, QPoint, QRect, QSize
from PySide6.QtGui import QFont, QIcon, QPalette, QColor, QPixmap
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QStatusBar,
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
from netops.gui.settings_dialog import SettingsDialog
from netops.gui.i18n import tr
from netops.gui.theme import Fonts, Glyphs, Icons, LOGO_PATH, APP_ICON_PATH, themed_icon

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

        # Верхня шапка для Варіанту 1
        self._header_frame = self._build_header()
        content_layout.addWidget(self._header_frame)

        # Верхній Top bar для контенту Варіанту 2
        self._content_topbar = self._build_content_topbar()
        content_layout.addWidget(self._content_topbar)

        # Вкладки
        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(True)
        self._tabs.setMovable(False)

        self._tab_dashboard       = DashboardTab(self._db, self._graph)
        self._tab_topology        = TopologyTab(self._graph)
        self._tab_events          = EventsTab(self._db)
        self._tab_recommendations = RecommendationsTab(self._graph)

        self._tabs.addTab(self._tab_dashboard,       tr("tab_dashboard", self._current_lang))
        self._tabs.addTab(self._tab_topology,        tr("tab_topology", self._current_lang))
        self._tabs.addTab(self._tab_events,          tr("tab_events", self._current_lang))
        self._tabs.addTab(self._tab_recommendations, tr("tab_recommendations", self._current_lang))
        self._tabs.currentChanged.connect(self._on_tab_changed)

        content_layout.addWidget(self._tabs, stretch=1)
        root_layout.addWidget(self._content_container, stretch=1)

        # Статусний рядок
        self._status_bar = QStatusBar()
        self.setStatusBar(self._status_bar)
        self._lbl_status = QLabel(tr("status_init", self._current_lang))
        self._lbl_time   = QLabel()
        self._status_bar.addWidget(self._lbl_status, 1)
        self._status_bar.addPermanentWidget(self._lbl_time)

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

        # Початковий режим макету ('auto' за умовчанням)
        initial_mode = self._settings.get("layout_mode", "auto")
        self._set_layout_mode(initial_mode)

        # Сумісність з тестами
        self._lbl_title = self._lbl_title_sidebar
        self._btn_lang_ua = QPushButton("UA")
        self._btn_lang_en = QPushButton("EN")
        self._btn_lang_ua.clicked.connect(lambda: self.set_language("uk"))
        self._btn_lang_en.clicked.connect(lambda: self.set_language("en"))
        self._btn_probe = QPushButton(tr("btn_probe", self._current_lang))
        self._btn_probe.clicked.connect(self._on_probe_router)

        # Застосувати локалізацію
        self.set_language(self._current_lang)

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
            ("EVENTS", 2),
            ("RECOMMENDATIONS", 3),
        ]
        for name, idx in tab_names:
            btn = QPushButton(name)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setObjectName("sidebarNavBtn")
            btn.clicked.connect(lambda _, i=idx: self._on_sidebar_btn_clicked(i))
            layout.addWidget(btn)
            self._sidebar_buttons.append(btn)

        layout.addStretch()

        # ── Інформаційна панель (нижня частина сайдбару) ──────────────
        info_frame = QFrame()
        info_frame.setObjectName("sidebarInfoFrame")
        info_frame.setStyleSheet(
            "QFrame#sidebarInfoFrame {"
            "  background-color: rgba(0, 191, 255, 0.05);"
            "  border: 1px solid rgba(0, 191, 255, 0.2);"
            "  border-radius: 8px;"
            "}"
        )
        info_layout = QVBoxLayout(info_frame)
        info_layout.setContentsMargins(10, 8, 10, 8)
        info_layout.setSpacing(4)

        def _info_row(icon: str, label: str, value_lbl_name: str) -> QLabel:
            row = QHBoxLayout()
            row.setSpacing(6)
            lbl_icon = QLabel(icon)
            lbl_icon.setFixedWidth(16)
            lbl_icon.setStyleSheet("color: #00bfff; background: transparent; border: none; font-size: 11px;")
            row.addWidget(lbl_icon)
            lbl_key = QLabel(label)
            lbl_key.setStyleSheet("color: #7aa3c8; background: transparent; border: none; font-size: 10px;")
            row.addWidget(lbl_key)
            row.addStretch()
            lbl_val = QLabel("—")
            lbl_val.setObjectName(value_lbl_name)
            lbl_val.setStyleSheet("color: #cac9c9; background: transparent; border: none; font-size: 10px; font-weight: 700;")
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
            "color: #00bfff; font-size: 10px; font-weight: 800; "
            "letter-spacing: 1px; background: transparent; border: none;"
        )
        info_layout.addWidget(lbl_info_title)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: rgba(0,191,255,0.2); background: rgba(0,191,255,0.2); border: none; max-height: 1px;")
        info_layout.addWidget(sep)

        self._info_gateway   = _info_row("⌖", "Шлюз:", "infoGateway")
        self._info_method    = _info_row("⚡", "Метод:", "infoMethod")
        self._info_iface     = _info_row("⬡", "Інтерфейс:", "infoIface")
        self._info_uptime    = _info_row("⏱", "Аптайм:", "infoUptime")
        self._info_devices   = _info_row("⬢", "Пристроїв:", "infoDevices")

        # Заповнити початкові значення
        self._info_gateway.setText(self._gateway_ip or "—")
        self._info_method.setText(self._settings.get("router_method", "—"))
        self._info_devices.setText("0")
        self._sidebar_uptime_start = time.time()

        layout.addWidget(info_frame)
        return sidebar

    def _build_header(self) -> QWidget:
        """Верхня панель для Варіанту 1 (Горизонтальний / Класичний макет)."""
        frame = QFrame()
        frame.setFixedHeight(50)
        frame.setObjectName("headerCompact")

        layout = QHBoxLayout(frame)
        layout.setContentsMargins(12, 0, 16, 0)
        layout.setSpacing(10)

        # Кнопка з трьома смужками (гамбургер ☰) для повернення до сучасного меню
        self._btn_toggle_layout = QPushButton()
        self._btn_toggle_layout.setIcon(themed_icon(Icons.MENU))
        self._btn_toggle_layout.setIconSize(QSize(20, 20))
        self._btn_toggle_layout.setFixedSize(34, 34)
        self._btn_toggle_layout.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_toggle_layout.setObjectName("burgerBtn")
        self._btn_toggle_layout.setToolTip("Перемкнути на виїзне меню (Auto)")
        self._btn_toggle_layout.clicked.connect(self._toggle_layout_mode)
        layout.addWidget(self._btn_toggle_layout)

        # Логотип 32x32 без темного фону
        pix = self._get_logo_pixmap(32)
        if pix:
            lbl_logo = QLabel()
            lbl_logo.setStyleSheet("background: transparent; border: none;")
            lbl_logo.setPixmap(pix)
            layout.addWidget(lbl_logo)

        # Назва програми
        self._lbl_title_header = QLabel("DEAD ZONE")
        self._lbl_title_header.setFont(QFont(Fonts.DISPLAY, 24, QFont.Weight.ExtraBold))
        self._lbl_title_header.setObjectName("headerTitle")
        layout.addWidget(self._lbl_title_header)

        layout.addStretch()

        # Статус підключення роутера (.HTTP_API)
        self._lbl_conn_header = QLabel(".HTTP_API")
        self._lbl_conn_header.setObjectName("badgeApi")
        layout.addWidget(self._lbl_conn_header)

        # Кнопка налаштувань ⚙
        self._btn_settings_header = QPushButton()
        self._btn_settings_header.setIcon(themed_icon(Icons.SETTINGS))
        self._btn_settings_header.setIconSize(QSize(20, 20))
        self._btn_settings_header.setFixedSize(34, 34)
        self._btn_settings_header.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_settings_header.setObjectName("btnSettings")
        self._btn_settings_header.setToolTip("Налаштування")
        self._btn_settings_header.clicked.connect(self._open_settings)
        layout.addWidget(self._btn_settings_header)

        return frame

    def _build_content_topbar(self) -> QWidget:
        """Верхня смуга контентної зони (коли сайдбар закритий або в режимі auto)."""
        frame = QFrame()
        frame.setFixedHeight(46)
        frame.setObjectName("contentTopBar")

        layout = QHBoxLayout(frame)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(10)

        # Кнопка гамбургер для відкриття сайдбару (показується коли сайдбар закритий)
        self._btn_toggle_topbar = QPushButton()
        self._btn_toggle_topbar.setIcon(themed_icon(Icons.MENU))
        self._btn_toggle_topbar.setIconSize(QSize(18, 18))
        self._btn_toggle_topbar.setFixedSize(30, 30)
        self._btn_toggle_topbar.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_toggle_topbar.setObjectName("burgerBtn")
        self._btn_toggle_topbar.setToolTip("Відкрити меню навігації")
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
        self._btn_settings_topbar.setToolTip("Налаштування")
        self._btn_settings_topbar.clicked.connect(self._open_settings)
        layout.addWidget(self._btn_settings_topbar)

        return frame

    def _set_layout_mode(self, mode: str) -> None:
        """Встановити режим макету: 'auto' (за умовчанням), 'sidebar' або 'compact'."""
        self._current_layout_mode = mode
        self._settings.set("layout_mode", mode)
        self._settings.save()

        if mode == "sidebar":
            # Завжди відкритий сайдбар
            self._header_frame.hide()
            self._sidebar_frame.show()
            self._content_topbar.show()
            self._btn_toggle_topbar.hide()
            self._tabs.tabBar().hide()
            self._update_sidebar_nav_style(self._tabs.currentIndex())
        elif mode == "compact":
            # Старий горизонтальний інтерфейс
            self._sidebar_frame.hide()
            self._content_topbar.hide()
            self._header_frame.show()
            self._tabs.tabBar().show()
        else:
            # Автоматичний (виїзний) режим за умовчанням:
            # Сайдбар закритий, вкладки приховані, доступні по кнопці ☰
            self._header_frame.hide()
            self._sidebar_frame.hide()
            self._content_topbar.show()
            self._btn_toggle_topbar.show()
            self._tabs.tabBar().hide()
            self._update_sidebar_nav_style(self._tabs.currentIndex())

    def _open_sidebar(self) -> None:
        """Відкрити сайдбар та приховати кнопку ☰."""
        self._sidebar_frame.show()
        self._btn_toggle_topbar.hide()

    def _close_sidebar(self) -> None:
        """Закрити сайдбар та повернути кнопку ☰ у режимі auto."""
        if getattr(self, "_current_layout_mode", "auto") == "auto":
            self._sidebar_frame.hide()
            self._btn_toggle_topbar.show()

    def _toggle_sidebar(self) -> None:
        """Перемкнути стан сайдбару за кнопкою гамбургера ☰."""
        if getattr(self, "_current_layout_mode", "auto") == "auto":
            if self._sidebar_frame.isVisible():
                self._close_sidebar()
            else:
                self._open_sidebar()
        elif getattr(self, "_current_layout_mode", "auto") == "compact":
            self._set_layout_mode("auto")
            self._open_sidebar()

    def _toggle_layout_mode(self) -> None:
        """Перемкнути з компактного на автоматичний режим."""
        self._set_layout_mode("auto")
        self._open_sidebar()

    def _on_sidebar_btn_clicked(self, idx: int) -> None:
        """Обробка вибору вкладки у сайдбарі."""
        self._tabs.setCurrentIndex(idx)

    def eventFilter(self, watched, event) -> bool:
        """Закриття сайдбару при кліку за його межами (в режимі auto).
        Виключає весь топбар (де знаходиться кнопка ☰) щоб уникнути
        race-condition між відкриттям та негайним закриттям сайдбару.
        """
        if event.type() == QEvent.Type.MouseButtonPress:
            if (
                getattr(self, "_current_layout_mode", "auto") == "auto"
                and hasattr(self, "_sidebar_frame")
                and self._sidebar_frame.isVisible()
            ):
                click_pos = event.globalPosition().toPoint()
                sidebar_top_left = self._sidebar_frame.mapToGlobal(QPoint(0, 0))
                sidebar_rect = QRect(sidebar_top_left, self._sidebar_frame.size())
                # Виключити топбар (кнопка ☰ там)
                topbar_rect = QRect()
                if hasattr(self, "_content_topbar") and self._content_topbar.isVisible():
                    tl = self._content_topbar.mapToGlobal(QPoint(0, 0))
                    topbar_rect = QRect(tl, self._content_topbar.size())
                if not sidebar_rect.contains(click_pos) and not topbar_rect.contains(click_pos):
                    self._close_sidebar()
        return super().eventFilter(watched, event)

    def _on_tab_changed(self, idx: int) -> None:
        """Оновити активний стан кнопок сайдбару та заголовок."""
        titles = ["DASHBOARD", "TOPOLOGY", "EVENTS", "RECOMMENDATIONS"]
        if 0 <= idx < len(titles):
            self._lbl_active_title.setText(titles[idx])
        self._update_sidebar_nav_style(idx)

    def _update_sidebar_nav_style(self, active_idx: int) -> None:
        """Підсвітити активну кнопку сайдбару (зміщені ліворуч)."""
        if not hasattr(self, "_sidebar_buttons"):
            return
        active_style = (
            "background-color: rgba(0, 191, 255, 0.12); color: #00bfff; "
            "font-family: 'Montserrat', sans-serif; font-weight: 800; font-size: 13px; "
            "border: none; border-left: 3px solid #00bfff; border-radius: 4px; "
            "padding: 10px 8px; text-align: left;"
        )
        inactive_style = (
            "background-color: transparent; color: #7aa3c8; "
            "font-family: 'Montserrat', sans-serif; font-weight: 700; font-size: 13px; "
            "border: none; border-left: 3px solid transparent; border-radius: 4px; "
            "padding: 10px 8px; text-align: left;"
        )
        for i, btn in enumerate(self._sidebar_buttons):
            btn.setStyleSheet(active_style if i == active_idx else inactive_style)

    def _open_settings(self) -> None:
        """Відкрити модальне вікно налаштувань."""
        dlg = SettingsDialog(self._current_lang, self._gateway_ip, self)
        dlg.language_changed.connect(self.set_language)
        dlg.layout_mode_changed.connect(self._set_layout_mode)
        dlg.probe_requested.connect(self._on_probe_router)
        dlg.exec()

    def set_language(self, lang: str) -> None:
        """Перемкнути активну мову інтерфейсу (uk / en)."""
        self._current_lang = lang
        self._settings.set("language", lang)
        self._settings.save()

        # Оновити заголовки вкладок
        if hasattr(self, "_tabs"):
            self._tabs.setTabText(0, tr("tab_dashboard", lang))
            self._tabs.setTabText(1, tr("tab_topology", lang))
            self._tabs.setTabText(2, tr("tab_events", lang))
            self._tabs.setTabText(3, tr("tab_recommendations", lang))

        # Оновити статусний рядок
        if hasattr(self, "_lbl_status"):
            self._lbl_status.setText(tr("status_init", lang))

        # Оновити дочірні вкладки
        if hasattr(self, "_tab_dashboard") and hasattr(self._tab_dashboard, "retranslate_ui"):
            self._tab_dashboard.retranslate_ui(lang)
        if hasattr(self, "_tab_topology") and hasattr(self._tab_topology, "retranslate_ui"):
            self._tab_topology.retranslate_ui(lang)
        if hasattr(self, "_tab_events") and hasattr(self._tab_events, "retranslate_ui"):
            self._tab_events.retranslate_ui(lang)
        if hasattr(self, "_tab_recommendations") and hasattr(self._tab_recommendations, "retranslate_ui"):
            self._tab_recommendations.retranslate_ui(lang)

    # ------------------------------------------------------------------
    # Dark theme
    # ------------------------------------------------------------------

    def _apply_dark_theme(self) -> None:
        """Темна тема Carbon Black (#252627) з акцентним неоновим стилем."""
        self.setStyleSheet("""
            /* ── Основний фон ─────────────────────────────── */
            QMainWindow, QWidget {
                background-color: #252627;
                color: #CAC9C9;
                font-family: "Montserrat", "Segoe UI", sans-serif;
                font-size: 13px;
                font-weight: 600;
            }

            /* ── Сайдбар (Варіант 2) ──────────────────────── */
            QFrame#sidebarFrame {
                background-color: #1a1e24;
                border-right: 1px solid #30363d;
            }
            QLabel#sidebarTitle {
                color: #00bfff;
                font-family: "MuseoModerno", "Montserrat", sans-serif;
                font-size: 24px;
                font-weight: 800;
                letter-spacing: 2px;
                background: transparent;
                border: none;
            }

            /* ── Шапка (Варіант 1) ────────────────────────── */
            QFrame#headerCompact {
                background-color: #1a1e24;
                border-bottom: 1px solid #30363d;
            }
            QLabel#headerTitle {
                color: #00bfff;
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
                background-color: #1e2229;
                border-bottom: 1px solid #30363d;
            }
            QLabel#activeTabTitle {
                color: #00bfff;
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
                color: #00bfff;
                border: none;
                font-size: 20px;
                font-weight: bold;
                padding: 0;
            }
            QPushButton#burgerBtn:hover {
                color: #ffffff;
                background-color: rgba(0, 191, 255, 0.15);
                border-radius: 4px;
            }

            /* ── Бейдж статусу API (.HTTP_API) ─────────────── */
            QLabel#badgeApi {
                color: #00bfff;
                font-family: "Montserrat", sans-serif;
                font-size: 11px;
                font-weight: 800;
                background-color: rgba(0, 191, 255, 0.1);
                border: 1px solid #00bfff;
                border-radius: 12px;
                padding: 4px 12px;
            }

            /* ── Кнопка налаштувань (⚙) ───────────────────── */
            QPushButton#btnSettings {
                background-color: transparent;
                color: #7aa3c8;
                border: 1px solid #30363d;
                border-radius: 8px;
                font-size: 16px;
                padding: 0;
            }
            QPushButton#btnSettings:hover {
                background-color: rgba(0, 191, 255, 0.15);
                border-color: #00bfff;
                color: #00bfff;
            }

            /* ── Загальні кнопки ──────────────────────────── */
            QPushButton {
                background-color: #1a1e24;
                color: #CAC9C9;
                border: 1px solid #30363d;
                border-radius: 6px;
                padding: 5px 14px;
                font-family: "Montserrat", sans-serif;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #2a3340;
                border-color: #00bfff;
                color: #ffffff;
            }
            QPushButton:pressed {
                background-color: #00bfff;
                color: #0a0d14;
            }

            /* ── Вкладки QTabBar ──────────────────────────── */
            QTabWidget::pane {
                border: none;
                background-color: #252627;
            }
            QTabBar::tab {
                background-color: #1a1e24;
                color: #7aa3c8;
                padding: 8px 20px;
                border: none;
                border-bottom: 2px solid transparent;
                font-family: "Montserrat", sans-serif;
                font-size: 12px;
                font-weight: 700;
                margin-right: 2px;
            }
            QTabBar::tab:selected {
                color: #00bfff;
                border-bottom: 2px solid #00bfff;
                background-color: #252627;
                font-weight: 800;
            }
            QTabBar::tab:hover {
                color: #ffffff;
                background-color: #2a3340;
            }

            /* ── Статусний рядок ──────────────────────────── */
            QStatusBar {
                background-color: #1a1e24;
                border-top: 1px solid #30363d;
                color: #7aa3c8;
                font-family: "Montserrat", sans-serif;
                font-weight: 600;
            }
        """)

    # ------------------------------------------------------------------
    # Signals & Slots
    # ------------------------------------------------------------------

    def _connect_signals(self) -> None:
        self._iface_collector.data_ready.connect(self._tab_dashboard.on_iface_metrics)
        self._iface_collector.data_ready.connect(self._on_iface_metrics_sidebar)
        self._iface_collector.error_occurred.connect(self._on_collector_error)
        self._ping_collector.data_ready.connect(self._tab_dashboard.on_ping_metric)
        self._ping_collector.error_occurred.connect(self._on_collector_error)

        # LAN scan → TopologyTab + NetworkGraph + Dashboard device count
        self._lan_scan_collector.devices_found.connect(self._on_devices_found)
        self._lan_scan_collector.error_occurred.connect(self._on_collector_error)

        # Traceroute → TopologyTab + NetworkGraph
        self._traceroute_collector.hops_ready.connect(self._on_hops_found)
        self._traceroute_collector.error_occurred.connect(self._on_collector_error)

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
                self._update_conn_labels(f"{Glyphs.WARNING} {tr('gateway_not_found', self._current_lang)}")
                return

        self._update_conn_labels(tr("status_probing", self._current_lang))

        self._probe_thread = _ProbeThread(gw, self)
        self._probe_thread.probe_finished.connect(self._on_probe_finished)
        self._probe_thread.start()

    def _auto_probe_router(self) -> None:
        """Автоматичне зондування роутера при запуску."""
        self._update_conn_labels(tr("status_probing", self._current_lang))
        self._probe_thread = _ProbeThread(self._gateway_ip, self)
        self._probe_thread.probe_finished.connect(self._on_probe_finished)
        self._probe_thread.start()

    @Slot(object)
    def _on_probe_finished(self, result) -> None:
        """Обробка результату зондування роутера."""
        if result is None or result.method == "none":
            self._update_conn_labels(tr("status_no_method", self._current_lang))
            logger.warning("Router probe: no method found")
            return

        method = result.method.upper()
        self._update_conn_labels(f".{method}")
        # Оновити метод у сайдбарі одразу
        if hasattr(self, "_info_method"):
            self._info_method.setText(method)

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
        self._lbl_status.setText(f"{Glyphs.WARNING} {msg}")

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

    def _on_event(self, event: Event) -> None:
        """Callback з EventEngine -> зберегти в БД + оновити вкладку подій."""
        self._db.insert_event(event)
        self._tab_events.add_event(event)
        if event.level in (EventLevel.WARNING, EventLevel.CRITICAL):
            self._lbl_status.setText(f"{Glyphs.EVENTS} {event.description}")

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

        # Зберегти у БД
        for node in nodes:
            self._db.upsert_node(node)

        # Report recovery transitions separately from first discovery.
        current_ids = {node.id for node in nodes}
        for node_id in previously_offline & current_ids:
            node = self._graph.get_node(node_id)
            if node:
                self._on_event(Event(
                    level=EventLevel.INFO,
                    event_type=EventType.NODE_ONLINE,
                    obj_id=node_id,
                    description=f"Пристрій знову в мережі: {node.hostname or node.ip or node.id}",
                ))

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
                # Persist the state transition as well as the event so the
                # database does not keep showing this node as online.
                self._db.upsert_node(node)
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
            f"{Glyphs.SEARCH} Знайдено {len(nodes)} пристроїв у LAN"
            + (f" (+{len(new_ids)} нових)" if new_ids else "")
            + (f" ({len(offline_ids)} офлайн)" if offline_ids else "")
        )

    @Slot(object)
    def _on_hops_found(self, hops: list) -> None:
        """Хопи traceroute -> оновити граф і топологію."""
        # Побудувати ланцюжок через NetworkGraph
        self._graph.build_topology_from_hops(hops, gateway_ip=self._gateway_ip)

        # Зберегти у БД
        for hop in hops:
            self._db.upsert_node(hop)

        # Оновити топологію (відображаємо всі вузли, включаючи хопи)
        all_nodes = self._graph.get_all_nodes()
        self._tab_topology.on_hops_found(hops)
        self._lbl_status.setText(f"{Glyphs.TRACEROUTE} Traceroute: {len(hops)} хопів до інтернету")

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
