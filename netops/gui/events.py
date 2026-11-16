"""
gui/events.py
=============
Вкладка «Події» (F-4.6).
Тиждень 1: базова таблиця журналу подій.
Тиждень 5: фільтри, пошук, тост-сповіщення Windows.
"""

from __future__ import annotations

import time
from typing import List

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget, QPushButton,
)

from netops.core.database import Database
from netops.core.models import Event, EventLevel
from netops.gui.theme import Colors


_LEVEL_COLORS = {
    EventLevel.INFO:     Colors.TEXT_MUTED,
    EventLevel.WARNING:  Colors.WARNING,
    EventLevel.CRITICAL: Colors.EVENT_CRITICAL,
}


class EventsTab(QWidget):
    """Вкладка журналу подій."""

    def __init__(self, db: Database, parent=None) -> None:
        super().__init__(parent)
        self._db = db
        self._setup_ui()
        self._load_recent()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        # Панель інструментів
        toolbar = QHBoxLayout()
        self._lbl_title = QLabel(" Журнал подій")
        self._lbl_title.setStyleSheet("font-size: 15px; font-weight: 800; color: #CAC9C9; font-family: 'Montserrat', sans-serif;")
        toolbar.addWidget(self._lbl_title)
        toolbar.addStretch()

        self._btn_clear = QPushButton(" Очистити")
        self._btn_clear.clicked.connect(self._clear)
        toolbar.addWidget(self._btn_clear)
        layout.addLayout(toolbar)

        # Таблиця
        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(["Час", "Рівень", "Тип", "Об'єкт", "Опис"])
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        self._table.setColumnWidth(0, 130)
        self._table.setColumnWidth(1, 80)
        self._table.setColumnWidth(2, 130)
        self._table.setColumnWidth(3, 150)
        self._table.setStyleSheet("""
            QTableWidget {
                background-color: #252627;
                alternate-background-color: #252627;
                color: #CAC9C9;
                border: 1px solid #969696;
                border-radius: 6px;
                font-family: 'Montserrat', sans-serif;
                gridline-color: #969696;
            }
            QHeaderView::section {
                background-color: #252627;
                color: #969696;
                font-weight: bold;
                border: 1px solid #969696;
                padding: 4px;
            }
        """)
        layout.addWidget(self._table, stretch=1)

    def retranslate_ui(self, lang: str = "uk") -> None:
        """Перекласти заголовки таблиці подій."""
        self._lbl_title.setText(" Журнал подій" if lang == "uk" else " Event Log")
        self._btn_clear.setText(" Очистити журнал" if lang == "uk" else " Clear Log")
        headers = ["Час", "Рівень", "Тип", "Об'єкт", "Опис"] if lang == "uk" else ["Time", "Level", "Type", "Object", "Description"]
        self._table.setHorizontalHeaderLabels(headers)
        self._table.verticalHeader().setVisible(False)
        self._table.setColumnWidth(0, 130)
        self._table.setColumnWidth(1, 80)
        self._table.setColumnWidth(2, 130)
        self._table.setColumnWidth(3, 150)

    def _load_recent(self) -> None:
        """Завантажити останні події з БД."""
        since = time.time() - 24 * 3600
        try:
            events = self._db.get_events(since_ts=since, limit=200)
            for event in reversed(events):
                self._insert_row(event)
        except Exception:
            pass

    @Slot(object)
    def add_event(self, event: Event) -> None:
        """Додати нову подію на початок таблиці (викликається з MainWindow)."""
        self._insert_row(event, prepend=True)

    def _insert_row(self, event: Event, prepend: bool = False) -> None:
        row = 0 if prepend else self._table.rowCount()
        if prepend:
            self._table.insertRow(0)
        else:
            self._table.insertRow(row)

        color = _LEVEL_COLORS.get(event.level, Colors.TEXT_PRIMARY)
        ts_str = time.strftime("%d.%m %H:%M:%S", time.localtime(event.ts))

        cells = [
            ts_str,
            event.level.value,
            event.event_type.value,
            event.obj_id,
            event.description,
        ]
        for col, text in enumerate(cells):
            item = QTableWidgetItem(text)
            item.setForeground(QColor(color))
            self._table.setItem(row, col, item)

        # Обмежити до 1000 рядків
        while self._table.rowCount() > 1000:
            self._table.removeRow(self._table.rowCount() - 1)

    @Slot()
    def _clear(self) -> None:
        self._table.setRowCount(0)
