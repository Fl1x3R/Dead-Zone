"""
gui/events.py
=============
Вкладка «Події» (F-4.6): журнал з часом, рівнем, типом, об'єктом і описом.

Версія 0.4.5: фільтри (рівень, тип, період) і пошук по тексту. Журнал читається з БД
(не лише події поточного сеансу); «Скинути фільтри» нічого не видаляє, а «Очистити журнал»
видаляє події з БД лише після підтвердження.
"""

from __future__ import annotations

import time
from typing import List

from PySide6.QtCore import QDateTime, Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QDateTimeEdit, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from netops.core.database import Database
from netops.core.labels import event_type_label, level_label
from netops.core.messages import render_msg
from netops.core.models import Event, EventLevel
from netops.core.notify_policy import CATEGORIES, CATEGORY_TITLES, category_of
from netops.gui.theme import Colors
from netops.i18n import N_, _

_LEVEL_COLORS = {
    EventLevel.INFO:     Colors.TEXT_MUTED,
    EventLevel.WARNING:  Colors.WARNING,
    EventLevel.CRITICAL: Colors.EVENT_CRITICAL,
}

# Період фільтра -> секунд назад (журнал зберігається 30 діб)
_PERIODS = (("day", N_("Today"), None), ("week", N_("7 days"), 7 * 86400), ("month", N_("30 days"), 30 * 86400),
            ("custom", N_("Date range…"), None))
_DEFAULT_PERIOD = "month"
_TS_FORMAT = "%d.%m.%Y %H:%M:%S"     # так подія шукається й за датою / часом («30.11», «12:05»)
_MAX_EVENTS = 5000          # у пам'яті вкладки; старіші за 30 діб видаляє політика зберігання


def _start_of_today(now: float) -> float:
    lt = time.localtime(now)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


class EventsTab(QWidget):
    """Вкладка журналу подій."""

    def __init__(self, db: Database, parent=None) -> None:
        super().__init__(parent)
        self._db = db
        self._events: List[Event] = []          # усі завантажені події, новіші першими
        self._setup_ui()
        self._load_recent()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        toolbar = QHBoxLayout()
        self._lbl_title = QLabel(_(" Event Log"))
        self._lbl_title.setStyleSheet("font-size: 15px; font-weight: 800; color: #CAC9C9; font-family: 'Montserrat', sans-serif;")
        toolbar.addWidget(self._lbl_title)
        toolbar.addStretch()
        self._btn_clear = QPushButton(_(" Clear Log"))
        self._btn_clear.setToolTip(_("Delete all events from the journal (asks for confirmation)"))
        self._btn_clear.clicked.connect(self._clear)
        toolbar.addWidget(self._btn_clear)
        layout.addLayout(toolbar)

        filters = QHBoxLayout()
        filters.setSpacing(8)
        self._search = QLineEdit()
        self._search.setPlaceholderText(_("Search: device, address, text, date or time…"))
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._apply_filters)
        filters.addWidget(self._search, stretch=2)
        self._cmb_level = QComboBox()
        self._cmb_category = QComboBox()
        self._cmb_period = QComboBox()
        for combo in (self._cmb_level, self._cmb_category, self._cmb_period):
            combo.currentIndexChanged.connect(self._apply_filters)
            filters.addWidget(combo, stretch=1)
        self._fill_combos()
        self._btn_reset = QPushButton(_("Reset filters"))
        self._btn_reset.clicked.connect(self._reset_filters)
        filters.addWidget(self._btn_reset)
        layout.addLayout(filters)

        # Діапазон дат і часу (період «Діапазон дат…»): від - до, з календарем
        range_row = QHBoxLayout()
        range_row.setSpacing(8)
        self._lbl_from = QLabel(_("From:"))
        self._lbl_to = QLabel(_("To:"))
        now = QDateTime.currentDateTime()
        self._dt_from = QDateTimeEdit(now.addDays(-1))
        self._dt_to = QDateTimeEdit(now)
        for edit in (self._dt_from, self._dt_to):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd.MM.yyyy HH:mm")
            edit.dateTimeChanged.connect(self._apply_filters)
        for widget in (self._lbl_from, self._dt_from, self._lbl_to, self._dt_to):
            range_row.addWidget(widget)
        range_row.addStretch()
        self._range_widgets = (self._lbl_from, self._dt_from, self._lbl_to, self._dt_to)
        layout.addLayout(range_row)
        self._update_range_visibility()

        self._lbl_count = QLabel()
        self._lbl_count.setStyleSheet("color: #737373; font-size: 11px;")
        layout.addWidget(self._lbl_count)

        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(self._header_labels())
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        self._set_column_widths()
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

    def _set_column_widths(self) -> None:
        for col, width in enumerate((130, 80, 130, 150)):
            self._table.setColumnWidth(col, width)

    def _fill_combos(self) -> None:
        """Пункти фільтрів поточною мовою; вибір зберігається."""
        specs = (
            (self._cmb_level, [("", N_("All levels"))] + [(lvl.value, None) for lvl in EventLevel]),
            (self._cmb_category, [("", N_("All types"))] + [(c, CATEGORY_TITLES[c]) for c in CATEGORIES]),
            (self._cmb_period, [(code, title) for code, title, _secs in _PERIODS]),
        )
        for combo, items in specs:
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for value, title in items:
                combo.addItem(level_label(EventLevel(value)) if title is None else _(title), value)
            idx = combo.findData(current) if current is not None else -1
            if idx < 0:
                idx = combo.findData(_DEFAULT_PERIOD) if combo is self._cmb_period else 0
            combo.setCurrentIndex(idx)
            combo.blockSignals(False)

    @staticmethod
    def _event_cells(event: Event) -> list:
        """Рівень, тип, об'єкт і опис події активною мовою."""
        return [
            level_label(event.level),
            event_type_label(event.event_type),
            event.obj_id,
            render_msg(event.description),
        ]

    @staticmethod
    def _header_labels() -> list:
        return [_("Time"), _("Level"), _("Type"), _("Object"), _("Description")]

    def retranslate_ui(self) -> None:
        """Перекласти заголовки, фільтри й рядки журналу."""
        self._lbl_title.setText(_(" Event Log"))
        self._btn_clear.setText(_(" Clear Log"))
        self._btn_clear.setToolTip(_("Delete all events from the journal (asks for confirmation)"))
        self._btn_reset.setText(_("Reset filters"))
        self._lbl_from.setText(_("From:"))
        self._lbl_to.setText(_("To:"))
        self._search.setPlaceholderText(_("Search: device, address, text, date or time…"))
        self._table.setHorizontalHeaderLabels(self._header_labels())
        self._fill_combos()
        self._apply_filters()
        self._table.verticalHeader().setVisible(False)
        self._set_column_widths()

    # ------------------------------------------------------------------
    # Дані й фільтри
    # ------------------------------------------------------------------

    def _load_recent(self) -> None:
        """Завантажити події з БД (за 30 діб - межа політики зберігання)."""
        since = time.time() - 30 * 24 * 3600
        try:
            self._events = self._db.get_events(since_ts=since, limit=_MAX_EVENTS)
        except Exception:
            self._events = []
        self._apply_filters()

    def matches(self, event: Event, now: float | None = None) -> bool:
        """Чи проходить подія поточні фільтри (рівень, тип, період, пошук)."""
        level = self._cmb_level.currentData()
        if level and event.level.value != level:
            return False
        category = self._cmb_category.currentData()
        if category and category_of(event) != category:
            return False
        now = time.time() if now is None else now
        period = self._cmb_period.currentData()
        if period == "custom":
            since = self._dt_from.dateTime().toSecsSinceEpoch()
            until = self._dt_to.dateTime().toSecsSinceEpoch() + 59      # до кінця вибраної хвилини
            if not since <= event.ts <= until:
                return False
        else:
            secs = next((s for code, _t, s in _PERIODS if code == period), None)
            since = _start_of_today(now) if period == "day" else (now - secs if secs else 0)
            if event.ts < since:
                return False
        needle = self._search.text().strip().lower()
        if needle:
            stamp = time.strftime(_TS_FORMAT, time.localtime(event.ts))
            haystack = " ".join([stamp, event.obj_id or "", *self._event_cells(event)]).lower()
            if needle not in haystack:
                return False
        return True

    def _update_range_visibility(self) -> None:
        custom = self._cmb_period.currentData() == "custom"
        for widget in getattr(self, "_range_widgets", ()):
            widget.setVisible(custom)

    @Slot()
    def _apply_filters(self, *_args) -> None:
        if not hasattr(self, "_table") or not hasattr(self, "_dt_to"):
            return
        self._update_range_visibility()
        now = time.time()
        shown = [e for e in self._events if self.matches(e, now)][:1000]
        self._table.setRowCount(0)
        for event in shown:
            self._insert_row(event)
        self._update_count(len(shown))

    def _update_count(self, shown: int) -> None:
        self._lbl_count.setText(_("Shown: {shown} of {total}").format(shown=shown, total=len(self._events)))

    @Slot()
    def _reset_filters(self) -> None:
        for combo in (self._cmb_level, self._cmb_category):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self._cmb_period.blockSignals(True)
        self._cmb_period.setCurrentIndex(self._cmb_period.findData(_DEFAULT_PERIOD))
        self._cmb_period.blockSignals(False)
        self._search.blockSignals(True)
        self._search.clear()
        self._search.blockSignals(False)
        self._apply_filters()

    @Slot(object)
    def add_event(self, event: Event) -> None:
        """Нова подія (з MainWindow): у журнал вкладки і на початок таблиці, якщо проходить фільтри."""
        self._events.insert(0, event)
        del self._events[_MAX_EVENTS:]
        if self.matches(event):
            self._insert_row(event, prepend=True)
            while self._table.rowCount() > 1000:
                self._table.removeRow(self._table.rowCount() - 1)
        self._update_count(self._table.rowCount())

    def _insert_row(self, event: Event, prepend: bool = False) -> None:
        row = 0 if prepend else self._table.rowCount()
        self._table.insertRow(row)
        color = _LEVEL_COLORS.get(event.level, Colors.TEXT_PRIMARY)
        ts_str = time.strftime("%d.%m %H:%M:%S", time.localtime(event.ts))
        for col, text in enumerate([ts_str, *self._event_cells(event)]):
            item = QTableWidgetItem(text)
            item.setForeground(QColor(color))
            if col == 0:
                item.setData(Qt.ItemDataRole.UserRole, event)
            self._table.setItem(row, col, item)

    def visible_events(self) -> List[Event]:
        """Події в таблиці зверху вниз (для тестів і експорту)."""
        result = []
        for row in range(self._table.rowCount()):
            item = self._table.item(row, 0)
            if item is not None:
                result.append(item.data(Qt.ItemDataRole.UserRole))
        return result

    def confirm_clear(self) -> bool:
        """Діалог підтвердження (тести підмінюють)."""
        answer = QMessageBox.question(
            self, _("Clear the journal"),
            _("Delete all events from the journal? This cannot be undone."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    @Slot()
    def _clear(self) -> None:
        if not self.confirm_clear():
            return
        try:
            self._db.delete_events()
        except Exception:
            return
        self._events = []
        self._apply_filters()
