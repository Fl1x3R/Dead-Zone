"""
gui/dashboard.py
================
Вкладка «Дашборд» (F-3.x).
Дашборд з KPI, утилізацією,
вибором часового періоду, графіком Jitter та панеллю топ-пристроїв.

Функціональні вимоги:
  F-3.1  Поточна швидкість передавання по вибраному каналу/пристрою
  F-3.2  Відсоток використання пропускної здатності
  F-3.3  Графіки динаміки навантаження в реальному часі
  F-3.4  Середнє та максимальне значення за вибраний період
         (1 хв, 15 хв, 1 год, доба, довільний)
  F-3.5  Графіки затримки, jitter, втрат
  F-3.6  Топ пристроїв за споживанням трафіку

Графіки:
  • Трафік (Rx/Tx) — з автоматичним масштабуванням одиниць
  • Утилізація каналу (%) — з порогами 70%/90%
  • Стабільність зв'язку (RTT) — для шлюзу, DNS, зовнішнього
  • Джитер (Jitter) — окремий графік
  • Втрати пакетів (Loss %) — по кожній цілі
"""

from __future__ import annotations

import time
from collections import deque
from typing import Dict, List, Optional, Tuple

import pyqtgraph as pg
from PySide6.QtCore import Qt, Slot, QTimer, QRect, Signal, QEvent, QSize
from PySide6.QtGui import QAction, QBrush, QColor, QCursor, QIcon
from PySide6.QtWidgets import (
    QApplication, QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QSplitter, QVBoxLayout, QWidget, QFrame, QSizePolicy,
    QTableWidget, QTableWidgetItem, QHeaderView, QProgressBar,
    QMenu, QToolButton, QMdiArea, QMdiSubWindow,
)
from netops.core.database import Database
from netops.core.models import Metric, Node, NodeType
from netops.analysis.graph import NetworkGraph
from netops.gui.i18n import tr
from netops.config.settings import Settings
from netops.gui.theme import Colors, Icons, themed_icon, themed_pixmap

# Кількість точок на графіку (N секунд history)
_HISTORY = 300  # 5 хвилин при інтервалі 1с

# Часові інтервали для вибору періоду (F-3.4) у секундах
_PERIODS = {
    "realtime": 0,       # реальний час (живі дані)
    "1min":     60,
    "15min":    900,
    "1hour":    3600,
    "1day":     86400,
    "all":      0,       # увесь час (з БД)
}


def _icon_label(path, size: int = 16) -> QLabel:
    """Create a compact QLabel containing one shared PNG icon."""
    label = QLabel()
    label.setStyleSheet("background: transparent; border: none; padding: 0px;")
    pixmap = themed_pixmap(path).scaled(
        size, size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    label.setPixmap(pixmap)
    label.setFixedSize(size, size)
    return label


def _chart_panel():
    """Build a chart container frame for subwindows without duplicate headers."""
    group = QFrame()
    group.setStyleSheet("background: transparent; border: none;")
    layout = QVBoxLayout(group)
    layout.setContentsMargins(4, 4, 4, 4)
    layout.setSpacing(0)
    return group, layout


def _style_metric_plot(plot: pg.PlotWidget) -> None:
    """Keep the metric axes visible even when the first values are all zero."""
    plot.setBackground(Colors.PANEL_DARK)
    for axis_name in ("left", "bottom"):
        axis = plot.getAxis(axis_name)
        axis.setPen(QColor(Colors.BORDER_SOFT))
        axis.setTextPen(QColor(Colors.TEXT_MUTED))


class _ChartSubWindow(QMdiSubWindow):
    """Вікно графіка всередині робочої області дашборда."""

    closed = Signal(str)

    def __init__(self, chart_key: str, parent=None) -> None:
        super().__init__(parent)
        self.chart_key = chart_key
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setWindowFlags(
            Qt.WindowType.SubWindow
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setMinimumSize(180, 140)
        self._dashboard = None

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self._dashboard is not None:
            self._dashboard._on_chart_window_moved(self)

    def closeEvent(self, event) -> None:
        self.closed.emit(self.chart_key)
        event.ignore()


def _bps_str(bps: float, lang: str = "uk") -> str:
    """Конвертувати біт/с у зручний рядок."""
    unit_g = "Гбіт/с" if lang == "uk" else "Gbps"
    unit_m = "Мбіт/с" if lang == "uk" else "Mbps"
    unit_k = "Кбіт/с" if lang == "uk" else "Kbps"
    unit_b = "біт/с" if lang == "uk" else "bps"
    if bps >= 1e9:
        return f"{bps/1e9:.2f} {unit_g}"
    if bps >= 1e6:
        return f"{bps/1e6:.2f} {unit_m}"
    if bps >= 1e3:
        return f"{bps/1e3:.1f} {unit_k}"
    return f"{bps:.0f} {unit_b}"


def _ms_str(ms: Optional[float], lang: str = "uk") -> str:
    """Конвертувати мс у зручний рядок."""
    if ms is None:
        return "—"
    unit_s = "с" if lang == "uk" else "s"
    unit_ms = "мс" if lang == "uk" else "ms"
    if ms >= 1000:
        return f"{ms/1000:.2f} {unit_s}"
    return f"{ms:.1f} {unit_ms}"


def _pct_str(pct: Optional[float]) -> str:
    """Конвертувати відсоток у рядок."""
    if pct is None:
        return "—"
    return f"{pct:.1f}%"


def _bytes_str(bytes_val: float, lang: str = "uk") -> str:
    """Конвертувати байти у зручний рядок."""
    unit_g = "ГБ" if lang == "uk" else "GB"
    unit_m = "МБ" if lang == "uk" else "MB"
    unit_k = "КБ" if lang == "uk" else "KB"
    unit_b = "Б" if lang == "uk" else "B"
    if bytes_val >= 1e9:
        return f"{bytes_val/1e9:.2f} {unit_g}"
    if bytes_val >= 1e6:
        return f"{bytes_val/1e6:.1f} {unit_m}"
    if bytes_val >= 1e3:
        return f"{bytes_val/1e3:.0f} {unit_k}"
    return f"{bytes_val:.0f} {unit_b}"


class _KpiCard(QFrame):
    """Сучасна KPI-картка з двосторонніми акцентними смужками (зліва та справа)."""

    def __init__(
        self, title: str, color: str, icon=None, parent=None
    ) -> None:
        super().__init__(parent)
        self._color = color
        self._icon = icon
        self.setFixedHeight(76)
        self.setObjectName("kpiCard")
        self.setStyleSheet(f"""
            QFrame#kpiCard {{
                background-color: {Colors.SURFACE_RAISED};
                border: 1px solid {Colors.BORDER_SOFT};
                border-radius: 8px;
                border-left: 4px solid {color};
                border-right: 4px solid {color};
            }}
        """)

        lyt = QVBoxLayout(self)
        lyt.setContentsMargins(12, 6, 12, 6)
        lyt.setSpacing(1)

        # Заголовок
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(5)
        if icon:
            title_row.addWidget(_icon_label(icon, 14))
        self._title_lbl = QLabel(title)
        self._title_lbl.setStyleSheet(
            "color: #737373; font-size: 11px; font-weight: 700; font-family: 'Montserrat', sans-serif; border: none; background: transparent;"
        )
        title_row.addWidget(self._title_lbl)
        title_row.addStretch()
        lyt.addLayout(title_row)

        # Значення
        self._val_lbl = QLabel("—")
        self._val_lbl.setStyleSheet(
            f"color: {color}; font-size: 20px; font-weight: 800; font-family: 'Montserrat', sans-serif; border: none; background: transparent;"
        )
        lyt.addWidget(self._val_lbl)

        # Підпис (avg/max)
        self._sub_lbl = QLabel("")
        self._sub_lbl.setStyleSheet(
            "color: #737373; font-size: 10px; font-weight: 600; font-family: 'Montserrat', sans-serif; border: none; background: transparent;"
        )
        lyt.addWidget(self._sub_lbl)

    def set_title(self, title: str) -> None:
        """Оновити заголовок картки (для перемикання мови)."""
        self._title_lbl.setText(title)

    def set_value(self, text: str, subtitle: str = "") -> None:
        self._val_lbl.setText(text)
        self._sub_lbl.setText(subtitle)


class _UtilizationBar(QFrame):
    """Картка утилізації з прогрес-баром (F-3.2)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(76)
        self.setObjectName("utilCard")
        self._pct = 0.0
        self._update_card_style(0.0)

        lyt = QVBoxLayout(self)
        lyt.setContentsMargins(12, 6, 12, 6)
        lyt.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(5)
        title_row.addWidget(_icon_label(Icons.UTILIZATION, 14))
        self._title_lbl = QLabel("Утилізація")
        self._title_lbl.setStyleSheet(
            "color: #737373; font-size: 11px; font-weight: 700; font-family: 'Montserrat', sans-serif; border: none; background: transparent;"
        )
        title_row.addWidget(self._title_lbl)
        title_row.addStretch()
        lyt.addLayout(title_row)

        self._val_lbl = QLabel("— %")
        self._val_lbl.setStyleSheet(
            "color: #00cd0e; font-size: 18px; font-weight: 800; font-family: 'Montserrat', sans-serif; border: none; background: transparent;"
        )
        lyt.addWidget(self._val_lbl)

        self._bar = QProgressBar()
        self._bar.setMinimum(0)
        self._bar.setMaximum(100)
        self._bar.setValue(0)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(8)
        self._bar.setStyleSheet(self._bar_style(Colors.SUCCESS))
        lyt.addWidget(self._bar)

    def set_title(self, title: str) -> None:
        self._title_lbl.setText(title)

    def set_utilization(self, pct: float, capacity_str: str = "") -> None:
        """Встановити відсоток утилізації (0-100)."""
        self._pct = min(pct, 100.0)
        color = self._level_color(pct)
        self._val_lbl.setText(f"{pct:.1f}%")
        self._val_lbl.setStyleSheet(
            f"color: {color}; font-size: 18px; font-weight: 800; font-family: 'Montserrat', sans-serif; border: none; background: transparent;"
        )
        self._bar.setValue(int(pct))
        self._bar.setStyleSheet(self._bar_style(color))
        self._update_card_style(pct)

    def _update_card_style(self, pct: float) -> None:
        color = self._level_color(pct)
        self.setStyleSheet(f"""
            QFrame#utilCard {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 {Colors.SURFACE_RAISED}, stop:1 {Colors.SURFACE_CARD});
                border: 1px solid {Colors.BORDER_SOFT};
                border-radius: 8px;
                border-left: 4px solid {color};
                border-right: 4px solid {color};
            }}
        """)

    @staticmethod
    def _level_color(pct: float) -> str:
        if pct >= 90:
            return Colors.CRITICAL
        if pct >= 70:
            return Colors.WARNING
        return Colors.SUCCESS

    @staticmethod
    def _bar_style(color: str) -> str:
        return f"""
            QProgressBar {{
                background-color: {Colors.PANEL_DARK};
                border: none;
                border-radius: 4px;
            }}
            QProgressBar::chunk {{
                background-color: {color};
                border-radius: 4px;
            }}
        """


class _TrafficChart(QWidget):
    """Повнорозмірний графік трафіку (Rx/Tx) з легендою."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        pg.setConfigOption("background", Colors.PANEL_DARK)
        pg.setConfigOption("foreground", Colors.TEXT_MUTED)

        self._plot = pg.PlotWidget()
        self._plot.setLabel("left", "Швидкість", units="біт/с")
        self._plot.setLabel("bottom", "Час", units="с")
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setMouseEnabled(x=True, y=True)
        self._plot.addLegend(offset=(10, 10))

        # Сірі смуги позначають часові інтервали з втратою пакетів.
        self._loss_bars = pg.BarGraphItem(
            x=[], width=0.8, y0=0, height=[],
            brush=pg.mkBrush(Colors.BORDER_SOFT),
            pen=pg.mkPen(color=Colors.BORDER_SOFT, width=1),
        )
        self._loss_bars.setZValue(-1)
        self._plot.addItem(self._loss_bars)

        # Криві
        self._rx_curve = self._plot.plot(
            pen=pg.mkPen(color=Colors.SUCCESS_RGBA_TUPLE, width=2),
            name="Прийом (Rx)",
        )
        self._tx_curve = self._plot.plot(
            pen=pg.mkPen(color=Colors.TX, width=2),
            name="Передача (Tx)",
        )

        layout.addWidget(self._plot)

        self._rx_data: deque = deque([0.0] * _HISTORY, maxlen=_HISTORY)
        self._tx_data: deque = deque([0.0] * _HISTORY, maxlen=_HISTORY)
        self._time_data: deque = deque(
            [float(-i) for i in range(_HISTORY - 1, -1, -1)],
            maxlen=_HISTORY,
        )
        self._loss_times: deque = deque(maxlen=_HISTORY)
        self._t0 = time.time()

    def update_data(self, rx_bps: float, tx_bps: float) -> None:
        elapsed = time.time() - self._t0
        self._time_data.append(elapsed)
        self._rx_data.append(rx_bps)
        self._tx_data.append(tx_bps)
        t = list(self._time_data)
        rx_data, tx_data = list(self._rx_data), list(self._tx_data)
        self._rx_curve.setData(t, rx_data)
        self._tx_curve.setData(t, tx_data)
        self._refresh_loss_bars(rx_data, tx_data)

    def _refresh_loss_bars(self, rx_data=None, tx_data=None) -> None:
        rx_data = list(self._rx_data) if rx_data is None else rx_data
        tx_data = list(self._tx_data) if tx_data is None else tx_data
        cutoff = time.time() - _HISTORY
        loss_times = [stamp - self._t0 for stamp in self._loss_times if stamp >= cutoff]
        peak_bps = max(max(rx_data, default=0), max(tx_data, default=0), 1.0)
        self._loss_bars.setOpts(
            x=loss_times,
            width=0.8,
            y0=0,
            height=[peak_bps] * len(loss_times),
        )

    def mark_packet_loss(self, timestamp: float) -> None:
        """Позначити час, коли хоча б одна контрольна ціль втратила пакети."""
        if self._loss_times and abs(self._loss_times[-1] - timestamp) < 0.35:
            return
        self._loss_times.append(timestamp)
        self._refresh_loss_bars()


class _UtilizationChart(QWidget):
    """Графік утилізації каналу (%) з порогами 70%/90% (F-3.2)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        pg.setConfigOption("background", Colors.PANEL_DARK)
        pg.setConfigOption("foreground", Colors.TEXT_MUTED)

        self._plot = pg.PlotWidget()
        self._plot.setLabel("left", "Утилізація", units="%")
        self._plot.setLabel("bottom", "Час", units="с")
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setYRange(0, 105)
        self._plot.setMouseEnabled(x=True, y=True)

        # Порогові лінії
        warn_line = pg.InfiniteLine(
            pos=70, angle=0,
            pen=pg.mkPen(color=Colors.WARNING, width=1, style=Qt.PenStyle.DashLine),
            label="70%", labelOpts={"position": 0.05, "color": Colors.WARNING},
        )
        crit_line = pg.InfiniteLine(
            pos=90, angle=0,
            pen=pg.mkPen(color=Colors.CRITICAL, width=1, style=Qt.PenStyle.DashLine),
            label="90%", labelOpts={"position": 0.05, "color": Colors.CRITICAL},
        )
        self._plot.addItem(warn_line)
        self._plot.addItem(crit_line)

        # Крива утилізації
        self._util_curve = self._plot.plot(
            pen=pg.mkPen(color=Colors.ACCENT_ALT, width=2),
            fillLevel=0,
            brush=pg.mkBrush(color=(150, 150, 150, 40)),
        )

        layout.addWidget(self._plot)

        self._data: deque = deque([0.0] * _HISTORY, maxlen=_HISTORY)
        self._time_data: deque = deque(
            [float(-i) for i in range(_HISTORY - 1, -1, -1)],
            maxlen=_HISTORY,
        )
        self._t0 = time.time()

    def update_util(self, pct: float) -> None:
        elapsed = time.time() - self._t0
        self._time_data.append(elapsed)
        self._data.append(pct)
        t = list(self._time_data)
        self._util_curve.setData(t, list(self._data))


class _LatencyChart(QWidget):
    """Графік RTT для кількох цілей."""

    # Кольори для різних цілей
    TARGET_COLORS = {
        "gateway":  Colors.JITTER_RGBA_TUPLE,
        "dns":      Colors.ACCENT_ALT,
        "external": Colors.WARNING,
    }
    TARGET_NAMES = {
        "gateway": "Шлюз",
        "dns": "DNS",
        "external": "Інтернет",
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        pg.setConfigOption("background", Colors.PANEL_DARK)
        pg.setConfigOption("foreground", Colors.TEXT_MUTED)

        self._plot = pg.PlotWidget()
        _style_metric_plot(self._plot)
        self._plot.setLabel("left", "Затримка", units="мс")
        self._plot.setLabel("bottom", "Час", units="с")
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setMouseEnabled(x=True, y=True)
        self._plot.addLegend(offset=(10, 10))

        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._data: Dict[str, deque] = {}
        self._time_data: Dict[str, deque] = {}

        for target, color in self.TARGET_COLORS.items():
            name = self.TARGET_NAMES.get(target, target)
            self._curves[target] = self._plot.plot(
                pen=pg.mkPen(color=color, width=2),
                symbol="o",
                symbolSize=4,
                symbolBrush=color,
                name=name,
            )
            self._data[target] = deque(maxlen=_HISTORY)
            self._time_data[target] = deque(maxlen=_HISTORY)

        layout.addWidget(self._plot)

        self._t0 = time.time()

    def update_target(self, label: str, rtt_ms: Optional[float]) -> None:
        if label not in self._data or rtt_ms is None:
            return
        elapsed = time.time() - self._t0
        self._time_data[label].append(elapsed)
        self._data[label].append(rtt_ms)

        self._curves[label].setData(
            list(self._time_data[label]),
            list(self._data[label]),
        )
        x_max = max(60.0, elapsed)
        self._plot.setXRange(max(0.0, x_max - 300.0), x_max, padding=0)
        y_max = max((max(values, default=0.0) for values in self._data.values()), default=0.0)
        self._plot.setYRange(-2.0, max(20.0, y_max * 1.2), padding=0)
        self._plot.update()


class _JitterChart(QWidget):
    """Окремий графік Jitter для кількох цілей (F-3.5)."""

    TARGET_COLORS = _LatencyChart.TARGET_COLORS
    TARGET_NAMES = {
        "gateway": "Шлюз",
        "dns": "DNS",
        "external": "Інтернет",
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        pg.setConfigOption("background", Colors.PANEL_DARK)
        pg.setConfigOption("foreground", Colors.TEXT_MUTED)

        self._plot = pg.PlotWidget()
        self._plot.setLabel("left", "Jitter", units="мс")
        self._plot.setLabel("bottom", "Час", units="с")
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setMouseEnabled(x=True, y=True)
        self._plot.addLegend(offset=(10, 10))

        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._data: Dict[str, deque] = {}
        self._time_data: Dict[str, deque] = {}

        for target, color in self.TARGET_COLORS.items():
            name = self.TARGET_NAMES.get(target, target)
            self._curves[target] = self._plot.plot(
                pen=pg.mkPen(color=color, width=2, style=Qt.PenStyle.DashDotLine),
                name=name,
            )
            self._data[target] = deque([0.0] * _HISTORY, maxlen=_HISTORY)
            self._time_data[target] = deque(
                [float(-i) for i in range(_HISTORY - 1, -1, -1)],
                maxlen=_HISTORY,
            )

        layout.addWidget(self._plot)

        self._t0 = time.time()

    def update_target(self, label: str, jitter_ms: Optional[float]) -> None:
        if label not in self._data or jitter_ms is None:
            return
        elapsed = time.time() - self._t0
        self._time_data[label].append(elapsed)
        self._data[label].append(jitter_ms)

        for target, curve in self._curves.items():
            d = list(self._data[target])
            td = list(self._time_data[target])
            min_len = min(len(td), len(d))
            curve.setData(td[-min_len:], d[-min_len:])


class _LossChart(QWidget):
    """Графік втрат пакетів (%) для кількох цілей."""

    TARGET_COLORS = {
        "gateway": Colors.CRITICAL,
        "dns": Colors.EVENT_CRITICAL,
        "external": Colors.ACCENT,
    }
    TARGET_NAMES = _LatencyChart.TARGET_NAMES

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        pg.setConfigOption("background", Colors.PANEL_DARK)
        pg.setConfigOption("foreground", Colors.TEXT_MUTED)

        self._plot = pg.PlotWidget()
        _style_metric_plot(self._plot)
        self._plot.setLabel("left", "Втрати", units="%")
        self._plot.setLabel("bottom", "Час", units="с")
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        # Keep zero-loss measurements visible just above the plot baseline.
        self._plot.setYRange(-5, 100, padding=0)
        self._plot.setMouseEnabled(x=True, y=True)
        self._plot.addLegend(offset=(10, 10))

        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._data: Dict[str, deque] = {}
        self._time_data: Dict[str, deque] = {}

        for target, color in self.TARGET_COLORS.items():
            name = self.TARGET_NAMES.get(target, target)
            self._curves[target] = self._plot.plot(
                pen=pg.mkPen(color=color, width=2, style=Qt.PenStyle.DashLine),
                symbol="o",
                symbolSize=4,
                symbolBrush=color,
                name=name,
            )
            self._data[target] = deque(maxlen=_HISTORY)
            self._time_data[target] = deque(maxlen=_HISTORY)

        layout.addWidget(self._plot)

        self._t0 = time.time()

    def update_target(self, label: str, loss_pct: Optional[float]) -> None:
        if label not in self._data or loss_pct is None:
            return
        elapsed = time.time() - self._t0
        self._time_data[label].append(elapsed)
        self._data[label].append(loss_pct)

        self._curves[label].setData(
            list(self._time_data[label]),
            list(self._data[label]),
        )

        x_max = max(60.0, elapsed)
        self._plot.setXRange(max(0.0, x_max - 300.0), x_max, padding=0)
        self._plot.update()


class _TopDevicesPanel(QFrame):
    """Панель топ-пристроїв за споживанням трафіку (F-3.6)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("topDevPanel")
        self.setStyleSheet(f"""
            QFrame#topDevPanel {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 {Colors.SURFACE_CARD}, stop:1 {Colors.SURFACE_RAISED});
                border: 1px solid {Colors.BORDER_SOFT};
                border-radius: 8px;
            }}
        """)

        lyt = QVBoxLayout(self)
        lyt.setContentsMargins(8, 8, 8, 8)
        lyt.setSpacing(4)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(5)
        title_row.addWidget(_icon_label(Icons.TOP_DEVICES, 16))
        self._title_lbl = QLabel("Топ пристроїв за трафіком")
        self._title_lbl.setStyleSheet(
            f"color: {Colors.ACCENT}; font-size: 12px; font-weight: 800; font-family: 'Montserrat', sans-serif; border: none; background: transparent;"
        )
        title_row.addWidget(self._title_lbl)
        title_row.addStretch()
        lyt.addLayout(title_row)

        self._table = QTableWidget(0, 5)
        self._set_headers("Пристрій", "IP", "Rx", "Tx", "Всього")
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.setStyleSheet("""
            QTableWidget {
                background-color: #252627;
                alternate-background-color: #252627;
                color: #CAC9C9;
                border: none;
                font-family: 'Montserrat', sans-serif;
                font-size: 11px;
                font-weight: 600;
            }
            QHeaderView::section {
                background-color: #252627;
                color: #737373;
                font-weight: 800;
                font-size: 10px;
                border: none;
                border-bottom: 1px solid #969696;
                padding: 4px 2px;
            }
        """)
        lyt.addWidget(self._table, stretch=1)

        # Внутрішній стан: device_id → (name, ip, rx_total, tx_total)
        self._device_traffic: Dict[str, Dict] = {}

    def set_title(self, title: str) -> None:
        self._title_lbl.setText(title)

    def _set_headers(self, name: str, ip: str, rx: str, tx: str, total: str) -> None:
        headers = [
            QTableWidgetItem(name), QTableWidgetItem(ip),
            QTableWidgetItem(themed_icon(Icons.DOWNLOAD), rx),
            QTableWidgetItem(themed_icon(Icons.UPLOAD), tx),
            QTableWidgetItem(total),
        ]
        for column, item in enumerate(headers):
            self._table.setHorizontalHeaderItem(column, item)

    def retranslate_ui(self, lang: str = "uk") -> None:
        self._title_lbl.setText(tr("top_devices_title", lang))
        headers = [
            tr("top_dev_col_name", lang),
            tr("top_dev_col_ip", lang),
            tr("top_dev_col_rx", lang),
            tr("top_dev_col_tx", lang),
            tr("top_dev_col_total", lang),
        ]
        self._set_headers(*headers)

    def update_device_traffic(self, device_id: str, name: str, ip: str,
                               rx_bps: float, tx_bps: float) -> None:
        """Оновити кумулятивний трафік пристрою."""
        if device_id not in self._device_traffic:
            self._device_traffic[device_id] = {
                "name": name, "ip": ip, "rx_total": 0.0, "tx_total": 0.0,
                "rx_bps": 0.0, "tx_bps": 0.0,
            }
        entry = self._device_traffic[device_id]
        entry["name"] = name or entry["name"]
        entry["ip"] = ip or entry["ip"]
        entry["rx_bps"] = rx_bps
        entry["tx_bps"] = tx_bps
        entry["rx_total"] += rx_bps
        entry["tx_total"] += tx_bps

    def set_devices_from_nodes(self, nodes: List[Node], lang: str = "uk") -> None:
        """Встановити список пристроїв і відобразити їхній трафік."""
        for node in nodes:
            if node.node_type in (NodeType.HOP, NodeType.INTERNET):
                continue
            if node.id not in self._device_traffic:
                self._device_traffic[node.id] = {
                    "name": node.display_name(),
                    "ip": node.ip or "—",
                    "rx_total": 0.0,
                    "tx_total": 0.0,
                    "rx_bps": 0.0,
                    "tx_bps": 0.0,
                }
            else:
                self._device_traffic[node.id]["name"] = node.display_name()
                self._device_traffic[node.id]["ip"] = node.ip or "—"
        self._refresh_table(lang)

    def _refresh_table(self, lang: str = "uk") -> None:
        """Перерисувати таблицю з сортуванням за загальним трафіком."""
        sorted_devs = sorted(
            self._device_traffic.items(),
            key=lambda x: x[1]["rx_total"] + x[1]["tx_total"],
            reverse=True,
        )[:20]  # максимум 20 записів

        self._table.setRowCount(len(sorted_devs))
        rank_colors = [Colors.GOLD, Colors.SILVER, Colors.BRONZE]

        for row, (dev_id, info) in enumerate(sorted_devs):
            items = [
                info["name"],
                info["ip"],
                _bps_str(info["rx_bps"], lang),
                _bps_str(info["tx_bps"], lang),
                _bps_str(info["rx_bps"] + info["tx_bps"], lang),
            ]
            for col, text in enumerate(items):
                item = QTableWidgetItem(text)
                if row < 3:
                    item.setForeground(QColor(rank_colors[row]))
                else:
                    item.setForeground(QColor(Colors.TEXT_PRIMARY))
                self._table.setItem(row, col, item)


class DashboardTab(QWidget):
    """
    Вкладка Дашборд.

    Відображає:
    - KPI-картки: Прийом, Передача, RTT, Jitter, Втрати, Пристроїв, Утилізація
    - Перемикач джерела трафіку та вибір часового періоду
    - Повнорозмірний графік трафіку (Rx/Tx)
    - Графік утилізації каналу (%) з порогами
    - Графік RTT по трьох цілях (шлюз, DNS, інтернет)
    - Окремий графік Jitter
    - Графік втрат пакетів
    - Панель топ-пристроїв за трафіком
    """

    startup_graphs_ready = Signal()

    def __init__(self, db: Database, graph: NetworkGraph, parent=None) -> None:
        super().__init__(parent)
        self._db    = db
        self._graph = graph
        self._lang  = "uk"
        self._startup_graphs_ready = False

        # Збереження середніх/максимальних
        self._rx_history: deque = deque(maxlen=_HISTORY)
        self._tx_history: deque = deque(maxlen=_HISTORY)
        self._rtt_history: Dict[str, deque] = {}
        self._jitter_history: Dict[str, deque] = {}
        self._loss_history: Dict[str, deque] = {}
        self._util_history: deque = deque(maxlen=_HISTORY)

        # Вибране джерело трафіку
        self._traffic_source = "local"  # "local" або "router"
        self._router_rx = 0.0
        self._router_tx = 0.0

        # Ємність каналу (від LinkSpeed або speedtest)
        self._link_capacity_bps: float = 0.0

        # Активний часовий період
        self._active_period = "realtime"
        self._settings = Settings.instance()
        self._chart_keys = ("traffic", "utilization", "latency", "jitter", "loss")
        saved_charts = self._settings.get("dashboard_visible_charts", list(self._chart_keys))
        if not isinstance(saved_charts, (list, tuple)):
            saved_charts = list(self._chart_keys)
        self._visible_chart_keys = set(saved_charts) & set(self._chart_keys)

        self._setup_ui()

        # Таймер для оновлення даних з БД (кожні 5 с) при обраному періоді != realtime
        self._period_timer = QTimer(self)
        self._period_timer.timeout.connect(self._load_period_stats)
        self._period_timer.start(5000)

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # ── Рядок KPI-карток (рядок 1) ──────────────────────────────────
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(8)

        self._kpi_rx     = _KpiCard("Прийом",     Colors.RX, Icons.DOWNLOAD)
        self._kpi_tx     = _KpiCard("Передача",   Colors.TX, Icons.UPLOAD)
        self._kpi_rtt    = _KpiCard("RTT",        Colors.RTT, Icons.LATENCY)
        self._kpi_jitter = _KpiCard("Jitter",     Colors.JITTER, Icons.JITTER)
        self._kpi_loss   = _KpiCard("Втрати",     Colors.CRITICAL, Icons.LOSS)
        self._kpi_dev    = _KpiCard("Пристроїв",  Colors.DEVICES, Icons.DEVICE)
        self._kpi_util   = _UtilizationBar()

        for w in (self._kpi_rx, self._kpi_tx, self._kpi_rtt,
                  self._kpi_jitter, self._kpi_loss, self._kpi_dev, self._kpi_util):
            kpi_row.addWidget(w)

        root.addLayout(kpi_row)

        # ── Рядок перемикачів: Джерело + Часовий період ──────────────────
        controls_row = QHBoxLayout()
        controls_row.setSpacing(16)

        # Джерело трафіку
        controls_row.addWidget(_icon_label(Icons.DASHBOARD, 16))
        self._lbl_source = QLabel("Джерело трафіку:")
        self._lbl_source.setStyleSheet("color: #737373; font-size: 12px; font-family: 'Montserrat', sans-serif; font-weight: 600;")
        controls_row.addWidget(self._lbl_source)

        self._source_combo = QComboBox()
        self._source_combo.addItem(themed_icon(Icons.COMPUTER), "Локальний ПК", "local")
        self._source_combo.addItem(themed_icon(Icons.INTERNET), "WAN роутера", "router")
        self._source_combo.setFixedWidth(200)
        self._source_combo.setIconSize(QSize(16, 16))
        self._source_combo.setStyleSheet(self._combo_style())
        self._source_combo.currentIndexChanged.connect(self._on_source_changed)
        controls_row.addWidget(self._source_combo)

        controls_row.addSpacing(24)

        # Часовий період (F-3.4)
        controls_row.addWidget(_icon_label(Icons.LATENCY, 16))
        self._lbl_period = QLabel("Період:")
        self._lbl_period.setStyleSheet("color: #737373; font-size: 12px; font-family: 'Montserrat', sans-serif; font-weight: 600;")
        controls_row.addWidget(self._lbl_period)

        self._period_combo = QComboBox()
        self._period_combo.addItem("Реальний час", "realtime")
        self._period_combo.addItem("1 хвилина", "1min")
        self._period_combo.addItem("15 хвилин", "15min")
        self._period_combo.addItem("1 година", "1hour")
        self._period_combo.addItem("1 доба", "1day")
        self._period_combo.addItem("Увесь час", "all")
        self._period_combo.setFixedWidth(180)
        self._period_combo.setStyleSheet(self._combo_style())
        self._period_combo.currentIndexChanged.connect(self._on_period_changed)
        controls_row.addWidget(self._period_combo)

        self._btn_chart_picker = QToolButton()
        self._btn_chart_picker.setText("Вікна графіків")
        self._btn_chart_picker.setIcon(themed_icon(Icons.CHART_WINDOWS))
        self._btn_chart_picker.setIconSize(QSize(16, 16))
        self._btn_chart_picker.setToolTip(tr("chart_picker_tooltip", self._lang))
        self._btn_chart_picker.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._btn_chart_picker.setStyleSheet("""
            QToolButton {
                background: #252627;
                color: #CAC9C9;
                border: 1px solid #969696;
                border-radius: 6px;
                padding: 5px 10px;
                font-family: 'Montserrat', sans-serif;
                font-weight: 600;
            }
            QToolButton:hover { background: rgba(138, 15, 15, 51); border-color: #8A0F0F; }
            QMenu { background: #252627; color: #CAC9C9; border: 1px solid #969696; }
            QMenu::item { padding: 6px 28px 6px 10px; }
            QMenu::item:selected { background: #8A0F0F; }
        """)
        self._chart_menu = QMenu(self._btn_chart_picker)
        self._btn_chart_picker.setMenu(self._chart_menu)
        controls_row.addWidget(self._btn_chart_picker)

        self._btn_chart_layout = QToolButton()
        self._btn_chart_layout.setText("Макет")
        self._btn_chart_layout.setIcon(themed_icon(Icons.LAYOUT))
        self._btn_chart_layout.setIconSize(QSize(16, 16))
        self._btn_chart_layout.setToolTip(tr("chart_layout_tooltip", self._lang))
        self._btn_chart_layout.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._btn_chart_layout.setStyleSheet(self._btn_chart_picker.styleSheet())
        self._layout_menu = QMenu(self._btn_chart_layout)
        self._btn_chart_layout.setMenu(self._layout_menu)
        controls_row.addWidget(self._btn_chart_layout)

        controls_row.addStretch()

        root.addLayout(controls_row)

        # ── Основна зона: Графіки + Топ-пристрої ────────────────────────
        main_splitter = QSplitter(Qt.Orientation.Horizontal)
        main_splitter.setChildrenCollapsible(False)
        main_splitter.setHandleWidth(4)
        main_splitter.setStyleSheet("""
            QSplitter::handle {
                background: #969696;
                width: 2px;
            }
        """)

        # Ліва частина: графіки
        charts_widget = QWidget()
        charts_lyt = QVBoxLayout(charts_widget)
        charts_lyt.setContentsMargins(0, 0, 0, 0)
        charts_lyt.setSpacing(0)

        self._chart_area = QMdiArea()
        self._chart_area.setViewMode(QMdiArea.ViewMode.SubWindowView)
        self._chart_area.setBackground(QBrush(QColor(Colors.PANEL_DARK)))
        self._chart_area.setOption(QMdiArea.AreaOption.DontMaximizeSubWindowOnActivation, True)
        self._chart_area.setStyleSheet(f"""
            QMdiArea {{ background: {Colors.PANEL_DARK}; border: 1px solid {Colors.BORDER}; }}
            QMdiSubWindow {{ background: {Colors.SURFACE_RAISED}; border: 1px solid {Colors.BORDER}; }}
        """)
        # Напівпрозора зона показує майбутній розмір вікна під час прив'язки.
        self._snap_preview = QWidget(self._chart_area.viewport())
        self._snap_preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._snap_preview.setStyleSheet(
            "background: rgba(138, 15, 15, 55); border: 2px solid #8A0F0F;"
        )
        self._snap_preview.hide()
        self._snap_drag_window = None
        self._snapped_windows = {}
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        charts_lyt.addWidget(self._chart_area, stretch=1)

        # Графік 1: Трафік
        self._traffic_group, traffic_lyt = _chart_panel()
        self._chart_traffic = _TrafficChart()
        traffic_lyt.addWidget(self._chart_traffic)

        # Графік 2: Утилізація каналу (F-3.2)
        self._util_group, util_lyt = _chart_panel()
        self._chart_utilization = _UtilizationChart()
        util_lyt.addWidget(self._chart_utilization)

        # Графік 3: RTT
        self._latency_group, latency_lyt = _chart_panel()
        self._chart_latency = _LatencyChart()
        latency_lyt.addWidget(self._chart_latency)

        # Графік 4: Jitter (F-3.5)
        self._jitter_group, jitter_lyt = _chart_panel()
        self._chart_jitter = _JitterChart()
        jitter_lyt.addWidget(self._chart_jitter)

        # Графік 5: Втрати
        self._loss_group, loss_lyt = _chart_panel()
        self._chart_loss = _LossChart()
        loss_lyt.addWidget(self._chart_loss)

        self._chart_groups = {
            "traffic": self._traffic_group,
            "utilization": self._util_group,
            "latency": self._latency_group,
            "jitter": self._jitter_group,
            "loss": self._loss_group,
        }
        chart_title_keys = {
            "traffic": "chart_traffic_title",
            "utilization": "chart_utilization_title",
            "latency": "chart_latency_title",
            "jitter": "chart_jitter_title",
            "loss": "chart_loss_title",
        }
        chart_icons = {
            "traffic": Icons.TRAFFIC,
            "utilization": Icons.UTILIZATION,
            "latency": Icons.LATENCY,
            "jitter": Icons.JITTER,
            "loss": Icons.LOSS,
        }
        self._chart_actions = {}
        for key in self._chart_keys:
            action = QAction(self._chart_menu)
            action.setIcon(themed_icon(chart_icons[key]))
            action.setCheckable(True)
            action.setChecked(key in self._visible_chart_keys)
            action.setData(chart_title_keys[key])
            action.setText(tr(chart_title_keys[key], self._lang))
            action.toggled.connect(
                lambda checked, chart_key=key: self._on_chart_visibility_changed(chart_key, checked)
            )
            self._chart_menu.addAction(action)
            self._chart_actions[key] = action
            self._chart_groups[key].setVisible(key in self._visible_chart_keys)

        self._chart_windows = {}
        for key, group in self._chart_groups.items():
            window = _ChartSubWindow(key, self._chart_area)
            window._dashboard = self
            window.setWidget(group)
            window.setWindowTitle(self._chart_window_title(key))
            window.setWindowIcon(themed_icon(chart_icons[key]))
            window.closed.connect(self._on_chart_window_closed)
            self._chart_area.addSubWindow(window)
            self._chart_windows[key] = window

        self._layout_actions = {}
        for layout_key in ("auto", "two_columns", "three_columns", "grid", "three_focus", "focus", "cascade"):
            action = QAction(self._layout_menu)
            action.setData(layout_key)
            action.setText(tr(f"layout_{layout_key}", self._lang))
            action.triggered.connect(lambda checked=False, key=layout_key: self._apply_chart_layout(key))
            self._layout_menu.addAction(action)
            self._layout_actions[layout_key] = action

        # Права частина: Топ-пристрої (F-3.6)
        self._top_devices = _TopDevicesPanel()

        main_splitter.addWidget(charts_widget)
        main_splitter.addWidget(self._top_devices)
        main_splitter.setStretchFactor(0, 7)
        main_splitter.setStretchFactor(1, 3)

        root.addWidget(main_splitter, stretch=1)

    @staticmethod
    def _combo_style() -> str:
        return """
            QComboBox {
                background: #252627;
                color: #CAC9C9;
                border: 1px solid #969696;
                border-radius: 6px;
                padding: 4px 10px;
                font-family: 'Montserrat', sans-serif;
                font-weight: 600;
            }
            QComboBox::drop-down { border: none; }
            QComboBox QAbstractItemView {
                background: #252627;
                color: #CAC9C9;
                selection-background-color: #8A0F0F;
                border: 1px solid #969696;
                font-family: 'Montserrat', sans-serif;
            }
        """

    def retranslate_ui(self, lang: str = "uk") -> None:
        """Динамічне перемикання мови інтерфейсу."""
        self._lang = lang
        self._kpi_rx.set_title(tr("kpi_rx", lang))
        self._kpi_tx.set_title(tr("kpi_tx", lang))
        self._kpi_rtt.set_title(tr("kpi_rtt", lang))
        self._kpi_jitter.set_title(tr("kpi_jitter", lang))
        self._kpi_loss.set_title(tr("kpi_loss", lang))
        self._kpi_dev.set_title(tr("kpi_devices", lang))
        self._kpi_util.set_title(tr("kpi_utilization", lang))
        self._lbl_source.setText(tr("traffic_source", lang))
        self._lbl_period.setText(tr("period_label", lang))
        self._btn_chart_picker.setText(tr("chart_picker", lang))
        self._btn_chart_picker.setToolTip(tr("chart_picker_tooltip", lang))
        self._btn_chart_layout.setText(tr("chart_layout", lang))
        self._btn_chart_layout.setToolTip(tr("chart_layout_tooltip", lang))
        for action in self._chart_actions.values():
            action.setText(tr(action.data(), lang))
        for key, window in self._chart_windows.items():
            window.setWindowTitle(self._chart_window_title(key))
        for action in self._layout_actions.values():
            action.setText(tr(f"layout_{action.data()}", lang))
        self._top_devices.retranslate_ui(lang)

        # Перемикач джерела
        curr_src_idx = self._source_combo.currentIndex()
        self._source_combo.blockSignals(True)
        self._source_combo.setItemText(0, tr("source_local", lang))
        self._source_combo.setItemText(1, tr("source_router", lang))
        self._source_combo.setCurrentIndex(curr_src_idx)
        self._source_combo.blockSignals(False)

        # Перемикач періоду
        curr_period_idx = self._period_combo.currentIndex()
        self._period_combo.blockSignals(True)
        self._period_combo.setItemText(0, tr("period_realtime", lang))
        self._period_combo.setItemText(1, tr("period_1min", lang))
        self._period_combo.setItemText(2, tr("period_15min", lang))
        self._period_combo.setItemText(3, tr("period_1hour", lang))
        self._period_combo.setItemText(4, tr("period_1day", lang))
        self._period_combo.setItemText(5, tr("period_all", lang))
        self._period_combo.setCurrentIndex(curr_period_idx)
        self._period_combo.blockSignals(False)

    def _on_source_changed(self, index: int) -> None:
        self._traffic_source = self._source_combo.itemData(index)
        if self._traffic_source == "router":
            self._update_traffic_display(self._router_rx, self._router_tx)
        else:
            self._update_traffic_display(
                self._rx_history[-1] if self._rx_history else 0.0,
                self._tx_history[-1] if self._tx_history else 0.0,
            )

    def _on_chart_window_moved(self, window: _ChartSubWindow) -> None:
        if not (QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
            return
        if self._snap_drag_window is not window:
            self._snapped_windows.pop(window, None)
        self._snap_drag_window = window
        zone = self._snap_zone_at(self._chart_area.viewport().mapFromGlobal(QCursor.pos()))
        if zone is None:
            self._snap_preview.hide()
            return
        self._snap_preview.setGeometry(zone[1])
        self._snap_preview.show()
        self._snap_preview.raise_()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.MouseButtonRelease and self._snap_drag_window is not None:
            window = self._snap_drag_window
            point = self._chart_area.viewport().mapFromGlobal(QCursor.pos())
            zone = self._snap_zone_at(point)
            self._snap_preview.hide()
            self._snap_drag_window = None
            if zone is not None:
                global_pos = QCursor.pos()
                QTimer.singleShot(
                    0,
                    lambda win=window, snap_zone=zone[0], pos=global_pos:
                        self._finish_chart_snap(win, snap_zone, pos),
                )
        return super().eventFilter(watched, event)

    def _finish_chart_snap(self, window: _ChartSubWindow, zone: str, global_pos) -> None:
        if zone == "top":
            menu = QMenu(self)
            choices = (
                (tr("snap_full", self._lang), "full"),
                (tr("snap_top_half", self._lang), "top_half"),
                (tr("snap_bottom_half", self._lang), "bottom_half"),
            )
            for title, choice in choices:
                action = menu.addAction(title)
                action.setData(choice)
            chosen = menu.exec(global_pos)
            if chosen is None:
                return
            self._apply_snap(window, chosen.data())
        else:
            self._apply_snap(window, zone)
        self._show_snap_assist(window)

    def _snap_zone_at(self, point):
        area = self._chart_area.viewport().rect()
        edge = 18
        x, y = point.x(), point.y()
        left, right = x <= edge, x >= area.width() - edge
        top, bottom = y <= edge, y >= area.height() - edge
        half_w, half_h = area.width() // 2, area.height() // 2
        if top and left:
            return "top_left", QRect(0, 0, half_w, half_h)
        if top and right:
            return "top_right", QRect(half_w, 0, area.width() - half_w, half_h)
        if bottom and left:
            return "bottom_left", QRect(0, half_h, half_w, area.height() - half_h)
        if bottom and right:
            return "bottom_right", QRect(half_w, half_h, area.width() - half_w, area.height() - half_h)
        if top:
            return "top", QRect(0, 0, area.width(), area.height())
        if left:
            return "left", QRect(0, 0, half_w, area.height())
        if right:
            return "right", QRect(half_w, 0, area.width() - half_w, area.height())
        if bottom:
            return "bottom", QRect(0, half_h, area.width(), area.height() - half_h)
        return None

    def _apply_snap(self, window: _ChartSubWindow, zone: str) -> None:
        if zone == "bottom":
            zone = "bottom_half"
        geometries = self._snap_geometries()
        window.showNormal()
        window.setGeometry(geometries[zone])
        self._snapped_windows[window] = zone
        window.raise_()
        self._chart_area.setActiveSubWindow(window)

    def _snap_geometries(self):
        area = self._chart_area.viewport().rect()
        half_w, half_h = area.width() // 2, area.height() // 2
        return {
            "full": QRect(0, 0, area.width(), area.height()),
            "top_half": QRect(0, 0, area.width(), half_h),
            "bottom_half": QRect(0, half_h, area.width(), area.height() - half_h),
            "left": QRect(0, 0, half_w, area.height()),
            "right": QRect(half_w, 0, area.width() - half_w, area.height()),
            "top_left": QRect(0, 0, half_w, half_h),
            "top_right": QRect(half_w, 0, area.width() - half_w, half_h),
            "bottom_left": QRect(0, half_h, half_w, area.height() - half_h),
            "bottom_right": QRect(half_w, half_h, area.width() - half_w, area.height() - half_h),
        }

    def _show_snap_assist(self, snapped_window: _ChartSubWindow) -> None:
        """Offer the remaining open chart windows for unoccupied snap regions."""
        candidates = [
            window for window in self._chart_windows.values()
            if window is not snapped_window
            and window not in self._snapped_windows
            and not window.isHidden()
            and not window.isMinimized()
        ]
        if not candidates:
            return

        zone_cells = {
            "full": {"tl", "tr", "bl", "br"},
            "top_half": {"tl", "tr"}, "bottom_half": {"bl", "br"},
            "left": {"tl", "bl"}, "right": {"tr", "br"},
            "top_left": {"tl"}, "top_right": {"tr"},
            "bottom_left": {"bl"}, "bottom_right": {"br"},
        }
        occupied = set()
        for zone in self._snapped_windows.values():
            occupied.update(zone_cells.get(zone, ()))
        regions = (
            ("full", {"tl", "tr", "bl", "br"}),
            ("top_half", {"tl", "tr"}), ("bottom_half", {"bl", "br"}),
            ("left", {"tl", "bl"}), ("right", {"tr", "br"}),
            ("top_left", {"tl"}), ("top_right", {"tr"}),
            ("bottom_left", {"bl"}), ("bottom_right", {"br"}),
        )
        available = [zone for zone, cells in regions if cells and not (cells & occupied)]
        if not available:
            return

        menu = QMenu(self)
        menu.setTitle(tr("snap_assist", self._lang))
        for candidate in candidates:
            submenu = menu.addMenu(candidate.windowTitle())
            for zone in available:
                action = submenu.addAction(tr(f"snap_zone_{zone}", self._lang))
                action.setData((candidate.chart_key, zone))

        chosen = menu.exec(QCursor.pos())
        if chosen is None:
            return
        chart_key, zone = chosen.data()
        next_window = self._chart_windows.get(chart_key)
        if next_window is not None and not next_window.isHidden():
            self._apply_snap(next_window, zone)
            self._show_snap_assist(next_window)

    def _on_chart_visibility_changed(self, chart_key: str, visible: bool) -> None:
        """Відкрити/закрити вікно графіка та зберегти вибір."""
        selected = {key for key, action in self._chart_actions.items() if action.isChecked()}
        self._visible_chart_keys = selected
        window = self._chart_windows[chart_key]
        # The chart frame can have been hidden when this window was initialized.
        # Showing only the QMdiSubWindow leaves a blank window unless its content is shown too.
        if visible:
            self._chart_groups[chart_key].setVisible(True)
            window.showNormal()
            self._chart_area.setActiveSubWindow(window)
        else:
            self._finish_chart_hide(chart_key)
        self._settings.set(
            "dashboard_visible_charts",
            [key for key in self._chart_keys if key in selected],
        )

    def _finish_chart_hide(self, chart_key: str) -> None:
        window = self._chart_windows[chart_key]
        self._chart_groups[chart_key].setVisible(False)
        window.hide()
        self._snapped_windows.pop(window, None)

    def _chart_window_title(self, chart_key: str) -> str:
        title_key = {
            "traffic": "chart_traffic_title",
            "utilization": "chart_utilization_title",
            "latency": "chart_latency_title",
            "jitter": "chart_jitter_title",
            "loss": "chart_loss_title",
        }[chart_key]
        return tr(title_key, self._lang)

    def _on_chart_window_closed(self, chart_key: str) -> None:
        action = self._chart_actions[chart_key]
        action.blockSignals(True)
        action.setChecked(False)
        action.blockSignals(False)
        self._on_chart_visibility_changed(chart_key, False)

    def _apply_chart_layout(self, layout_key: str) -> None:
        """Arrange chart subwindows inside the dashboard workspace."""
        windows = [
            window for window in self._chart_windows.values()
            if not window.isHidden()
        ]
        if not windows:
            return
        for window in windows:
            window.showNormal()

        rect = self._chart_area.viewport().rect()
        count = len(windows)

        if layout_key == "cascade":
            self._chart_area.cascadeSubWindows()
        elif layout_key == "auto":
            self._chart_area.tileSubWindows()
        elif layout_key == "three_focus" and count == 3:
            self._layout_three_focus(windows, rect)
        elif layout_key == "focus" and count > 1:
            main_width = int(rect.width() * 0.64)
            windows[0].setGeometry(QRect(0, 0, main_width, rect.height()))
            side_width = rect.width() - main_width
            side_height = rect.height() // (count - 1)
            for i, window in enumerate(windows[1:]):
                y = i * side_height
                height = rect.height() - y if i == count - 2 else side_height
                window.setGeometry(QRect(main_width, y, side_width, height))
        else:
            if layout_key == "two_columns":
                columns = min(2, count)
            elif layout_key == "three_columns":
                columns = min(3, count)
            elif layout_key in ("grid", "three_focus") and count <= 4:
                columns = min(2, count)
            else:
                columns = max(1, int(count ** 0.5))
                if columns * columns < count:
                    columns += 1
            rows = (count + columns - 1) // columns
            cell_width = rect.width() // columns
            cell_height = rect.height() // rows
            for i, window in enumerate(windows):
                column, row = i % columns, i // columns
                x, y = column * cell_width, row * cell_height
                width = rect.width() - column * cell_width if column == columns - 1 else cell_width
                height = rect.height() - row * cell_height if row == rows - 1 else cell_height
                window.setGeometry(QRect(x, y, width, height))

        self._settings.set("dashboard_chart_layout", layout_key)

    @staticmethod
    def _layout_three_focus(windows, rect: QRect) -> None:
        """Two windows at the top; a centered window below them."""
        top_height = rect.height() // 2
        half_width = rect.width() // 2
        windows[0].setGeometry(QRect(0, 0, half_width, top_height))
        windows[1].setGeometry(QRect(half_width, 0, rect.width() - half_width, top_height))
        bottom_height = rect.height() - top_height
        bottom_width = rect.width() // 2
        windows[2].setGeometry(QRect((rect.width() - bottom_width) // 2, top_height, bottom_width, bottom_height))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not getattr(self, "_initial_chart_layout_applied", False):
            self._initial_chart_layout_applied = True
            for key in self._visible_chart_keys:
                self._chart_windows[key].show()
            layout_key = self._settings.get("dashboard_chart_layout", "auto")
            if layout_key not in {"auto", "two_columns", "three_columns", "grid", "three_focus", "focus", "cascade"}:
                layout_key = "auto"
            QTimer.singleShot(0, lambda key=layout_key: self._finish_initial_chart_setup(key))

    def _finish_initial_chart_setup(self, layout_key: str) -> None:
        self._apply_chart_layout(layout_key)
        if not self._startup_graphs_ready:
            self._startup_graphs_ready = True
            self.startup_graphs_ready.emit()

    def close_chart_windows(self) -> None:
        """Hide chart subwindows before the main app exits."""
        for window in self._chart_windows.values():
            window.hide()

    def _on_period_changed(self, index: int) -> None:
        self._active_period = self._period_combo.itemData(index)
        if self._active_period != "realtime":
            self._load_period_stats()

    # ------------------------------------------------------------------
    # Slots — підключаються з MainWindow
    # ------------------------------------------------------------------

    @Slot(object)
    def on_iface_metrics(self, metrics: Dict[str, Metric]) -> None:
        """Оновити rx/tx зведено по всіх інтерфейсах."""
        total_rx = sum(m.rx_bps or 0 for m in metrics.values())
        total_tx = sum(m.tx_bps or 0 for m in metrics.values())

        # Зберегти локальні дані
        self._rx_history.append(total_rx)
        self._tx_history.append(total_tx)

        # Якщо джерело "local" — оновлюємо графік та KPI
        if self._traffic_source == "local":
            self._update_traffic_display(total_rx, total_tx)

        # Зберегти в БД
        metric = Metric(id="local:all_ifaces", rx_bps=total_rx, tx_bps=total_tx)
        try:
            self._db.insert_metric(metric)
        except Exception:
            pass

    @Slot(object)
    def on_router_metric(self, metric: Metric) -> None:
        """Оновити дані WAN-трафіку роутера."""
        self._router_rx = metric.rx_bps or 0
        self._router_tx = metric.tx_bps or 0

        # Якщо джерело "router" — оновлюємо графік та KPI
        if self._traffic_source == "router":
            self._update_traffic_display(self._router_rx, self._router_tx)

        # Зберегти в БД
        try:
            self._db.insert_metric(metric)
        except Exception:
            pass

    @Slot(object)
    def on_ping_metric(self, metric: Metric) -> None:
        """Оновити RTT / Jitter / Loss для конкретної цілі."""
        # Витягуємо label з id (формат: "ping:gateway", "ping:dns", "ping:external")
        label = metric.id.replace("ping:", "")

        rtt = metric.rtt_ms
        jitter = metric.jitter_ms
        loss = metric.loss_pct
        if loss is not None and loss > 0:
            self._chart_traffic.mark_packet_loss(metric.ts)

        # Оновити графіки (передаємо 0 якщо значення відсутнє)
        self._chart_latency.update_target(label, rtt)
        self._chart_jitter.update_target(label, jitter)
        self._chart_loss.update_target(label, loss)

        # Зберегти історію
        if label not in self._rtt_history:
            self._rtt_history[label] = deque(maxlen=_HISTORY)
            self._jitter_history[label] = deque(maxlen=_HISTORY)
            self._loss_history[label] = deque(maxlen=_HISTORY)

        if rtt is not None:
            self._rtt_history[label].append(rtt)
        if jitter is not None:
            self._jitter_history[label].append(jitter)
        if loss is not None:
            self._loss_history[label].append(loss)

        # Оновити KPI (показуємо дані "external" або першого доступного)
        self._update_ping_kpi()

        # Зберегти в БД
        try:
            self._db.insert_metric(metric)
        except Exception:
            pass

    @Slot(float)
    def on_link_speed_detected(self, speed_bps: float) -> None:
        """Оновити ємність каналу від InterfaceCollector (LinkSpeed)."""
        if speed_bps > 0:
            self._link_capacity_bps = speed_bps

    # ------------------------------------------------------------------
    # Display helpers
    # ------------------------------------------------------------------

    def _update_traffic_display(self, rx: float, tx: float) -> None:
        """Оновити KPI та графік трафіку."""
        lang = self._lang

        if self._active_period == "realtime":
            self._kpi_rx.set_value(
                _bps_str(rx, lang),
                self._calc_avg_max_str(self._rx_history, lambda v: _bps_str(v, lang)),
            )
            self._kpi_tx.set_value(
                _bps_str(tx, lang),
                self._calc_avg_max_str(self._tx_history, lambda v: _bps_str(v, lang)),
            )

        self._chart_traffic.update_data(rx, tx)

        # Утилізація (F-3.2)
        if self._link_capacity_bps > 0:
            peak = max(rx, tx)
            util_pct = min(peak / self._link_capacity_bps * 100, 100.0)
            self._util_history.append(util_pct)
            self._kpi_util.set_utilization(util_pct)
            self._chart_utilization.update_util(util_pct)

    def _update_ping_kpi(self) -> None:
        """Оновити KPI карток RTT/Jitter/Loss з пріоритетом external > gateway > dns."""
        lang = self._lang
        if self._active_period != "realtime":
            return  # при обраному періоді KPI показує статистику з БД

        for pref in ("external", "gateway", "dns"):
            if pref in self._rtt_history and self._rtt_history[pref]:
                rtt_val = self._rtt_history[pref][-1]
                self._kpi_rtt.set_value(
                    _ms_str(rtt_val, lang),
                    self._calc_avg_max_str(self._rtt_history[pref], lambda v: _ms_str(v, lang)),
                )
                break

        for pref in ("external", "gateway", "dns"):
            if pref in self._jitter_history and self._jitter_history[pref]:
                jitter_val = self._jitter_history[pref][-1]
                self._kpi_jitter.set_value(
                    _ms_str(jitter_val, lang),
                    self._calc_avg_max_str(self._jitter_history[pref], lambda v: _ms_str(v, lang)),
                )
                break

        for pref in ("external", "gateway", "dns"):
            if pref in self._loss_history and self._loss_history[pref]:
                loss_val = self._loss_history[pref][-1]
                self._kpi_loss.set_value(
                    _pct_str(loss_val),
                    self._calc_avg_max_str(self._loss_history[pref], _pct_str),
                )
                break

    def _load_period_stats(self) -> None:
        """Завантажити агреговані метрики з БД за обраний часовий період (F-3.4)."""
        if self._active_period == "realtime":
            return

        lang = self._lang
        now = time.time()

        # Визначити початок часового вікна
        period_seconds = _PERIODS.get(self._active_period, 0)
        if self._active_period == "all":
            since_ts = 0.0
        elif period_seconds > 0:
            since_ts = now - period_seconds
        else:
            return

        # Визначити bucket розмір для агрегації
        bucket_map = {
            "1min":  5.0,
            "15min": 30.0,
            "1hour": 60.0,
            "1day":  900.0,
            "all":   3600.0,
        }
        bucket_s = bucket_map.get(self._active_period, 60.0)

        # Завантажити статистику трафіку
        source_id = "local:all_ifaces" if self._traffic_source == "local" else "router:wan"
        try:
            agg = self._db.get_aggregated_metrics(source_id, since_ts, bucket_s)
            if agg:
                avg_rx = sum(r.get("avg_rx", 0) or 0 for r in agg) / len(agg)
                avg_tx = sum(r.get("avg_tx", 0) or 0 for r in agg) / len(agg)
                max_rx = max((r.get("max_rx", 0) or 0 for r in agg), default=0)
                max_tx = max((r.get("max_tx", 0) or 0 for r in agg), default=0)

                self._kpi_rx.set_value(
                    _bps_str(avg_rx, lang),
                    f"avg {_bps_str(avg_rx, lang)} · max {_bps_str(max_rx, lang)}",
                )
                self._kpi_tx.set_value(
                    _bps_str(avg_tx, lang),
                    f"avg {_bps_str(avg_tx, lang)} · max {_bps_str(max_tx, lang)}",
                )
        except Exception:
            pass

        # Завантажити статистику RTT
        for target_label in ("external", "gateway", "dns"):
            try:
                agg = self._db.get_aggregated_metrics(f"ping:{target_label}", since_ts, bucket_s)
                if agg:
                    avg_rtt = sum(r.get("avg_rtt", 0) or 0 for r in agg) / len(agg)
                    max_rtt = max((r.get("max_rtt", 0) or 0 for r in agg), default=0)
                    avg_loss = sum(r.get("avg_loss", 0) or 0 for r in agg) / len(agg)

                    if target_label == "external" or (target_label == "gateway" and "external" not in self._rtt_history):
                        self._kpi_rtt.set_value(
                            _ms_str(avg_rtt, lang),
                            f"avg {_ms_str(avg_rtt, lang)} · max {_ms_str(max_rtt, lang)}",
                        )
                        self._kpi_loss.set_value(
                            _pct_str(avg_loss),
                            f"avg {_pct_str(avg_loss)}",
                        )
                    break
            except Exception:
                pass

    @staticmethod
    def _calc_avg_max_str(data: deque, fmt_fn) -> str:
        """Обчислити рядок 'avg / max' для deque."""
        if not data:
            return ""
        vals = [v for v in data if v is not None]
        if not vals:
            return ""
        avg = sum(vals) / len(vals)
        mx = max(vals)
        return f"avg {fmt_fn(avg)} · max {fmt_fn(mx)}"

    def set_device_count(self, count: int) -> None:
        """Оновити KPI-картку кількості пристроїв."""
        self._kpi_dev.set_value(str(count))

    def update_top_devices(self, nodes: List[Node]) -> None:
        """Оновити панель топ-пристроїв (F-3.6)."""
        self._top_devices.set_devices_from_nodes(nodes, self._lang)
