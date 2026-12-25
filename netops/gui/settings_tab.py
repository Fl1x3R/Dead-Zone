"""
gui/settings_tab.py
===================
Сторінка налаштувань Dead Zone (вбудована в головне вікно, як Дашборд чи Топологія; не окреме вікно).
Ліворуч - меню розділів (загальні, роутер, інтернет, спостереження, сповіщення, дані й допомога), праворуч -
одна сторінка з картками: у рядку назва, пояснення під нею і саме значення. Меню гортає сторінку до розділу
й показує, який розділ зараз на екрані.

Відкривається кнопкою ⚙ у верхній смузі. Зміни (зокрема мова) записуються лише кнопкою «Зберегти»:
поки є незбережені, вона пульсує, а вихід зі сторінки чи закриття вікна питає, що з ними робити
(confirm_leave). Коліщатко мишки гортає сторінку й ніколи не змінює значень (gui/wheel_guard.py).
"""

from __future__ import annotations

from ipaddress import IPv4Address
from typing import Any, Dict

from PySide6.QtCore import QSize, Qt, QTime, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QScrollArea, QSlider, QSpinBox, QStyle, QTimeEdit, QVBoxLayout, QWidget,
)

from netops.config.settings import Settings
from netops.core import autostart, sounds
from netops.core.models import EventLevel
from netops.core.notify_policy import (
    CATEGORIES, MODE_LOG, MODE_OFF, MODE_POPUP, SOUND_DEADZONE, SOUND_OFF, SOUND_WINDOWS, merged_config,
)
from netops.gui.animations import LiquidToggle, PulseButton, glide_scroll, squeeze_change
from netops.gui.cards import NAME_STYLE, NOTE_STYLE, Card, SlidingNav, ToggleSwitch
from netops.gui.setup_screen import PRIMARY_LANGUAGES, OtherLanguagesCombo
from netops.gui.theme import ICONS_DIR, Icons, themed_icon
from netops.gui.wheel_guard import WheelGuard
from netops.i18n import N_, _, current_language, set_language

_MAX_CONTENT_WIDTH = 860   # на широких вікнах форма не розтягується на весь екран
_NAV_WIDTH = 216
_FIELD_WIDTH = 400         # текстові поля й списки, що займають половину рядка
_NAV_MIN_PAGE = 760        # вужча сторінка - без меню розділів, щоб полям вистачило місця

# Розділи сторінки в порядку показу
_SECTIONS = (
    ("general", N_("General"), Icons.SETTINGS),
    ("router", N_("Router"), ICONS_DIR / "ROUTER.png"),
    ("internet", N_("Internet"), Icons.INTERNET),
    ("monitoring", N_("Monitoring"), Icons.TRAFFIC),
    ("notifications", N_("Notifications"), Icons.JITTER),
    ("data", N_("Data and help"), Icons.DOWNLOAD),
)

# Типи подій у блоці «Сповіщення» (ключі - категорії core/notify_policy.py)
_CATEGORY_LABELS = {
    "device_new":     N_("New device:"),
    "device_online":  N_("Device back online:"),
    "device_offline": N_("Device lost:"),
    "device_watch":   N_("Watched device:"),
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


class _Name(QLabel):
    """Назва рядка: двокрапка в кінці, потрібна в старому вигляді «Назва: поле», тут зайва."""

    def setText(self, text: str) -> None:
        super().setText(text.rstrip(" :\u00a0\u202f\uff1a"))


class _Note(QLabel):
    """Приглушене пояснення; порожнє не займає місця в картці."""

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self.setWordWrap(True)
        self.setStyleSheet(NOTE_STYLE)
        self.setText(text)

    def setText(self, text: str) -> None:
        super().setText(text)
        if not text:
            self.hide()
        elif self.parentWidget() is not None:      # без батька show() відкрив би мітку окремим вікном
            self.show()


class _Row(QWidget):
    """Рядок картки: ліворуч назва й пояснення, праворуч - поля. Клік по рядку перемикає його перемикач."""

    def __init__(self, name: QLabel, note, controls, stretch: bool) -> None:
        super().__init__()
        lyt = QHBoxLayout(self)
        lyt.setContentsMargins(0, 2, 0, 2)
        lyt.setSpacing(10)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(name)
        if note is not None:
            texts.addWidget(note)
        lyt.addLayout(texts, stretch=1)
        if stretch:                                # поля різних рядків починаються на одній вертикалі
            box = QWidget()
            box.setFixedWidth(_FIELD_WIDTH)
            fields = QHBoxLayout(box)
            fields.setContentsMargins(0, 0, 0, 0)
            fields.setSpacing(10)
            for control in controls:
                fields.addWidget(control, stretch=0 if isinstance(control, (QPushButton, QLabel)) else 1)
            lyt.addWidget(box)
        else:
            for control in controls:
                lyt.addWidget(control, alignment=Qt.AlignmentFlag.AlignVCenter)
        self._switch = next((c for c in controls if isinstance(c, ToggleSwitch)), None)

    def mouseReleaseEvent(self, event) -> None:
        if self._switch is not None and self._switch.isEnabled() and self.rect().contains(event.position().toPoint()):
            self._switch.toggle()


class SettingsTab(QWidget):
    """Сторінка налаштувань програми."""

    language_changed = Signal(str)
    probe_requested = Signal(str)   # вписана адреса роутера; порожня - визначає програма
    update_check_requested = Signal()
    backup_requested = Signal()
    restore_requested = Signal()
    saved = Signal()            # значення збережено й мають бути застосовані (пороги, ємність, захоплення)

    def __init__(self, gateway_ip: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsPage")
        self._settings = Settings.instance()
        self._gateway_ip = gateway_ip

        self._tr_widgets: list = []   # (віджет, msgid тексту, msgid підказки) для перемикання мови
        self._accessible: list = []   # (поле, msgid назви) - назви для диктора екрана
        self._probe_method = str(self._settings.get("router_method", "") or "")
        self._probe_busy = False
        self._probe_bad_ip = False    # вписано не IPv4-адресу: зонд не запускався
        self._reset_done = False      # показано повідомлення про скидання (для перекладу)
        self._setup_ui()
        self._apply_style()
        self._load_values()
        self._wheel_guard = WheelGuard(self)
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
        widget.setText(_(text))
        if tip:
            widget.setToolTip(_(tip))

    def retranslate_ui(self) -> None:
        for widget, text, tip in self._tr_widgets:
            self._apply_text(widget, text, tip)
        for control, name in self._accessible:
            control.setAccessibleName(_(name).rstrip(" :"))
        self._retranslate_units()
        self._refresh_probe_status()
        self._update_lang_buttons()
        self._fill_mode_combos()
        self._fill_driver_combo()
        self._fill_metered_combo()
        self._refresh_driver_status()
        self._retranslate_autostart()
        self._refresh_secrets_label()
        self._lbl_updates.setText("")
        self._lbl_backup.setText("")
        if self._lbl_saved.text():
            self._lbl_saved.setText(
                _("Settings were reset. The language menu will appear at the next start.")
                if self._reset_done else _("Settings saved"))

    # ------------------------------------------------------------------
    # Драйвер роутера (0.4.4)
    # ------------------------------------------------------------------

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
        elif self._probe_bad_ip:
            self._lbl_probe_status.setText(_("Enter a valid IPv4 address of the router."))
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
        middle = QHBoxLayout()
        middle.setSpacing(0)
        outer.addLayout(middle, stretch=1)
        middle.addWidget(self._build_nav())

        scroll = self._scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        middle.addWidget(scroll, stretch=1)

        page = QWidget()
        page.setObjectName("settingsScrollContent")
        scroll.setWidget(page)
        page_lyt = QHBoxLayout(page)
        page_lyt.setContentsMargins(24, 16, 24, 20)
        page_lyt.addStretch(1)
        content = self._content = QWidget()
        content.setMaximumWidth(_MAX_CONTENT_WIDTH)
        page_lyt.addWidget(content, stretch=100)
        page_lyt.addStretch(1)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        builders = {
            "general": (self._build_language_card, self._build_background_card),
            "router": (self._build_router_card,),
            "internet": (self._build_capacity_card, self._build_metered_card),
            "monitoring": (self._build_intervals_card, self._build_checks_card),
            "notifications": (self._build_notifications_card, self._build_thresholds_card),
            "data": (self._build_backup_card, self._build_updates_card, self._build_contact_card),
        }
        self._gliding = ""                            # розділ, до якого зараз прокручується сторінка
        self._section_heads: Dict[str, QLabel] = {}
        for key, title, _icon in _SECTIONS:
            head = self._reg(QLabel(), title)
            head.setObjectName("settingsSection")
            self._section_heads[key] = head
            layout.addWidget(head)
            for build in builders[key]:
                layout.addWidget(build())
        layout.addStretch()
        scroll.verticalScrollBar().valueChanged.connect(self._mark_visible_section)

        outer.addWidget(self._build_footer())
        self._retranslate_units()

    def _build_nav(self) -> QFrame:
        nav = self._nav = SlidingNav()
        nav.setObjectName("settingsNav")
        nav.setFixedWidth(_NAV_WIDTH)
        lyt = QVBoxLayout(nav)
        lyt.setContentsMargins(12, 16, 12, 12)
        lyt.setSpacing(4)
        group = QButtonGroup(self)
        self._nav_buttons: Dict[str, QPushButton] = {}
        for key, title, icon in _SECTIONS:
            button = self._reg(QPushButton(), title)
            button.setObjectName("settingsNavItem")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIcon(themed_icon(icon))
            button.setIconSize(QSize(16, 16))
            button.clicked.connect(lambda _checked=False, k=key: self.show_section(k))
            group.addButton(button)
            nav.follow(button)
            self._nav_buttons[key] = button
            lyt.addWidget(button)
        self._nav_buttons["general"].setChecked(True)
        lyt.addStretch()
        return nav

    def show_section(self, key: str) -> None:
        """Прогорнути сторінку до розділу."""
        head = self._section_heads[key]
        top = head.mapTo(self._scroll.widget(), head.rect().topLeft()).y() - 10
        self._gliding = key                          # позначка їде одразу до вибраного, а не через усі розділи
        glide_scroll(self._scroll.verticalScrollBar(), top, on_finished=lambda: self._end_glide(key))
        self._nav_buttons[key].setChecked(True)      # останній розділ може не діставати до верху сторінки

    def _end_glide(self, key: str) -> None:
        if self._gliding == key:
            self._gliding = ""

    def _mark_visible_section(self, value: int) -> None:
        if self._gliding:
            return
        bar, page = self._scroll.verticalScrollBar(), self._scroll.widget()
        current = _SECTIONS[0][0]
        for key, head in self._section_heads.items():
            if head.mapTo(page, head.rect().topLeft()).y() - 60 <= value:
                current = key
        if value >= bar.maximum() > 0:
            current = _SECTIONS[-1][0]
        self._nav_buttons[current].setChecked(True)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._nav.setVisible(self.width() >= _NAV_MIN_PAGE)

    def _build_footer(self) -> QFrame:
        """Нижня панель: скидання, повідомлення про збереження, кнопка «Зберегти»."""
        footer = QFrame()
        footer.setObjectName("settingsFooter")
        footer_lyt = QHBoxLayout(footer)
        footer_lyt.setContentsMargins(24, 10, 24, 10)
        self._lbl_saved = QLabel("")
        self._lbl_saved.setStyleSheet("color: #00cd0e; font-size: 12px;")
        self._btn_reset = self._button(
            N_("×  Reset settings"),   # «×» є в Montserrat, «✕» - ні
            N_("Restore the default settings. The language menu appears again at the next start."))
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
        return footer

    # --- Деталі карток ---------------------------------------------------

    def _card(self, title: str, icon=None) -> Card:
        card = Card(icon)
        self._reg(card.title, title)
        return card

    @staticmethod
    def _note(text: str = "") -> QLabel:
        """Приглушене пояснення (перекладне - через _hint, змінне - напряму)."""
        return _Note(text)

    def _hint(self, text: str) -> QLabel:
        return self._reg(self._note(), text)

    def _button(self, text: str, tip: str = "") -> QPushButton:
        button = self._reg(QPushButton(), text, tip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    @staticmethod
    def _spin(low: int, high: int, step: int = 1) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setFixedWidth(136)
        return spin

    def _row(self, card: Card, name: str, *controls, note=None, stretch: bool = False) -> None:
        """Рядок картки. note - msgid пояснення або готова мітка; stretch - поля на всю ширину _FIELD_WIDTH."""
        label = _Name()
        label.setWordWrap(True)
        label.setStyleSheet(NAME_STYLE)
        self._reg(label, name)
        for control in controls:
            if not isinstance(control, (QPushButton, QLabel)):
                self._accessible.append((control, name))
                control.setAccessibleName(_(name).rstrip(" :"))
        card.body.addWidget(_Row(label, self._hint(note) if isinstance(note, str) else note, controls, stretch))

    def _switch(self, card: Card, name: str, note=None) -> ToggleSwitch:
        switch = self._reg(ToggleSwitch(), name)       # текст самого перемикача не малюється: його читає диктор
        self._row(card, name, switch, note=note)
        return switch

    def _retranslate_units(self) -> None:
        for spin in (self._spn_warn, self._spn_crit, self._spn_loss_warn, self._spn_loss_crit):
            spin.setSuffix(" %")
        for spin in (self._spn_rtt_warn, self._spn_rtt_crit):
            spin.setSuffix(" " + _("ms"))
        for spin in (self._spn_traffic, self._spn_ping, self._spn_lan, self._spn_route):
            spin.setSuffix(" " + _("s"))

    # --- Загальні --------------------------------------------------------

    def _build_language_card(self) -> Card:
        card = self._card(N_("Interface language"))
        row = QHBoxLayout()
        row.setSpacing(16)
        self._lang_toggle = LiquidToggle(PRIMARY_LANGUAGES, current_language())
        self._lang_toggle.selected.connect(self._select_lang)
        row.addWidget(self._lang_toggle, stretch=3)
        self._cmb_lang = OtherLanguagesCombo()
        self._cmb_lang.setObjectName("otherLanguages")
        self._cmb_lang.language_chosen.connect(self._select_lang)
        row.addWidget(self._cmb_lang, stretch=1)
        card.body.addLayout(row)
        return card

    def _build_background_card(self) -> Card:
        """Робота у фоні (0.4.4): закриття в трей і автозапуск з Windows."""
        card = self._card(N_("Background work"))
        self._chk_close_tray = self._switch(
            card, N_("Closing the window keeps Dead Zone running in the tray"),
            N_("Monitoring and notifications continue. Quit from the tray icon menu."))
        self._lbl_autostart = self._note()
        self._chk_autostart = self._switch(card, N_("Start with Windows (minimized to the tray)"), self._lbl_autostart)
        self._retranslate_autostart()
        return card

    # --- Роутер ----------------------------------------------------------

    def _build_router_card(self) -> Card:
        """Адреса й зонд, логін, драйвер (0.4.4), SNMP."""
        card = self._card(N_("Gateway / Router"))
        self._txt_gw = QLineEdit()
        self._txt_gw.setPlaceholderText("192.168.1.1")
        self._btn_probe = self._button(N_("Probe now"))
        self._btn_probe.setObjectName("btnProbeAction")
        self._btn_probe.clicked.connect(self._on_probe_click)
        self._lbl_probe_status = self._note()
        self._refresh_probe_status()
        self._row(card, N_("Router IP:"), self._txt_gw, self._btn_probe, note=self._lbl_probe_status, stretch=True)

        self._txt_router_user = QLineEdit()
        self._txt_router_user.setPlaceholderText("admin")
        self._row(card, N_("Router login:"), self._txt_router_user, stretch=True,
                  note=N_("Used only to read the client list from the router. Stored in Windows Credential Manager."))
        self._txt_router_pass = QLineEdit()
        self._txt_router_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self._row(card, N_("Password:"), self._txt_router_pass, stretch=True)

        self._cmb_driver = QComboBox()
        self._lbl_driver_status = self._note()
        self._driver_statuses = []        # None - перевіряється, [] - ще не перевірявся
        self._fill_driver_combo()
        self._row(card, N_("Router driver:"), self._cmb_driver, stretch=True)
        card.body.addWidget(self._lbl_driver_status)
        self._refresh_driver_status()
        self._chk_experimental = self._switch(
            card, N_("Allow experimental drivers (TP-Link, Mercusys, Xiaomi, D-Link, Cudy, Huawei, ZTE, ASUS, NETGEAR, Tenda)"),
            N_("These drivers use unofficial web interfaces. They only read data and turn themselves off "
               "after the first error."))
        self._txt_snmp = QLineEdit()
        self._row(card, N_("Router SNMP community:"), self._txt_snmp, stretch=True)
        self._lbl_secrets = self._note()
        card.body.addWidget(self._lbl_secrets)
        return card

    # --- Інтернет --------------------------------------------------------

    def _build_capacity_card(self) -> Card:
        card = self._card(N_("Link capacity"))
        self._spn_wan = self._spin(0, 100000)
        self._row(card, N_("WAN capacity, Mbps (0 = measure):"), self._spn_wan)
        self._chk_speedtest = self._switch(card, N_("Measure link capacity (test download once an hour)"))
        self._txt_iperf = QLineEdit()
        self._txt_iperf.setPlaceholderText("iperf.example.net:5201")
        self._row(card, N_("iperf3 server (optional):"), self._txt_iperf, stretch=True,
                  note=N_("If iperf3.exe is installed (in PATH) and a server is set, capacity is measured with iperf3: "
                          "download and upload. Format: host or host:port."))
        return card

    def _build_metered_card(self) -> Card:
        """Мобільне / лімітне з'єднання (0.4.4): режим, економія трафіку, місячний ліміт мобільних даних."""
        card = self._card(N_("Mobile and metered connection"))
        self._lbl_connection = self._note()
        card.body.addWidget(self._lbl_connection)
        self._cmb_metered = QComboBox()
        self._cmb_metered.setMinimumWidth(200)
        self._row(card, N_("Metered connection:"), self._cmb_metered,
                  note=N_("Automatic - as Windows reports it; a phone hotspot or a mobile modem counts as metered "
                          "when Windows does not know."))
        self._fill_metered_combo()
        self._chk_save_traffic = self._switch(
            card, N_("On a metered connection, pause the speed test and trace the route less often"))
        self._spn_data_limit = self._spin(0, 10_000_000, 500)
        self._row(card, N_("Monthly mobile data limit, MB (0 = none):"), self._spn_data_limit,
                  note=N_("Traffic of this PC is counted only while the connection is metered."))
        self._spn_data_warn = self._spin(10, 99)
        self._row(card, N_("Warn when this share of the limit is used, %"), self._spn_data_warn)
        return card

    # --- Спостереження ---------------------------------------------------

    def _build_intervals_card(self) -> Card:
        """Інтервали опитування: трафік, ping, LAN-скан і маршрут (F-1.7, версія 0.4.5)."""
        card = self._card(N_("Polling intervals (seconds)"))
        self._spn_traffic, self._spn_ping = self._spin(1, 60), self._spin(1, 60)
        self._spn_lan, self._spn_route = self._spin(30, 600, 10), self._spin(60, 3600, 60)
        self._row(card, N_("Traffic:"), self._spn_traffic)
        self._row(card, N_("Ping:"), self._spn_ping)
        self._row(card, N_("LAN scan:"), self._spn_lan)
        self._row(card, N_("Route:"), self._spn_route,
                  note=N_("Route tracing to the internet. On a metered connection it runs less often."))
        return card

    def _build_checks_card(self) -> Card:
        card = self._card(N_("Checks"))
        self._chk_wifi = self._switch(
            card, N_("Check Wi-Fi channels around and the signal of this PC"),
            N_("Uses netsh. Windows 11 may require location access for the scan."))
        self._chk_dns = self._switch(
            card, N_("Compare the router DNS with public DNS servers"),
            N_("Once an hour, a few DNS requests to the router, 1.1.1.1 and 8.8.8.8."))
        self._chk_dhcp = self._switch(
            card, N_("Learn device names from DHCP requests (requires Npcap)"),
            N_("Devices announce their name when they join the network. Dead Zone only listens; "
               "it works with any router."))
        self._chk_capture = self._switch(
            card, N_("Real packet capture on this PC for the animation and the protocol breakdown (requires Npcap)"),
            N_("Only packet headers of this PC are read (addresses, protocol, size); content is never read.\n"
               "Requires scapy and the Npcap driver; running as administrator may be needed."))
        self._sld_divisor = QSlider(Qt.Orientation.Horizontal)
        self._sld_divisor.setRange(1, 100)
        self._sld_divisor.valueChanged.connect(self._on_divisor_changed)
        self._lbl_div_value = QLabel()
        self._lbl_div_value.setMinimumWidth(40)
        self._btn_auto = self._button(
            N_("Auto"), N_("Automatically choose the share of packets so the diagram runs at 45 fps"))
        self._btn_auto.setCheckable(True)
        self._btn_auto.toggled.connect(self._on_auto_toggled)
        self._row(card, N_("Packets shown on the topology:"), self._sld_divisor, self._lbl_div_value, self._btn_auto,
                  stretch=True, note=N_("Share of packets shown in the topology animation. "
                                        "Lower the value when the network is busy and the diagram lags."))
        return card

    # --- Сповіщення ------------------------------------------------------

    def _build_notifications_card(self) -> Card:
        """Сповіщення (0.4.4): режим кожного типу подій, звук, тихі години."""
        card = self._card(N_("Events"))
        card.body.addWidget(self._hint(N_("Notification - journal and a system notification; "
                                          "Journal only - no notification; Off - the event is ignored.")))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnMinimumWidth(2, 12)
        self._cmb_modes: Dict[str, QComboBox] = {}
        for i, category in enumerate(CATEGORIES):
            name = self._reg(_Name(), _CATEGORY_LABELS[category])
            name.setWordWrap(True)
            name.setStyleSheet(NAME_STYLE)
            combo = self._cmb_modes[category] = QComboBox()
            combo.setMinimumWidth(150)
            row, col = divmod(i, 2)
            grid.addWidget(name, row, col * 3)
            grid.addWidget(combo, row, col * 3 + 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(3, 1)
        card.body.addLayout(grid)

        self._chk_notify_unknown = self._switch(
            card, N_("Notify only about unknown (untrusted) devices"),
            N_("Notifications about new or returning devices appear only for devices that are not marked "
               "as your own on the Devices page. All devices are still logged either way."))
        self._cmb_sound = QComboBox()
        self._cmb_sound.setMinimumWidth(170)
        self._row(card, N_("Notification sound:"), self._cmb_sound,
                  note=N_("Dead Zone sounds play for warnings and critical events. Other notifications are silent."))
        self._btn_sounds = []
        for level, text in ((EventLevel.WARNING, N_("Warning")), (EventLevel.CRITICAL, N_("Critical"))):
            button = self._button(text)
            button.clicked.connect(lambda _checked=False, lv=level: self._preview_sound(lv))
            self._btn_sounds.append(button)
        self._row(card, N_("Listen:"), *self._btn_sounds)
        self._cmb_sound.currentIndexChanged.connect(self._update_sound_buttons)
        self._fill_mode_combos()

        self._chk_quiet = self._reg(ToggleSwitch(), N_("Quiet hours from"))
        self._tm_quiet_start, self._tm_quiet_end = QTimeEdit(), QTimeEdit()
        for edit in (self._tm_quiet_start, self._tm_quiet_end):
            edit.setDisplayFormat("HH:mm")
            edit.setFixedWidth(122)
            self._chk_quiet.toggled.connect(edit.setEnabled)
        self._row(card, N_("Quiet hours from"), self._tm_quiet_start, self._reg(QLabel(), N_("to")),
                  self._tm_quiet_end, self._chk_quiet,
                  note=N_("No system notifications during these hours; events are still logged."))
        return card

    def _build_thresholds_card(self) -> Card:
        """Пороги навантаження (F-4.8), затримки й втрат однією таблицею: попередження і критично."""
        card = self._card(N_("Thresholds"))
        self._spn_warn, self._spn_crit = self._spin(1, 99), self._spin(2, 100)
        self._spn_rtt_warn, self._spn_rtt_crit = self._spin(5, 5000), self._spin(10, 10000)
        self._spn_loss_warn, self._spn_loss_crit = self._spin(1, 99), self._spin(2, 100)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(0, 1)
        for col, text in ((1, N_("Warning")), (2, N_("Critical"))):
            grid.addWidget(self._hint(text), 0, col)
        rows = ((_CATEGORY_LABELS["link_load"], self._spn_warn, self._spn_crit),
                (_CATEGORY_LABELS["latency"], self._spn_rtt_warn, self._spn_rtt_crit),
                (_CATEGORY_LABELS["loss"], self._spn_loss_warn, self._spn_loss_crit))
        for row, (text, *spins) in enumerate(rows, start=1):
            name = self._reg(_Name(), text)
            name.setStyleSheet(NAME_STYLE)
            grid.addWidget(name, row, 0)
            for col, spin in enumerate(spins, start=1):
                grid.addWidget(spin, row, col)
        card.body.addLayout(grid)
        self._spn_debounce = self._spin(1, 10)
        self._row(card, N_("After N samples:"), self._spn_debounce,
                  note=N_("How many measurements in a row must exceed the threshold before an alert."))
        self._chk_anomaly = self._switch(
            card, N_("Warn about unusual latency, loss and traffic for this hour"),
            N_("Compared with the same hours of the last four weeks; needs a few days of history."))
        return card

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

    # --- Дані й допомога -------------------------------------------------

    def _build_backup_card(self) -> Card:
        """Резервна копія (0.7.0): створення й відновлення виконує головне вікно."""
        card = self._card(N_("Backup"))
        card.body.addWidget(self._hint(N_("Settings, device names and history in one file. The router login and password "
                                          "are not saved in it.")))
        row = QHBoxLayout()
        self._btn_backup = self._button(N_("Create a backup"))
        self._btn_backup.clicked.connect(self.backup_requested.emit)
        self._btn_restore = self._button(N_("Restore from a backup"))
        self._btn_restore.clicked.connect(self.restore_requested.emit)
        row.addWidget(self._btn_backup)
        row.addWidget(self._btn_restore)
        row.addStretch()
        card.body.addLayout(row)
        self._lbl_backup = self._note()
        self._lbl_backup.setTextFormat(Qt.TextFormat.PlainText)
        card.body.addWidget(self._lbl_backup)
        return card

    def set_backup_status(self, text: str, busy: bool = False) -> None:
        self._lbl_backup.setText(text)
        for button in (self._btn_backup, self._btn_restore):
            button.setEnabled(not busy)

    def _build_updates_card(self) -> Card:
        """Перевірка оновлень на GitHub: вимикач і перевірка вручну; результат показує головне вікно."""
        card = self._card(N_("Updates"))
        self._chk_updates = self._switch(
            card, N_("Check for updates once a day"),
            N_("Dead Zone asks GitHub for the latest version. Nothing is downloaded without your consent."))
        row = QHBoxLayout()
        self._btn_updates = self._button(N_("Check now"))
        self._btn_updates.clicked.connect(self.update_check_requested.emit)
        row.addWidget(self._btn_updates)
        self._lbl_updates = self._note()
        row.addWidget(self._lbl_updates, stretch=1)
        card.body.addLayout(row)
        return card

    def set_update_status(self, text: str, busy: bool = False) -> None:
        self._lbl_updates.setText(text)
        self._btn_updates.setEnabled(not busy)

    def _build_contact_card(self) -> Card:
        """Зв'язок з розробником (0.6.0 beta): лист у поштовій програмі користувача, нічого не надсилається само."""
        card = self._card(N_("Contact the developer"))
        card.body.addWidget(self._hint(N_("Found a problem or have an idea? Write to the developer: the letter opens in "
                                          "your mail app, and you see the whole text before sending.")))
        row = QHBoxLayout()
        self._btn_contact = self._button(N_("Report a problem or idea…"))
        self._btn_contact.clicked.connect(self.open_feedback)
        row.addWidget(self._btn_contact)
        row.addStretch()
        card.body.addLayout(row)
        return card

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
        supported = autostart.is_supported()
        self._chk_autostart.setEnabled(supported)
        self._lbl_autostart.setText(
            _("Adds Dead Zone to your Windows startup apps. No administrator rights are needed.") if supported
            else _("Available only in the installed program (Dead Zone.exe), not when running from the source code."))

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

    def _preview_sound(self, level: EventLevel) -> None:
        """Прослухати те, що вибрано у списку (навіть ще не збережене)."""
        if self._cmb_sound.currentData() == SOUND_WINDOWS:
            sounds.preview_windows()               # сповіщення Windows звучить однаково для обох рівнів
        else:
            sounds.preview(level)

    def _update_sound_buttons(self) -> None:
        for button in self._btn_sounds:
            button.setEnabled(self._cmb_sound.currentData() != SOUND_OFF)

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

    def _router_ip_valid(self) -> bool:
        try:
            IPv4Address(self._txt_gw.text().strip())
        except ValueError:
            return False
        return True

    def _commit(self, show_errors: bool) -> bool:
        """Зберегти значення. False, якщо вони некоректні (пороги); show_errors - показати попередження."""
        if not self._thresholds_valid():
            if show_errors:
                QMessageBox.warning(self, _("Thresholds"),
                                    _("The critical threshold must be higher than the warning one."))
            return False
        if not self.has_unsaved_changes():
            return True
        if "router_ip" in self._changed_values() and not self._router_ip_valid():
            if show_errors:
                QMessageBox.warning(self, _("Gateway / Router"), _("Enter a valid IPv4 address of the router."))
            return False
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
        sound = merged_config(self._settings.get("notifications"))["sound"]
        if sound == SOUND_WINDOWS:
            box.setIcon(QMessageBox.Icon.Warning)  # з цим значком Qt сам грає звук Windows
        else:                                      # той самий трикутник картинкою - без звуку Windows
            size = self.style().pixelMetric(QStyle.PixelMetric.PM_MessageBoxIconSize)
            icon = self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning)
            box.setIconPixmap(icon.pixmap(size, size))
        box.setWindowTitle(_("Unsaved changes"))
        box.setText(_("You changed the settings but did not save them. Save the changes?"))
        save_btn = box.addButton(_("Save"), QMessageBox.ButtonRole.AcceptRole)
        discard_btn = box.addButton(_("Don't save"), QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton(_("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save_btn)
        box.setEscapeButton(cancel_btn)
        if sound == SOUND_DEADZONE:
            sounds.play_question()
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

    # ------------------------------------------------------------------
    # Мова та зондування
    # ------------------------------------------------------------------

    def _select_lang(self, lang: str) -> None:
        """Мова перемикається одразу, щоб її було видно, але записується кнопкою «Зберегти»."""
        # Перемикач має власний рух, тому видимий наживо; усе інше вікно переходить на нову мову разом із ним
        squeeze_change(self.window(), lambda: self._apply_language(lang), depth=0.03, hole=self._lang_toggle)
        self._refresh_dirty()

    def _apply_language(self, lang: str) -> None:
        set_language(lang)   # спершу активна мова, потім переклад віджетів
        self._lang_toggle.select(lang)
        self._cmb_lang.sync()
        self.retranslate_ui()
        self.language_changed.emit(lang)

    def _update_lang_buttons(self) -> None:
        """Перемикач показує активну мову без анімації."""
        self._lang_toggle.select(current_language(), animate=False)
        self._cmb_lang.sync()

    def _on_probe_click(self) -> None:
        """Зондувати вписану адресу (зберігати її не потрібно); порожнє поле - адресу визначає програма."""
        address = self._txt_gw.text().strip()
        try:
            self._probe_bad_ip = False
            if address:
                IPv4Address(address)
        except ValueError:
            self._probe_bad_ip = True
        self._probe_busy = not self._probe_bad_ip
        self._refresh_probe_status()
        if self._probe_busy:
            self.probe_requested.emit(address)

    def set_probe_result(self, method: str) -> None:
        self._probe_busy = self._probe_bad_ip = False
        self._probe_method = method
        self._refresh_probe_status()

    # ------------------------------------------------------------------
    # Оформлення
    # ------------------------------------------------------------------

    def _apply_style(self) -> None:
        self.setStyleSheet("""
            QWidget#settingsPage, QWidget#settingsScrollContent { background-color: #252627; }
            QWidget { background: transparent; color: #CAC9C9; font-family: 'Montserrat', sans-serif; }
            QDialog, QMenu { background-color: #252627; }
            QScrollArea { background: transparent; border: none; }
            QFrame#settingsNav { background-color: #252627; border-right: 1px solid #555759; }
            QPushButton#settingsNavItem {
                background: transparent; color: #969696; border: none;
                border-radius: 6px; padding: 9px 13px; text-align: left; font-size: 13px; font-weight: 700;
            }
            QPushButton#settingsNavItem:hover { color: #CAC9C9; }
            QPushButton#settingsNavItem:checked {
                color: #CAC9C9;
            }
            QLabel#settingsSection {
                color: #CAC9C9; font-size: 15px; font-weight: 800; padding: 8px 0 0 2px;
            }
            QFrame#settingsFooter { background-color: #1d1e1f; border-top: 1px solid #969696; }
            QLineEdit, QSpinBox, QComboBox, QTimeEdit {
                background-color: #252627;
                color: #CAC9C9;
                border: 1px solid #737373;
                border-radius: 6px;
                padding: 4px 8px;
                min-height: 18px;
            }
            QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QTimeEdit:focus { border-color: #8A0F0F; }
            QSpinBox:disabled, QTimeEdit:disabled, QComboBox:disabled { color: #737373; border-color: #555759; }
            QComboBox QAbstractItemView {
                background-color: #252627; color: #CAC9C9; selection-background-color: #8A0F0F;
            }
        """ + _spin_buttons_style() + """
            QComboBox#otherLanguages::down-arrow { image: none; width: 0; height: 0; }
            QPushButton {
                background-color: #252627;
                color: #CAC9C9;
                border: 1px solid #969696;
                border-radius: 6px;
                padding: 6px 14px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:disabled { color: #737373; border-color: #555759; }
            QPushButton:checked { background-color: #8A0F0F; border-color: #8A0F0F; }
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
