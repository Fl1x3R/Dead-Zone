"""
gui/device_page.py
==================
Сторінка пристрою (версія 0.7.0): затримка, втрати, доступність і трафік за годину, день або тиждень,
події лише цього пристрою. Відкривається з вкладки «Пристрої» замість таблиці.

Поки сторінка відкрита, головне вікно вимірює ping до цього пристрою, навіть якщо за ним не стежать
(без сповіщень): інакше графік звичайного пристрою завжди був би порожній.
"""
from __future__ import annotations

import time
from typing import List, Optional, Tuple

import pyqtgraph as pg
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QScrollArea, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from netops.analysis.device_stats import DeviceStats, device_stats
from netops.analysis.graph import WATCH_LIMIT, NetworkGraph
from netops.core.data_usage import format_bytes
from netops.core.database import Database
from netops.core.labels import event_type_label, level_label, node_state_label, node_type_label, vendor_label
from netops.core.messages import render_msg
from netops.core.models import Node
from netops.gui import hints
from netops.gui.dashboard import _KpiCard, _ms_str, _pct_str
from netops.gui.events import _LEVEL_COLORS
from netops.gui.theme import Colors, Icons
from netops.i18n import N_, _

# Період -> секунд, крок усереднення графіка
PERIODS = (("hour", N_("1 hour"), 3600, 30.0), ("day", N_("1 day"), 86400, 600.0),
           ("week", N_("7 days"), 7 * 86400, 3600.0))
_REFRESH_MS = {"hour": 5000, "day": 15000, "week": 60000}     # довший період змінюється повільніше
_CHART_H = 170


def duration_text(seconds: float) -> str:
    hours, rem = divmod(int(seconds), 3600)
    return _("{h} h {m} min").format(h=hours, m=rem // 60)


def _with_gaps(points: List[Tuple[float, Optional[float]]], step: float) -> Tuple[list, list]:
    """Ряд для графіка: там, де вимірів не було, лінія розривається, а не з'єднує далекі точки."""
    xs: list = []
    ys: list = []
    for ts, value in points:
        if xs and ts - xs[-1] > step * 2.5:
            xs.append(xs[-1] + step)
            ys.append(float("nan"))
        xs.append(ts)
        ys.append(float("nan") if value is None else float(value))
    return xs, ys


class AvailabilityBar(QWidget):
    """Смуга часу: зелене - у мережі, сіре - не було, темне - програма не працювала (невідомо)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._stats: Optional[DeviceStats] = None
        self.setFixedHeight(34)

    def set_stats(self, stats: DeviceStats) -> None:
        self._stats = stats
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(Colors.SURFACE_RAISED))
        stats = self._stats
        if stats is None or stats.until <= stats.since:
            return
        scale = self.width() / (stats.until - stats.since)
        for intervals, color in ((stats.monitored, Colors.OFFLINE), (stats.online, Colors.TOPOLOGY_ONLINE)):
            for start, end in intervals:
                painter.fillRect(QRectF((start - stats.since) * scale, 4, max(1.0, (end - start) * scale), 26),
                                 QColor(color))


class DevicePage(QWidget):
    """Одна сторінка для всіх пристроїв: show_device(id) підставляє потрібний."""

    back_requested = Signal()
    edit_requested = Signal(str)
    topology_requested = Signal(str)
    dashboard_requested = Signal(str)
    changed = Signal()                  # змінено «свій» або стеження

    def __init__(self, graph: NetworkGraph, db: Database, parent=None) -> None:
        super().__init__(parent)
        self._graph, self._db = graph, db
        self._client_traffic = None
        self._node_id = ""
        self.stats: Optional[DeviceStats] = None
        self._event_rows: Optional[list] = None      # що зараз у таблиці подій
        self._setup_ui()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)

    @property
    def node_id(self) -> str:
        return self._node_id

    def set_client_traffic(self, tracker) -> None:
        self._client_traffic = tracker

    def show_device(self, node_id: str) -> None:
        self._node_id = node_id
        self.refresh()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh()
        self._timer.start(_REFRESH_MS[self._cmb_period.currentData()])

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def _on_period(self, _index: int) -> None:
        self.refresh()
        if self._timer.isActive():
            self._timer.start(_REFRESH_MS[self._cmb_period.currentData()])

    # ------------------------------------------------------------------
    # Інтерфейс
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        self._btn_back = QPushButton()
        self._btn_back.clicked.connect(self.back_requested.emit)
        top.addWidget(self._btn_back)
        self._lbl_name = QLabel()
        self._lbl_name.setTextFormat(Qt.TextFormat.PlainText)     # ім'я задає сам пристрій у мережі
        self._lbl_name.setStyleSheet("font-size: 16px; font-weight: 800; color: #CAC9C9;")
        top.addWidget(self._lbl_name, stretch=1)
        self._cmb_period = QComboBox()
        self._cmb_period.setMinimumWidth(120)
        for code, title, _secs, _step in PERIODS:
            self._cmb_period.addItem(_(title), code)
        self._cmb_period.setCurrentIndex(1)
        self._cmb_period.currentIndexChanged.connect(self._on_period)
        top.addWidget(self._cmb_period)
        outer.addLayout(top)

        self._lbl_about = QLabel()
        self._lbl_about.setTextFormat(Qt.TextFormat.PlainText)
        self._lbl_about.setWordWrap(True)
        self._lbl_about.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._lbl_about.setStyleSheet(f"color: {Colors.TEXT_DIM}; font-size: 12px;")
        outer.addWidget(self._lbl_about)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._btn_watch = QPushButton()
        self._btn_watch.clicked.connect(self._toggle_watch)
        hints.attach(self._btn_watch, N_("Watch\nCheck this device often and notify when it disappears. Suits "
                                         "printers, cameras and servers; sleeping phones may seem gone."))
        self._btn_trust = QPushButton()
        self._btn_trust.clicked.connect(self._toggle_trust)
        self._btn_edit = QPushButton()
        self._btn_edit.clicked.connect(lambda: self.edit_requested.emit(self._node_id))
        self._btn_topology = QPushButton()
        self._btn_topology.clicked.connect(lambda: self.topology_requested.emit(self._node_id))
        self._btn_dashboard = QPushButton()
        self._btn_dashboard.clicked.connect(lambda: self.dashboard_requested.emit(self._node_id))
        for button in (self._btn_watch, self._btn_trust, self._btn_edit, self._btn_topology, self._btn_dashboard):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            buttons.addWidget(button)
        buttons.addStretch()
        outer.addLayout(buttons)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        lyt = QVBoxLayout(body)
        lyt.setContentsMargins(0, 0, 6, 0)
        lyt.setSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll, stretch=1)

        cards = QHBoxLayout()
        cards.setSpacing(8)
        self._kpi_rtt = _KpiCard("", Colors.RTT, Icons.LATENCY)
        self._kpi_loss = _KpiCard("", Colors.CRITICAL, Icons.LOSS)
        self._kpi_online = _KpiCard("", Colors.TOPOLOGY_ONLINE, Icons.DEVICE)
        self._kpi_traffic = _KpiCard("", Colors.RX, Icons.TRAFFIC)
        for card in (self._kpi_rtt, self._kpi_loss, self._kpi_online, self._kpi_traffic):
            cards.addWidget(card)
        lyt.addLayout(cards)

        self._lbl_online = self._title()
        lyt.addWidget(self._lbl_online)
        self._bar_online = AvailabilityBar()
        lyt.addWidget(self._bar_online)

        self._lbl_no_ping = QLabel()
        self._lbl_no_ping.setWordWrap(True)
        self._lbl_no_ping.setStyleSheet(f"color: {Colors.TEXT_MUTED}; font-size: 12px;")
        lyt.addWidget(self._lbl_no_ping)

        charts = QGridLayout()
        charts.setSpacing(8)
        self._lbl_rtt, self._lbl_loss = self._title(), self._title()
        self._plot_rtt, self._plot_loss = self._plot(), self._plot()
        self._curve_rtt = self._plot_rtt.plot(pen=pg.mkPen(Colors.RTT, width=2), connect="finite")
        self._curve_loss = self._plot_loss.plot(pen=pg.mkPen(Colors.CRITICAL, width=2), connect="finite")
        self._plot_loss.setYRange(0, 100)
        for col, (label, plot) in enumerate(((self._lbl_rtt, self._plot_rtt), (self._lbl_loss, self._plot_loss))):
            charts.addWidget(label, 0, col)
            charts.addWidget(plot, 1, col)
            charts.setColumnStretch(col, 1)
        lyt.addLayout(charts)

        self._lbl_traffic = self._title()
        lyt.addWidget(self._lbl_traffic)
        self._lbl_no_traffic = QLabel()
        self._lbl_no_traffic.setWordWrap(True)
        self._lbl_no_traffic.setStyleSheet(f"color: {Colors.TEXT_MUTED}; font-size: 12px;")
        lyt.addWidget(self._lbl_no_traffic)
        self._plot_traffic = self._plot()
        self._bars_rx = pg.BarGraphItem(x=[], height=[], width=1, brush=Colors.RX, pen=None)
        self._bars_tx = pg.BarGraphItem(x=[], height=[], width=1, brush=Colors.TX, pen=None)
        self._plot_traffic.addItem(self._bars_rx)
        self._plot_traffic.addItem(self._bars_tx)
        lyt.addWidget(self._plot_traffic)

        self._lbl_events = self._title()
        lyt.addWidget(self._lbl_events)
        self._events = QTableWidget(0, 4)
        self._events.verticalHeader().setVisible(False)
        self._events.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._events.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        header = self._events.horizontalHeader()
        for col in range(3):       # не ResizeToContents: він переміряє весь стовпець після кожної комірки
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._events.setMinimumHeight(180)
        lyt.addWidget(self._events)
        lyt.addStretch()
        self.retranslate_ui()

    @staticmethod
    def _title() -> QLabel:
        label = QLabel()
        label.setStyleSheet(f"color: {Colors.TEXT_DIM}; font-size: 12px; font-weight: 700;")
        return label

    @staticmethod
    def _plot() -> pg.PlotWidget:
        plot = pg.PlotWidget(axisItems={"bottom": pg.DateAxisItem()})
        plot.setBackground(Colors.PANEL_DARK)
        plot.showGrid(x=True, y=True, alpha=0.15)
        plot.setMouseEnabled(x=False, y=False)      # коліщатко гортає сторінку, а не масштабує графік
        plot.getPlotItem().setMenuEnabled(False)
        plot.getPlotItem().hideButtons()
        plot.wheelEvent = lambda event: event.ignore()
        plot.getAxis("left").enableAutoSIPrefix(False)
        plot.setFixedHeight(_CHART_H)
        return plot

    def retranslate_ui(self) -> None:
        self._btn_back.setText("‹ " + _("Back"))
        self._btn_edit.setText(_("Edit…"))
        self._btn_topology.setText(_("Show on the topology"))
        self._btn_dashboard.setText(_("Show on the dashboard"))
        for i, (_code, title, _secs, _step) in enumerate(PERIODS):
            self._cmb_period.setItemText(i, _(title))
        self._kpi_rtt.set_title(_("Latency"))
        self._kpi_loss.set_title(_("Packet Loss"))
        self._kpi_online.set_title(_("Availability"))
        self._kpi_traffic.set_title(_("Traffic"))
        self._lbl_online.setText(_("Availability"))
        self._lbl_rtt.setText(_("Latency") + ", " + _("ms"))
        self._lbl_loss.setText(_("Packet Loss") + ", %")
        self._lbl_events.setText(_("Events of this device"))
        self._events.setHorizontalHeaderLabels([_("Time"), _("Level"), _("Type"), _("Description")])
        self._lbl_no_ping.setText(_("No latency measurements for this period. They are taken while this page is open "
                                    "or all the time if you watch the device."))
        self._lbl_traffic.setText(_("Traffic by hour, MB"))
        self.refresh()

    # ------------------------------------------------------------------
    # Дані
    # ------------------------------------------------------------------

    def refresh(self) -> None:
        node = self._graph.get_node(self._node_id) if self._node_id else None
        if node is None:
            return
        self._show_header(node)
        code, _title, seconds, step = PERIODS[max(0, self._cmb_period.currentIndex())]
        now = time.time()
        stats = self.stats = device_stats(self._db, self._graph, node.id, now - seconds, now, step)

        self._kpi_rtt.set_value(_ms_str(stats.rtt_avg), "" if stats.rtt_avg is None else _(
            "avg {avg} · max {max}").format(avg=_ms_str(stats.rtt_avg), max=_ms_str(stats.rtt_max)))
        self._kpi_loss.set_value(_pct_str(stats.loss_avg))
        share = stats.availability
        self._kpi_online.set_value(_pct_str(share), "" if share is None else _("{online} of {total}").format(
            online=duration_text(stats.online_s), total=duration_text(stats.monitored_s)))
        self._bar_online.set_stats(stats)

        self._lbl_no_ping.setVisible(not stats.points)
        for plot, curve, column in ((self._plot_rtt, self._curve_rtt, 1), (self._plot_loss, self._curve_loss, 2)):
            xs, ys = _with_gaps([(p[0], p[column]) for p in stats.points], step)
            curve.setData(xs, ys)
            plot.setXRange(stats.since, stats.until, padding=0)
        self._show_traffic(stats)
        self._show_events(stats)

    def _show_header(self, node: Node) -> None:
        self._lbl_name.setText(node.display_name())
        extra = node.extra or {}
        parts = [node_state_label(node.state), node_type_label(node.node_type), vendor_label(node.vendor),
                 extra.get("model"), node.ip, node.mac, extra.get("notes")]
        self._lbl_about.setText(" · ".join(str(p) for p in parts if p))
        editable = self._graph.can_rename(node.id)
        watched = self._graph.is_watched(node.id)
        self._btn_watch.setText(_("Stop watching") if watched else _("Watch"))
        self._btn_watch.setEnabled(editable and not extra.get("is_self"))
        self._btn_trust.setText(_("Mark as unknown") if self._graph.is_trusted(node.id) else _("Mark as own"))
        self._btn_trust.setEnabled(editable)
        self._btn_edit.setEnabled(editable)
        self._btn_dashboard.setEnabled(bool(node.mac) and not extra.get("is_self"))

    def _show_traffic(self, stats: DeviceStats) -> None:
        rx, tx = sum(r[1] for r in stats.traffic), sum(r[2] for r in stats.traffic)
        self._kpi_traffic.set_value(f"↓ {format_bytes(rx)}" if stats.traffic else "—",
                                    f"↑ {format_bytes(tx)}" if stats.traffic else "")
        available = self._client_traffic is not None and self._client_traffic.available
        self._lbl_no_traffic.setText(
            _("Collecting data: traffic appears after the second reading of the router counters (about a minute).")
            if available else
            _("The router does not report traffic per device. Supported: MikroTik, OpenWrt (Wi-Fi clients), "
              "Keenetic, UniFi, Tenda (RX), ASUS (firmware 388+)."))
        self._lbl_no_traffic.setVisible(not stats.traffic)
        self._plot_traffic.setVisible(bool(stats.traffic))
        hours = [r[0] for r in stats.traffic]
        self._bars_rx.setOpts(x=[h + 1000 for h in hours], height=[r[1] / 1e6 for r in stats.traffic], width=1300)
        self._bars_tx.setOpts(x=[h + 2500 for h in hours], height=[r[2] / 1e6 for r in stats.traffic], width=1300)
        # Трафік відомий лише за цілі години, тож за «1 годину» видно їх повністю
        self._plot_traffic.setXRange(min([stats.since, *hours]), max([stats.until, *(h + 3600 for h in hours)]),
                                     padding=0)

    def _show_events(self, stats: DeviceStats) -> None:
        rows = [(event.level, time.strftime("%d.%m %H:%M:%S", time.localtime(event.ts)), level_label(event.level),
                 event_type_label(event.event_type), render_msg(event.description)) for event in stats.events]
        if rows == self._event_rows:
            return
        self._event_rows = rows
        scroll = self._events.verticalScrollBar().value()
        self._events.setRowCount(len(rows))
        for row, (level, *cells) in enumerate(rows):
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setForeground(QColor(_LEVEL_COLORS.get(level, Colors.TEXT_PRIMARY)))
                self._events.setItem(row, col, item)
        for col in range(3):
            self._events.resizeColumnToContents(col)
        self._events.verticalScrollBar().setValue(scroll)

    # ------------------------------------------------------------------
    # Дії
    # ------------------------------------------------------------------

    def _toggle_watch(self) -> None:
        if self._graph.set_watched(self._node_id, not self._graph.is_watched(self._node_id)) is None:
            QMessageBox.information(self, _("Watch"),
                                    _("You can watch up to {n} devices at a time.").format(n=WATCH_LIMIT))
        self.refresh()
        self.changed.emit()

    def _toggle_trust(self) -> None:
        self._graph.set_trusted(self._node_id, not self._graph.is_trusted(self._node_id))
        self.refresh()
        self.changed.emit()
