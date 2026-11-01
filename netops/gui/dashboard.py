"""
gui/dashboard.py
================
Вкладка «Дашборд» (F-3.x).
Тиждень 2: повнорозмірні динамічні графіки pyqtgraph з вибором джерела,
розрахунок середнього/максимального за період, KPI-картки.

Графіки:
  • Трафік (Rx/Tx) — з автоматичним масштабуванням одиниць
  • Стабільність зв'язку (RTT + Jitter) — для шлюзу, DNS, зовнішнього
  • Втрати пакетів (Loss %) — по кожній цілі
"""

from __future__ import annotations

import time
from collections import deque
from typing import Dict, List, Optional

import pyqtgraph as pg
from PySide6.QtCore import Qt, Slot, QTimer
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QSplitter, QVBoxLayout, QWidget, QFrame, QSizePolicy,
)

from netops.core.database import Database
from netops.core.models import Metric
from netops.analysis.graph import NetworkGraph
from netops.gui.i18n import tr

# Кількість точок на графіку (N секунд history)
_HISTORY = 300  # 5 хвилин при інтервалі 1с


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


class _KpiCard(QFrame):
    """Сучасна KPI-картка з двосторонніми акцентними смужками (зліва та справа)."""

    def __init__(
        self, title: str, color: str, icon: str = "", parent=None
    ) -> None:
        super().__init__(parent)
        self._color = color
        self._icon  = icon
        self.setFixedHeight(76)
        self.setObjectName("kpiCard")
        self.setStyleSheet(f"""
            QFrame#kpiCard {{
                background-color: #0f1520;
                border: 1px solid #2a3340;
                border-radius: 8px;
                border-left: 4px solid {color};
                border-right: 4px solid {color};
            }}
        """)

        lyt = QVBoxLayout(self)
        lyt.setContentsMargins(12, 6, 12, 6)
        lyt.setSpacing(1)

        # Заголовок
        self._title_lbl = QLabel(f"{icon}  {title}" if icon else title)
        self._title_lbl.setStyleSheet(
            "color: #7aa3c8; font-size: 11px; font-weight: 700; font-family: 'Montserrat', sans-serif; border: none; background: transparent;"
        )
        lyt.addWidget(self._title_lbl)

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
        self._title_lbl.setText(f"{self._icon}  {title}" if self._icon else title)

    def set_value(self, text: str, subtitle: str = "") -> None:
        self._val_lbl.setText(text)
        self._sub_lbl.setText(subtitle)


class _TrafficChart(QWidget):
    """Повнорозмірний графік трафіку (Rx/Tx) з легендою."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        pg.setConfigOption("background", "#0d1117")
        pg.setConfigOption("foreground", "#8b949e")

        self._plot = pg.PlotWidget()
        self._plot.setLabel("left", "Швидкість", units="біт/с")
        self._plot.setLabel("bottom", "Час", units="с")
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setMouseEnabled(x=True, y=True)
        self._plot.addLegend(offset=(10, 10))

        # Криві
        self._rx_curve = self._plot.plot(
            pen=pg.mkPen(color="#3fb950", width=2),
            name="⬇ Прийом (Rx)",
        )
        self._tx_curve = self._plot.plot(
            pen=pg.mkPen(color="#f78166", width=2),
            name="⬆ Передача (Tx)",
        )

        layout.addWidget(self._plot)

        self._rx_data: deque = deque([0.0] * _HISTORY, maxlen=_HISTORY)
        self._tx_data: deque = deque([0.0] * _HISTORY, maxlen=_HISTORY)
        self._time_data: deque = deque(
            [float(-i) for i in range(_HISTORY - 1, -1, -1)],
            maxlen=_HISTORY,
        )
        self._t0 = time.time()

    def update(self, rx_bps: float, tx_bps: float) -> None:
        elapsed = time.time() - self._t0
        self._time_data.append(elapsed)
        self._rx_data.append(rx_bps)
        self._tx_data.append(tx_bps)
        t = list(self._time_data)
        self._rx_curve.setData(t, list(self._rx_data))
        self._tx_curve.setData(t, list(self._tx_data))


class _LatencyChart(QWidget):
    """Графік RTT + Jitter для кількох цілей."""

    # Кольори для різних цілей
    TARGET_COLORS = {
        "gateway":  "#e3b341",
        "dns":      "#58a6ff",
        "external": "#bc8cff",
    }
    TARGET_NAMES = {
        "gateway":  "🏠 Шлюз",
        "dns":      "🛡 DNS",
        "external": "🌐 Інтернет",
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        pg.setConfigOption("background", "#0d1117")
        pg.setConfigOption("foreground", "#8b949e")

        self._plot = pg.PlotWidget()
        self._plot.setLabel("left", "Затримка", units="мс")
        self._plot.setLabel("bottom", "Час", units="с")
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setMouseEnabled(x=True, y=True)
        self._plot.addLegend(offset=(10, 10))

        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._data: Dict[str, deque] = {}

        for target, color in self.TARGET_COLORS.items():
            name = self.TARGET_NAMES.get(target, target)
            self._curves[target] = self._plot.plot(
                pen=pg.mkPen(color=color, width=2),
                name=name,
            )
            self._data[target] = deque([0.0] * _HISTORY, maxlen=_HISTORY)

        layout.addWidget(self._plot)

        self._time_data: deque = deque(
            [float(-i) for i in range(_HISTORY - 1, -1, -1)],
            maxlen=_HISTORY,
        )
        self._t0 = time.time()

    def update_target(self, label: str, rtt_ms: float) -> None:
        elapsed = time.time() - self._t0
        self._time_data.append(elapsed)

        if label in self._data:
            self._data[label].append(rtt_ms)
            # Вирівняти інші черги, якщо вони відстали
            for other_label, dq in self._data.items():
                if other_label != label and len(dq) < len(self._time_data):
                    while len(dq) < len(self._time_data):
                        dq.append(dq[-1] if dq else 0.0)

        t = list(self._time_data)
        for target, curve in self._curves.items():
            d = list(self._data[target])
            # Обрізати до довжини часу
            if len(d) > len(t):
                d = d[-len(t):]
            elif len(d) < len(t):
                d = [0.0] * (len(t) - len(d)) + d
            curve.setData(t, d)


class _LossChart(QWidget):
    """Графік втрат пакетів (%) для кількох цілей."""

    TARGET_COLORS = _LatencyChart.TARGET_COLORS
    TARGET_NAMES = _LatencyChart.TARGET_NAMES

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        pg.setConfigOption("background", "#0d1117")
        pg.setConfigOption("foreground", "#8b949e")

        self._plot = pg.PlotWidget()
        self._plot.setLabel("left", "Втрати", units="%")
        self._plot.setLabel("bottom", "Час", units="с")
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setYRange(0, 100)
        self._plot.setMouseEnabled(x=True, y=True)
        self._plot.addLegend(offset=(10, 10))

        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._data: Dict[str, deque] = {}

        for target, color in self.TARGET_COLORS.items():
            name = self.TARGET_NAMES.get(target, target)
            self._curves[target] = self._plot.plot(
                pen=pg.mkPen(color=color, width=2, style=Qt.PenStyle.DashLine),
                name=name,
            )
            self._data[target] = deque([0.0] * _HISTORY, maxlen=_HISTORY)

        layout.addWidget(self._plot)

        self._time_data: deque = deque(
            [float(-i) for i in range(_HISTORY - 1, -1, -1)],
            maxlen=_HISTORY,
        )
        self._t0 = time.time()

    def update_target(self, label: str, loss_pct: float) -> None:
        elapsed = time.time() - self._t0
        self._time_data.append(elapsed)

        if label in self._data:
            self._data[label].append(loss_pct)
            for other_label, dq in self._data.items():
                if other_label != label and len(dq) < len(self._time_data):
                    while len(dq) < len(self._time_data):
                        dq.append(dq[-1] if dq else 0.0)

        t = list(self._time_data)
        for target, curve in self._curves.items():
            d = list(self._data[target])
            if len(d) > len(t):
                d = d[-len(t):]
            elif len(d) < len(t):
                d = [0.0] * (len(t) - len(d)) + d
            curve.setData(t, d)


class DashboardTab(QWidget):
    """
    Вкладка Дашборд.

    Відображає:
    - KPI-картки: Прийом, Передача, RTT, Jitter, Втрати, Пристроїв
    - Повнорозмірний графік трафіку (Rx/Tx)
    - Графік RTT по трьох цілях (шлюз, DNS, інтернет)
    - Графік втрат пакетів
    - Підтримка вибору джерела (локальний ПК / WAN роутера)
    """

    def __init__(self, db: Database, graph: NetworkGraph, parent=None) -> None:
        super().__init__(parent)
        self._db    = db
        self._graph = graph

        # Збереження середніх/максимальних
        self._rx_history: deque = deque(maxlen=_HISTORY)
        self._tx_history: deque = deque(maxlen=_HISTORY)
        self._rtt_history: Dict[str, deque] = {}
        self._jitter_history: Dict[str, deque] = {}
        self._loss_history: Dict[str, deque] = {}

        # Вибране джерело трафіку
        self._traffic_source = "local"  # "local" або "router"
        self._router_rx = 0.0
        self._router_tx = 0.0

        self._setup_ui()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # ── Рядок KPI-карток ────────────────────────────────────────────
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)

        self._kpi_rx     = _KpiCard("Прийом",     "#038649", "⬇")
        self._kpi_tx     = _KpiCard("Передача",   "#ff6b1a", "⬆")
        self._kpi_rtt    = _KpiCard("RTT",        "#e0c10e", "⏱")
        self._kpi_jitter = _KpiCard("Jitter",     "#6d0bb7", "〰")
        self._kpi_loss   = _KpiCard("Втрати",     "#c01414", "📉")
        self._kpi_dev    = _KpiCard("Пристроїв",  "#00bfff", "💻")

        for w in (self._kpi_rx, self._kpi_tx, self._kpi_rtt,
                  self._kpi_jitter, self._kpi_loss, self._kpi_dev):
            kpi_row.addWidget(w)

        root.addLayout(kpi_row)

        # ── Перемикач джерела трафіку ────────────────────────────────────
        source_row = QHBoxLayout()
        source_row.setSpacing(8)

        self._lbl_source = QLabel("📊 Джерело трафіку:")
        self._lbl_source.setStyleSheet("color: #8b949e; font-size: 12px; font-family: 'Montserrat', sans-serif; font-weight: 600;")
        source_row.addWidget(self._lbl_source)

        self._source_combo = QComboBox()
        self._source_combo.addItem("🖥 Локальний ПК", "local")
        self._source_combo.addItem("🌐 WAN роутера", "router")
        self._source_combo.setFixedWidth(200)
        self._source_combo.setStyleSheet("""
            QComboBox {
                background: #21262d;
                color: #c9d1d9;
                border: 1px solid #30363d;
                border-radius: 6px;
                padding: 4px 10px;
                font-family: 'Montserrat', sans-serif;
                font-weight: 600;
            }
            QComboBox::drop-down { border: none; }
            QComboBox QAbstractItemView {
                background: #161b22;
                color: #c9d1d9;
                selection-background-color: #1f6feb;
                border: 1px solid #30363d;
                font-family: 'Montserrat', sans-serif;
            }
        """)
        self._source_combo.currentIndexChanged.connect(self._on_source_changed)
        source_row.addWidget(self._source_combo)
        source_row.addStretch()

        root.addLayout(source_row)

        # ── Графіки ─────────────────────────────────────────────────────
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(4)
        splitter.setStyleSheet("""
            QSplitter::handle {
                background: #30363d;
                height: 2px;
            }
        """)

        # Графік 1: Трафік
        self._traffic_group = QGroupBox("📈 Трафік (Rx/Tx)")
        traffic_lyt = QVBoxLayout(self._traffic_group)
        traffic_lyt.setContentsMargins(4, 4, 4, 4)
        self._chart_traffic = _TrafficChart()
        traffic_lyt.addWidget(self._chart_traffic)
        splitter.addWidget(self._traffic_group)

        # Графік 2: RTT + Jitter
        self._latency_group = QGroupBox("⏱ Затримка (RTT)")
        latency_lyt = QVBoxLayout(self._latency_group)
        latency_lyt.setContentsMargins(4, 4, 4, 4)
        self._chart_latency = _LatencyChart()
        latency_lyt.addWidget(self._chart_latency)
        splitter.addWidget(self._latency_group)

        # Графік 3: Втрати
        self._loss_group = QGroupBox("📉 Втрати пакетів (%)")
        loss_lyt = QVBoxLayout(self._loss_group)
        loss_lyt.setContentsMargins(4, 4, 4, 4)
        self._chart_loss = _LossChart()
        loss_lyt.addWidget(self._chart_loss)
        splitter.addWidget(self._loss_group)

        # Розподілити простір: трафік — 50%, RTT — 30%, втрати — 20%
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 3)
        splitter.setStretchFactor(2, 2)

        root.addWidget(splitter, stretch=1)

    def retranslate_ui(self, lang: str = "uk") -> None:
        """Динамічне перемикання мови інтерфейсу."""
        self._lang = lang
        self._kpi_rx.set_title(tr("kpi_rx", lang))
        self._kpi_tx.set_title(tr("kpi_tx", lang))
        self._kpi_rtt.set_title(tr("kpi_rtt", lang))
        self._kpi_jitter.set_title(tr("kpi_jitter", lang))
        self._kpi_loss.set_title(tr("kpi_loss", lang))
        self._kpi_dev.set_title(tr("kpi_devices", lang))
        self._lbl_source.setText(tr("traffic_source", lang))
        self._traffic_group.setTitle("📈 " + tr("chart_traffic_title", lang))
        self._latency_group.setTitle("⏱ " + tr("chart_latency_title", lang))
        self._loss_group.setTitle("📉 " + tr("chart_loss_title", lang))

        curr_idx = self._source_combo.currentIndex()
        self._source_combo.blockSignals(True)
        self._source_combo.setItemText(0, tr("source_local", lang))
        self._source_combo.setItemText(1, tr("source_router", lang))
        self._source_combo.setCurrentIndex(curr_idx)
        self._source_combo.blockSignals(False)

    def _on_source_changed(self, index: int) -> None:
        self._traffic_source = self._source_combo.itemData(index)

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

        # Оновити графіки
        self._chart_latency.update_target(label, rtt or 0)
        self._chart_loss.update_target(label, loss or 0)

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

    # ------------------------------------------------------------------
    # Display helpers
    # ------------------------------------------------------------------

    def _update_traffic_display(self, rx: float, tx: float) -> None:
        """Оновити KPI та графік трафіку."""
        lang = getattr(self, "_lang", "uk")
        self._kpi_rx.set_value(
            _bps_str(rx, lang),
            self._calc_avg_max_str(self._rx_history, lambda v: _bps_str(v, lang)),
        )
        self._kpi_tx.set_value(
            _bps_str(tx, lang),
            self._calc_avg_max_str(self._tx_history, lambda v: _bps_str(v, lang)),
        )
        self._chart_traffic.update(rx, tx)

    def _update_ping_kpi(self) -> None:
        """Оновити KPI карток RTT/Jitter/Loss з пріоритетом external > gateway > dns."""
        lang = getattr(self, "_lang", "uk")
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
