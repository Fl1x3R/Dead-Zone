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
from netops.gui.theme import Fonts, Glyphs


class SettingsDialog(QDialog):
    """Вікно налаштувань програми."""

    language_changed = Signal(str)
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
        title_lbl = QLabel("НАЛАШТУВАННЯ СИСТЕМИ")
        title_lbl.setFont(QFont(Fonts.BODY, 14, QFont.Weight.Bold))
        title_lbl.setStyleSheet("color: #969696; letter-spacing: 1px;")
        layout.addWidget(title_lbl)

        # ── Розділ: Мова інтерфейсу ───────────────────────────────────────
        grp_lang = QGroupBox("Мова інтерфейсу / Language")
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
        grp_router = QGroupBox("Шлюз / Роутер")
        grp_router.setFont(QFont(Fonts.BODY, 10, QFont.Weight.Bold))
        lyt_router = QVBoxLayout(grp_router)
        lyt_router.setSpacing(8)

        row_gw = QHBoxLayout()
        lbl_gw = QLabel("IP роутера:")
        lbl_gw.setFixedWidth(90)
        row_gw.addWidget(lbl_gw)
        self._txt_gw = QLineEdit(self._gateway_ip or self._settings.get("router_ip", ""))
        self._txt_gw.setPlaceholderText("192.168.1.1")
        self._txt_gw.setMinimumWidth(180)
        self._txt_gw.setFixedHeight(36)
        row_gw.addWidget(self._txt_gw, stretch=1)
        lyt_router.addLayout(row_gw)

        # Статус методу + кнопка — у двох окремих рядках для запобігання врізання
        self._lbl_probe_status = QLabel(f"Метод: {self._settings.get('router_method', 'не визначено')}")
        self._lbl_probe_status.setStyleSheet("color: #737373; font-size: 11px;")
        self._lbl_probe_status.setWordWrap(True)
        lyt_router.addWidget(self._lbl_probe_status)

        row_probe = QHBoxLayout()
        row_probe.addStretch()
        self._btn_probe = QPushButton("Зондувати зараз")
        self._btn_probe.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_probe.setObjectName("btnProbeAction")
        self._btn_probe.setMinimumWidth(190)
        self._btn_probe.setMinimumHeight(36)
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

    def _select_lang(self, lang: str) -> None:
        self._current_lang = lang
        self._settings.set("language", lang)
        self._settings.save()
        self._update_lang_buttons()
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
        if self._current_lang == "uk":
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
        """)
