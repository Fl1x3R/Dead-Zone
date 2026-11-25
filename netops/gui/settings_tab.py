"""
gui/settings_tab.py
===================
Сторінка налаштувань Dead Zone (вбудована в головне вікно, як Дашборд чи Топологія; не окреме вікно).
Містить:
  - Вибір мови інтерфейсу (Українська / English)
  - Зондування роутера (перевірка зв'язку, статус методу HTTP/UPnP/SNMP)
  - Інтервали збору даних
  - Пороги сповіщень, ємність WAN, speedtest, захоплення пакетів, SNMP community

Відкривається кнопкою ⚙ у верхній смузі. Зміни зберігаються кнопкою «Зберегти» або автоматично,
коли користувач залишає сторінку (якщо значення коректні).
"""

from __future__ import annotations

from typing import Any, Dict

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from netops.config.settings import Settings
from netops.gui.theme import Fonts
from netops.i18n import N_, _, current_language, set_language

_MAX_CONTENT_WIDTH = 760   # на широких вікнах форма не розтягується на весь екран


class SettingsTab(QWidget):
    """Сторінка налаштувань програми."""

    language_changed = Signal(str)
    probe_requested = Signal()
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
        if self._lbl_saved.text():
            self._lbl_saved.setText(
                _("Settings were reset. The language menu will appear at the next start.")
                if self._reset_done else _("Settings saved"))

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

        content = QWidget()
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

        self._btn_lang_uk = QPushButton("Українська (UK)")
        self._btn_lang_uk.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_lang_uk.clicked.connect(lambda: self._select_lang("uk"))

        self._btn_lang_en = QPushButton("English (GB)")
        self._btn_lang_en.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_lang_en.clicked.connect(lambda: self._select_lang("en"))

        lyt_lang.addWidget(self._btn_lang_uk)
        lyt_lang.addWidget(self._btn_lang_en)
        layout.addWidget(grp_lang)
        self._update_lang_buttons()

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

        self._chk_capture = self._reg(
            QCheckBox(),
            N_("Real packet capture on this PC for the animation (requires Npcap)"),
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

        layout.addWidget(grp_alerts)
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

        btn_save = self._reg(QPushButton(), N_("Save"))
        btn_save.setObjectName("btnProbeAction")
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.setMinimumWidth(140)
        btn_save.clicked.connect(self._on_save_clicked)
        footer_lyt.addWidget(btn_save)
        outer.addWidget(footer)

    # ------------------------------------------------------------------
    # Значення: читання з налаштувань / запис
    # ------------------------------------------------------------------

    def set_gateway_ip(self, gateway_ip: str) -> None:
        """Адреса шлюзу, визначена застосунком (показується, якщо в налаштуваннях її немає)."""
        self._gateway_ip = gateway_ip or ""
        if not self._txt_gw.hasFocus():
            self._txt_gw.setText(self._gateway_ip or str(self._settings.get("router_ip", "") or ""))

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
        self._spn_warn.setValue(int(float(s.get("warn_pct", 70.0))))
        self._spn_crit.setValue(int(float(s.get("crit_pct", 90.0))))
        self._spn_debounce.setValue(int(s.get("debounce_n", 3)))
        self._spn_wan.setValue(int(float(s.get("wan_capacity_mbps", 0))))
        self._chk_speedtest.setChecked(bool(s.get("speedtest_enabled", True)))
        self._chk_capture.setChecked(bool(s.get("packet_capture_enabled", False)))
        self._txt_snmp.setText(s.get_secret("snmp_community", "public"))
        self._probe_method = str(s.get("router_method", "") or "")
        self._refresh_probe_status()
        self._remember_values()

    def _remember_values(self) -> None:
        """Знімок полів: зберігаються лише ті значення, які користувач змінив."""
        self._loaded = self._collect()
        self._loaded_snmp = self._snmp_value()

    def _changed_values(self) -> Dict[str, Any]:
        return {key: value for key, value in self._collect().items() if self._loaded.get(key) != value}

    def _collect(self) -> Dict[str, Any]:
        """Значення з полів (ключ налаштування -> значення); порожня адреса роутера не записується."""
        values: Dict[str, Any] = {
            "interval_traffic_s": float(self._spn_traffic.value()),
            "interval_ping_s": float(self._spn_ping.value()),
            "warn_pct": float(self._spn_warn.value()),
            "crit_pct": float(self._spn_crit.value()),
            "debounce_n": int(self._spn_debounce.value()),
            "wan_capacity_mbps": int(self._spn_wan.value()),
            "speedtest_enabled": bool(self._chk_speedtest.isChecked()),
            "packet_capture_enabled": bool(self._chk_capture.isChecked()),
            "packet_display_percent": int(self._sld_divisor.value()),
            "packet_auto_fps": bool(self._btn_auto.isChecked()),
        }
        ip = self._txt_gw.text().strip()
        if ip:
            values["router_ip"] = ip
        return values

    def _snmp_value(self) -> str:
        return self._txt_snmp.text().strip() or "public"

    def _is_dirty(self) -> bool:
        return bool(self._changed_values()) or self._snmp_value() != self._loaded_snmp

    def _commit(self, show_errors: bool) -> bool:
        """Зберегти значення. False, якщо вони некоректні (пороги); show_errors - показати попередження."""
        if self._spn_crit.value() <= self._spn_warn.value():   # критичний поріг має бути вищим за попередження
            if show_errors:
                QMessageBox.warning(self, _("Thresholds"),
                                    _("The critical threshold must be higher than the warning one."))
            return False
        if not self._is_dirty():
            return True
        for key, value in self._changed_values().items():
            self._settings.set(key, value)
        self._settings.set_secret("snmp_community", self._snmp_value())
        self._settings.save()
        self._remember_values()
        self.saved.emit()
        return True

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
        self._lbl_saved.setText("")
        self._load_values()

    def hideEvent(self, event) -> None:
        """Користувач залишив сторінку: коректні зміни зберігаються автоматично, некоректні відкидаються."""
        super().hideEvent(event)
        if not self._commit(show_errors=False):
            self._load_values()

    # ------------------------------------------------------------------
    # Мова та зондування
    # ------------------------------------------------------------------

    def _select_lang(self, lang: str) -> None:
        set_language(lang)   # спершу активна мова, потім переклад віджетів
        self._settings.set("language", lang)
        self._settings.save()
        self.retranslate_ui()
        self.language_changed.emit(lang)

    def _update_lang_buttons(self) -> None:
        active = (
            "background-color: #8A0F0F; color: #CAC9C9; font-weight: bold; "
            "border: none; border-radius: 6px; padding: 6px 12px;"
        )
        inactive = (
            "background-color: #252627; color: #CAC9C9; "
            "border: 1px solid #969696; border-radius: 6px; padding: 6px 12px;"
        )
        if current_language() == "uk":
            self._btn_lang_uk.setStyleSheet(active)
            self._btn_lang_en.setStyleSheet(inactive)
        else:
            self._btn_lang_uk.setStyleSheet(inactive)
            self._btn_lang_en.setStyleSheet(active)

    def _on_probe_click(self) -> None:
        ip = self._txt_gw.text().strip()
        if ip:
            self._settings.set("router_ip", ip)
            self._settings.save()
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
            QLineEdit, QSpinBox, QComboBox {
                background-color: #252627;
                color: #CAC9C9;
                border: 1px solid #969696;
                border-radius: 6px;
                padding: 2px 8px;
                font-family: 'Montserrat', sans-serif;
            }
            QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
                border-color: #8A0F0F;
            }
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
