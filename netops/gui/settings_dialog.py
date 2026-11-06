"""
gui/settings_dialog.py
======================
Діалог налаштувань Dead Zone.
Містить:
  - Вибір мови інтерфейсу (Українська / English)
  - Зондування роутера (перевірка зв'язку, статус методу HTTP/UPnP/SNMP)
  - Інтервали збору даних
  - Перемикач стилю оформлення (Варіант 1 / Варіант 2)
"""

from __future__ import annotations

from typing import Optional
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QSpinBox, QGroupBox, QComboBox, QFrame, QMessageBox,
)

from netops.config.settings import Settings
from netops.gui.i18n import tr
from netops.gui.theme import Fonts, Icons


class SettingsDialog(QDialog):
    """Вікно налаштувань програми."""

    language_changed = Signal(str)
    layout_mode_changed = Signal(str)
    probe_requested = Signal()

    def __init__(self, current_lang: str = "uk", gateway_ip: str = "", parent=None) -> None:
        super().__init__(parent)
        self._settings = Settings.instance()
        self._current_lang = current_lang
        self._gateway_ip = gateway_ip

        self.setWindowTitle("Налаштування" if self._current_lang == "uk" else "Settings")
        self.setMinimumSize(520, 500)
        self.resize(560, 520)
        self.setModal(True)
        self._setup_ui()
        self._apply_style()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)

        # Заголовок вікна
        title_lbl = QLabel(f"{Icons.SETTINGS_GLYPH}  НАЛАШТУВАННЯ СИСТЕМИ")
        title_lbl.setFont(QFont(Fonts.BODY, 14, QFont.Weight.Bold))
        title_lbl.setStyleSheet("color: #00bfff; letter-spacing: 1px;")
        layout.addWidget(title_lbl)

        # ── Розділ: Мова інтерфейсу ───────────────────────────────────────
        grp_lang = QGroupBox("Мова інтерфейсу / Language")
        grp_lang.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt_lang = QHBoxLayout(grp_lang)

        self._btn_lang_uk = QPushButton(f"{Icons.UK_FLAG} Українська (UK)")
        self._btn_lang_uk.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_lang_uk.clicked.connect(lambda: self._select_lang("uk"))

        self._btn_lang_en = QPushButton(f"{Icons.GB_FLAG} English (GB)")
        self._btn_lang_en.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_lang_en.clicked.connect(lambda: self._select_lang("en"))

        lyt_lang.addWidget(self._btn_lang_uk)
        lyt_lang.addWidget(self._btn_lang_en)
        layout.addWidget(grp_lang)
        self._update_lang_buttons()

        # ── Розділ: Оформлення інтерфейсу ─────────────────────────────────
        grp_layout = QGroupBox("Макет інтерфейсу / Layout")
        grp_layout.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt_layout = QHBoxLayout(grp_layout)

        self._combo_layout = QComboBox()
        self._populate_layout_options()
        self._select_current_layout_mode()
        self._combo_layout.currentIndexChanged.connect(self._on_layout_mode_changed)

        lyt_layout.addWidget(self._combo_layout)
        layout.addWidget(grp_layout)

        # ── Розділ: Зондування роутера ────────────────────────────────────
        grp_router = QGroupBox("Шлюз / Роутер")
        grp_router.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt_router = QVBoxLayout(grp_router)
        lyt_router.setSpacing(8)

        row_gw = QHBoxLayout()
        lbl_gw = QLabel("IP роутера:")
        lbl_gw.setMinimumWidth(90)
        row_gw.addWidget(lbl_gw)
        self._txt_gw = QLineEdit(self._gateway_ip or self._settings.get("router_ip", ""))
        self._txt_gw.setPlaceholderText("192.168.1.1")
        self._txt_gw.setMinimumWidth(180)
        self._txt_gw.setMinimumHeight(32)
        row_gw.addWidget(self._txt_gw, stretch=1)
        lyt_router.addLayout(row_gw)

        # Статус методу + кнопка — у двох окремих рядках для запобігання врізання
        self._lbl_probe_status = QLabel(f"Метод: {self._settings.get('router_method', 'не визначено')}")
        self._lbl_probe_status.setStyleSheet("color: #7aa3c8; font-size: 11px;")
        self._lbl_probe_status.setWordWrap(True)
        lyt_router.addWidget(self._lbl_probe_status)

        row_probe = QHBoxLayout()
        row_probe.addStretch()
        self._btn_probe = QPushButton(f"{Icons.SEARCH} Зондувати зараз")
        self._btn_probe.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_probe.setObjectName("btnProbeAction")
        self._btn_probe.setMinimumWidth(190)
        self._btn_probe.setMinimumHeight(32)
        self._btn_probe.clicked.connect(self._on_probe_click)
        row_probe.addWidget(self._btn_probe)
        lyt_router.addLayout(row_probe)

        layout.addWidget(grp_router)

        # ── Розділ: Інтервали опитування ─────────────────────────────────
        grp_intervals = QGroupBox("Інтервали опитування (секунди)")
        grp_intervals.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt_intervals = QHBoxLayout(grp_intervals)

        lyt_intervals.addWidget(QLabel("Трафік:"))
        self._spn_traffic = QSpinBox()
        self._spn_traffic.setRange(1, 60)
        self._spn_traffic.setValue(int(float(self._settings.get("interval_traffic_s", 1.0))))
        lyt_intervals.addWidget(self._spn_traffic)

        lyt_intervals.addWidget(QLabel("Пінг:"))
        self._spn_ping = QSpinBox()
        self._spn_ping.setRange(1, 60)
        self._spn_ping.setValue(int(float(self._settings.get("interval_ping_s", 5.0))))
        lyt_intervals.addWidget(self._spn_ping)

        layout.addWidget(grp_intervals)

        layout.addStretch()

        # ── Кнопки дії ───────────────────────────────────────────────────
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        btn_close = QPushButton("Закрити")
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self._save_and_close)
        btn_layout.addWidget(btn_close)

        layout.addLayout(btn_layout)

    def _populate_layout_options(self) -> None:
        """Заповнити випадаючий список режимів макету відповідно до поточної мови."""
        self._combo_layout.clear()
        if self._current_lang == "uk":
            self._combo_layout.addItem(f"Автоматичний (виїзне меню по {Icons.MENU_GLYPH}, клік зовні закриває)", "auto")
            self._combo_layout.addItem("Завжди відкритий сайдбар", "sidebar")
            self._combo_layout.addItem("Старий інтерфейс (вкладки меню вгорі)", "compact")
        else:
            self._combo_layout.addItem(f"Automatic (drawer via {Icons.MENU_GLYPH}, click outside closes)", "auto")
            self._combo_layout.addItem("Always open sidebar", "sidebar")
            self._combo_layout.addItem("Classic interface (horizontal menu tabs)", "compact")

    def _select_current_layout_mode(self) -> None:
        """Вибрати поточний збережений режим у списку."""
        current_mode = self._settings.get("layout_mode", "auto")
        for i in range(self._combo_layout.count()):
            if self._combo_layout.itemData(i) == current_mode:
                self._combo_layout.setCurrentIndex(i)
                break

    def _select_lang(self, lang: str) -> None:
        self._current_lang = lang
        self._settings.set("language", lang)
        self._settings.save()
        self._update_lang_buttons()
        # Оновити тексти списку макетів зі збереженням вибору
        current_mode = self._combo_layout.currentData() or self._settings.get("layout_mode", "auto")
        self._combo_layout.blockSignals(True)
        self._populate_layout_options()
        for i in range(self._combo_layout.count()):
            if self._combo_layout.itemData(i) == current_mode:
                self._combo_layout.setCurrentIndex(i)
                break
        self._combo_layout.blockSignals(False)
        self.language_changed.emit(lang)

    def _update_lang_buttons(self) -> None:
        active = (
            "background-color: #00bfff; color: #0a0d14; font-weight: bold; "
            "border: none; border-radius: 6px; padding: 6px 12px;"
        )
        inactive = (
            "background-color: #1f2530; color: #CAC9C9; "
            "border: 1px solid #3d495c; border-radius: 6px; padding: 6px 12px;"
        )
        if self._current_lang == "uk":
            self._btn_lang_uk.setStyleSheet(active)
            self._btn_lang_en.setStyleSheet(inactive)
        else:
            self._btn_lang_uk.setStyleSheet(inactive)
            self._btn_lang_en.setStyleSheet(active)

    def _on_layout_mode_changed(self, idx: int) -> None:
        mode = self._combo_layout.currentData()
        if mode:
            self._settings.set("layout_mode", mode)
            self._settings.save()
            self.layout_mode_changed.emit(mode)

    def _on_probe_click(self) -> None:
        ip = self._txt_gw.text().strip()
        if ip:
            self._settings.set("router_ip", ip)
            self._settings.save()
        self._lbl_probe_status.setText("⟳ Зондування…")
        self.probe_requested.emit()

    def set_probe_result(self, method: str) -> None:
        self._lbl_probe_status.setText(f"Метод: {method}")

    def _save_and_close(self) -> None:
        ip = self._txt_gw.text().strip()
        if ip:
            self._settings.set("router_ip", ip)
        self._settings.set("interval_traffic_s", float(self._spn_traffic.value()))
        self._settings.set("interval_ping_s", float(self._spn_ping.value()))
        self._settings.save()
        self.accept()

    def _apply_style(self) -> None:
        self.setStyleSheet("""
            QDialog {
                background-color: #252627;
                color: #CAC9C9;
                font-family: 'Montserrat', sans-serif;
            }
            QGroupBox {
                color: #00bfff;
                border: 1px solid #3d495c;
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
                font-family: 'Montserrat', sans-serif;
            }
            QLineEdit, QSpinBox, QComboBox {
                background-color: #1a1e24;
                color: #ffffff;
                border: 1px solid #3d495c;
                border-radius: 6px;
                padding: 5px 8px;
                font-family: 'Montserrat', sans-serif;
            }
            QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
                border-color: #00bfff;
            }
            QPushButton {
                background-color: #1a1e24;
                color: #CAC9C9;
                border: 1px solid #3d495c;
                border-radius: 6px;
                padding: 6px 14px;
                font-family: 'Montserrat', sans-serif;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #2a3340;
                border-color: #00bfff;
                color: #ffffff;
            }
            QPushButton#btnProbeAction {
                background-color: #00bfff;
                color: #0a0d14;
                border: none;
                font-weight: bold;
            }
            QPushButton#btnProbeAction:hover {
                background-color: #33ccff;
            }
        """)
