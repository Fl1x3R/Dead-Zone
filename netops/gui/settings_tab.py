"""
gui/settings_tab.py
===================
Сторінка налаштувань Dead Zone (вбудована в головне вікно, як Дашборд чи Топологія; не окреме вікно).
Містить:
  - Вибір мови інтерфейсу (Українська / English)
  - Зондування роутера (перевірка зв'язку, статус методу HTTP/UPnP/SNMP)
  - Інтервали збору даних
  - Пороги сповіщень, ємність WAN, speedtest, захоплення пакетів, SNMP community

Відкривається кнопкою ⚙ у верхній смузі. Зміни (зокрема мова) записуються лише кнопкою «Зберегти»:
поки є незбережені, вона пульсує, а вихід зі сторінки чи закриття вікна питає, що з ними робити
(confirm_leave). Коліщатко мишки гортає сторінку й ніколи не змінює значень (_WheelGuard).
"""

from __future__ import annotations

from typing import Any, Dict

from PySide6.QtCore import QEvent, QObject, Qt, QTime, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractSlider, QAbstractSpinBox, QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QScrollArea, QScrollBar, QSlider, QSpinBox, QTimeEdit, QVBoxLayout, QWidget,
)

from netops.config.settings import Settings
from netops.core import autostart, sounds
from netops.core.models import EventLevel
from netops.core.notify_policy import (
    CATEGORIES, MODE_LOG, MODE_OFF, MODE_POPUP, SOUND_DEADZONE, SOUND_OFF, SOUND_WINDOWS, merged_config,
)
from netops.gui.animations import LiquidToggle, PulseButton
from netops.gui.setup_screen import PRIMARY_LANGUAGES, OtherLanguagesCombo
from netops.gui.theme import ICONS_DIR, Fonts
from netops.i18n import N_, _, current_language, set_language

_MAX_CONTENT_WIDTH = 760   # на широких вікнах форма не розтягується на весь екран

# Типи подій у блоці «Сповіщення» (ключі - категорії core/notify_policy.py)
_CATEGORY_LABELS = {
    "device_new":     N_("New device:"),
    "device_online":  N_("Device back online:"),
    "device_offline": N_("Device lost:"),
    "link_load":      N_("Link load:"),
    "latency":        N_("High latency:"),
    "loss":           N_("Packet loss:"),
    "data_usage":     N_("Mobile data limit:"),
    "anomaly":        N_("Unusual activity:"),
    "speedtest":      N_("Capacity measured:"),
    "system":         N_("System messages:"),
}
_MODE_LABELS = (
    (MODE_POPUP, N_("Notification")),
    (MODE_LOG,   N_("Journal only")),
    (MODE_OFF,   N_("Off")),
)
_SOUND_LABELS = (
    (SOUND_DEADZONE, "Dead Zone"),            # власна назва не перекладається
    (SOUND_WINDOWS,  N_("Windows default")),
    (SOUND_OFF,      N_("No sound")),
)


def _spin_buttons_style() -> str:
    """Кнопки +/- лічильників і стрілки випадних списків без темної обводки: лише трикутники."""
    up, down = (ICONS_DIR / "scroll_up.png").as_posix(), (ICONS_DIR / "scroll_down.png").as_posix()
    both = "QSpinBox::{0}, QTimeEdit::{0}"
    return (
        "QSpinBox, QTimeEdit { padding-right: 44px; }"
        f"{both.format('up-button')} {{ subcontrol-origin: border; subcontrol-position: center right; right: 22px;"
        f" width: 18px; height: 18px; border: none; border-radius: 4px; background: transparent; }}"
        f"{both.format('down-button')} {{ subcontrol-origin: border; subcontrol-position: center right; right: 3px;"
        f" width: 18px; height: 18px; border: none; border-radius: 4px; background: transparent; }}"
        f"{both.format('up-button:hover')}, {both.format('down-button:hover')} {{ background: rgba(138, 15, 15, 120); }}"
        f"{both.format('up-arrow')} {{ image: url({up}); width: 10px; height: 10px; }}"
        f"{both.format('down-arrow')} {{ image: url({down}); width: 10px; height: 10px; }}"
        # випадні списки: кнопка зі стрілкою без окремої темної рамки
        "QComboBox { padding-right: 26px; }"
        "QComboBox::drop-down { subcontrol-origin: border; subcontrol-position: center right; right: 3px;"
        " width: 20px; height: 20px; border: none; border-radius: 4px; background: transparent; }"
        f"QComboBox::down-arrow {{ image: url({down}); width: 10px; height: 10px; }}"
    )


class _WheelGuard(QObject):
    """Коліщатко над полем не змінює значення, а йде далі до сторінки й гортає її."""

    def protect(self, root: QWidget) -> None:
        for cls in (QAbstractSpinBox, QComboBox, QAbstractSlider):
            for widget in root.findChildren(cls):
                if isinstance(widget, QScrollBar):
                    continue                                    # смуги прокрутки гортаються як завжди
                widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)   # без фокусу від коліщатка
                widget.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()             # не прийнято - Qt передає подію батьківському віджету
            return True
        return False


class SettingsTab(QWidget):
    """Сторінка налаштувань програми."""

    language_changed = Signal(str)
    probe_requested = Signal()
    update_check_requested = Signal()
    saved = Signal()            # значення збережено й мають бути застосовані (пороги, ємність, захоплення)

    def __init__(self, gateway_ip: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsPage")
        self._settings = Settings.instance()
        self._gateway_ip = gateway_ip

        self._tr_widgets: list = []   # (віджет, msgid тексту, msgid підказки) для перемикання мови
        self._probe_method = str(self._settings.get("router_method", "") or "")
        self._probe_busy = False
        self._reset_done = False      # показано повідомлення про скидання (для перекладу)
        self._setup_ui()
        self._apply_style()
        self._load_values()
        self._wheel_guard = _WheelGuard(self)
        self._wheel_guard.protect(self._content)
        self._watch_edits()

    # ------------------------------------------------------------------
    # Переклад віджетів
    # ------------------------------------------------------------------

    def _reg(self, widget, text: str, tip: str = ""):
        """Запам'ятати віджет, щоб перекласти його при зміні мови, і одразу задати текст."""
        self._tr_widgets.append((widget, text, tip))
        self._apply_text(widget, text, tip)
        return widget

    @staticmethod
    def _apply_text(widget, text: str, tip: str = "") -> None:
        if isinstance(widget, QGroupBox):
            widget.setTitle(_(text))
        else:
            widget.setText(_(text))
        if tip:
            widget.setToolTip(_(tip))

    def retranslate_ui(self) -> None:
        for widget, text, tip in self._tr_widgets:
            self._apply_text(widget, text, tip)
        self._refresh_probe_status()
        self._update_lang_buttons()
        self._fill_mode_combos()
        self._fill_driver_combo()
        self._fill_metered_combo()
        self._refresh_driver_status()
        self._retranslate_autostart()
        self._refresh_secrets_label()
        self._lbl_updates.setText("")
        if self._lbl_saved.text():
            self._lbl_saved.setText(
                _("Settings were reset. The language menu will appear at the next start.")
                if self._reset_done else _("Settings saved"))

    # ------------------------------------------------------------------
    # Драйвер роутера (0.4.4)
    # ------------------------------------------------------------------

    def _build_driver_controls(self, lyt) -> None:
        """Логін роутера, вибір драйвера, дозвіл експериментальних драйверів і стан драйвера."""
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.addWidget(self._reg(QLabel(), N_("Router login:"),
                                 N_("Used only to read the client list from the router. "
                                    "Stored in Windows Credential Manager.")), 0, 0)
        self._txt_router_user = QLineEdit()
        self._txt_router_user.setPlaceholderText("admin")
        grid.addWidget(self._txt_router_user, 0, 1)
        grid.addWidget(self._reg(QLabel(), N_("Password:")), 1, 0)
        self._txt_router_pass = QLineEdit()
        self._txt_router_pass.setEchoMode(QLineEdit.EchoMode.Password)
        grid.addWidget(self._txt_router_pass, 1, 1)
        grid.addWidget(self._reg(QLabel(), N_("Router driver:")), 2, 0)
        self._cmb_driver = QComboBox()
        grid.addWidget(self._cmb_driver, 2, 1)
        grid.setColumnStretch(1, 1)
        lyt.addLayout(grid)
        self._fill_driver_combo()

        self._chk_experimental = self._reg(
            QCheckBox(), N_("Allow experimental drivers (TP-Link, Mercusys, Xiaomi, D-Link, Cudy, Huawei, ZTE, ASUS, NETGEAR, Tenda)"),
            N_("These drivers use unofficial web interfaces. They only read data and turn themselves off "
               "after the first error."))
        lyt.addWidget(self._chk_experimental)
        self._chk_dhcp = self._reg(
            QCheckBox(), N_("Learn device names from DHCP requests (requires Npcap)"),
            N_("Devices announce their name when they join the network. Dead Zone only listens; "
               "it works with any router."))
        lyt.addWidget(self._chk_dhcp)

        self._lbl_driver_status = QLabel()
        self._lbl_driver_status.setWordWrap(True)
        self._lbl_driver_status.setStyleSheet("color: #737373; font-size: 11px;")
        lyt.addWidget(self._lbl_driver_status)
        self._driver_statuses = []        # None - перевіряється, [] - ще не перевірявся
        self._refresh_driver_status()

    def _fill_driver_combo(self) -> None:
        from netops.collectors.router.drivers.registry import DRIVER_CLASSES

        current = self._cmb_driver.currentData() or self._settings.get("router_driver_mode", "auto")
        self._cmb_driver.blockSignals(True)
        self._cmb_driver.clear()
        self._cmb_driver.addItem(_("Automatic"), "auto")
        for cls in DRIVER_CLASSES:
            self._cmb_driver.addItem(cls.title + (_(" (experimental)") if cls.experimental else ""), cls.name)
        self._cmb_driver.addItem(_("Off"), "off")
        self._cmb_driver.setCurrentIndex(max(self._cmb_driver.findData(current), 0))
        self._cmb_driver.blockSignals(False)

    def set_driver_status(self, statuses) -> None:
        """Стани драйверів від головного вікна: None - перевіряється, список DriverStatus - результат."""
        self._driver_statuses = statuses
        self._refresh_driver_status()

    def _refresh_driver_status(self) -> None:
        from netops.collectors.router.drivers.registry import ACTIVE, DISABLED, NO_DRIVER_HINT, NOT_DETECTED

        statuses = self._driver_statuses
        if statuses is None:
            self._lbl_driver_status.setText(_("⟳ Looking for a router driver…"))
            return
        if not statuses:
            self._lbl_driver_status.setText(
                _("Router driver is off.") if self._settings.get("router_driver_mode") == "off" else "")
            return
        active = [s for s in statuses if s.state == ACTIVE]
        if active:
            self._lbl_driver_status.setText("✓ " + active[-1].describe())
            return
        # Лише стани, що щось пояснюють: «вимкнено» - тільки для драйвера, який упізнав цей роутер
        useful = [s.describe() for s in statuses if s.detected or s.state not in (NOT_DETECTED, DISABLED)]
        lines = [_("No router driver works.")] + useful + [_(NO_DRIVER_HINT)]
        self._lbl_driver_status.setText("\n".join(lines))

    def _secret_values(self) -> Dict[str, str]:
        return {"snmp_community": self._snmp_value(),
                "router_username": self._txt_router_user.text().strip(),
                "router_password": self._txt_router_pass.text()}

    def _refresh_probe_status(self) -> None:
        if self._probe_busy:
            self._lbl_probe_status.setText(_("⟳ Probing…"))
        else:
            method = self._probe_method or _("not detected")
            self._lbl_probe_status.setText(_("Method: {method}").format(method=method))

    # ------------------------------------------------------------------
    # Побудова інтерфейсу
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll, stretch=1)

        page = QWidget()
        page.setObjectName("settingsScrollContent")
        scroll.setWidget(page)
        page_lyt = QHBoxLayout(page)
        page_lyt.setContentsMargins(24, 20, 24, 20)
        page_lyt.addStretch(1)

        content = self._content = QWidget()
        content.setMaximumWidth(_MAX_CONTENT_WIDTH)
        page_lyt.addWidget(content, stretch=100)
        page_lyt.addStretch(1)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)

        # Заголовок сторінки
        title_lbl = self._reg(QLabel(), N_("SYSTEM SETTINGS"))
        title_lbl.setFont(QFont(Fonts.BODY, 14, QFont.Weight.Bold))
        title_lbl.setStyleSheet("color: #969696; letter-spacing: 1px;")
        layout.addWidget(title_lbl)

        # ── Розділ: Мова інтерфейсу ───────────────────────────────────────
        grp_lang = self._reg(QGroupBox(), N_("Interface language"))
        grp_lang.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt_lang = QHBoxLayout(grp_lang)

        self._lang_toggle = LiquidToggle(PRIMARY_LANGUAGES, current_language())
        self._lang_toggle.selected.connect(self._select_lang)
        lyt_lang.addWidget(self._lang_toggle, stretch=3)
        self._cmb_lang = OtherLanguagesCombo()
        self._cmb_lang.language_chosen.connect(self._select_lang)
        lyt_lang.addWidget(self._cmb_lang, stretch=1)
        layout.addWidget(grp_lang)

        # ── Розділ: Зондування роутера ────────────────────────────────────
        grp_router = self._reg(QGroupBox(), N_("Gateway / Router"))
        grp_router.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt_router = QVBoxLayout(grp_router)
        lyt_router.setSpacing(8)

        row_gw = QHBoxLayout()
        lbl_gw = self._reg(QLabel(), N_("Router IP:"))
        lbl_gw.setMinimumWidth(90)
        row_gw.addWidget(lbl_gw)
        self._txt_gw = QLineEdit()
        self._txt_gw.setPlaceholderText("192.168.1.1")
        self._txt_gw.setMinimumWidth(180)
        self._txt_gw.setFixedHeight(36)
        row_gw.addWidget(self._txt_gw, stretch=1)
        lyt_router.addLayout(row_gw)

        # Статус методу + кнопка — у двох окремих рядках для запобігання врізання
        self._lbl_probe_status = QLabel()
        self._refresh_probe_status()
        self._lbl_probe_status.setStyleSheet("color: #737373; font-size: 11px;")
        self._lbl_probe_status.setWordWrap(True)
        lyt_router.addWidget(self._lbl_probe_status)

        row_probe = QHBoxLayout()
        row_probe.addStretch()
        self._btn_probe = self._reg(QPushButton(), N_("Probe now"))
        self._btn_probe.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_probe.setObjectName("btnProbeAction")
        self._btn_probe.setMinimumWidth(190)
        self._btn_probe.setMinimumHeight(36)
        self._btn_probe.clicked.connect(self._on_probe_click)
        row_probe.addWidget(self._btn_probe)
        lyt_router.addLayout(row_probe)
        self._build_driver_controls(lyt_router)

        layout.addWidget(grp_router)

        # ── Розділ: Інтервали опитування ─────────────────────────────────
        grp_intervals = self._reg(QGroupBox(), N_("Polling intervals (seconds)"))
        grp_intervals.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt_intervals = QHBoxLayout(grp_intervals)

        lyt_intervals.addWidget(self._reg(QLabel(), N_("Traffic:")))
        self._spn_traffic = QSpinBox()
        self._spn_traffic.setRange(1, 60)
        lyt_intervals.addWidget(self._spn_traffic)

        lyt_intervals.addWidget(self._reg(QLabel(), N_("Ping:")))
        self._spn_ping = QSpinBox()
        self._spn_ping.setRange(1, 60)
        lyt_intervals.addWidget(self._spn_ping)

        # LAN-скан і маршрут (F-1.7, версія 0.4.5)
        lyt_intervals.addWidget(self._reg(QLabel(), N_("LAN scan:")))
        self._spn_lan = QSpinBox()
        self._spn_lan.setRange(30, 600)
        self._spn_lan.setSingleStep(10)
        lyt_intervals.addWidget(self._spn_lan)

        lyt_intervals.addWidget(self._reg(QLabel(), N_("Route:"),
                                          N_("Route tracing to the internet. On a metered connection it runs "
                                             "less often.")))
        self._spn_route = QSpinBox()
        self._spn_route.setRange(60, 3600)
        self._spn_route.setSingleStep(60)
        lyt_intervals.addWidget(self._spn_route)
        lyt_intervals.addStretch()

        layout.addWidget(grp_intervals)

        # ── Розділ: Сповіщення та канали (F-4.8, F-1.6) ──────────────────
        grp_alerts = self._reg(QGroupBox(), N_("Alerts and links"))
        grp_alerts.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt_alerts = QVBoxLayout(grp_alerts)
        lyt_alerts.setSpacing(8)

        row_thr = QHBoxLayout()
        row_thr.addWidget(self._reg(QLabel(), N_("Warning, %:")))
        self._spn_warn = QSpinBox()
        self._spn_warn.setRange(1, 99)
        row_thr.addWidget(self._spn_warn)
        row_thr.addWidget(self._reg(QLabel(), N_("Critical, %:")))
        self._spn_crit = QSpinBox()
        self._spn_crit.setRange(2, 100)
        row_thr.addWidget(self._spn_crit)
        row_thr.addWidget(self._reg(QLabel(), N_("After N samples:")))
        self._spn_debounce = QSpinBox()
        self._spn_debounce.setRange(1, 10)
        row_thr.addWidget(self._spn_debounce)
        row_thr.addStretch()
        lyt_alerts.addLayout(row_thr)

        row_wan = QHBoxLayout()
        row_wan.addWidget(self._reg(QLabel(), N_("WAN capacity, Mbps (0 = measure):")))
        self._spn_wan = QSpinBox()
        self._spn_wan.setRange(0, 100000)
        row_wan.addWidget(self._spn_wan)
        row_wan.addStretch()
        lyt_alerts.addLayout(row_wan)

        self._chk_speedtest = self._reg(QCheckBox(), N_("Measure link capacity (test download once an hour)"))
        lyt_alerts.addWidget(self._chk_speedtest)

        self._chk_anomaly = self._reg(
            QCheckBox(), N_("Warn about unusual latency, loss and traffic for this hour"),
            N_("Compared with the same hours of the last four weeks; needs a few days of history."))
        lyt_alerts.addWidget(self._chk_anomaly)
        self._chk_wifi = self._reg(
            QCheckBox(), N_("Check Wi-Fi channels around and the signal of this PC"),
            N_("Uses netsh. Windows 11 may require location access for the scan."))
        lyt_alerts.addWidget(self._chk_wifi)
        self._chk_dns = self._reg(
            QCheckBox(), N_("Compare the router DNS with public DNS servers"),
            N_("Once an hour, a few DNS requests to the router, 1.1.1.1 and 8.8.8.8."))
        lyt_alerts.addWidget(self._chk_dns)

        row_iperf = QHBoxLayout()
        row_iperf.addWidget(self._reg(
            QLabel(), N_("iperf3 server (optional):"),
            N_("If iperf3.exe is installed (in PATH) and a server is set, capacity is measured with iperf3: "
               "download and upload. Format: host or host:port.")))
        self._txt_iperf = QLineEdit()
        self._txt_iperf.setPlaceholderText("iperf.example.net:5201")
        row_iperf.addWidget(self._txt_iperf, stretch=1)
        lyt_alerts.addLayout(row_iperf)

        self._chk_capture = self._reg(
            QCheckBox(),
            N_("Real packet capture on this PC for the animation and the protocol breakdown (requires Npcap)"),
            N_("Only packet headers of this PC are read (addresses, protocol, size); content is never read.\n"
               "Requires scapy and the Npcap driver; running as administrator may be needed."),
        )
        lyt_alerts.addWidget(self._chk_capture)

        row_div = QHBoxLayout()
        row_div.addWidget(self._reg(QLabel(), N_("Packets shown on the topology:"),
                                    N_("Share of packets shown in the topology animation. "
                                       "Lower the value when the network is busy and the diagram lags.")))
        self._sld_divisor = QSlider(Qt.Orientation.Horizontal)
        self._sld_divisor.setRange(1, 100)
        self._sld_divisor.setMinimumWidth(180)
        self._sld_divisor.valueChanged.connect(self._on_divisor_changed)
        row_div.addWidget(self._sld_divisor, stretch=1)
        self._lbl_div_value = QLabel()
        self._lbl_div_value.setMinimumWidth(40)
        row_div.addWidget(self._lbl_div_value)
        self._btn_auto = self._reg(
            QPushButton(), N_("Auto"),
            N_("Automatically choose the share of packets so the diagram runs at 45 fps"))
        self._btn_auto.setCheckable(True)
        self._btn_auto.setFixedHeight(28)
        self._btn_auto.setMinimumWidth(70)
        self._btn_auto.toggled.connect(self._on_auto_toggled)
        row_div.addWidget(self._btn_auto)
        lyt_alerts.addLayout(row_div)

        row_snmp = QHBoxLayout()
        row_snmp.addWidget(self._reg(QLabel(), N_("Router SNMP community:")))
        self._txt_snmp = QLineEdit()
        self._txt_snmp.setMinimumWidth(160)
        row_snmp.addWidget(self._txt_snmp, stretch=1)
        lyt_alerts.addLayout(row_snmp)

        self._lbl_secrets = QLabel()
        self._lbl_secrets.setWordWrap(True)
        self._lbl_secrets.setStyleSheet("color: #737373; font-size: 11px;")
        lyt_alerts.addWidget(self._lbl_secrets)

        layout.addWidget(grp_alerts)
        layout.addWidget(self._build_metered_group())
        layout.addWidget(self._build_notifications_group())
        layout.addWidget(self._build_background_group())
        layout.addWidget(self._build_updates_group())
        layout.addWidget(self._build_contact_group())
        layout.addStretch()

        # ── Нижня панель: повідомлення про збереження + кнопка «Зберегти» ───
        footer = QFrame()
        footer.setObjectName("settingsFooter")
        footer_lyt = QHBoxLayout(footer)
        footer_lyt.setContentsMargins(24, 10, 24, 10)
        self._lbl_saved = QLabel("")
        self._lbl_saved.setStyleSheet("color: #00cd0e; font-size: 12px;")

        self._btn_reset = self._reg(
            QPushButton(), N_("×  Reset settings"),   # «×» є в Montserrat, «✕» - ні
            N_("Restore the default settings. The language menu appears again at the next start."))
        self._btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_reset.clicked.connect(self._on_reset_clicked)
        footer_lyt.addWidget(self._btn_reset)
        footer_lyt.addStretch()
        footer_lyt.addWidget(self._lbl_saved)

        btn_save = self._btn_save = self._reg(PulseButton(), N_("Save"))
        btn_save.setObjectName("btnProbeAction")
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.setMinimumWidth(140)
        btn_save.clicked.connect(self._on_save_clicked)
        footer_lyt.addWidget(btn_save)
        outer.addWidget(footer)

    def _build_notifications_group(self) -> QGroupBox:
        """Сповіщення (0.4.4): режим кожного типу подій, пороги затримки й втрат, тихі години."""
        grp = self._reg(QGroupBox(), N_("Notifications"))
        grp.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt = QVBoxLayout(grp)
        lyt.setSpacing(8)

        hint = self._reg(QLabel(), N_("Notification - journal and a system notification; "
                                      "Journal only - no notification; Off - the event is ignored."))
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #737373; font-size: 11px;")
        lyt.addWidget(hint)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        self._cmb_modes: Dict[str, QComboBox] = {}
        for row, category in enumerate(CATEGORIES):
            grid.addWidget(self._reg(QLabel(), _CATEGORY_LABELS[category]), row // 2, (row % 2) * 2)
            combo = QComboBox()
            combo.setMinimumWidth(150)
            self._cmb_modes[category] = combo
            grid.addWidget(combo, row // 2, (row % 2) * 2 + 1)
        lyt.addLayout(grid)

        row_sound = QHBoxLayout()
        row_sound.addWidget(self._reg(QLabel(), N_("Notification sound:")))
        self._cmb_sound = QComboBox()
        self._cmb_sound.setMinimumWidth(150)
        row_sound.addWidget(self._cmb_sound)
        row_sound.addSpacing(12)
        row_sound.addWidget(self._reg(QLabel(), N_("Listen:")))
        self._btn_sounds = []
        for level, text in ((EventLevel.WARNING, N_("Warning")), (EventLevel.CRITICAL, N_("Critical"))):
            button = self._reg(QPushButton(), text, N_("Dead Zone sounds play for warnings and critical events. "
                                                       "Other notifications are silent."))
            button.clicked.connect(lambda _checked=False, lv=level: sounds.preview(lv))
            self._btn_sounds.append(button)
            row_sound.addWidget(button)
        row_sound.addStretch()
        lyt.addLayout(row_sound)
        self._fill_mode_combos()

        self._chk_notify_unknown = self._reg(
            QCheckBox(), N_("Notify only about unknown (untrusted) devices"),
            N_("Notifications about new or returning devices appear only for devices that are not marked "
               "as your own on the Devices page. All devices are still logged either way."),
        )
        lyt.addWidget(self._chk_notify_unknown)

        row_rtt = QHBoxLayout()
        row_rtt.addWidget(self._reg(QLabel(), N_("Latency, ms - warning:")))
        self._spn_rtt_warn = QSpinBox()
        self._spn_rtt_warn.setRange(5, 5000)
        row_rtt.addWidget(self._spn_rtt_warn)
        row_rtt.addWidget(self._reg(QLabel(), N_("critical:")))
        self._spn_rtt_crit = QSpinBox()
        self._spn_rtt_crit.setRange(10, 10000)
        row_rtt.addWidget(self._spn_rtt_crit)
        row_rtt.addStretch()
        lyt.addLayout(row_rtt)

        row_loss = QHBoxLayout()
        row_loss.addWidget(self._reg(QLabel(), N_("Packet loss, % - warning:")))
        self._spn_loss_warn = QSpinBox()
        self._spn_loss_warn.setRange(1, 99)
        row_loss.addWidget(self._spn_loss_warn)
        row_loss.addWidget(self._reg(QLabel(), N_("critical:")))
        self._spn_loss_crit = QSpinBox()
        self._spn_loss_crit.setRange(2, 100)
        row_loss.addWidget(self._spn_loss_crit)
        row_loss.addStretch()
        lyt.addLayout(row_loss)

        row_quiet = QHBoxLayout()
        self._chk_quiet = self._reg(QCheckBox(), N_("Quiet hours from"),
                                    N_("No system notifications during these hours; events are still logged."))
        row_quiet.addWidget(self._chk_quiet)
        self._tm_quiet_start = QTimeEdit()
        self._tm_quiet_start.setDisplayFormat("HH:mm")
        row_quiet.addWidget(self._tm_quiet_start)
        row_quiet.addWidget(self._reg(QLabel(), N_("to")))
        self._tm_quiet_end = QTimeEdit()
        self._tm_quiet_end.setDisplayFormat("HH:mm")
        row_quiet.addWidget(self._tm_quiet_end)
        row_quiet.addStretch()
        self._chk_quiet.toggled.connect(self._tm_quiet_start.setEnabled)
        self._chk_quiet.toggled.connect(self._tm_quiet_end.setEnabled)
        lyt.addLayout(row_quiet)
        return grp

    def _build_metered_group(self) -> QGroupBox:
        """Мобільне / лімітне з'єднання (0.4.4): режим, економія трафіку, місячний ліміт мобільних даних."""
        grp = self._reg(QGroupBox(), N_("Mobile and metered connection"))
        grp.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt = QVBoxLayout(grp)
        lyt.setSpacing(8)

        self._lbl_connection = QLabel()
        self._lbl_connection.setWordWrap(True)
        self._lbl_connection.setStyleSheet("color: #737373; font-size: 11px;")
        lyt.addWidget(self._lbl_connection)

        row_mode = QHBoxLayout()
        row_mode.addWidget(self._reg(
            QLabel(), N_("Metered connection:"),
            N_("Automatic - as Windows reports it; a phone hotspot or a mobile modem counts as metered "
               "when Windows does not know.")))
        self._cmb_metered = QComboBox()
        self._cmb_metered.setMinimumWidth(200)
        row_mode.addWidget(self._cmb_metered)
        row_mode.addStretch()
        lyt.addLayout(row_mode)
        self._fill_metered_combo()

        self._chk_save_traffic = self._reg(
            QCheckBox(), N_("On a metered connection, pause the speed test and trace the route less often"))
        lyt.addWidget(self._chk_save_traffic)

        row_limit = QHBoxLayout()
        row_limit.addWidget(self._reg(QLabel(), N_("Monthly mobile data limit, MB (0 = none):"),
                                      N_("Traffic of this PC is counted only while the connection is metered.")))
        self._spn_data_limit = QSpinBox()
        self._spn_data_limit.setRange(0, 10_000_000)
        self._spn_data_limit.setSingleStep(500)
        row_limit.addWidget(self._spn_data_limit)
        row_limit.addWidget(self._reg(QLabel(), N_("warn at, %:")))
        self._spn_data_warn = QSpinBox()
        self._spn_data_warn.setRange(10, 99)
        row_limit.addWidget(self._spn_data_warn)
        row_limit.addStretch()
        lyt.addLayout(row_limit)
        return grp

    def _fill_metered_combo(self) -> None:
        current = self._cmb_metered.currentData() or self._settings.get("metered_mode", "auto")
        self._cmb_metered.blockSignals(True)
        self._cmb_metered.clear()
        for value, label in (("auto", N_("Automatic")), ("on", N_("Always metered")), ("off", N_("Never metered"))):
            self._cmb_metered.addItem(_(label), value)
        self._cmb_metered.setCurrentIndex(max(self._cmb_metered.findData(current), 0))
        self._cmb_metered.blockSignals(False)

    def set_connection_text(self, text: str) -> None:
        """Поточне підключення від головного вікна (тип, лімітне, IPv6, хотспот телефону)."""
        self._lbl_connection.setText(text)

    def _build_background_group(self) -> QGroupBox:
        """Робота у фоні (0.4.4): закриття в трей і автозапуск з Windows."""
        grp = self._reg(QGroupBox(), N_("Background work"))
        grp.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt = QVBoxLayout(grp)
        lyt.setSpacing(8)
        self._chk_close_tray = self._reg(
            QCheckBox(), N_("Closing the window keeps Dead Zone running in the tray"),
            N_("Monitoring and notifications continue. Quit from the tray icon menu."))
        lyt.addWidget(self._chk_close_tray)
        self._chk_autostart = QCheckBox()
        lyt.addWidget(self._chk_autostart)
        self._retranslate_autostart()
        return grp

    def _build_updates_group(self) -> QGroupBox:
        """Перевірка оновлень на GitHub: вимикач і перевірка вручну; результат показує головне вікно."""
        grp = self._reg(QGroupBox(), N_("Updates"))
        grp.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt = QVBoxLayout(grp)
        lyt.setSpacing(8)
        self._chk_updates = self._reg(
            QCheckBox(), N_("Check for updates once a day"),
            N_("Dead Zone asks GitHub for the latest version. Nothing is downloaded without your consent."))
        lyt.addWidget(self._chk_updates)
        row = QHBoxLayout()
        self._btn_updates = self._reg(QPushButton(), N_("Check now"))
        self._btn_updates.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_updates.clicked.connect(self.update_check_requested.emit)
        row.addWidget(self._btn_updates)
        self._lbl_updates = QLabel("")
        self._lbl_updates.setWordWrap(True)
        self._lbl_updates.setStyleSheet("color: #737373; font-size: 11px;")
        row.addWidget(self._lbl_updates, stretch=1)
        lyt.addLayout(row)
        return grp

    def set_update_status(self, text: str, busy: bool = False) -> None:
        self._lbl_updates.setText(text)
        self._btn_updates.setEnabled(not busy)

    def _build_contact_group(self) -> QGroupBox:
        """Зв'язок з розробником (0.6.0 beta): лист у поштовій програмі користувача, нічого не надсилається само."""
        grp = self._reg(QGroupBox(), N_("Contact the developer"))
        grp.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt = QVBoxLayout(grp)
        lyt.setSpacing(8)
        hint = self._reg(QLabel(), N_("Found a problem or have an idea? Write to the developer: the letter opens in "
                                      "your mail app, and you see the whole text before sending."))
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #737373; font-size: 11px;")
        lyt.addWidget(hint)
        row = QHBoxLayout()
        self._btn_contact = self._reg(QPushButton(), N_("Report a problem or idea…"))
        self._btn_contact.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_contact.clicked.connect(self.open_feedback)
        row.addWidget(self._btn_contact)
        row.addStretch()
        lyt.addLayout(row)
        return grp

    def set_device_count(self, count: int) -> None:
        """Кількість пристроїв онлайн - для технічних відомостей звіту."""
        self._device_count = int(count)

    def feedback_diagnostics(self):
        from netops.core.feedback import Diagnostics

        statuses = self._driver_statuses or []
        return Diagnostics(language=current_language(), connection=self._lbl_connection.text(),
                           router_method=self._probe_method,
                           driver_status=[s.describe() for s in statuses if hasattr(s, "describe")],
                           devices=getattr(self, "_device_count", -1))

    def open_feedback(self) -> None:
        from netops.gui.feedback_dialog import FeedbackDialog

        FeedbackDialog(self.feedback_diagnostics(), self).exec()

    def _retranslate_autostart(self) -> None:
        self._chk_autostart.setText(_("Start with Windows (minimized to the tray)"))
        if autostart.is_supported():
            self._chk_autostart.setEnabled(True)
            self._chk_autostart.setToolTip(_("Adds Dead Zone to your Windows startup apps. "
                                             "No administrator rights are needed."))
        else:
            self._chk_autostart.setEnabled(False)
            self._chk_autostart.setToolTip(_("Available only in the installed program (Dead Zone.exe), "
                                             "not when running from the source code."))

    def _fill_mode_combos(self) -> None:
        """Пункти режимів поточною мовою; вибране значення зберігається."""
        combos = [(combo, _MODE_LABELS) for combo in self._cmb_modes.values()]
        for combo, labels in [*combos, (self._cmb_sound, _SOUND_LABELS)]:
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for mode, label in labels:
                combo.addItem(_(label), mode)
            idx = combo.findData(current)
            combo.setCurrentIndex(max(idx, 0))
            combo.blockSignals(False)

    def _refresh_secrets_label(self) -> None:
        if self._settings.secrets_in_credential_manager:
            self._lbl_secrets.setText(_("The SNMP community and router password are stored in "
                                        "Windows Credential Manager."))
        else:
            self._lbl_secrets.setText(_("Windows Credential Manager is unavailable: secrets are stored in "
                                        "config/secrets.json."))

    # ------------------------------------------------------------------
    # Значення: читання з налаштувань / запис
    # ------------------------------------------------------------------

    def set_gateway_ip(self, gateway_ip: str) -> None:
        """Адреса шлюзу, визначена застосунком (показується, якщо в налаштуваннях її немає)."""
        self._gateway_ip = gateway_ip or ""
        if self._txt_gw.hasFocus() or "router_ip" in self._changed_values():
            return                                  # не затирати те, що вписав користувач
        self._txt_gw.setText(self._gateway_ip or str(self._settings.get("router_ip", "") or ""))
        ip = self._txt_gw.text().strip()            # адресу підставила програма - це не зміна користувача
        self._loaded.pop("router_ip", None)
        if ip:
            self._loaded["router_ip"] = ip
        self._refresh_dirty()

    def _on_divisor_changed(self, value: int) -> None:
        self._lbl_div_value.setText(f"{value}%")

    def _on_auto_toggled(self, checked: bool) -> None:
        """«Авто» керує слайдером: поки воно увімкнене, слайдер показує значення, а не редагується."""
        self._sld_divisor.setEnabled(not checked)

    def _load_values(self) -> None:
        """Підставити в поля поточні збережені значення."""
        s = self._settings
        from netops.gui.topology import initial_percent   # старий 1/N переводиться у відсотки
        self._sld_divisor.setValue(initial_percent(s))
        self._btn_auto.setChecked(bool(s.get("packet_auto_fps", False)))
        self._on_auto_toggled(self._btn_auto.isChecked())
        self._txt_gw.setText(self._gateway_ip or str(s.get("router_ip", "") or ""))
        self._spn_traffic.setValue(int(float(s.get("interval_traffic_s", 1.0))))
        self._spn_ping.setValue(int(float(s.get("interval_ping_s", 5.0))))
        self._spn_lan.setValue(int(float(s.get("interval_lan_scan_s", 60.0))))
        self._spn_route.setValue(int(float(s.get("interval_tracert_s", 300.0))))
        self._spn_warn.setValue(int(float(s.get("warn_pct", 70.0))))
        self._spn_crit.setValue(int(float(s.get("crit_pct", 90.0))))
        self._spn_debounce.setValue(int(s.get("debounce_n", 3)))
        self._spn_wan.setValue(int(float(s.get("wan_capacity_mbps", 0))))
        self._chk_speedtest.setChecked(bool(s.get("speedtest_enabled", True)))
        self._chk_anomaly.setChecked(bool(s.get("anomaly_enabled", True)))
        self._chk_wifi.setChecked(bool(s.get("wifi_scan_enabled", True)))
        self._chk_dns.setChecked(bool(s.get("dns_check_enabled", True)))
        self._txt_iperf.setText(str(s.get("iperf3_server", "") or ""))
        self._chk_capture.setChecked(bool(s.get("packet_capture_enabled", False)))
        self._chk_notify_unknown.setChecked(bool(s.get("notify_only_unknown_devices", False)))
        notif = merged_config(s.get("notifications"))
        for category, combo in self._cmb_modes.items():
            combo.setCurrentIndex(max(combo.findData(notif["modes"][category]), 0))
        self._cmb_sound.setCurrentIndex(max(self._cmb_sound.findData(notif["sound"]), 0))
        self._spn_rtt_warn.setValue(int(notif["rtt_warn_ms"]))
        self._spn_rtt_crit.setValue(int(notif["rtt_crit_ms"]))
        self._spn_loss_warn.setValue(int(notif["loss_warn_pct"]))
        self._spn_loss_crit.setValue(int(notif["loss_crit_pct"]))
        quiet = notif["quiet_hours"]
        self._chk_quiet.setChecked(bool(quiet["enabled"]))
        self._tm_quiet_start.setTime(QTime.fromString(quiet["start"], "HH:mm"))
        self._tm_quiet_end.setTime(QTime.fromString(quiet["end"], "HH:mm"))
        self._tm_quiet_start.setEnabled(self._chk_quiet.isChecked())
        self._tm_quiet_end.setEnabled(self._chk_quiet.isChecked())
        self._chk_close_tray.setChecked(bool(s.get("close_to_tray", False)))
        self._chk_autostart.setChecked(autostart.is_enabled())
        self._chk_updates.setChecked(bool(s.get("update_check_enabled", True)))
        self._refresh_secrets_label()
        self._txt_snmp.setText(s.get_secret("snmp_community", "public"))
        self._txt_router_user.setText(s.get_secret("router_username", ""))
        self._txt_router_pass.setText(s.get_secret("router_password", ""))
        self._cmb_driver.setCurrentIndex(max(self._cmb_driver.findData(s.get("router_driver_mode", "auto")), 0))
        self._chk_experimental.setChecked(bool(s.get("router_drivers_experimental", False)))
        self._chk_dhcp.setChecked(bool(s.get("dhcp_sniff_enabled", True)))
        self._cmb_metered.setCurrentIndex(max(self._cmb_metered.findData(s.get("metered_mode", "auto")), 0))
        self._chk_save_traffic.setChecked(bool(s.get("metered_save_traffic", True)))
        self._spn_data_limit.setValue(int(float(s.get("mobile_data_limit_mb", 0) or 0)))
        self._spn_data_warn.setValue(int(float(s.get("mobile_data_warn_pct", 80) or 80)))
        self._probe_method = str(s.get("router_method", "") or "")
        self._refresh_probe_status()
        self._remember_values()

    def _remember_values(self) -> None:
        """Знімок полів: зберігаються лише ті значення, які користувач змінив."""
        self._loaded = self._collect()
        self._loaded_secrets = self._secret_values()
        self._loaded_autostart = self._chk_autostart.isChecked()
        self._loaded_language = current_language()
        self._refresh_dirty()

    def _watch_edits(self) -> None:
        """Кожна зміна поля на сторінці перераховує, чи є незбережене (пульсація «Зберегти»)."""
        signals = ((QSpinBox, "valueChanged"), (QSlider, "valueChanged"), (QTimeEdit, "timeChanged"),
                   (QCheckBox, "toggled"), (QComboBox, "currentIndexChanged"))
        for cls, name in signals:
            for widget in self._content.findChildren(cls):
                getattr(widget, name).connect(self._refresh_dirty)
        for edit in (self._txt_gw, self._txt_router_user, self._txt_router_pass, self._txt_iperf, self._txt_snmp):
            edit.textChanged.connect(self._refresh_dirty)
        self._btn_auto.toggled.connect(self._refresh_dirty)

    def _refresh_dirty(self, *_args) -> None:
        dirty = self.has_unsaved_changes()
        self._btn_save.set_pulsing(dirty)
        if dirty:
            self._lbl_saved.setText("")

    def _language_changed(self) -> bool:
        """Мову перемкнено на цій сторінці, але ще не записано."""
        lang = current_language()
        return lang != self._loaded_language and lang != self._settings.get("language", "uk")

    def _changed_values(self) -> Dict[str, Any]:
        return {key: value for key, value in self._collect().items() if self._loaded.get(key) != value}

    def _collect(self) -> Dict[str, Any]:
        """Значення з полів (ключ налаштування -> значення); порожня адреса роутера не записується."""
        values: Dict[str, Any] = {
            "interval_traffic_s": float(self._spn_traffic.value()),
            "interval_ping_s": float(self._spn_ping.value()),
            "interval_lan_scan_s": float(self._spn_lan.value()),
            "interval_tracert_s": float(self._spn_route.value()),
            "warn_pct": float(self._spn_warn.value()),
            "crit_pct": float(self._spn_crit.value()),
            "debounce_n": int(self._spn_debounce.value()),
            "wan_capacity_mbps": int(self._spn_wan.value()),
            "speedtest_enabled": bool(self._chk_speedtest.isChecked()),
            "anomaly_enabled": bool(self._chk_anomaly.isChecked()),
            "wifi_scan_enabled": bool(self._chk_wifi.isChecked()),
            "dns_check_enabled": bool(self._chk_dns.isChecked()),
            "iperf3_server": self._txt_iperf.text().strip(),
            "packet_capture_enabled": bool(self._chk_capture.isChecked()),
            "notify_only_unknown_devices": bool(self._chk_notify_unknown.isChecked()),
            "packet_display_percent": int(self._sld_divisor.value()),
            "packet_auto_fps": bool(self._btn_auto.isChecked()),
            "close_to_tray": bool(self._chk_close_tray.isChecked()),
            "update_check_enabled": bool(self._chk_updates.isChecked()),
            "router_driver_mode": self._cmb_driver.currentData() or "auto",
            "router_drivers_experimental": bool(self._chk_experimental.isChecked()),
            "dhcp_sniff_enabled": bool(self._chk_dhcp.isChecked()),
            "metered_mode": self._cmb_metered.currentData() or "auto",
            "metered_save_traffic": bool(self._chk_save_traffic.isChecked()),
            "mobile_data_limit_mb": int(self._spn_data_limit.value()),
            "mobile_data_warn_pct": int(self._spn_data_warn.value()),
            "notifications": {
                "modes": {category: combo.currentData() for category, combo in self._cmb_modes.items()},
                "quiet_hours": {
                    "enabled": bool(self._chk_quiet.isChecked()),
                    "start": self._tm_quiet_start.time().toString("HH:mm"),
                    "end": self._tm_quiet_end.time().toString("HH:mm"),
                },
                "sound": self._cmb_sound.currentData() or SOUND_DEADZONE,
                "rtt_warn_ms": int(self._spn_rtt_warn.value()),
                "rtt_crit_ms": int(self._spn_rtt_crit.value()),
                "loss_warn_pct": int(self._spn_loss_warn.value()),
                "loss_crit_pct": int(self._spn_loss_crit.value()),
            },
        }
        ip = self._txt_gw.text().strip()
        if ip:
            values["router_ip"] = ip
        return values

    def _snmp_value(self) -> str:
        return self._txt_snmp.text().strip() or "public"

    def has_unsaved_changes(self) -> bool:
        return (bool(self._changed_values()) or self._secret_values() != self._loaded_secrets
                or self._language_changed()
                or self._chk_autostart.isChecked() != self._loaded_autostart)

    def _thresholds_valid(self) -> bool:
        """Критичні пороги (навантаження, затримка, втрати) мають бути вищими за попередження."""
        return (self._spn_crit.value() > self._spn_warn.value()
                and self._spn_rtt_crit.value() > self._spn_rtt_warn.value()
                and self._spn_loss_crit.value() > self._spn_loss_warn.value())

    def _commit(self, show_errors: bool) -> bool:
        """Зберегти значення. False, якщо вони некоректні (пороги); show_errors - показати попередження."""
        if not self._thresholds_valid():
            if show_errors:
                QMessageBox.warning(self, _("Thresholds"),
                                    _("The critical threshold must be higher than the warning one."))
            return False
        if not self.has_unsaved_changes():
            return True
        if self._chk_autostart.isChecked() != self._loaded_autostart:
            if not autostart.set_enabled(self._chk_autostart.isChecked()):
                self._chk_autostart.setChecked(autostart.is_enabled())
        for key, value in self._changed_values().items():
            self._settings.set(key, value)
        if self._language_changed():
            self._settings.set("language", current_language())
        for key, value in self._secret_values().items():
            if value != self._loaded_secrets.get(key):      # незмінені секрети не перезаписуються
                self._settings.set_secret(key, value)
        self._settings.save()
        self._remember_values()
        self.saved.emit()
        return True

    def discard_changes(self) -> None:
        """Повернути збережені значення; мову, змінену без збереження, - теж."""
        if self._language_changed():
            self._apply_language(self._loaded_language)
        self._load_values()

    def confirm_leave(self) -> bool:
        """Перед виходом зі сторінки чи з програми. True - можна йти (нічого не змінено, збережено
        або відкинуто), False - користувач лишається (скасував або значення некоректні)."""
        if not self.has_unsaved_changes():
            return True
        answer = self._ask_unsaved()
        if answer == "save":
            return self._commit(show_errors=True)
        if answer == "discard":
            self.discard_changes()
            return True
        return False

    def _ask_unsaved(self) -> str:
        """Меню попередження: "save", "discard" або "cancel" (також Esc і хрестик меню)."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(_("Unsaved changes"))
        box.setText(_("You changed the settings but did not save them. Save the changes?"))
        save_btn = box.addButton(_("Save"), QMessageBox.ButtonRole.AcceptRole)
        discard_btn = box.addButton(_("Don't save"), QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton(_("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        return {save_btn: "save", discard_btn: "discard"}.get(box.clickedButton(), "cancel")

    def _confirm_reset(self) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(_("Reset settings"))
        box.setText(_("Restore all settings to their defaults? "
                      "The language menu will appear again at the next start."))
        reset_btn = box.addButton(_("Reset"), QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton(_("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        return box.clickedButton() is reset_btn

    def _on_reset_clicked(self) -> None:
        if not self._confirm_reset():
            return
        self._settings.reset_to_defaults()
        set_language(self._settings.get("language", "uk"))
        self.retranslate_ui()
        self.language_changed.emit(current_language())
        self._load_values()
        self.saved.emit()                # пороги, ємність, захоплення, пакети - одразу
        self._lbl_saved.setText(_("Settings were reset. The language menu will appear at the next start."))
        self._reset_done = True

    def _on_save_clicked(self) -> None:
        self._reset_done = False
        if self._commit(show_errors=True):
            self._lbl_saved.setText(_("Settings saved"))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self.has_unsaved_changes():   # вікно згортали з незбереженими змінами - вони лишаються
            self._lbl_saved.setText("")
            self._load_values()
        self._update_lang_buttons()
        self._lang_toggle.play_in()          # морф при відкритті сторінки

    # ------------------------------------------------------------------
    # Мова та зондування
    # ------------------------------------------------------------------

    def _select_lang(self, lang: str) -> None:
        """Мова перемикається одразу, щоб її було видно, але записується кнопкою «Зберегти»."""
        self._apply_language(lang)
        self._refresh_dirty()

    def _apply_language(self, lang: str) -> None:
        set_language(lang)   # спершу активна мова, потім переклад віджетів
        self._lang_toggle.select(lang)
        self._cmb_lang.sync()
        self.retranslate_ui()
        self.language_changed.emit(lang)

    def _update_lang_buttons(self) -> None:
        """Перемикач показує активну мову без анімації; морф при відкритті сторінки - у showEvent."""
        self._lang_toggle.select(current_language(), animate=False)
        self._cmb_lang.sync()

    def _on_probe_click(self) -> None:
        self._probe_busy = True
        self._refresh_probe_status()
        self.probe_requested.emit()

    def set_probe_result(self, method: str) -> None:
        self._probe_busy = False
        self._probe_method = method
        self._refresh_probe_status()

    # ------------------------------------------------------------------
    # Оформлення
    # ------------------------------------------------------------------

    def _apply_style(self) -> None:
        self.setStyleSheet("""
            QWidget#settingsPage, QWidget#settingsScrollContent {
                background-color: #252627;
                color: #CAC9C9;
                font-family: 'Montserrat', sans-serif;
            }
            QScrollArea { background: transparent; border: none; }
            QFrame#settingsFooter {
                background-color: #1d1e1f;
                border-top: 1px solid #969696;
            }
            QGroupBox {
                color: #969696;
                border: 1px solid #969696;
                border-radius: 8px;
                margin-top: 10px;
                padding-top: 14px;
                font-weight: bold;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 4px;
            }
            QLabel {
                color: #CAC9C9;
                background: transparent;
                font-family: 'Montserrat', sans-serif;
            }
            QCheckBox {
                color: #CAC9C9;
                background: transparent;
                font-family: 'Montserrat', sans-serif;
            }
            QLineEdit, QSpinBox, QComboBox, QTimeEdit {
                background-color: #252627;
                color: #CAC9C9;
                border: 1px solid #969696;
                border-radius: 6px;
                padding: 2px 8px;
                font-family: 'Montserrat', sans-serif;
            }
            QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QTimeEdit:focus {
                border-color: #8A0F0F;
            }
        """ + _spin_buttons_style() + """
            QPushButton {
                background-color: #252627;
                color: #CAC9C9;
                border: 1px solid #969696;
                border-radius: 6px;
                padding: 6px 14px;
                font-family: 'Montserrat', sans-serif;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(138, 15, 15, 51);
                border-color: #8A0F0F;
                color: #CAC9C9;
            }
            QPushButton#btnProbeAction {
                background-color: #8A0F0F;
                color: #CAC9C9;
                border: none;
                font-weight: bold;
            }
            QPushButton#btnProbeAction:hover {
                background-color: #a62121;
            }
            QSlider::groove:horizontal {
                height: 6px;
                background: #969696;
                border-radius: 3px;
            }
            QSlider::sub-page:horizontal {
                background: #8A0F0F;
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background: #CAC9C9;
                width: 14px;
                margin: -5px 0;
                border-radius: 7px;
            }
        """)
