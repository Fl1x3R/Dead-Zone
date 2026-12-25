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

import copy
import logging
import sys
import time
from ipaddress import IPv4Address
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    QTimer, Qt, Slot, QThread, Signal, QEvent, QPoint, QProcess, QProcessEnvironment, QRect, QSize,
)
from PySide6.QtGui import QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QStatusBar,
    QVBoxLayout, QWidget, QPushButton,
    QFrame,
)

from netops import __version__
from netops.core import updates
from netops.core import backup
from netops.core.database import Database
from netops.core.netutil import detect_physical_gateway
from netops.core.event_engine import EventEngine
from netops.core.models import VENDOR_UNKNOWN, Event, EventLevel, EventType, Metric, NodeState, NodeType
from netops.core.notify_policy import SOUND_DEADZONE, SOUND_WINDOWS, NotificationPolicy, category_of, merged_config
from netops.core.sounds import AlertSound
from netops.config.settings import Settings
from netops.analysis.graph import NetworkGraph
from netops.collectors.interfaces import InterfaceCollector
from netops.collectors.ping import PingCollector
from netops.collectors.watch import WatchCollector
from netops.collectors.lan_scan import LanScanCollector
from netops.collectors.traceroute import TracerouteCollector
from netops.collectors.speedtest import SpeedtestCollector
from netops.collectors.capture import PacketCaptureCollector, capture_available
from netops.core.packet_bus import INTERNET, SELF, bus, emit_packet
from PySide6.QtWidgets import QMenu, QSystemTrayIcon
from netops.collectors.dhcp_sniff import DhcpSnifferCollector
from netops.collectors.router.drivers.registry import RouterDriverCollector
from netops.collectors.connection import (
    HOTSPOT_ANDROID, IPV6_TARGETS, KIND_ETHERNET, KIND_WIFI, KIND_WWAN, ConnectionInfo, ConnectionMonitor,
    detect_hotspot,
)
from netops.core.data_usage import OVER, DataUsageMeter, format_bytes
from netops.core.client_traffic import ClientTrafficTracker
from netops.core.baseline import AnomalyDetector, Baseline
from netops.analysis.forecast import forecast_text, wan_forecast
from netops.collectors import dns_check, wifi as wifi_scan

from netops.collectors.base import BaseCollector
from netops.gui.animations import PulseButton, SqueezeLabel, SqueezeTabs, press_squeeze
from netops.gui.dashboard import DashboardTab
from netops.gui.topology import TopologyTab
from netops.gui.devices_tab import DevicesTab
from netops.gui.events import EventsTab
from netops.gui.recommendations import RecommendationsTab
from netops.gui.settings_tab import SettingsTab
from netops.gui.setup_screen import SetupScreen, apply_layout_direction
from netops.gui.update_dialog import UpdateChecker, UpdateDialog
from netops.core.messages import encode_msg, render_msg
from netops.i18n import N_, _, current_language, set_language
from netops.gui.theme import Fonts, Icons, LOGO_PATH, APP_ICON_PATH, themed_icon
from netops.gui.side_menu import SideMenu, BurgerButton
from netops.gui import hints, scrollbars, titlebar, tray_notify
from netops.gui.loading_screen import LoadingScreen
from netops.gui.wheel_guard import blocks_wheel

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


class _DriverThread(QThread):
    """Фоновий вибір драйвера роутера (клієнти, імена, порти). Ніколи не кидає виняток назовні."""
    driver_selected = Signal(object, object)   # RouterDriver або None, list[DriverStatus]

    def __init__(self, gateway_ip: str, parent=None) -> None:
        super().__init__(parent)
        self._gw = gateway_ip
        self.cancelled = False

    def run(self) -> None:
        driver, statuses = None, []
        try:
            from netops.collectors.router.drivers import registry

            settings = Settings.instance()
            classes = registry.DRIVER_CLASSES
            if not settings.get("snmp_enabled", True):
                classes = tuple(c for c in classes if c.name != "snmp")
            driver, statuses = registry.select_driver(
                self._gw,
                username=settings.get_secret("router_username", ""),
                password=settings.get_secret("router_password", ""),
                community=settings.get_secret("snmp_community", "public"),
                mode=str(settings.get("router_driver_mode", "auto") or "auto"),
                allow_experimental=bool(settings.get("router_drivers_experimental", False)),
                preferred=settings.get("router_driver", "") or None,
                classes=classes,
                should_stop=lambda: self.cancelled,
            )
        except Exception:
            logger.exception("Router driver selection failed")
        finally:
            self.driver_selected.emit(driver, statuses)


class _BackupThread(QThread):
    """Створення копії або перевірка й розпакування вибраної: велика база не повинна зупиняти вікно."""
    done = Signal(str)          # "" - успішно, інакше msgid помилки

    def __init__(self, job, parent=None) -> None:
        super().__init__(parent)
        self._job = job

    def run(self) -> None:
        error = ""
        try:
            self._job()
        except backup.BackupError as exc:
            error = str(exc)
        except Exception:
            logger.exception("Backup job failed")
            error = N_("Something went wrong. See the log for details.")
        self.done.emit(error)


class _StatusLog:
    """
    Замість нижнього рядка стану (версія 0.4.5): повідомлення програми («Знайдено 5 пристроїв»,
    «Колектор роутера активний», помилки колекторів) пишуться в журнал «Події» як системні.
    Той самий текст повторно - не частіше разу на repeat_after_s, щоб періодичні звіти колекторів
    (LAN-скан щохвилини) не засмічували журнал.
    """

    def __init__(self, sink, repeat_after_s: float = 1800.0) -> None:
        self._sink = sink
        self._repeat = repeat_after_s
        self._seen: dict = {}
        self._text = ""

    def text(self) -> str:
        return self._text

    def setText(self, text: str, level: EventLevel = EventLevel.INFO) -> None:
        text = (text or "").strip()
        if not text:
            return
        self._text = text
        now = time.monotonic()
        last = self._seen.get(text)
        if last is not None and now - last < self._repeat:
            return
        self._seen[text] = now
        self._sink(text, level)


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
        apply_layout_direction()   # і напрямок: графіки беруть його лише під час створення

        # Ядро
        self._db    = Database(self._settings.get("db_path", "data/netops.db"))
        self._db.open()
        self._db.cleanup_old_data(presence_days=float(self._settings.get("presence_retention_days", 90)))
        self._paused = False          # моніторинг призупинено з меню трея
        self._session_ending = False  # Windows завершує сеанс або інсталятор оновлює: без запитань
        self._quitting = False        # справжній вихід (а не «закрити в трей»)
        self._tray_hint_shown = False
        self._graph = NetworkGraph(db=self._db)
        self._graph.restore_from_db()
        # Нові й повернені пристрої (0.7.0): швидкий результат ARP лише запам'ятовує їх, а подія створюється
        # на повному скані, коли вже відомі ім'я й виробник
        self._known_lan = any(self._graph.can_rename(n.id) for n in self._graph.get_all_nodes())
        self._pending_new: set = set()
        self._pending_back: set = set()
        self._seen_online: set = set()               # хто був у мережі цього сеансу
        bus()                      # шина пакетів створюється в потоці GUI (до запуску колекторів)
        self._capture = None       # PacketCaptureCollector (етап 2), створюється за потреби
        self._warn_pct = float(self._settings.get("warn_pct", 70.0))
        self._crit_pct = float(self._settings.get("crit_pct", 90.0))
        notif = merged_config(self._settings.get("notifications"))
        self._event_engine = EventEngine(
            on_event=self._on_event,
            warn_pct=self._warn_pct,
            crit_pct=self._crit_pct,
            debounce_n=int(self._settings.get("debounce_n", 3)),
            rtt_warn_ms=notif["rtt_warn_ms"], rtt_crit_ms=notif["rtt_crit_ms"],
            loss_warn_pct=notif["loss_warn_pct"], loss_crit_pct=notif["loss_crit_pct"],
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

        # Пристрої, за якими стежать, і той, чия сторінка відкрита (0.7.0); цілі задає _sync_watch
        self._watch_collector = WatchCollector(
            interval_s=max(3.0, float(self._settings.get("interval_watch_s", 10.0) or 10.0)))
        self._watch_collector.gateway = lambda: self._gateway_ip or ""
        self._watch_targets: dict = {}
        self._watched_ids: set = set()
        self._router_ip_setting = str(self._settings.get("router_ip") or "")

        # Колектор роутера (буде створений після зондування)
        self._router_collector = None
        self._probe_thread: Optional[_ProbeThread] = None
        self._probe_running = False
        self._probe_foreign = False                  # перевіряється вписана адреса, а не поточний шлюз
        self._probe_queued: Optional[str] = None     # адреса, яку просили перевірити під час іншого зонду
        self._probe_on_resume = False                # адресу роутера змінено під час паузи
        self._backup_thread: Optional[_BackupThread] = None

        # LAN-сканер (тиждень 3)
        self._lan_scan_collector = LanScanCollector(
            interval_s=float(self._settings.get("interval_lan_scan_s", 60.0)),
            extra_networks=self._settings.get("extra_subnets", []) or [],
            dns_server=self._settings.get("dns_server", "") or self._gateway_ip or "",
            arp_retries=int(self._settings.get("arp_retries", 3)),
        )

        # Клієнти, імена й порти з роутера: драйвер (SNMP, TR-064, API вендора) обирається у фоні
        # після запуску (_start_driver_detection); без драйвера працюють LAN-скан, DHCP і DNS.
        self._driver_collector: Optional[RouterDriverCollector] = None
        self._driver_thread: Optional[_DriverThread] = None
        self._retired: list = []             # зупинені колектори, чий останній запит ще триває
        self._driver_statuses: list = []

        # Пасивний DHCP: імена й ОС пристроїв за будь-якого роутера (потрібен Npcap)
        self._dhcp_sniffer = None
        if self._settings.get("dhcp_sniff_enabled", True):
            self._dhcp_sniffer = DhcpSnifferCollector()
            self._dhcp_sniffer.lease_seen.connect(self._on_dhcp_lease)
            self._dhcp_sniffer.status_changed.connect(lambda msg: logger.info("DHCP: %s", msg))

        # Traceroute-колектор (тиждень 3)
        tracert_interval = self._settings.get("interval_tracert_s") or self._settings.get("interval_traceroute_s") or 300.0
        self._traceroute_collector = TracerouteCollector(
            target=self._settings.get("traceroute_target", "8.8.8.8"),
            interval_s=float(tracert_interval),
            db_path=self._db.path,
        )
        self._tracert_interval = float(tracert_interval)
        self._ipv4_targets = (self._ping_collector.targets, list(self._traceroute_collector.targets))

        # Підключення (0.4.4): тип, лімітне з'єднання, телефон як точка доступу, IPv6-only, модем у ПК.
        # Speedtest запускається лише після першої відповіді монітора - щоб на лімітному з'єднанні
        # не встигнути завантажити тестові 10 МБ.
        self._connection = ConnectionInfo(hotspot=detect_hotspot(self._gateway_ip))
        self._connection_known = False
        self._metered = False
        self._ipv6_mode = False
        self._mobile_signal: Optional[dict] = None      # останній сигнал (драйвер LTE або модем у ПК)
        self._connection_monitor = ConnectionMonitor(
            gateway=lambda: self._gateway_ip,
            interval_s=float(self._settings.get("interval_connection_s", 30.0)))
        self._connection_monitor.changed.connect(self._on_connection_changed)
        self._data_meter = DataUsageMeter(
            self._db, limit_mb=float(self._settings.get("mobile_data_limit_mb", 0) or 0),
            warn_pct=float(self._settings.get("mobile_data_warn_pct", 80) or 80))
        self._data_ui_ts = 0.0
        self._ping_loss: dict = {}                      # останні втрати кожної цілі ping (відмова каналів)
        self._client_traffic = ClientTrafficTracker(self._db)   # трафік пристроїв з лічильників роутера (0.4.6)
        # Розумний аналіз (0.5.0): базова лінія з погодинних підсумків, огляд Wi-Fi, перевірка DNS
        self._baseline = Baseline(self._db)
        self._anomalies = AnomalyDetector(self._baseline, self._on_anomaly,
                                          samples=int(self._settings.get("anomaly_samples", 5)))
        self._next_aggregate = time.time() + 10
        self._wifi_state: dict = {"own": None, "networks": []}
        self._dns_state: dict = {"router": None, "results": {}}
        self._wifi_collector = wifi_scan.WifiCollector()
        self._wifi_collector.updated.connect(self._on_wifi)
        self._dns_collector = dns_check.DnsCollector(
            router=lambda: str(self._settings.get("dns_server", "") or self._gateway_ip or "") or None)
        self._dns_collector.updated.connect(self._on_dns)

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
        self._refresh_connection_ui()
        self._tab_settings.set_connection_text(self._connection_text())
        self._start_collectors()
        self._sync_packet_capture()

        # Таймер оновлення статусного рядка (щосекунди)
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._update_status)
        self._status_timer.start(1000)

        self._setup_updates()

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
        self._tabs = SqueezeTabs()
        self._tabs.setDocumentMode(True)
        self._tabs.setMovable(False)
        self._tabs.tabBar().hide()

        self._tab_dashboard       = DashboardTab(self._db, self._graph)
        self._tab_topology        = TopologyTab(self._graph)
        self._tab_devices         = DevicesTab(self._graph, db=self._db)
        self._tab_events          = EventsTab(self._db)
        self._tab_recommendations = RecommendationsTab(
            self._graph, db=self._db, warn_pct=self._warn_pct, crit_pct=self._crit_pct,
        )
        self._tab_devices.node_activated.connect(self._on_device_activated)
        self._tab_devices.topology_requested.connect(self._show_on_topology)
        self._tab_devices.dashboard_requested.connect(self._show_on_dashboard)
        self._tab_recommendations.graph_changed.connect(self._tab_topology.refresh_from_graph)
        self._tab_dashboard.set_client_traffic(self._client_traffic)
        self._tab_devices.set_client_traffic(self._client_traffic)
        self._tab_recommendations.set_insights([self._wifi_tips, self._dns_tips, self._forecast_tips])

        self._tabs.addTab(self._tab_dashboard,       _(" Dashboard"))
        self._tabs.addTab(self._tab_topology,        _(" Topology"))
        self._tabs.addTab(self._tab_devices,         _(" Devices"))
        self._tabs.addTab(self._tab_events,          _(" Events"))
        self._tabs.addTab(self._tab_recommendations, _(" Recommendations"))

        # Налаштування - ще одна сторінка в цьому ж просторі (без власного пункту меню; відкривається кнопкою ⚙)
        self._tab_settings = SettingsTab(self._gateway_ip)
        # Мову з налаштувань записує лише «Зберегти»; до того вона діє тільки на екрані
        self._tab_settings.language_changed.connect(lambda lang: self.set_language(lang, persist=False))
        self._tab_settings.probe_requested.connect(self._on_probe_router)
        self._tab_settings.saved.connect(self._apply_runtime_settings)
        self._tab_settings.update_check_requested.connect(self.check_updates_now)
        self._tab_settings.backup_requested.connect(self._on_backup_requested)
        self._tab_settings.restore_requested.connect(self._on_restore_requested)
        self._tabs.addTab(self._tab_settings, _(" Settings"))
        self._settings_return_index = 0   # вкладка, на яку повертає повторне натискання ⚙
        self._tabs.currentChanged.connect(self._on_tab_changed)

        content_layout.addWidget(self._tabs, stretch=1)
        root_layout.addWidget(self._content_container, stretch=1)

        # Нижнього рядка стану немає (0.4.5): повідомлення програми йдуть у журнал «Події»
        self._lbl_status = _StatusLog(self._log_status)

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
        self._retranslate_menu_hints()

        # Встановлення іконки вікна
        if APP_ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(APP_ICON_PATH)))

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
        self._btn_probe.clicked.connect(lambda: self._on_probe_router())

        # Застосувати локалізацію
        self.set_language(current_language())

    @staticmethod
    def _get_logo_pixmap(size: int = 76) -> Optional[QPixmap]:
        """Отримати масштабований QPixmap логотипу."""
        p = LOGO_PATH
        if p.exists():
            # QIcon бере з .ico відповідний розмір, а QPixmap - перший (16x16), який розмивається
            pix = QIcon(str(p)).pixmap(size, size)
            if not pix.isNull():
                return pix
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
        # Підключення (0.4.4): рядки сигналу й мобільних даних видно лише на мобільному / лімітному
        self._info_conn      = _info_row("◎", N_("Connection:"), "infoConnection")
        self._info_signal    = _info_row("▂", N_("Signal:"), "infoSignal")
        self._info_data      = _info_row("⇅", N_("Mobile data:"), "infoData")
        self._info_signal.parentWidget().setVisible(False)
        self._info_data.parentWidget().setVisible(False)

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
        # Меню виїжджає зліва всіма мовами, тож і кнопка меню лишається зліва (не дзеркалиться)
        frame.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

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
        self._lbl_active_title = SqueezeLabel("DASHBOARD")
        self._lbl_active_title.setFont(QFont(Fonts.DISPLAY, 15, QFont.Weight.ExtraBold))
        self._lbl_active_title.setObjectName("activeTabTitle")
        layout.addWidget(self._lbl_active_title)

        layout.addStretch()

        # Статус роутера / API
        self._lbl_conn_topbar = QLabel(".HTTP_API")
        self._lbl_conn_topbar.setObjectName("badgeApi")
        self._lbl_conn_topbar.setFixedHeight(34)          # як кнопка налаштувань
        self._lbl_conn_topbar.setAlignment(Qt.AlignmentFlag.AlignCenter)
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

    def _retranslate_menu_hints(self) -> None:
        self._side_menu.set_hints([
            _("Live charts: traffic, ping, signal and devices"),
            _("Network diagram with devices and the route to the internet"),
            _("All devices: search, filters, own names"),
            _("Event journal with filters and search"),
            _("Analysis, what-if tests, reports and advice"),
        ])

    def _on_side_menu_item_clicked(self, idx: int) -> None:
        """Обробка натискання пункту анімованого меню."""
        if self._can_leave_settings():
            self._tabs.setCurrentIndex(idx)

    def _on_sidebar_btn_clicked(self, idx: int) -> None:
        """Обробка вибору вкладки у сайдбарі."""
        if self._can_leave_settings():
            self._tabs.setCurrentIndex(idx)

    def _can_leave_settings(self) -> bool:
        """Незбережені налаштування: спитати, перш ніж показати іншу сторінку."""
        return self._tabs.currentWidget() is not self._tab_settings or self._tab_settings.confirm_leave()

    def _on_device_activated(self, node_id: str) -> None:
        """Подвійний клік по рядку в «Пристроях» або «Докладніше» -> сторінка пристрою."""
        self._tabs.setCurrentWidget(self._tab_devices)
        self._tab_devices.open_device(node_id)
        self._sync_watch()

    def _show_on_topology(self, node_id: str) -> None:
        self._tabs.setCurrentWidget(self._tab_topology)
        self._tab_topology.focus_node(node_id)

    def _show_on_dashboard(self, node_id: str) -> None:
        self._tab_dashboard.select_device(node_id)
        self._tabs.setCurrentWidget(self._tab_dashboard)
        self._sync_watch()

    def eventFilter(self, watched, event) -> bool:
        """Події всієї програми: коліщатко над полем нічого не змінює, заголовок вікна - кольору програми,
        клік поза меню закриває його (в режимі auto)."""
        if blocks_wheel(watched, event):
            return True
        if event.type() == QEvent.Type.Show:
            titlebar.paint(watched)
        if event.type() == QEvent.Type.MouseButtonPress:
            if type(watched) in (QPushButton, PulseButton) and event.button() == Qt.MouseButton.LeftButton:
                press_squeeze(watched)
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
            if self._can_leave_settings():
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

    def set_language(self, lang: str, persist: bool = True) -> None:
        """Перемкнути активну мову інтерфейсу; persist=False - лише на екрані, без запису."""
        set_language(lang)   # далі _() видає цю мову
        apply_layout_direction()
        if persist:
            self._settings.set("language", lang)
            self._settings.save()
        # Статус підключення роутера (якщо це текст, а не назва методу)
        conn_msgid = getattr(self, "_conn_msgid", None)
        if conn_msgid:
            self._set_conn_status(conn_msgid)
        # Бічна панель, підказки верхньої смуги
        if hasattr(self, "_side_menu"):
            self._retranslate_menu_hints()
        for lbl, msgid in getattr(self, "_info_key_labels", []):
            lbl.setText(_(msgid))
        self._refresh_connection_ui()
        if hasattr(self, "_tab_settings"):
            self._tab_settings.set_connection_text(self._connection_text())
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
        if hasattr(self, "_btn_probe"):
            self._btn_probe.setText(_(" Probe Router"))

        self._retranslate_tray()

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
        app = QApplication.instance()
        scrollbars.install(app)          # смуги прокрутки в діалогах і випадних списках
        hints.install(app)               # підказки лише з лівим Ctrl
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
                border-radius: 8px;
                padding: 0 12px;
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
        """ + scrollbars.stylesheet())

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
        self._ping_collector.data_ready.connect(self._on_ping_metric_alerts)
        self._ping_collector.error_occurred.connect(self._on_collector_error)
        self._ping_collector.initial_cycle_finished.connect(self._on_ping_cycle_finished)
        self._watch_collector.result_ready.connect(self._on_watch_result)
        self._watch_collector.error_occurred.connect(self._on_collector_error)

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

    def _on_probe_router(self, address: str = "") -> None:
        """
        Запустити зонд роутера у фоновому потоці. address - адреса, вписана в налаштуваннях: якщо це не
        поточний шлюз, програма лише показує результат, а робочий колектор, драйвер і налаштування не чіпає.
        """
        address = (address or "").strip()
        if self._probe_running:
            self._probe_queued = address             # стартує, щойно завершиться поточний
            return
        if address and address != self._gateway_ip:
            self._start_probe(address, None, foreign=True)
            return
        gw = self._gateway_ip
        if not gw:
            gw = self._detect_physical_gateway()
            if gw:
                self._gateway_ip = gw
            else:
                self._set_conn_status(N_("Gateway not found"))
                self._tab_settings.set_probe_result("none")
                return
        if detect_hotspot(gw):
            self._connection.hotspot = detect_hotspot(gw)
            self._on_hotspot()
            return

        self._set_conn_status(N_("Probing…"))

        # Ручний запуск - повний зонд (без збереженого методу): користувач хоче перевірити все заново
        self._start_probe(gw, None)
        self._start_driver_detection()

    def _start_probe(self, ip: str, saved_method: Optional[str], foreign: bool = False) -> None:
        self._probe_running, self._probe_foreign = True, foreign
        self._probe_thread = _ProbeThread(ip, saved_method, self)
        self._probe_thread.probe_finished.connect(self._on_probe_finished)
        self._probe_thread.start()

    def _auto_probe_router(self) -> None:
        """Автоматичне зондування роутера при запуску: спершу збережений метод (швидкий шлях)."""
        if self._connection.hotspot:
            self._on_hotspot()
            return
        self._set_conn_status(N_("Probing…"))
        saved = self._settings.get("router_method", None)
        self._start_probe(self._gateway_ip, saved)
        self._start_driver_detection()

    # ------------------------------------------------------------------
    # Драйвер роутера (клієнти, імена, порти)
    # ------------------------------------------------------------------

    def _driver_settings_key(self) -> tuple:
        s = self._settings
        return (s.get("router_driver_mode", "auto"), bool(s.get("router_drivers_experimental", False)),
                bool(s.get("snmp_enabled", True)), s.get_secret("router_username", ""),
                s.get_secret("router_password", ""), s.get_secret("snmp_community", "public"))

    def _start_driver_detection(self) -> None:
        """Обрати драйвер у фоні. Попередній колектор драйвера зупиняється."""
        if not self._gateway_ip or self._paused:
            return
        if self._driver_thread is not None and self._driver_thread.isRunning():
            return                                    # перебір уже йде
        if self._driver_collector is not None:
            self._retire(self._driver_collector)
            self._driver_collector = None
        self._driver_key = self._driver_settings_key()
        self._tab_settings.set_driver_status(None)    # «перевіряється…»
        thread = self._driver_thread = _DriverThread(self._gateway_ip, self)
        thread.driver_selected.connect(lambda driver, statuses: self._on_driver_selected(driver, statuses, thread))
        thread.start()

    def _on_driver_selected(self, driver, statuses, thread=None) -> None:
        """Перебір завершено; thread - хто саме відповів: результат для попередньої адреси роутера відкидається."""
        thread = thread or self._driver_thread
        if thread is not None and (thread is not self._driver_thread or thread._gw != self._gateway_ip):
            if driver is not None:
                driver.close()
            if thread is self._driver_thread and not self._quitting:
                thread.wait(2000)                                      # потік уже віддав результат і завершується
                self._start_driver_detection()
            return
        self._driver_statuses = list(statuses or [])
        self._tab_settings.set_driver_status(self._driver_statuses)
        if driver is None:
            logger.info("Router driver: none (%s)", "; ".join(f"{s.name}={s.state}{'*' if s.detected else ''}" for s in self._driver_statuses))
            return
        if self._quitting or self._paused:
            driver.close()
            return
        self._settings.set("router_driver", driver.name)
        self._settings.save()
        logger.info("Router driver: %s %s", driver.name, driver.info)
        collector = RouterDriverCollector(
            driver, interval_s=float(self._settings.get("interval_router_clients_s", 60.0)))
        # Відповідь колектора, який уже замінено (інша адреса роутера), могла чекати в черзі - вона не потрібна
        collector.clients_ready.connect(
            lambda data: self._on_router_clients(data) if collector is self._driver_collector else None)
        collector.driver_failed.connect(self._on_driver_failed)
        if self._driver_collector is not None:
            self._retire(self._driver_collector)
        self._driver_collector = collector
        collector.start_collecting()

    @Slot(object)
    def _on_driver_failed(self, status) -> None:
        """Драйвер перестав працювати: показати причину в налаштуваннях; програма працює далі без нього."""
        self._driver_statuses = [s for s in self._driver_statuses if s.name != status.name] + [status]
        self._tab_settings.set_driver_status(self._driver_statuses)
        self._lbl_status.setText(status.describe())

    @Slot(object)
    def _on_dhcp_lease(self, info: dict) -> None:
        """Пасивний DHCP: ім'я хоста й підказка про ОС -> граф, БД, топологія."""
        node = self._graph.apply_dhcp_hint(info)
        if node is None:
            return
        stored = self._graph.get_node_for_storage(node.id)
        if stored is not None:
            self._db.upsert_node(stored)
        self._tab_topology.on_devices_found(self._graph.get_all_nodes())

    # ------------------------------------------------------------------
    # Підключення: лімітне з'єднання, телефон як точка доступу, IPv6-only, мобільний сигнал (0.4.4)
    # ------------------------------------------------------------------

    @Slot(object)
    def _on_connection_changed(self, info: ConnectionInfo) -> None:
        """Новий стан підключення від ConnectionMonitor -> політика трафіку, цілі ping, сайдбар."""
        first = not self._connection_known
        if not info.hotspot and info.kind != KIND_WWAN:
            info.hotspot = detect_hotspot(self._gateway_ip)   # шлюз міг змінитись (ручний зонд, налаштування)
        self._connection = info
        self._connection_known = True
        self._apply_ip_family(info, announce=not first or info.ipv6_only)
        self._apply_metered_policy(announce=not first)
        wwan = next((w for w in info.wwan if w.get("connected")), None)
        if wwan is not None and (self._mobile_signal or {}).get("source") in (None, "wwan"):
            self._mobile_signal = {
                "source": "wwan", "operator": wwan.get("provider", ""), "network_type": wwan.get("cellular_class", ""),
                "signal_pct": wwan.get("signal_pct"), "rssi": wwan.get("rssi_dbm"), "rsrp": None, "rsrq": None,
                "sinr": None, "band": "", "roaming": bool(wwan.get("roaming"))}
        self._tab_settings.set_connection_text(self._connection_text())
        self._refresh_connection_ui()

    def _metered_now(self) -> bool:
        return self._connection.is_metered(str(self._settings.get("metered_mode", "auto") or "auto"))

    def _apply_metered_policy(self, announce: bool = True) -> None:
        """
        Лімітне з'єднання: без щогодинного speedtest, traceroute рідше, лічильник мобільних даних.
        Безлімітне - усе як було. Speedtest уперше стартує саме тут (після першого стану підключення).
        """
        metered = self._metered_now()
        save = metered and bool(self._settings.get("metered_save_traffic", True))
        changed = metered != self._metered
        self._metered = metered
        factor = max(1.0, float(self._settings.get("metered_traceroute_factor", 4) or 1))
        self._traceroute_collector.interval_s = self._tracert_interval * (factor if save else 1.0)
        st = self._speedtest_collector
        if st is not None:
            if save or self._paused:
                if st.collecting:
                    st.request_stop()
            elif not st.collecting and self._connection_known:
                st.start_collecting()
        if not metered:
            self._data_meter.flush()
            self._data_meter.reset_clock()
        if changed and announce:
            self._on_event(Event(level=EventLevel.INFO, event_type=EventType.CONNECTION, obj_id="wan",
                                 description=encode_msg("ev_metered_on" if metered else "ev_metered_off")))

    def _apply_ip_family(self, info: ConnectionInfo, announce: bool = True) -> None:
        """IPv6-only (без 464XLAT): ping і traceroute - до адрес IPv6 замість «помилки» IPv4."""
        ipv6_mode = info.ipv6_only
        if ipv6_mode == self._ipv6_mode:
            return
        self._ipv6_mode = ipv6_mode
        ping_v4, tracert_v4 = self._ipv4_targets
        if ipv6_mode:
            targets = {k: v for k, v in ping_v4.items() if k not in IPV6_TARGETS and ":" in v}
            targets.update(IPV6_TARGETS)
            self._ping_collector.set_targets(targets)
            self._traceroute_collector.set_targets([IPV6_TARGETS["external"], IPV6_TARGETS["dns"]])
        else:
            self._ping_collector.set_targets(ping_v4)
            self._traceroute_collector.set_targets(tracert_v4)
        if announce:
            self._on_event(Event(level=EventLevel.WARNING if ipv6_mode else EventLevel.INFO,
                                 event_type=EventType.CONNECTION, obj_id="wan",
                                 description=encode_msg("ev_ipv6_only" if ipv6_mode else "ev_ipv4_back")))

    def _connection_kind_text(self) -> str:
        info = self._connection
        if info.hotspot:
            return _("Phone (iPhone)") if info.hotspot != HOTSPOT_ANDROID else _("Phone (Android)")
        return {KIND_ETHERNET: _("Ethernet"), KIND_WIFI: _("Wi-Fi"),
                KIND_WWAN: _("Mobile modem")}.get(info.kind, _("unknown"))

    def _connection_text(self) -> str:
        """Опис для налаштувань: «Wi-Fi «Home»: лімітне; IPv6 через 464XLAT»."""
        info = self._connection
        if not self._connection_known:
            return _("Connection type is being determined…")
        parts = [self._connection_kind_text() + (f" «{info.profile_name}»" if info.profile_name else "")]
        if self._metered:
            parts.append(_("metered — the speed test is paused, the route is traced less often")
                         if self._settings.get("metered_save_traffic", True) else _("metered"))
        elif info.metered is None and not info.mobile:
            parts.append(_("Windows does not report whether it is metered"))
        else:
            parts.append(_("not metered"))
        if info.roaming:
            parts.append(_("roaming"))
        if info.ipv6_only:
            parts.append(_("IPv4 is unavailable — measured over IPv6"))
        elif info.clat or (info.nat64 and info.ipv4):
            parts.append(_("IPv4 over IPv6 (464XLAT)"))
        if info.hotspot:
            parts.append(_("a phone hotspot has no router interface — this is not an error"))
        return "; ".join(parts)

    def _signal_text(self) -> str:
        from netops.collectors.router.drivers.base import signal_quality

        sig = self._mobile_signal or {}
        bits = [b for b in (sig.get("network_type"), sig.get("band")) if b]
        if sig.get("rsrp") is not None:
            bits.append(_("{v} dBm").format(v=f"{sig['rsrp']:.0f}"))
        elif sig.get("rssi") is not None:
            bits.append(_("{v} dBm").format(v=f"{sig['rssi']:.0f}"))
        elif sig.get("signal_pct") is not None:
            bits.append(f"{sig['signal_pct']}%")
        quality = signal_quality(sig)
        labels = {"excellent": N_("excellent"), "good": N_("good"), "fair": N_("fair"), "poor": N_("poor")}
        if quality:
            bits.append(_(labels[quality]))
        return " · ".join(bits) or "—"

    def _signal_tooltip(self) -> str:
        sig = self._mobile_signal or {}

        def num(key: str, fmt: str, unit: str) -> Optional[str]:
            return None if sig.get(key) is None else _(unit).format(v=format(sig[key], fmt))

        rows = [(_("Operator"), sig.get("operator")), (_("Network"), sig.get("network_type")),
                (_("Band"), sig.get("band")),
                ("RSRP", num("rsrp", ".0f", N_("{v} dBm"))), ("RSRQ", num("rsrq", ".1f", N_("{v} dB"))),
                ("SINR", num("sinr", ".1f", N_("{v} dB"))), ("RSSI", num("rssi", ".0f", N_("{v} dBm"))),
                (_("Roaming"), _("yes") if sig.get("roaming") else None),
                (_("Router counter, month"), format_bytes(sig["data_month"]) if sig.get("data_month") else None)]
        return "\n".join(f"{k}: {v}" for k, v in rows if v)

    def _refresh_connection_ui(self) -> None:
        """Сайдбар: тип підключення, сигнал (мобільний) і мобільні дані (лімітне)."""
        if not hasattr(self, "_info_conn"):
            return
        text = self._connection_kind_text() if self._connection_known or self._connection.hotspot else "—"
        if self._metered:
            text += " · " + _("metered")
        if self._connection.ipv6_only:
            text += " · IPv6"
        self._info_conn.setText(text)
        self._info_conn.setToolTip(self._connection_text())
        show_signal = bool(self._mobile_signal)
        self._info_signal.parentWidget().setVisible(show_signal)
        if show_signal:
            operator = (self._mobile_signal or {}).get("operator") or ""
            self._info_signal.setText(self._signal_text())
            self._info_signal.setToolTip(self._signal_tooltip() or operator)
        self._info_data.parentWidget().setVisible(self._metered)
        if self._metered:
            self._refresh_data_label()

    def _refresh_data_label(self) -> None:
        totals = self._data_meter.totals()
        limit = self._data_meter.limit_mb
        text = format_bytes(totals["month"]) + (f" / {format_bytes(limit * 1e6)}" if limit > 0 else "")
        self._info_data.setText(text)
        self._info_data.setToolTip(_("Today: {today}\nThis month: {month}").format(
            today=format_bytes(totals["today"]), month=format_bytes(totals["month"])))

    def _count_mobile_data(self, metrics: dict) -> None:
        """Трафік ПК на лімітному з'єднанні -> лічильник за добу/місяць, поріг ліміту (раз на 10 с)."""
        if not self._metered or not metrics:
            return
        rx = sum(m.rx_bps or 0 for m in metrics.values())
        tx = sum(m.tx_bps or 0 for m in metrics.values())
        self._data_meter.add_rates(rx, tx)
        now = time.time()
        if now - self._data_ui_ts < 10:
            return
        self._data_ui_ts = now
        self._refresh_data_label()
        level = self._data_meter.check_limit(now)
        if level is None:
            return
        used = self._data_meter.totals(now)["month"]
        limit = self._data_meter.limit_mb * 1e6
        if level == OVER:
            desc = encode_msg("ev_data_over", used=format_bytes(used), limit=format_bytes(limit))
        else:
            desc = encode_msg("ev_data_warn", used=format_bytes(used), limit=format_bytes(limit),
                              pct=f"{used / limit * 100:.0f}")
        self._on_event(Event(level=EventLevel.CRITICAL if level == OVER else EventLevel.WARNING,
                             event_type=EventType.DATA_LIMIT, obj_id="wan", description=desc))

    def _on_mobile_signal(self, signal: dict) -> None:
        """Сигнал від LTE-драйвера роутера має пріоритет над модемом у ПК (там більше даних)."""
        self._mobile_signal = dict(signal)
        self._refresh_connection_ui()

    def _on_hotspot(self) -> None:
        """Телефон як точка доступу: зонд роутера й драйвери не запускаються - це не помилка."""
        self._mark_startup_stage("probe")
        self._set_conn_status(N_("Phone hotspot"))
        self._tab_settings.set_probe_result("none")
        self._tab_settings.set_driver_status([])
        self._tab_settings.set_connection_text(self._connection_text())
        self._refresh_connection_ui()
        logger.info("Phone hotspot (%s): router probe skipped", self._connection.hotspot)

    @Slot(object)
    def _on_probe_finished(self, result) -> None:
        """Обробка результату зондування роутера (у головному потоці)."""
        foreign, self._probe_foreign = self._probe_foreign, False
        queued, self._probe_queued = self._probe_queued, None
        self._probe_running = False
        if queued is None:                           # результат видно на сторінці налаштувань
            self._tab_settings.set_probe_result("none" if result is None else result.method)
        if not foreign:
            self._apply_probe_result(result)
        if queued is not None:
            self._on_probe_router(queued)

    def _apply_probe_result(self, result) -> None:
        """Результат для поточного шлюзу: запам'ятати метод і запустити колектор."""
        self._mark_startup_stage("probe")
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

    def _retire(self, collector) -> None:
        """
        Зупинити колектор, який більше не потрібен, не чекаючи на нього: роутер, що не відповідає, тримає запит
        до 10 с. Посилання живе до кінця потоку - знищений працюючий QThread аварійно закриває програму.
        """
        if not (isinstance(collector, QThread) and collector.isRunning()):
            collector.stop_collecting()
            return
        for name in ("data_ready", "clients_ready", "driver_failed", "error_occurred"):
            if hasattr(collector, name):
                try:
                    getattr(collector, name).disconnect()
                except (RuntimeError, TypeError):
                    pass
        self._retired.append(collector)
        collector.finished.connect(lambda: self._drop_retired(collector))
        collector.request_stop()

    def _drop_retired(self, collector) -> None:
        collector.wait(1000)
        if collector in self._retired:
            self._retired.remove(collector)

    def _start_router_collector(self, collector) -> None:
        """Запустити колектор WAN-трафіку роутера."""
        # Зупинити попередній, якщо був
        if self._router_collector is not None:
            self._retire(self._router_collector)

        self._router_collector = collector
        self._router_collector.data_ready.connect(self._tab_dashboard.on_router_metric)
        self._router_collector.data_ready.connect(self._on_router_metric_alerts)
        self._router_collector.error_occurred.connect(self._on_collector_error)
        self._router_collector.start_collecting()
        self._lbl_status.setText(_("Router collector active"))

    @Slot(str)
    def _on_collector_error(self, msg: str) -> None:
        logger.warning("Collector error: %s", msg)
        self._lbl_status.setText(msg, EventLevel.WARNING)

    def _log_status(self, text: str, level: EventLevel) -> None:
        """Повідомлення програми -> журнал «Події» (тип «системне»; режим задає категорія «Системні»)."""
        self._on_event(Event(level=level, event_type=EventType.SYSTEM, obj_id="Dead Zone", description=text))

    @Slot(object)
    def _on_iface_metrics_sidebar(self, metrics) -> None:
        """Назва активного інтерфейсу в сайдбарі."""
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
        self._count_mobile_data(metrics)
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

    # ------------------------------------------------------------------
    # Розумний аналіз (0.5.0)
    # ------------------------------------------------------------------

    def _sync_analysis_collectors(self) -> None:
        """Увімкнути / вимкнути огляд Wi-Fi і перевірку DNS згідно з налаштуваннями."""
        for collector, key in ((self._wifi_collector, "wifi_scan_enabled"),
                               (self._dns_collector, "dns_check_enabled")):
            want = bool(self._settings.get(key, True))
            if want and not collector.collecting:
                collector.start_collecting()
            elif not want and collector.collecting:
                collector.stop_collecting()

    def _aggregate_if_due(self) -> None:
        """Раз на годину згорнути повні години метрик для базової лінії й прогнозу."""
        if time.time() < self._next_aggregate:
            return
        self._next_aggregate = time.time() + 3600
        try:
            if self._db.aggregate_hours():
                self._baseline.invalidate()
        except Exception:      # noqa: BLE001
            logger.exception("Hourly aggregation failed")

    def _on_anomaly(self, metric_id: str, kind: str, value: float, usual: float) -> None:
        target = metric_id.split(":", 1)[-1]
        if kind == "rtt":
            desc = encode_msg("ev_anom_rtt", target=target, value=f"{value:.0f}", usual=f"{usual:.0f}")
        elif kind == "loss":
            desc = encode_msg("ev_anom_loss", target=target, value=f"{value:.0f}", usual=f"{usual:.0f}")
        else:
            desc = encode_msg("ev_anom_bps", value=f"{value / 1e6:.0f}", usual=f"{usual / 1e6:.0f}")
        self._on_event(Event(level=EventLevel.WARNING, event_type=EventType.ANOMALY, obj_id=metric_id,
                             description=desc))

    def _is_night(self) -> bool:
        """Тихі години, якщо ввімкнені, інакше 23:00-07:00."""
        cfg = merged_config(self._settings.get("notifications"))["quiet_hours"]
        start = cfg["start"] if cfg["enabled"] else "23:00"
        end = cfg["end"] if cfg["enabled"] else "07:00"
        now = time.strftime("%H:%M")
        return (start <= now < end) if start < end else (now >= start or now < end)

    @Slot(object)
    def _on_wifi(self, data: dict) -> None:
        self._wifi_state = dict(data)
        self._tab_dashboard.add_wifi_sample(data.get("own"))

    @Slot(object)
    def _on_dns(self, data: dict) -> None:
        self._dns_state = dict(data)

    def _wifi_tips(self) -> list:
        return wifi_scan.recommend(self._wifi_state.get("networks") or [], self._wifi_state.get("own"))

    def _dns_tips(self) -> list:
        return dns_check.recommend(self._dns_state.get("router"), self._dns_state.get("results") or {})

    def _forecast_tips(self) -> list:
        link_id = self._graph.wan_link_id()
        link = self._graph.get_link(link_id) if link_id else None
        result = wan_forecast(self._db, float(link.capacity_bps or 0) if link else 0.0)
        return [forecast_text(result)] if result else []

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
        if self._settings.get("anomaly_enabled", True):
            self._anomalies.check(metric.id, "bps", max(metric.rx_bps or 0, metric.tx_bps or 0), metric.ts)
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
            description=encode_msg("ev_speed_iperf", down=f"{bps / 1e6:.1f}",
                                   up=f"{float(result['upload_bps']) / 1e6:.1f}")
            if result.get("upload_bps") else encode_msg("ev_speed", mbps=f"{bps / 1e6:.1f}"),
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

    # ------------------------------------------------------------------
    # Стеження за пристроями (0.7.0)
    # ------------------------------------------------------------------

    def _sync_watch(self) -> None:
        """
        Цілі частого ping: пристрої під наглядом, а також вибраний на дашборді чи відкритий у «Пристроях»
        (без сповіщень). Викликається щосекунди: змін зазвичай немає, тож це лише порівняння словників.
        """
        targets = self._graph.watch_targets()
        watched = set(targets)
        for node_id in (self._tab_dashboard.source_device(), self._tab_devices.open_device_id()):
            node = self._graph.get_node(node_id) if node_id else None
            if node is None or not node.mac or node_id == self._graph.gateway_id or (node.extra or {}).get("is_self"):
                continue
            address = self._graph.address_of(node_id)
            if address:
                targets.setdefault(node_id, address)
        for node_id in self._watched_ids - watched:
            self._event_engine.forget(f"watch:{node_id}", f"ping:{node_id}")
        self._watched_ids = watched
        if targets != self._watch_targets:
            added = set(targets) - set(self._watch_targets)
            self._watch_targets = targets
            self._watch_collector.set_watch(targets, [i for i in added if self._db.has_replies(f"ping:{i}")])

    @Slot(object)
    def _on_watch_result(self, result) -> None:
        """Одна перевірка пристрою: виміри - у БД й на графіки, зникнення й пороги - лише для тих, за ким стежать."""
        if result.metric is not None:
            self._tab_dashboard.on_device_ping(result.mac, result.metric)
        node, override = self._graph.get_node(result.mac), self._graph.get_override(result.mac)
        if node is None or override is None or not override.watched:
            return
        if not result.reachable and result.isolated:
            return                       # від мережі відрізано цей ПК: про пристрій нічого не відомо
        name = node.display_name()
        self._event_engine.check_reachability(
            f"watch:{result.mac}", result.reachable,
            lambda up: Event(level=EventLevel.INFO if up else EventLevel.CRITICAL, event_type=EventType.WATCH,
                             obj_id=result.mac, description=encode_msg("ev_watch_back" if up else "ev_watch_lost",
                                                                       name=name)))
        if result.reachable and result.metric is not None:
            self._event_engine.check_metric(result.metric, name=name, obj_id=result.mac,
                                            rtt_warn_ms=override.watch_rtt_ms, loss_warn_pct=override.watch_loss_pct)

    # ------------------------------------------------------------------
    # Нова адреса роутера без перезапуску (0.7.0)
    # ------------------------------------------------------------------

    def _apply_router_address(self) -> None:
        """Адресу в налаштуваннях змінено (або скинуто - тоді її знову визначає програма)."""
        setting = str(self._settings.get("router_ip") or "").strip()
        if setting == self._router_ip_setting:
            return
        self._router_ip_setting = setting
        address = setting or self._detect_physical_gateway() or ""
        try:
            IPv4Address(address)
        except ValueError:
            return
        if address != self._gateway_ip:
            self._change_gateway(address)

    def _change_gateway(self, address: str) -> None:
        logger.info("Router address changed: %s -> %s", self._gateway_ip, address)
        self._gateway_ip = address
        self._graph.change_gateway(address)
        # Виміри старого роутера не продовжуються виміром нового
        self._ping_loss.pop("gateway", None)
        self._event_engine.forget("gateway", "ping:gateway")
        ping_v4, tracert_v4 = self._ipv4_targets
        ping_v4 = {"gateway": address, **{k: v for k, v in ping_v4.items() if k != "gateway"}}
        self._ipv4_targets = (ping_v4, tracert_v4)
        if not self._ipv6_mode:
            self._ping_collector.set_targets(ping_v4)
        self._lan_scan_collector._dns_server = self._settings.get("dns_server", "") or address
        self._info_gateway.setText(address)
        self._tab_settings.set_gateway_ip(address)
        if self._router_collector is not None:
            self._retire(self._router_collector)
            self._router_collector = None
        if self._driver_collector is not None:
            self._retire(self._driver_collector)
            self._driver_collector = None
        self._client_traffic.reset()                 # лічильники іншого роутера не продовжують старі
        if self._driver_thread is not None and self._driver_thread.isRunning():
            self._driver_thread.cancelled = True     # його результат стосується старої адреси
        if self._probe_running:
            self._probe_foreign = True
        self._settings.set("router_method", "auto")
        self._settings.save()
        self._connection.hotspot = detect_hotspot(address)
        self._tab_topology.on_devices_found(self._graph.get_all_nodes())
        if self._paused:
            self._probe_on_resume = True
            return
        self._on_probe_router()
        self._lan_scan_collector.trigger_now()
        self._traceroute_collector.trigger_now()     # маршрут на схемі починається з нового шлюзу

    # ------------------------------------------------------------------
    # Резервна копія (0.7.0)
    # ------------------------------------------------------------------

    def _data_root(self) -> Path:
        from netops.core import database
        return Path(database._PROJECT_ROOT)

    def _run_backup_job(self, job, finished, status: str) -> None:
        self._tab_settings.set_backup_status(status, busy=True)
        self._backup_thread = _BackupThread(job, self)
        self._backup_thread.done.connect(finished)
        self._backup_thread.start()

    def _on_backup_requested(self) -> None:
        name = f"Dead Zone {time.strftime('%Y-%m-%d')}{backup.SUFFIX}"
        path = self._ask_backup_path(save=True, name=name)
        if not path:
            return
        settings, layouts = copy.deepcopy(self._settings._data), self._data_root() / "data" / "layouts.json"
        self._run_backup_job(
            lambda: backup.create_backup(Path(path), self._db.path, settings, layouts, __version__),
            lambda error: self._tab_settings.set_backup_status(
                _(error) if error else _("Backup saved: {path}").format(path=path)),
            _("Creating the backup…"))

    def _on_restore_requested(self) -> None:
        path = self._ask_backup_path(save=False)
        if not path:
            return
        try:
            manifest = backup.read_manifest(Path(path))
        except backup.BackupError as exc:
            self._tab_settings.set_backup_status(_(str(exc)))
            return
        created = manifest.get("created")
        date = time.strftime("%d.%m.%Y %H:%M", time.localtime(created)) if isinstance(created, (int, float)) else "?"
        if not self._confirm_restore(date):
            return
        status = _("Checking the backup…")
        self._restore_screen = LoadingScreen(self, title=_("Restore from a backup"))
        self._restore_screen.set_status(status)
        self._restore_screen.show()
        self._run_backup_job(lambda: backup.stage_restore(Path(path), self._data_root()),
                             self._on_restore_staged, status)

    def _on_restore_staged(self, error: str) -> None:
        self._tab_settings.set_backup_status(_(error) if error else "")
        if error:
            self._restore_screen.dismiss()
            return
        self._restart_for_restore()

    def _restart_for_restore(self) -> None:
        """
        Базу не можна замінити, поки її тримають потоки цього вікна, тож копію застосовує новий запуск.
        Екран завантаження лишається, доки новий не взявся за дані: програма не зникає з екрана.
        """
        app = QApplication.instance()
        screen, pending = self._restore_screen, backup.pending_dir(self._data_root())
        screen.detach()
        self._wind_down(8.0)
        app.setQuitOnLastWindowClosed(False)
        app._main_window = None            # інакше closeEvent завершив би програму разом з екраном
        app._closing_window = self         # потоки ще живі: вікно не можна знищити до виходу
        self._session_ending = True        # незбережені зміни в полях замінить копія - не питати про них
        self.quit_app()
        if not self._start_again():
            screen.finish()
            self._tell_restore_ready()     # не вдалося запустити: далі - вручну
            app.quit()
            return
        deadline = time.monotonic() + 15.0

        def hand_over() -> None:
            if pending.exists() and time.monotonic() < deadline:
                return
            self._handover_timer.stop()
            QTimer.singleShot(700, leave)         # новий екран завантаження з'являється одразу після заміни даних

        def leave() -> None:
            screen.finish()                       # відкритий екран не дає закрити себе й скасував би вихід
            app.quit()

        self._handover_timer = QTimer(self)
        self._handover_timer.timeout.connect(hand_over)
        self._handover_timer.start(100)

    def _wind_down(self, limit_s: float) -> None:
        """Попросити колектори спинитись і дочекатись їх, не зупиняючи анімацію екрана завантаження."""
        running = [c for c in vars(self).values() if isinstance(c, BaseCollector) and c.isRunning()]
        for collector in running:
            collector.request_stop()
        deadline = time.monotonic() + limit_s
        while any(c.isRunning() for c in running) and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)

    def _start_again(self) -> bool:
        """Запустити програму знову окремим процесом (окремий метод - тести його підмінюють)."""
        process = QProcess()
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYINSTALLER_RESET_ENVIRONMENT", "1")     # новий екземпляр, а не дочірній процес цього
        process.setProcessEnvironment(environment)
        process.setProgram(sys.executable)
        if not getattr(sys, "frozen", False):
            process.setArguments(["-m", "netops"])
            process.setWorkingDirectory(str(Path(__file__).resolve().parents[2]))
        return bool(process.startDetached())

    def _ask_backup_path(self, save: bool, name: str = "") -> str:
        """Вибір файлу (окремий метод - тести його підмінюють)."""
        from PySide6.QtWidgets import QFileDialog

        kinds = _("Dead Zone backup") + f" (*{backup.SUFFIX})"
        if save:
            return QFileDialog.getSaveFileName(self, _("Create a backup"), str(Path.home() / name), kinds)[0]
        return QFileDialog.getOpenFileName(self, _("Restore from a backup"), str(Path.home()), kinds)[0]

    def _confirm_restore(self, date: str) -> bool:
        from PySide6.QtWidgets import QMessageBox

        box = QMessageBox(QMessageBox.Icon.Warning, _("Restore from a backup"),
                          _("Replace the current settings, device names and history with the backup of {date}? "
                            "The current data will be kept in the «before_restore» folder. "
                            "The router password is not in the backup and will not change.").format(date=date),
                          parent=self)
        yes = box.addButton(_("Restore"), QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(_("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is yes

    def _tell_restore_ready(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.information(self, _("Restore from a backup"),
                                _("The backup is ready. Dead Zone will close now; start it again to finish."))

    def report_restore(self, restored: Optional[bool]) -> None:
        """Чим закінчилось відновлення під час цього запуску (None - його не було)."""
        if restored is not None:
            self._lbl_status.setText(
                _("Data restored from the backup.") if restored else
                _("The backup could not be restored: the data is in use. Close all Dead Zone windows and start again."),
                EventLevel.INFO if restored else EventLevel.WARNING)

    def _apply_runtime_settings(self) -> None:
        """Застосувати пороги сповіщень і ємність WAN одразу після закриття налаштувань (F-4.8)."""
        self._warn_pct = float(self._settings.get("warn_pct", 70.0))
        self._crit_pct = float(self._settings.get("crit_pct", 90.0))
        notif = merged_config(self._settings.get("notifications"))
        self._event_engine.update_thresholds(
            warn_pct=self._warn_pct,
            crit_pct=self._crit_pct,
            debounce_n=int(self._settings.get("debounce_n", 3)),
            rtt_warn_ms=notif["rtt_warn_ms"], rtt_crit_ms=notif["rtt_crit_ms"],
            loss_warn_pct=notif["loss_warn_pct"], loss_crit_pct=notif["loss_crit_pct"],
        )
        self._apply_wan_capacity()
        self._sync_packet_capture()
        self._anomalies.samples = max(1, int(self._settings.get("anomaly_samples", 5)))
        if not self._paused:
            self._sync_analysis_collectors()
        # Інтервали опитування (F-1.7): з наступного циклу кожного колектора, без перезапуску
        self._iface_collector.interval_s = float(self._settings.get("interval_traffic_s", 1.0))
        self._ping_collector.interval_s = float(self._settings.get("interval_ping_s", 5.0))
        self._lan_scan_collector.interval_s = float(self._settings.get("interval_lan_scan_s", 60.0))
        self._tracert_interval = float(self._settings.get("interval_tracert_s", 300.0) or 300.0)
        self._traceroute_collector.interval_s = self._tracert_interval
        # Лімітне з'єднання: режим, економія трафіку, ліміт мобільних даних (і множник traceroute)
        self._data_meter.limit_mb = float(self._settings.get("mobile_data_limit_mb", 0) or 0)
        self._data_meter.warn_pct = float(self._settings.get("mobile_data_warn_pct", 80) or 80)
        if self._connection_known and not self._paused:
            self._apply_metered_policy()
        self._tab_settings.set_connection_text(self._connection_text())
        self._refresh_connection_ui()
        from netops.gui.topology import initial_percent
        self._tab_topology.set_packet_percent(initial_percent(self._settings))
        self._tab_topology.set_auto(bool(self._settings.get("packet_auto_fps", False)))
        self._apply_router_address()
        # Змінено логін роутера / вибір драйвера - підібрати драйвер заново
        if self._gateway_ip and self._driver_settings_key() != getattr(self, "_driver_key", None):
            self._start_driver_detection()

    def _setup_tray(self) -> None:
        """
        Піктограма в треї (0.4.4): меню «Відкрити / Пауза моніторингу / Вихід» і єдине місце для системних
        сповіщень (F-4.7). Без системного трея (рідко) програма працює як раніше: закриття - вихід.
        """
        self._tray = None
        self._alert_sound = AlertSound()
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self)
        tray.setIcon(self.windowIcon())
        tray.setToolTip("Dead Zone")
        menu = QMenu(self)
        self._act_tray_open = menu.addAction("", self.show_from_tray)
        self._act_tray_pause = menu.addAction("", self.toggle_pause)
        menu.addSeparator()
        self._act_tray_quit = menu.addAction("", self.quit_app)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.messageClicked.connect(self._on_tray_message_clicked)
        self._tray_menu = menu
        self._retranslate_tray()
        tray.show()
        self._tray = tray
        # Вихід з Windows або оновлення інсталятором (Restart Manager): «закривати в трей» не має цьому заважати
        QApplication.instance().commitDataRequest.connect(self._on_session_end)

    def _on_tray_message_clicked(self) -> None:
        """Натиснуто сповіщення: про новий пристрій - список незнайомих, про пристрій під наглядом - його сторінка."""
        category, node_id = getattr(self, "_tray_target", ("", ""))
        if category not in ("device_new", "device_watch"):
            return
        self.show_from_tray()
        if not self._can_leave_settings():
            return
        if category == "device_watch":
            self._on_device_activated(node_id)
        else:
            self._tabs.setCurrentWidget(self._tab_devices)
            self._tab_devices.show_unknown()

    def _on_session_end(self, _manager=None) -> None:
        self._quitting = True
        self._session_ending = True

    def _retranslate_tray(self) -> None:
        if not hasattr(self, "_act_tray_open"):
            return
        self._act_tray_open.setText(_("Open Dead Zone"))
        self._act_tray_pause.setText(_("Resume monitoring") if self._paused else _("Pause monitoring"))
        self._act_tray_quit.setText(_("Quit"))
        if self._tray is not None:
            self._tray.setToolTip("Dead Zone" + (" — " + _("monitoring paused") if self._paused else ""))

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_from_tray()

    # ------------------------------------------------------------------
    # Оновлення (core/updates.py): під час кожного запуску, а далі раз на годину дивимось, чи минула доба
    # ------------------------------------------------------------------

    def _setup_updates(self) -> None:
        self._update_checker: Optional[UpdateChecker] = None
        self._update_manual = False                 # перевірку запустив користувач з налаштувань
        self._pending_update = None                 # знайдено, поки вікно було сховане в трей
        self._update_dialog_open = False
        self._update_checked = False                # цього запуску GitHub уже відповів
        self._update_timer = QTimer(self)
        self._update_timer.timeout.connect(self._check_updates_if_due)
        self._update_timer.start(3_600_000)
        self._first_update_check = QTimer(self)     # не заважаємо екрану завантаження й привітанню
        self._first_update_check.setSingleShot(True)
        self._first_update_check.timeout.connect(self._on_first_update_check)
        self.startup_ready.connect(lambda: self._first_update_check.start(5000))
        # Запуск у трей (--minimized): вікна не видно, графіки не малюються, і startup_ready не настає
        self._first_update_check.start(60_000)

    def _on_first_update_check(self) -> None:
        if self.isVisible() and not self._startup_ready_emitted:
            self._first_update_check.start(5000)    # ще триває екран завантаження
            return
        self._check_updates_if_due()

    def _check_updates_if_due(self) -> None:
        """Перша вдала перевірка після запуску - завжди, наступні - не частіше разу на добу."""
        s = self._settings
        if (s.get("update_check_enabled", True) and s.get("setup_completed", False)
                and (not self._update_checked or updates.is_due(s.get("update_last_check", 0.0)))):
            self._start_update_check()

    def check_updates_now(self) -> None:
        """Кнопка «Перевірити зараз»: показує й пропущену версію."""
        self._update_manual = True
        self._tab_settings.set_update_status(_("Checking for updates…"), busy=True)
        self._start_update_check()

    def _start_update_check(self) -> None:
        if self._update_checker is not None or self._update_dialog_open:
            if self._update_checker is None:        # вікно оновлення вже на екрані
                self._finish_update_check("")
            return
        self._update_checker = UpdateChecker()
        self._update_checker.finished.connect(self._on_update_checked)
        self._update_checker.failed.connect(self._on_update_check_failed)
        self._update_checker.start()

    def _finish_update_check(self, status: str) -> bool:
        """Завершити перевірку; True - її запускав користувач."""
        manual, self._update_manual = self._update_manual, False
        self._update_checker = None
        if manual:
            self._tab_settings.set_update_status(status)
        return manual

    def _on_update_check_failed(self) -> None:
        self._finish_update_check(_("Could not check for updates. Try again later."))

    def _on_update_checked(self, release) -> None:
        self._update_checked = True
        self._settings.set("update_last_check", time.time())
        self._settings.save()
        if release is None:
            self._finish_update_check(_("You have the latest version ({version}).").format(version=__version__))
            return
        status = _("Version {version} is available.").format(version=release.version)
        manual = self._finish_update_check(status)
        if not manual and release.version == self._settings.get("update_skipped_version", ""):
            return
        if self.isVisible():
            self._show_update_dialog(release)
            return
        self._pending_update = release              # вікно в треї: сповіщення, а вибір - коли його відкриють
        if self._tray is not None:
            self._tray_message(status, QSystemTrayIcon.MessageIcon.Information, 8000)

    def _show_update_dialog(self, release) -> None:
        self._pending_update = None
        self._update_dialog_open = True
        dialog = UpdateDialog(release, self)
        dialog.skipped.connect(self._on_update_skipped)
        dialog.installer_started.connect(self.quit_app)
        dialog.finished.connect(self._on_update_dialog_closed)
        dialog.open()

    def _on_update_dialog_closed(self, _result: int) -> None:
        self._update_dialog_open = False

    def _on_update_skipped(self, version: str) -> None:
        self._settings.set("update_skipped_version", version)
        self._settings.save()

    def show_from_tray(self) -> None:
        """Показати вікно (з трея або після запуску з --minimized)."""
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        if self._pending_update is not None:
            self._show_update_dialog(self._pending_update)

    def toggle_pause(self) -> None:
        """Пауза моніторингу: колектори зупиняються, інтервали історії доступності закриваються."""
        if self._paused:
            self._paused = False
            self._start_collectors()
            if self._driver_collector is None:
                self._start_driver_detection()
            self._sync_packet_capture()
            if self._router_collector is not None:
                self._router_collector.start_collecting()
            if self._probe_on_resume:
                self._probe_on_resume = False
                self._on_probe_router()
        else:
            self._paused = True
            self._stop_collectors()
            self._db.close_presence()
            self._lbl_status.setText(_("Monitoring paused"))
        self._retranslate_tray()

    def quit_app(self) -> None:
        """Справжній вихід (пункт «Вихід» у треї): закриття вікна вже не ховає програму в трей."""
        self._quitting = True
        self.close()

    def _notification_policy(self) -> NotificationPolicy:
        return NotificationPolicy(self._settings.get("notifications"),
                                  bool(self._settings.get("notify_only_unknown_devices", False)))

    def _notify_tray(self, event: Event) -> None:
        """
        Єдине місце для системних сповіщень. Що спливає, вирішує NotificationPolicy: режим типу події,
        тихі години, «лише про незнайомі пристрої» (у журнал подія пишеться незалежно від цього).
        """
        tray = getattr(self, "_tray", None)
        if tray is None:
            return
        trusted = self._graph.is_trusted(event.obj_id)
        if not self._notification_policy().should_popup(event, trusted=trusted):
            return
        if event.level == EventLevel.CRITICAL:
            icon = QSystemTrayIcon.MessageIcon.Critical
        elif event.level == EventLevel.WARNING:
            icon = QSystemTrayIcon.MessageIcon.Warning
        else:
            icon = QSystemTrayIcon.MessageIcon.Information
        self._tray_message(render_msg(event.description), icon, 6000, event.level)
        self._tray_target = (category_of(event), event.obj_id)

    def _tray_message(self, text: str, icon, msecs: int, level: Optional[EventLevel] = None) -> None:
        """Сповіщення з вибраним звуком: власний (лише для попереджень і критичних), Windows або без звуку."""
        self._tray_target = ("", "")
        sound = merged_config(self._settings.get("notifications"))["sound"]
        if sound == SOUND_WINDOWS or not tray_notify.show_silent("Dead Zone", text, icon):
            self._tray.showMessage("Dead Zone", text, icon, msecs)      # зі стандартним звуком
        elif sound == SOUND_DEADZONE and level is not None:
            self._alert_sound.play(level)

    @Slot(object)
    def _on_ping_metric_alerts(self, metric: Metric) -> None:
        """RTT і втрати кожної цілі ping -> пороги затримки/втрат (EventEngine.check_metric) і відмова каналів."""
        self._event_engine.check_metric(metric)
        self._check_link_failures(metric)
        if self._settings.get("anomaly_enabled", True):
            self._anomalies.check(metric.id, "rtt", metric.rtt_ms, metric.ts)
            self._anomalies.check(metric.id, "loss", metric.loss_pct, metric.ts)

    def _check_link_failures(self, metric: Metric) -> None:
        """
        Відмова й відновлення каналів (F-2.4, F-4.3, F-4.4, версія 0.4.5):
        * «шлюз → цей ПК» - шлюз не відповідає на жоден ping (100 % втрат) debounce_n циклів поспіль;
        * WAN - шлюз відповідає, а DNS і зовнішній вузол ні.
        Без відповіді шлюзу стан інтернету невідомий (не оцінюється). Точка доступу телефону, яка
        може не відповідати на ping, відмовою шлюзу не вважається.
        """
        label = metric.id.split(":", 1)[-1]
        self._ping_loss[label] = 100.0 if metric.loss_pct is None else float(metric.loss_pct)
        if label == "gateway" and self._gateway_ip and not self._connection.hotspot:
            gw = self._gateway_ip
            state = self._event_engine.check_reachability(
                "gateway", self._ping_loss[label] < 100.0,
                lambda up: Event(level=EventLevel.INFO if up else EventLevel.CRITICAL,
                                 event_type=EventType.LINK_UP if up else EventType.LINK_DOWN, obj_id=gw,
                                 description=encode_msg("ev_gw_up" if up else "ev_gw_down", ip=gw)))
            self_id = self._self_node_id()
            if state is not None and self._graph.gateway_id and self_id:
                self._set_link_down(f"lan:{self._graph.gateway_id}->{self_id}", not state)
        # Оцінюється раз на цикл ping (ціль external іде останньою), щоб debounce рахував цикли
        if label == "external" and "dns" in self._ping_loss:
            if self._event_engine.reachability("gateway") is False:
                return                       # без шлюзу інтернет недосяжний за визначенням
            if "gateway" in self._ping_collector.targets and self._ping_loss.get("gateway", 100.0) >= 100.0:
                return
            reachable = min(self._ping_loss["dns"], self._ping_loss["external"]) < 100.0
            state = self._event_engine.check_reachability(
                "wan", reachable,
                lambda up: Event(level=EventLevel.INFO if up else EventLevel.CRITICAL,
                                 event_type=EventType.LINK_UP if up else EventType.LINK_DOWN, obj_id="wan",
                                 description=encode_msg("ev_wan_up" if up else "ev_wan_down")))
            wan = self._graph.wan_link_id()
            if state is not None and wan:
                self._set_link_down(wan, not state)

    def _set_link_down(self, link_id: str, down: bool) -> None:
        if self._graph.set_link_down(link_id, down, self._warn_pct, self._crit_pct):
            self._tab_topology.on_devices_found(self._graph.get_all_nodes())

    def _on_event(self, event: Event, popup: bool = True) -> None:
        """Callback з EventEngine -> зберегти в БД, оновити вкладку подій і системне повідомлення."""
        if not self._notification_policy().should_log(event):
            return   # тип події вимкнено в налаштуваннях
        self._db.insert_event(event)
        self._tab_events.add_event(event)
        # Рішення, чи спливати, - у _notify_tray (у т.ч. INFO-події про незнайомі пристрої)
        if popup:
            self._notify_tray(event)

    # ------------------------------------------------------------------
    # Нові й повернені пристрої
    # ------------------------------------------------------------------

    _MANY_NEW = 3        # більше нових пристроїв одразу - одне спільне сповіщення замість низки

    def _offline_ids(self) -> set:
        """
        Пристрої, що цього сеансу вже були в мережі й зникли. Відновлені з бази після запуску теж офлайн,
        але їхня поява - не «повернення», інакше кожен запуск писав би подію про кожен пристрій.
        """
        return {n.id for n in self._graph.get_all_nodes() if n.state == NodeState.OFFLINE and n.id in self._seen_online}

    def _announce_devices(self) -> None:
        """Події про нові й повернені пристрої, накопичені швидкими результатами та повним сканом."""
        back, new = self._pending_back - self._pending_new, self._pending_new
        self._pending_back, self._pending_new = set(), set()
        nodes = {i: self._graph.get_node(i) for i in back | new}
        nodes = {i: n for i, n in nodes.items() if n is not None}
        for node_id in back & set(nodes):
            if self._graph.is_watched(node_id):
                continue                            # про нього повідомляє стеження, і раніше
            self._on_event(Event(level=EventLevel.INFO, event_type=EventType.NODE_ONLINE, obj_id=node_id,
                                 description=encode_msg("ev_device_back", name=nodes[node_id].display_name())))
        new = [i for i in nodes if i in new and i != self._graph.gateway_id
               and not (nodes[i].extra or {}).get("is_self")]
        # Перший скан на цьому комп'ютері: нові всі, тож замість десятків сповіщень - одне
        single = self._known_lan and len(new) <= self._MANY_NEW
        night = self._is_night()
        for node_id in new:
            node = nodes[node_id]
            match_id = self._graph.possible_match(node_id)
            match_node = self._graph.get_node(match_id) if match_id else None
            code = "ev_device_new_night" if night else "ev_device_new"
            params = {"name": node.display_name(), "vendor": node.vendor or VENDOR_UNKNOWN}
            if match_node is not None:
                code += "_hint"
                params["match"] = match_node.display_name()
            self._on_event(Event(level=EventLevel.WARNING, event_type=EventType.NODE_DISCOVERED, obj_id=node_id,
                                 description=encode_msg(code, **params)), popup=single)
        if new and not single:
            self._notify_tray(Event(level=EventLevel.WARNING, event_type=EventType.NODE_DISCOVERED, obj_id="",
                                    description=encode_msg("ev_devices_new_many", n=str(len(new)))))

    @Slot(object)
    def _on_devices_found(self, nodes: list) -> None:
        """
        LAN-пристрої виявлено -> оновити граф, топологію, дашборд.
        Генерує події NODE_DISCOVERED для нових та NODE_OFFLINE для зниклих.
        """
        from netops.core.models import Event, EventLevel, EventType

        previously_offline = self._offline_ids()
        # Побудувати топологію через NetworkGraph (виявить нових та офлайн)
        new_ids, offline_ids = self._graph.build_topology_from_lan(
            nodes, gateway_ip=self._gateway_ip
        )

        # Зберегти у БД об'єднані вузли графа (давніша модель тощо), але без перевизначень користувача:
        # ті живуть лише в device_overrides
        for node in nodes:
            self._db.upsert_node(self._graph.get_node_for_storage(node.id) or node)

        # Історія доступності: інтервали онлайн лише для пристроїв LAN (без хопів, «Інтернету», what-if)
        self._db.update_presence(
            n.id for n in self._graph.get_all_nodes()
            if n.state == NodeState.ONLINE and not n.is_virtual
            and n.node_type not in (NodeType.HOP, NodeType.INTERNET)
        )

        current_ids = {node.id for node in nodes}
        self._pending_new.update(new_ids)
        self._pending_back.update(previously_offline & current_ids)
        self._seen_online.update(current_ids)
        new_count = len(self._pending_new)
        self._announce_devices()
        self._known_lan = True

        # Генерувати події для зниклих пристроїв
        for node_id in offline_ids:
            node = self._graph.get_node(node_id)
            if node:
                # Persist the state transition as well as the event so the
                # database does not keep showing this node as online.
                self._db.upsert_node(self._graph.get_node_for_storage(node_id) or node)
                if self._graph.is_watched(node_id):
                    continue                        # про нього вже повідомило стеження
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
        self._tab_settings.set_device_count(online_count)
        self._lbl_status.setText(
            _("Found {n} devices on the LAN").format(n=len(nodes))
            + (_(" (+{n} new)").format(n=new_count) if new_count else "")
            + (_(" ({n} offline)").format(n=len(offline_ids)) if offline_ids else "")
        )
        self._topology_step_done("lan")

    @Slot(object)
    def _on_router_clients(self, data: dict) -> None:
        """Клієнти з роутера (драйвер) -> підтверджені зв'язки у графі, БД і топології; сигнал LTE -> сайдбар."""
        if data.get("mobile"):
            self._on_mobile_signal(data["mobile"])
        if "clients" not in data:
            return                       # цикл лише сигналу мобільної мережі
        clients = data.get("clients", [])
        self._pending_new.update(self._graph.apply_router_clients(clients, source=data.get("source", "snmp")))
        # Про нові повідомить найближчий повний скан: він дасть імена й виробників
        self._client_traffic.update(clients)          # трафік пристроїв (драйвери з CLIENT_TRAFFIC, 0.4.6)
        for c in clients:
            node = self._graph.get_node_for_storage(str(c.get("mac", "")).upper())
            if node is not None:
                self._db.upsert_node(node)
        self._tab_topology.on_devices_found(self._graph.get_all_nodes())
        from netops.collectors.router.drivers.registry import driver_class
        cls = driver_class(data.get("source", ""))
        self._lbl_status.setText(_("Router ({driver}): {n} clients").format(
            driver=cls.title if cls else data.get("source", ""), n=len(clients)))

    @Slot(object)
    def _on_devices_partial(self, nodes: list) -> None:
        """Швидкий результат ARP (MAC + виробник) -> граф і топологія без лічильника пропусків."""
        ids = {n.id for n in nodes}
        self._pending_back.update(self._offline_ids() & ids)
        new_ids, _offline = self._graph.build_topology_from_lan(
            nodes, gateway_ip=self._gateway_ip, count_misses=False)
        self._pending_new.update(new_ids)
        self._seen_online.update(ids)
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
        self._aggregate_if_due()
        self._sync_watch()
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
        self._sync_watch()
        self._watch_collector.start_collecting()
        self._lan_scan_collector.start_collecting()
        self._traceroute_collector.start_collecting()
        if self._driver_collector is not None:
            self._driver_collector.start_collecting()
        if self._dhcp_sniffer is not None:
            self._dhcp_sniffer.start_sniffing()
        self._connection_monitor.start_collecting()
        self._sync_analysis_collectors()
        if self._connection_known:
            self._apply_metered_policy(announce=False)    # speedtest - лише на безлімітному з'єднанні
        self._lbl_status.setText(_("Collectors running"))

    def _stop_collectors(self) -> None:
        self._watch_collector.request_stop()        # його цикл найдовший - хай завершується, поки спиняються інші
        self._iface_collector.stop_collecting()
        self._ping_collector.stop_collecting()
        self._lan_scan_collector.stop_collecting()
        self._traceroute_collector.stop_collecting()
        if self._driver_collector is not None:
            self._driver_collector.stop_collecting()
        if self._dhcp_sniffer is not None:
            self._dhcp_sniffer.stop_sniffing()
        if self._driver_thread is not None and self._driver_thread.isRunning():
            self._driver_thread.cancelled = True
            self._driver_thread.wait(8000)
        if self._speedtest_collector is not None:
            self._speedtest_collector.stop_collecting()
        self._watch_collector.stop_collecting()
        self._connection_monitor.stop_collecting()
        self._wifi_collector.stop_collecting()
        self._dns_collector.stop_collecting()
        self._data_meter.flush()
        self._data_meter.reset_clock()
        if self._capture is not None:
            self._capture.stop_capture()
        if self._router_collector is not None:
            self._router_collector.stop_collecting()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def _confirm_close(self) -> bool:
        """Хрестик вікна або «Вихід» з незбереженими налаштуваннями: спитати користувача."""
        if self._session_ending or not self._tab_settings.has_unsaved_changes():
            return True
        if not self.isVisible() or self.isMinimized():     # «Вихід» з трея: спершу показати, про що мова
            self.showNormal()
            self.raise_()
            self.activateWindow()
        self._tabs.setCurrentWidget(self._tab_settings)
        return self._tab_settings.confirm_leave()

    def closeEvent(self, event) -> None:
        if not self._confirm_close():
            self._quitting = False
            event.ignore()
            return
        # «Закривати в трей»: вікно ховається, моніторинг і сповіщення тривають (вихід - з меню трея)
        tray = getattr(self, "_tray", None)
        if not self._quitting and tray is not None and bool(self._settings.get("close_to_tray", False)):
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._tray_message(_("Dead Zone keeps monitoring in the tray. "
                                     "Use the tray menu to quit."),
                                   QSystemTrayIcon.MessageIcon.Information, 4000)
            return
        self._status_timer.stop()
        self._update_timer.stop()
        self._first_update_check.stop()
        self._probe_queued = None
        self._tab_dashboard.close_chart_windows()
        self._stop_collectors()
        for collector in list(self._retired):
            collector.wait(10_000)
        if self._probe_thread is not None and self._probe_thread.isRunning():
            self._probe_thread.quit()
            self._probe_thread.wait(2000)
        if self._backup_thread is not None and self._backup_thread.isRunning():
            self._backup_thread.wait(60_000)        # обірваний запис лишив би неповну копію
        self._db.close_presence()
        self._db.close()
        self._settings.save()
        if tray is not None:
            tray.hide()   # інакше піктограма «висить» у треї до наведення мишки
        super().closeEvent(event)
        # Вікно могло бути приховане в трей або запущене з --minimized (quitOnLastWindowClosed вимкнено
        # чи не спрацює) - повне закриття головного вікна завершує програму явно
        app = QApplication.instance()
        if app is not None and getattr(app, "_main_window", None) is self:
            app.quit()

    # ------------------------------------------------------------------
    # Gateway detection (з фільтрацією віртуальних адаптерів)
    # ------------------------------------------------------------------

    @staticmethod
    def _detect_physical_gateway() -> str:
        """IP фізичного шлюзу (спільна реалізація в core.netutil)."""
        return detect_physical_gateway() or ""
