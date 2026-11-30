"""
gui/dashboard.py
================
Вкладка «Дашборд» (F-3.x).
Дашборд з KPI, утилізацією,
вибором часового періоду та графіком Jitter.

Функціональні вимоги:
  F-3.1  Поточна швидкість передавання по вибраному каналу/пристрою
  F-3.2  Відсоток використання пропускної здатності
  F-3.3  Графіки динаміки навантаження в реальному часі
  F-3.4  Середнє та максимальне значення за вибраний період
         (1 хв, 15 хв, 1 год, доба, довільний)
  F-3.5  Графіки затримки, jitter, втрат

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
from typing import Dict, Optional

import pyqtgraph as pg
from PySide6.QtCore import Qt, Slot, QTimer, QRect, Signal, QEvent, QSize, QDateTime, QPointF, QRectF
from PySide6.QtGui import QAction, QBrush, QColor, QCursor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QComboBox, QHBoxLayout, QLabel,
    QVBoxLayout, QWidget, QFrame, QProgressBar,
    QMenu, QToolButton, QMdiArea, QMdiSubWindow,
    QDialog, QDateTimeEdit, QDialogButtonBox,
)
from netops.core.data_usage import format_bytes
from netops.core.database import Database
from netops.core.models import Metric
from netops.analysis.graph import NetworkGraph
from netops.config.settings import Settings
from netops.gui.theme import Colors, Fonts, Icons, themed_icon, themed_pixmap
from netops.i18n import N_, _, pgettext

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

# Назви періодів у списку (код -> msgid); "custom" - довільний діапазон
_PERIOD_TITLES = {
    "realtime": N_("Real-time"),
    "1min": N_("1 minute"),
    "15min": N_("15 minutes"),
    "1hour": N_("1 hour"),
    "1day": N_("1 day"),
    "custom": N_("Custom..."),
    "all": N_("All time"),
}


def _chart_title(key: str) -> str:
    """Назва графіка (вікно, пункт меню) активною мовою."""
    return {
        "traffic": _("Traffic Speed"),
        "utilization": _("Channel Utilization"),
        "latency": _("Latency (RTT)"),
        "jitter": pgettext("chart title", "Jitter"),
        "loss": pgettext("chart title", "Packet Loss"),
        "top_devices": _("Top devices by traffic"),
        "protocols": _("Traffic by protocol"),
    }[key]


def _layout_title(key: str) -> str:
    """Назва розкладки вікон графіків активною мовою."""
    return {
        "auto": _("Auto arrange"),
        "two_columns": _("Side by side, 2 columns"),
        "three_columns": _("3 columns"),
        "three_focus": _("2 top + 1 bottom centered"),
        "grid": _("2×2 — four windows"),
        "focus": _("Focus + side windows"),
        "cascade": _("Cascade"),
    }[key]


def _snap_zone_title(zone: str) -> str:
    """Назва зони прив'язки вікна графіка активною мовою."""
    return {
        "full": _("Full area"),
        "top_half": _("Top half"),
        "bottom_half": _("Bottom half"),
        "left": _("Left half"),
        "right": _("Right half"),
        "top_left": _("Top-left quarter"),
        "top_right": _("Top-right quarter"),
        "bottom_left": _("Bottom-left quarter"),
        "bottom_right": _("Bottom-right quarter"),
    }[zone]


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


def _set_axis_texts(plot: pg.PlotWidget, left_label: str, left_unit: str) -> None:
    """Підписи осей графіка активною мовою (ліва - величина й одиниця, нижня - час у секундах).
    Час подається в секундах без SI-префікса: pyqtgraph інакше показує «2.6 ks» замість «2600 s»."""
    plot.setLabel("left", left_label, units=left_unit)
    plot.setLabel("bottom", _("Time"), units=_("s"))
    plot.getAxis("bottom").enableAutoSIPrefix(False)


def _as_qcolor(color) -> QColor:
    """Колір із переліку Colors: рядок «#RRGGBB» або кортеж (r, g, b, a)."""
    return QColor(*color) if isinstance(color, tuple) else QColor(color)


class _LegendItem(QAbstractButton):
    """
    Канал у легенді: актуальне значення кольором його лінії та назва.
    Натискання ховає канал на графіку (елемент стає сірим і перекресленим) або повертає.
    """

    _GAP = 5

    def __init__(self, color: QColor, formatter, parent=None) -> None:
        super().__init__(parent)
        self._color = QColor(color.rgb())       # без прозорості лінії: цифри мають читатися
        self._format = formatter
        self._value = None                      # None - ще немає виміру або відповіді
        self._value_width = 0                   # лише росте: сусіди не «стрибають» щосекунди
        self._value_font = QFont(Fonts.BODY)
        self._value_font.setPixelSize(12)
        self._value_font.setWeight(QFont.Weight.ExtraBold)
        self._name_font = QFont(Fonts.BODY)
        self._name_font.setPixelSize(10)
        self.setCheckable(True)
        self.setChecked(True)                   # увімкнений = канал видно
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggled.connect(lambda _checked: self.update())

    def set_value(self, value: Optional[float]) -> None:
        self._value = value
        width = self._value_width
        self._reserve()
        if self._value_width != width:
            self.updateGeometry()
        self.update()

    def value_text(self) -> str:
        return "—" if self._value is None else self._format(self._value)

    def _reserve(self) -> None:
        advance = QFontMetrics(self._value_font).horizontalAdvance(self.value_text())
        self._value_width = max(self._value_width, advance)

    def sizeHint(self) -> QSize:
        self._reserve()
        name = QFontMetrics(self._name_font).horizontalAdvance(self.text())
        return QSize(self._value_width + self._GAP + name + 2,
                     QFontMetrics(self._value_font).height() + 2)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        shown = self.isChecked()
        align = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        # перекреслення й значення, і назви: лише сірий колір не відрізнити від сірої лінії DNS
        value_font, font = QFont(self._value_font), QFont(self._name_font)
        value_font.setStrikeOut(not shown)
        font.setStrikeOut(not shown)
        painter.setFont(value_font)
        painter.setPen(self._color if shown else QColor(Colors.TEXT_MUTED))
        painter.drawText(QRectF(0, 0, self._value_width + 2, self.height()), align, self.value_text())
        painter.setFont(font)
        painter.setPen(QColor(Colors.TEXT_PRIMARY if shown else Colors.TEXT_MUTED))
        left = self._value_width + self._GAP
        painter.drawText(QRectF(left, 0, self.width() - left, self.height()), align, self.text())


class _ChartLegend(QWidget):
    """Легенда під графіком: зліва направо, під віссю часу, поза областю даних.
    Відступ зліва - ширина осі значень, щоб легенда стояла під самим графіком."""

    series_toggled = Signal(str, bool)       # (ключ каналу, видимий)

    def __init__(self, formatter, parent=None) -> None:
        super().__init__(parent)
        self.setStyleSheet(f"background: {Colors.PANEL_DARK};")   # явний фон: не залежить від батьківського віджета
        self._format = formatter
        self.items: Dict[str, _LegendItem] = {}
        self._lyt = QHBoxLayout(self)
        self._lyt.setContentsMargins(58, 2, 8, 6)
        self._lyt.setSpacing(18)
        self._lyt.addStretch()

    def set_items(self, items: list) -> None:
        """items: [(ключ, назва, колір)]. Повторний виклик (зміна мови) зберігає значення й вимкнені канали."""
        for key, name, color in items:
            item = self.items.get(key)
            if item is None:
                item = self.items[key] = _LegendItem(_as_qcolor(color), self._format)
                item.toggled.connect(lambda shown, k=key: self.series_toggled.emit(k, shown))
                self._lyt.insertWidget(self._lyt.count() - 1, item)
            item.setText(name)
            item.setToolTip(_("Click to hide or show this channel"))
            item.updateGeometry()
            item.update()

    def set_value(self, key: str, value: Optional[float]) -> None:
        if key in self.items:
            self.items[key].set_value(value)


def _target_items(colors: dict) -> list:
    """Елементи легенди для цілей вимірювання (шлюз, DNS, інтернет)."""
    return [(target, _target_name(target), color) for target, color in colors.items()]


def _target_name(target: str) -> str:
    """Назва цілі вимірювання для легенди графіків (шлюз, DNS, інтернет)."""
    return {"gateway": _("Gateway"), "dns": "DNS", "external": _("Internet")}.get(target, target)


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


def _bps_str(bps: float) -> str:
    """Конвертувати біт/с у зручний рядок (одиниці активною мовою)."""
    if bps >= 1e9:
        return "{:.2f} {}".format(bps / 1e9, _("Gbps"))
    if bps >= 1e6:
        return "{:.2f} {}".format(bps / 1e6, _("Mbps"))
    if bps >= 1e3:
        return "{:.1f} {}".format(bps / 1e3, _("Kbps"))
    return "{:.0f} {}".format(bps, _("bps"))


def _ms_str(ms: Optional[float]) -> str:
    """Конвертувати мс у зручний рядок (одиниці активною мовою)."""
    if ms is None:
        return "—"
    if ms >= 1000:
        return "{:.2f} {}".format(ms / 1000, _("s"))
    return "{:.1f} {}".format(ms, _("ms"))


def _pct_str(pct: Optional[float]) -> str:
    """Конвертувати відсоток у рядок."""
    if pct is None:
        return "—"
    return f"{pct:.1f}%"


class _ValueBubble(QWidget):
    """Напівпрозора «пігулка» біля мишки: значення осі Y на висоті курсора."""

    _PAD_X, _PAD_Y, _OFFSET = 18, 5, 12

    def __init__(self, plot: pg.PlotWidget, formatter) -> None:
        super().__init__(plot.viewport())
        self._plot = plot
        self._format = formatter     # число осі -> рядок з одиницею активною мовою
        self._mouse = None           # позиція мишки у viewport; None - мишка не над графіком
        self._text = ""
        self._font = QFont()
        self._font.setFamilies([Fonts.DISPLAY, Fonts.BODY])
        self._font.setPixelSize(15)
        self._font.setWeight(QFont.Weight.ExtraBold)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        plot.viewport().installEventFilter(self)
        # живі дані зсувають вісь під нерухомою мишкою - значення має оновитись
        plot.getPlotItem().vb.sigRangeChanged.connect(self._on_range_changed)

    def text(self) -> str:
        return self._text

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.MouseMove:
            self._mouse = event.position().toPoint()
            self._refresh()
        elif event.type() == QEvent.Type.Leave:
            self._mouse = None
            self.hide()
        return False                 # подію не забираємо: масштабування й перетягування працюють

    def _on_range_changed(self, *args) -> None:
        if self._mouse is not None:
            self._refresh()

    def _refresh(self) -> None:
        view = self._plot.getPlotItem().vb
        scene_pos = self._plot.mapToScene(self._mouse)
        if not view.sceneBoundingRect().contains(scene_pos):    # над віссю чи підписом
            self.hide()
            return
        # вісь має запас нижче нуля, а від'ємних швидкостей і затримок не буває
        self._text = self._format(max(0.0, view.mapSceneToView(scene_pos).y()))
        metrics = QFontMetrics(self._font)
        self.resize(metrics.horizontalAdvance(self._text) + 2 * self._PAD_X,
                    metrics.height() + 2 * self._PAD_Y)
        x = self._mouse.x() + self._OFFSET
        y = self._mouse.y() - self._OFFSET - self.height()
        if x + self.width() > self.parentWidget().width():     # біля краю - з іншого боку курсора
            x = self._mouse.x() - self._OFFSET - self.width()
        if y < 0:
            y = self._mouse.y() + self._OFFSET
        self.move(x, y)
        self.show()
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = QColor(Colors.APP_BG)
        fill.setAlpha(205)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(Colors.TEXT_PRIMARY), 1))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.setPen(QColor(Colors.TEXT_PRIMARY))
        painter.setFont(self._font)
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._text)




class _DetailPopup(QWidget):
    """
    Розширена інформація біля мишки над KPI-карткою (версія 0.4.5): той самий вигляд, що й значення
    біля мишки на графіках, але кілька рядків - заголовок і «підпис: значення».
    """

    _PAD_X, _PAD_Y, _OFFSET, _GAP = 16, 10, 16, 4

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._lines: list = []
        self._title_font = QFont()
        self._title_font.setFamilies([Fonts.DISPLAY, Fonts.BODY])
        self._title_font.setPixelSize(14)
        self._title_font.setWeight(QFont.Weight.ExtraBold)
        self._font = QFont()
        self._font.setFamilies([Fonts.BODY])
        self._font.setPixelSize(12)
        self._font.setWeight(QFont.Weight.DemiBold)

    def lines(self) -> list:
        return list(self._lines)

    def set_lines(self, lines: list) -> None:
        """Новий текст: розмір перераховується й вікно перемальовується лише тоді, коли текст змінився."""
        lines = list(lines)
        if lines == self._lines:
            return
        self._lines = lines
        if not lines:
            self.hide()
            return
        tm, bm = QFontMetrics(self._title_font), QFontMetrics(self._font)
        width = max([tm.horizontalAdvance(lines[0])] + [bm.horizontalAdvance(line) for line in lines[1:]]) \
            + 2 * self._PAD_X
        height = tm.height() + (len(lines) - 1) * (bm.height() + self._GAP) + 2 * self._PAD_Y + self._GAP
        if (width, height) != (self.width(), self.height()):
            self.resize(width, height)
        self.update()

    def follow(self, global_pos) -> None:
        """Пересунути до курсора (дешево: без перерахунку тексту й перемальовування)."""
        if not self._lines:
            return
        width, height = self.width(), self.height()
        x, y = global_pos.x() + self._OFFSET, global_pos.y() + self._OFFSET
        screen = QApplication.screenAt(global_pos)
        if screen is not None:
            area = screen.availableGeometry()
            if x + width > area.right():                       # біля краю - з іншого боку курсора
                x = global_pos.x() - self._OFFSET - width
            if y + height > area.bottom():
                y = global_pos.y() - self._OFFSET - height
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)
        if not self.isVisible():
            self.show()

    def show_at(self, global_pos, lines: list) -> None:
        self.set_lines(lines)
        if self._lines:
            self.follow(global_pos)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = QColor(Colors.APP_BG)
        fill.setAlpha(225)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(Colors.TEXT_PRIMARY), 1))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 12, 12)
        y = self._PAD_Y
        for i, line in enumerate(self._lines):
            font = self._title_font if i == 0 else self._font
            painter.setFont(font)
            painter.setPen(QColor(Colors.TEXT_PRIMARY if i == 0 else Colors.TEXT_MUTED))
            h = QFontMetrics(font).height()
            painter.drawText(QRectF(self._PAD_X, y, self.width() - 2 * self._PAD_X, h),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
            y += h + self._GAP + (self._GAP if i == 0 else 0)


class _HoverDetails:
    """
    Домішка для KPI-карток: provider() -> список рядків, показ біля мишки, поки вона над карткою.
    Дані рахуються при наведенні й далі раз на секунду (таймер), а рух мишки лише пересуває
    готову підказку - інакше кожен рух (десятки на секунду) робив запити до БД і підвисав.
    """

    _popup: Optional[_DetailPopup] = None          # один на всю програму
    _timer: Optional[QTimer] = None
    _active = None                                 # картка, над якою зараз мишка
    REFRESH_MS = 1000

    def set_details(self, provider) -> None:
        self._details_provider = provider
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def details(self) -> list:
        provider = getattr(self, "_details_provider", None)
        try:
            return list(provider()) if provider is not None else []
        except Exception:      # noqa: BLE001  (підказка не має ламати дашборд)
            return []

    @classmethod
    def popup(cls) -> _DetailPopup:
        if _HoverDetails._popup is None:
            _HoverDetails._popup = _DetailPopup()
        return _HoverDetails._popup

    @classmethod
    def _refresh_active(cls) -> None:
        card = _HoverDetails._active
        if card is None or _HoverDetails._popup is None:
            return
        _HoverDetails._popup.set_lines(card.details())
        _HoverDetails._popup.follow(QCursor.pos())

    def _show_details(self, global_pos) -> None:
        """Наведення: порахувати рядки один раз, показати й запустити оновлення раз на секунду."""
        _HoverDetails._active = self
        self.popup().show_at(global_pos, self.details())
        if _HoverDetails._timer is None:
            _HoverDetails._timer = QTimer()
            _HoverDetails._timer.setInterval(self.REFRESH_MS)
            _HoverDetails._timer.timeout.connect(_HoverDetails._refresh_active)
        _HoverDetails._timer.start()

    def _hide_details(self) -> None:
        if _HoverDetails._active is not self:
            return
        _HoverDetails._active = None
        if _HoverDetails._timer is not None:
            _HoverDetails._timer.stop()
        if _HoverDetails._popup is not None:
            _HoverDetails._popup.hide()

    def enterEvent(self, event) -> None:
        self._show_details(event.globalPosition().toPoint())
        super().enterEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if _HoverDetails._active is not self:
            self._show_details(event.globalPosition().toPoint())
        elif _HoverDetails._popup is not None:
            _HoverDetails._popup.follow(event.globalPosition().toPoint())
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hide_details()
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self._hide_details()
        super().hideEvent(event)


class _KpiCard(_HoverDetails, QFrame):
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


class _UtilizationBar(_HoverDetails, QFrame):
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
        self._title_lbl = QLabel(_("Utilization"))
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

    def set_utilization(self, pct: float) -> None:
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
        _set_axis_texts(self._plot, _("Speed"), _("bps"))
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setMouseEnabled(x=True, y=True)
        self._value_bubble = _ValueBubble(self._plot, _bps_str)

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
            name=_("Download (Rx)"),
        )
        self._tx_curve = self._plot.plot(
            pen=pg.mkPen(color=Colors.TX, width=2),
            name=_("Upload (Tx)"),
        )

        layout.addWidget(self._plot)
        self._legend = _ChartLegend(_bps_str)
        self._legend.series_toggled.connect(self._set_series_visible)
        layout.addWidget(self._legend)
        self._refresh_legend()

        self._rx_data: deque = deque([0.0] * _HISTORY, maxlen=_HISTORY)
        self._tx_data: deque = deque([0.0] * _HISTORY, maxlen=_HISTORY)
        self._time_data: deque = deque(
            [float(-i) for i in range(_HISTORY - 1, -1, -1)],
            maxlen=_HISTORY,
        )
        self._loss_times: deque = deque(maxlen=_HISTORY)
        self._t0 = time.time()

    def _refresh_legend(self) -> None:
        self._legend.set_items([
            ("rx", _("Download (Rx)"), Colors.SUCCESS_RGBA_TUPLE),
            ("tx", _("Upload (Tx)"), Colors.TX),
        ])

    def _set_series_visible(self, key: str, visible: bool) -> None:
        {"rx": self._rx_curve, "tx": self._tx_curve}[key].setVisible(visible)
        self._refresh_loss_bars()                              # висота смуг - за видимими каналами
        self._plot.getPlotItem().vb.updateAutoRange()          # вісь підлаштовується під те, що видно

    def retranslate(self) -> None:
        _set_axis_texts(self._plot, _("Speed"), _("bps"))
        self._refresh_legend()

    def update_data(self, rx_bps: float, tx_bps: float) -> None:
        elapsed = time.time() - self._t0
        self._time_data.append(elapsed)
        self._rx_data.append(rx_bps)
        self._tx_data.append(tx_bps)
        t = list(self._time_data)
        rx_data, tx_data = list(self._rx_data), list(self._tx_data)
        self._rx_curve.setData(t, rx_data)
        self._tx_curve.setData(t, tx_data)
        self._legend.set_value("rx", rx_bps)
        self._legend.set_value("tx", tx_bps)
        self._refresh_loss_bars(rx_data, tx_data)

    def set_historical_data(self, timestamps: list, rx_list: list, tx_list: list) -> None:
        """Встановити історичні дані на графік."""
        if not timestamps:
            return
        t0 = timestamps[0]
        t = [ts - t0 for ts in timestamps]
        self._rx_curve.setData(t, rx_list)
        self._tx_curve.setData(t, tx_list)
        self._legend.set_value("rx", rx_list[-1])
        self._legend.set_value("tx", tx_list[-1])

    def _refresh_loss_bars(self, rx_data=None, tx_data=None) -> None:
        rx_data = list(self._rx_data) if rx_data is None else rx_data
        tx_data = list(self._tx_data) if tx_data is None else tx_data
        cutoff = time.time() - _HISTORY
        loss_times = [stamp - self._t0 for stamp in self._loss_times if stamp >= cutoff]
        peak_bps = max(max(rx_data, default=0) if self._rx_curve.isVisible() else 0,
                       max(tx_data, default=0) if self._tx_curve.isVisible() else 0, 1.0)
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
        _set_axis_texts(self._plot, _("Utilization"), "%")
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setYRange(0, 105)
        self._plot.setMouseEnabled(x=True, y=True)
        self._value_bubble = _ValueBubble(self._plot, _pct_str)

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

    def retranslate(self) -> None:
        _set_axis_texts(self._plot, _("Utilization"), "%")

    def update_util(self, pct: float) -> None:
        elapsed = time.time() - self._t0
        self._time_data.append(elapsed)
        self._data.append(pct)
        t = list(self._time_data)
        self._util_curve.setData(t, list(self._data))

    def set_historical_data(self, timestamps: list, pct_list: list) -> None:
        """Встановити історичні дані на графік."""
        if not timestamps:
            return
        t0 = timestamps[0]
        t = [ts - t0 for ts in timestamps]
        self._util_curve.setData(t, pct_list)


class _LatencyChart(QWidget):
    """Графік RTT для кількох цілей."""

    # Кольори для різних цілей
    TARGET_COLORS = {
        "gateway":  Colors.JITTER_RGBA_TUPLE,
        "dns":      Colors.ACCENT_ALT,
        "external": Colors.WARNING,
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
        _set_axis_texts(self._plot, _("Latency"), _("ms"))
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setMouseEnabled(x=True, y=True)
        self._value_bubble = _ValueBubble(self._plot, _ms_str)

        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._data: Dict[str, deque] = {}
        self._time_data: Dict[str, deque] = {}

        for target, color in self.TARGET_COLORS.items():
            name = _target_name(target)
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
        self._legend = _ChartLegend(_ms_str)
        self._legend.series_toggled.connect(self._set_series_visible)
        layout.addWidget(self._legend)
        self._refresh_legend()

        self._t0 = time.time()

    def _refresh_legend(self) -> None:
        self._legend.set_items(_target_items(self.TARGET_COLORS))

    def _set_series_visible(self, key: str, visible: bool) -> None:
        self._curves[key].setVisible(visible)
        self._fit_y()

    def _fit_y(self) -> None:
        """Вісь Y за видимими каналами."""
        peaks = []
        for curve in self._curves.values():
            values = curve.getData()[1]
            if curve.isVisible() and values is not None and len(values):
                peaks.append(float(max(values)))
        self._plot.setYRange(-2.0, max(20.0, max(peaks, default=0.0) * 1.2), padding=0)

    def retranslate(self) -> None:
        _set_axis_texts(self._plot, _("Latency"), _("ms"))
        self._refresh_legend()

    def update_target(self, label: str, rtt_ms: Optional[float]) -> None:
        if label not in self._data:
            return
        self._legend.set_value(label, rtt_ms)          # немає відповіді - «—», а не старе значення
        if rtt_ms is None:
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
        self._fit_y()
        self._plot.update()

    def set_historical_data(self, target: str, timestamps: list, values: list) -> None:
        """Встановити історичні дані для конкретної цілі."""
        if target not in self._curves or not timestamps:
            return
        t0 = timestamps[0]
        t = [ts - t0 for ts in timestamps]
        self._curves[target].setData(t, values)
        self._legend.set_value(target, values[-1])


class _JitterChart(QWidget):
    """Окремий графік Jitter для кількох цілей (F-3.5)."""

    TARGET_COLORS = _LatencyChart.TARGET_COLORS

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        pg.setConfigOption("background", Colors.PANEL_DARK)
        pg.setConfigOption("foreground", Colors.TEXT_MUTED)

        self._plot = pg.PlotWidget()
        _set_axis_texts(self._plot, _("Jitter"), _("ms"))
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        self._plot.setMouseEnabled(x=True, y=True)
        self._value_bubble = _ValueBubble(self._plot, _ms_str)

        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._data: Dict[str, deque] = {}
        self._time_data: Dict[str, deque] = {}

        for target, color in self.TARGET_COLORS.items():
            name = _target_name(target)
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
        self._legend = _ChartLegend(_ms_str)
        self._legend.series_toggled.connect(self._set_series_visible)
        layout.addWidget(self._legend)
        self._refresh_legend()

        self._t0 = time.time()

    def _refresh_legend(self) -> None:
        self._legend.set_items(_target_items(self.TARGET_COLORS))

    def _set_series_visible(self, key: str, visible: bool) -> None:
        self._curves[key].setVisible(visible)
        self._plot.getPlotItem().vb.updateAutoRange()

    def retranslate(self) -> None:
        _set_axis_texts(self._plot, _("Jitter"), _("ms"))
        self._refresh_legend()

    def update_target(self, label: str, jitter_ms: Optional[float]) -> None:
        if label not in self._data:
            return
        self._legend.set_value(label, jitter_ms)
        if jitter_ms is None:
            return
        elapsed = time.time() - self._t0
        self._time_data[label].append(elapsed)
        self._data[label].append(jitter_ms)

        for target, curve in self._curves.items():
            d = list(self._data[target])
            td = list(self._time_data[target])
            min_len = min(len(td), len(d))
            curve.setData(td[-min_len:], d[-min_len:])

    def set_historical_data(self, target: str, timestamps: list, values: list) -> None:
        """Встановити історичні дані для конкретної цілі."""
        if target not in self._curves or not timestamps:
            return
        t0 = timestamps[0]
        t = [ts - t0 for ts in timestamps]
        self._curves[target].setData(t, values)
        self._legend.set_value(target, values[-1])


class _LossChart(QWidget):
    """Графік втрат пакетів (%) для кількох цілей."""

    TARGET_COLORS = {
        "gateway": Colors.CRITICAL,
        "dns": Colors.EVENT_CRITICAL,
        "external": Colors.ACCENT,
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
        _set_axis_texts(self._plot, _("Loss"), "%")
        self._plot.showGrid(x=True, y=True, alpha=0.15)
        # Keep zero-loss measurements visible just above the plot baseline.
        self._plot.setYRange(-5, 100, padding=0)
        self._plot.setMouseEnabled(x=True, y=True)
        self._value_bubble = _ValueBubble(self._plot, _pct_str)

        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._data: Dict[str, deque] = {}
        self._time_data: Dict[str, deque] = {}

        for target, color in self.TARGET_COLORS.items():
            name = _target_name(target)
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
        self._legend = _ChartLegend(_pct_str)
        self._legend.series_toggled.connect(self._set_series_visible)
        layout.addWidget(self._legend)
        self._refresh_legend()

        self._t0 = time.time()

    def _refresh_legend(self) -> None:
        self._legend.set_items(_target_items(self.TARGET_COLORS))

    def _set_series_visible(self, key: str, visible: bool) -> None:
        self._curves[key].setVisible(visible)          # вісь втрат фіксована: 0-100 %

    def retranslate(self) -> None:
        _set_axis_texts(self._plot, _("Loss"), "%")
        self._refresh_legend()

    def update_target(self, label: str, loss_pct: Optional[float]) -> None:
        if label not in self._data:
            return
        self._legend.set_value(label, loss_pct)
        if loss_pct is None:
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

    def set_historical_data(self, target: str, timestamps: list, values: list) -> None:
        """Встановити історичні дані для конкретної цілі."""
        if target not in self._curves or not timestamps:
            return
        t0 = timestamps[0]
        t = [ts - t0 for ts in timestamps]
        self._curves[target].setData(t, values)
        self._legend.set_value(target, values[-1])



class _TopDevicesChart(QWidget):
    """
    Топ пристроїв за трафіком (F-3.6, версія 0.4.6): горизонтальні смуги «завантажено / вивантажено»
    з лічильників роутера. Без драйвера з лічильниками клієнтів - пояснення замість порожнього графіка.
    """

    ROW_H = 30

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list = []          # [(назва, rx, tx)]
        self._message = ""
        self.setMinimumHeight(120)

    def rows(self) -> list:
        return list(self._rows)

    def message(self) -> str:
        return self._message

    def set_rows(self, rows: list, message: str = "") -> None:
        self._rows, self._message = list(rows), message
        self.setMinimumHeight(max(120, 16 + self.ROW_H * len(self._rows)))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont()
        font.setFamilies([Fonts.BODY])
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        if not self._rows:
            painter.setPen(QColor(Colors.TEXT_MUTED))
            painter.drawText(self.rect().adjusted(16, 8, -16, -8),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._message)
            return
        peak = max(rx + tx for _name, rx, tx in self._rows) or 1
        label_w = min(200, self.width() // 3)
        value_w = 150
        bar_w = max(40, self.width() - label_w - value_w - 24)
        metrics = QFontMetrics(font)
        for i, (name, rx, tx) in enumerate(self._rows):
            y = 8 + i * self.ROW_H
            painter.setPen(QColor(Colors.TEXT_PRIMARY))
            painter.drawText(QRectF(8, y, label_w - 8, self.ROW_H - 6),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             metrics.elidedText(name, Qt.TextElideMode.ElideRight, label_w - 12))
            x = label_w + 4
            rx_w = bar_w * rx / peak
            tx_w = bar_w * tx / peak
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(Colors.RX))
            painter.drawRoundedRect(QRectF(x, y + 6, rx_w, 12), 3, 3)
            painter.setBrush(QColor(Colors.TX))
            painter.drawRoundedRect(QRectF(x + rx_w, y + 6, tx_w, 12), 3, 3)
            painter.setPen(QColor(Colors.TEXT_DIM))
            painter.drawText(QRectF(label_w + bar_w + 12, y, value_w, self.ROW_H - 6),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             f"↓ {format_bytes(rx)}  ↑ {format_bytes(tx)}")


class _ProtocolChart(QWidget):
    """Трафік цього ПК за протоколами (версія 0.4.6): кільцева діаграма й легенда з частками."""

    _COLORS = {"https": Colors.RX, "quic": Colors.JITTER, "dns": Colors.WARNING, "http": Colors.EVENT_CRITICAL,
               "games": Colors.CRITICAL, "other": Colors.BORDER_SOFT}

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._data: Dict[str, int] = {}
        self._message = ""
        self.setMinimumHeight(160)

    def data(self) -> Dict[str, int]:
        return dict(self._data)

    def message(self) -> str:
        return self._message

    def set_data(self, data: Dict[str, int], message: str = "") -> None:
        self._data = {k: v for k, v in data.items() if v > 0}
        self._message = message
        self.update()

    def paintEvent(self, event) -> None:
        from netops.core.protocol_stats import CATEGORIES, CATEGORY_TITLES

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont()
        font.setFamilies([Fonts.BODY])
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        total = sum(self._data.values())
        if not total:
            painter.setPen(QColor(Colors.TEXT_MUTED))
            painter.drawText(self.rect().adjusted(16, 8, -16, -8),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._message)
            return
        size = max(60, min(self.height() - 20, self.width() // 2 - 20))
        ring = QRectF(12, (self.height() - size) / 2, size, size)
        angle = 90 * 16
        for cat in CATEGORIES:
            value = self._data.get(cat, 0)
            if not value:
                continue
            span = -int(round(value / total * 360 * 16))
            painter.setPen(QPen(QColor(self._COLORS[cat]), max(10, size // 6), Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.FlatCap))
            painter.drawArc(ring.adjusted(size / 12, size / 12, -size / 12, -size / 12), angle, span)
            angle += span
        painter.setPen(QColor(Colors.TEXT_PRIMARY))
        painter.drawText(ring, Qt.AlignmentFlag.AlignCenter, format_bytes(total))
        x = ring.right() + 24
        y = max(8.0, (self.height() - 22 * len(self._data)) / 2)
        for cat in CATEGORIES:
            value = self._data.get(cat, 0)
            if not value:
                continue
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self._COLORS[cat]))
            painter.drawRoundedRect(QRectF(x, y + 4, 12, 12), 3, 3)
            painter.setPen(QColor(Colors.TEXT_PRIMARY))
            painter.drawText(QRectF(x + 20, y, self.width() - x - 24, 20),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             f"{_(CATEGORY_TITLES[cat])} — {value / total * 100:.0f}% ({format_bytes(value)})")
            y += 22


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
    """

    startup_graphs_ready = Signal()

    def __init__(self, db: Database, graph: NetworkGraph, parent=None) -> None:
        super().__init__(parent)
        self._db    = db
        self._graph = graph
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

        # Ємність каналу для кожного джерела: "local" - швидкість найзайнятішого адаптера (LinkSpeed),
        # "router" - WAN (вручну або виміряна speedtest). 0 = невідомо, утилізація не рахується.
        self._capacity_bps: Dict[str, float] = {"local": 0.0, "router": 0.0}

        # Активний часовий період
        self._active_period = "realtime"
        self._custom_since_ts = 0.0
        self._custom_until_ts = 0.0
        self._settings = Settings.instance()
        # top_devices і protocols (0.4.6) типово приховані: вмикаються в меню «Вікна графіків»
        self._chart_keys = ("traffic", "utilization", "latency", "jitter", "loss", "top_devices", "protocols")
        default_charts = ["traffic", "utilization", "latency", "jitter", "loss"]
        saved_charts = self._settings.get("dashboard_visible_charts", default_charts)
        if not isinstance(saved_charts, (list, tuple)):
            saved_charts = default_charts
        self._client_traffic = None        # ClientTrafficTracker (задає головне вікно)
        self._visible_chart_keys = set(saved_charts) & set(self._chart_keys)

        self._setup_ui()

        # Таймер для оновлення даних з БД (кожні 5 с) при обраному періоді != realtime
        self._period_timer = QTimer(self)
        self._period_timer.timeout.connect(self._load_period_stats)
        self._period_timer.timeout.connect(self.refresh_breakdowns)
        self._period_timer.start(5000)

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # ── Рядок KPI-карток (рядок 1) ──────────────────────────────────
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(8)

        self._kpi_rx     = _KpiCard(_("Download"),    Colors.RX, Icons.DOWNLOAD)
        self._kpi_tx     = _KpiCard(_("Upload"),      Colors.TX, Icons.UPLOAD)
        self._kpi_rtt    = _KpiCard("RTT",            Colors.RTT, Icons.LATENCY)
        self._kpi_jitter = _KpiCard(_("Jitter"),      Colors.JITTER, Icons.JITTER)
        self._kpi_loss   = _KpiCard(_("Packet Loss"), Colors.CRITICAL, Icons.LOSS)
        self._kpi_dev    = _KpiCard(_("Devices"),     Colors.DEVICES, Icons.DEVICE)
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
        self._lbl_source = QLabel(_("Traffic Source:"))
        self._lbl_source.setStyleSheet("color: #737373; font-size: 12px; font-family: 'Montserrat', sans-serif; font-weight: 600;")
        controls_row.addWidget(self._lbl_source)

        self._source_combo = QComboBox()
        self._source_combo.addItem(themed_icon(Icons.COMPUTER), _("Local PC"), "local")
        self._source_combo.addItem(themed_icon(Icons.INTERNET), _("Router WAN"), "router")
        self._source_combo.setFixedWidth(200)
        self._source_combo.setIconSize(QSize(16, 16))
        self._source_combo.setStyleSheet(self._combo_style())
        self._source_combo.currentIndexChanged.connect(self._on_source_changed)
        controls_row.addWidget(self._source_combo)

        controls_row.addSpacing(24)

        # Часовий період (F-3.4)
        controls_row.addWidget(_icon_label(Icons.LATENCY, 16))
        self._lbl_period = QLabel(_("Period:"))
        self._lbl_period.setStyleSheet("color: #737373; font-size: 12px; font-family: 'Montserrat', sans-serif; font-weight: 600;")
        controls_row.addWidget(self._lbl_period)

        self._period_combo = QComboBox()
        for code, text in _PERIOD_TITLES.items():
            self._period_combo.addItem(_(text), code)
        self._period_combo.setFixedWidth(180)
        self._period_combo.setStyleSheet(self._combo_style())
        self._period_combo.currentIndexChanged.connect(self._on_period_changed)
        controls_row.addWidget(self._period_combo)

        self._btn_chart_picker = QToolButton()
        self._btn_chart_picker.setText(_("Chart Windows"))
        self._btn_chart_picker.setIcon(themed_icon(Icons.CHART_WINDOWS))
        self._btn_chart_picker.setIconSize(QSize(16, 16))
        self._btn_chart_picker.setToolTip(_("Open or close chart windows"))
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
        self._btn_chart_layout.setText(_("Layout"))
        self._btn_chart_layout.setIcon(themed_icon(Icons.LAYOUT))
        self._btn_chart_layout.setIconSize(QSize(16, 16))
        self._btn_chart_layout.setToolTip(_("Arrange open chart windows"))
        self._btn_chart_layout.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._btn_chart_layout.setStyleSheet(self._btn_chart_picker.styleSheet())
        self._layout_menu = QMenu(self._btn_chart_layout)
        self._btn_chart_layout.setMenu(self._layout_menu)
        controls_row.addWidget(self._btn_chart_layout)

        controls_row.addStretch()

        root.addLayout(controls_row)

        # ── Розширена інформація біля мишки над картками (F-6.1 - F-6.3, версія 0.4.5) ─────
        self._kpi_rx.set_details(lambda: self._traffic_details("rx"))
        self._kpi_tx.set_details(lambda: self._traffic_details("tx"))
        self._kpi_rtt.set_details(lambda: self._ping_details("rtt"))
        self._kpi_jitter.set_details(lambda: self._ping_details("jitter"))
        self._kpi_loss.set_details(lambda: self._ping_details("loss"))
        self._kpi_dev.set_details(self._devices_details)
        self._kpi_util.set_details(self._utilization_details)

        # ── Основна зона: графіки ───────────────────────────────────────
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

        # Графік 6: Топ пристроїв за трафіком (F-3.6, 0.4.6)
        self._top_group, top_lyt = _chart_panel()
        self._chart_top = _TopDevicesChart()
        top_lyt.addWidget(self._chart_top)

        # Графік 7: Трафік за протоколами (0.4.6)
        self._proto_group, proto_lyt = _chart_panel()
        self._chart_protocols = _ProtocolChart()
        proto_lyt.addWidget(self._chart_protocols)

        self._chart_groups = {
            "traffic": self._traffic_group,
            "utilization": self._util_group,
            "latency": self._latency_group,
            "jitter": self._jitter_group,
            "loss": self._loss_group,
            "top_devices": self._top_group,
            "protocols": self._proto_group,
        }
        chart_icons = {
            "traffic": Icons.TRAFFIC,
            "utilization": Icons.UTILIZATION,
            "latency": Icons.LATENCY,
            "jitter": Icons.JITTER,
            "loss": Icons.LOSS,
            "top_devices": Icons.DEVICE,
            "protocols": Icons.TRAFFIC,
        }
        self._chart_actions = {}
        for key in self._chart_keys:
            action = QAction(self._chart_menu)
            action.setIcon(themed_icon(chart_icons[key]))
            action.setCheckable(True)
            action.setChecked(key in self._visible_chart_keys)
            action.setData(key)
            action.setText(_chart_title(key))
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
            if key not in self._visible_chart_keys:
                # без явного hide() вікно показалось би разом з областю - з прихованим (порожнім) вмістом
                window.hide()
            self._chart_windows[key] = window

        self._layout_actions = {}
        for layout_key in ("auto", "two_columns", "three_columns", "grid", "three_focus", "focus", "cascade"):
            action = QAction(self._layout_menu)
            action.setData(layout_key)
            action.setText(_layout_title(layout_key))
            action.triggered.connect(lambda checked=False, key=layout_key: self._apply_chart_layout(key))
            self._layout_menu.addAction(action)
            self._layout_actions[layout_key] = action

        root.addWidget(charts_widget, stretch=1)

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

    def retranslate_ui(self) -> None:
        """Динамічне перемикання мови інтерфейсу."""
        for chart in (self._chart_traffic, self._chart_utilization, self._chart_latency,
                      self._chart_jitter, self._chart_loss):
            chart.retranslate()
        self._kpi_rx.set_title(_("Download"))
        self._kpi_tx.set_title(_("Upload"))
        self._kpi_rtt.set_title(_("RTT"))
        self._kpi_jitter.set_title(_("Jitter"))
        self._kpi_loss.set_title(_("Packet Loss"))
        self._kpi_dev.set_title(_("Devices"))
        self._kpi_util.set_title(_("Utilization"))
        self._lbl_source.setText(_("Traffic Source:"))
        self._lbl_period.setText(_("Period:"))
        self._btn_chart_picker.setText(_("Chart Windows"))
        self._btn_chart_picker.setToolTip(_("Open or close chart windows"))
        self._btn_chart_layout.setText(_("Layout"))
        self._btn_chart_layout.setToolTip(_("Arrange open chart windows"))
        for key, action in self._chart_actions.items():
            action.setText(_chart_title(key))
        for key, window in self._chart_windows.items():
            window.setWindowTitle(self._chart_window_title(key))
        self.refresh_breakdowns()
        for action in self._layout_actions.values():
            action.setText(_layout_title(action.data()))

        # Перемикач джерела
        curr_src_idx = self._source_combo.currentIndex()
        self._source_combo.blockSignals(True)
        self._source_combo.setItemText(0, _("Local PC"))
        self._source_combo.setItemText(1, _("Router WAN"))
        self._source_combo.setCurrentIndex(curr_src_idx)
        self._source_combo.blockSignals(False)

        # Перемикач періоду
        curr_period_idx = self._period_combo.currentIndex()
        self._period_combo.blockSignals(True)
        for i, text in enumerate(_PERIOD_TITLES.values()):
            self._period_combo.setItemText(i, _(text))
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
                (_("Full chart workspace"), "full"),
                (_("Top half"), "top_half"),
                (_("Bottom half"), "bottom_half"),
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
        menu.setTitle(_("Choose a chart to fill the remaining area"))
        for candidate in candidates:
            submenu = menu.addMenu(candidate.windowTitle())
            for zone in available:
                action = submenu.addAction(_snap_zone_title(zone))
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
        if chart_key in ("top_devices", "protocols"):
            self.refresh_breakdowns()

    def hideEvent(self, event) -> None:
        from netops.core.protocol_stats import protocol_stats

        protocol_stats().wanted = False          # дашборд сховано - захоплення лише для анімації топології
        super().hideEvent(event)

    def _finish_chart_hide(self, chart_key: str) -> None:
        window = self._chart_windows[chart_key]
        self._chart_groups[chart_key].setVisible(False)
        window.hide()
        self._snapped_windows.pop(window, None)

    def _chart_window_title(self, chart_key: str) -> str:
        return _chart_title(chart_key)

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
        QTimer.singleShot(0, self.refresh_breakdowns)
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
        if self._active_period == "custom":
            self._select_custom_period()
        elif self._active_period != "realtime":
            self._load_period_stats()

    def _select_custom_period(self) -> None:
        """Відкрити діалог вибору довільного діапазону часу (F-3.4)."""
        dlg = QDialog(self)
        dlg.setWindowTitle(_("Select Time Period"))
        dlg.setStyleSheet("""
            QDialog {
                background-color: #252627;
                color: #CAC9C9;
                font-family: 'Montserrat', sans-serif;
            }
            QLabel {
                color: #CAC9C9;
                font-size: 12px;
            }
            QDateTimeEdit {
                background-color: #1e1e1e;
                color: #CAC9C9;
                border: 1px solid #969696;
                border-radius: 4px;
                padding: 4px;
            }
            QPushButton {
                background: #8A0F0F;
                color: #FFFFFF;
                border: none;
                border-radius: 4px;
                padding: 6px 16px;
                font-weight: bold;
            }
            QPushButton:hover {
                background: #a91313;
            }
        """)
        vbox = QVBoxLayout(dlg)
        vbox.setSpacing(10)

        now = QDateTime.currentDateTime()
        one_hour_ago = now.addSecs(-3600)

        lbl_start = QLabel(_("Start:"))
        dt_start = QDateTimeEdit(one_hour_ago)
        dt_start.setCalendarPopup(True)

        lbl_end = QLabel(_("End:"))
        dt_end = QDateTimeEdit(now)
        dt_end.setCalendarPopup(True)

        vbox.addWidget(lbl_start)
        vbox.addWidget(dt_start)
        vbox.addWidget(lbl_end)
        vbox.addWidget(dt_end)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText(_("OK"))
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText(_("Cancel"))
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        vbox.addWidget(btns)

        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._custom_since_ts = dt_start.dateTime().toSecsSinceEpoch()
            self._custom_until_ts = dt_end.dateTime().toSecsSinceEpoch()
            self._load_period_stats()
        else:
            # Повернутись до realtime
            self._period_combo.blockSignals(True)
            self._period_combo.setCurrentIndex(0)
            self._active_period = "realtime"
            self._period_combo.blockSignals(False)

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


    # ------------------------------------------------------------------
    # Display helpers
    # ------------------------------------------------------------------

    def set_link_capacity(self, source: str, bps: float) -> None:
        """Задати ємність каналу для джерела ("local" або "router"), біт/с. 0 - невідомо."""
        self._capacity_bps[source] = float(bps or 0.0)

    def _link_capacity_bps(self) -> float:
        """Ємність каналу для поточного джерела трафіку."""
        return self._capacity_bps.get(self._traffic_source, 0.0)

    def _update_traffic_display(self, rx: float, tx: float) -> None:
        """Оновити KPI та графік трафіку."""

        if self._active_period == "realtime":
            self._kpi_rx.set_value(
                _bps_str(rx),
                self._calc_avg_max_str(self._rx_history, lambda v: _bps_str(v)),
            )
            self._kpi_tx.set_value(
                _bps_str(tx),
                self._calc_avg_max_str(self._tx_history, lambda v: _bps_str(v)),
            )

        self._chart_traffic.update_data(rx, tx)

        # Утилізація (F-3.2)
        capacity = self._link_capacity_bps()
        if capacity > 0:
            peak = max(rx, tx)
            util_pct = min(peak / capacity * 100, 100.0)
            self._util_history.append(util_pct)
            self._kpi_util.set_utilization(util_pct)
            self._chart_utilization.update_util(util_pct)

    def _update_ping_kpi(self) -> None:
        """Оновити KPI карток RTT/Jitter/Loss з пріоритетом external > gateway > dns."""
        if self._active_period != "realtime":
            return  # при обраному періоді KPI показує статистику з БД

        for pref in ("external", "gateway", "dns"):
            if pref in self._rtt_history and self._rtt_history[pref]:
                rtt_val = self._rtt_history[pref][-1]
                self._kpi_rtt.set_value(
                    _ms_str(rtt_val),
                    self._calc_avg_max_str(self._rtt_history[pref], lambda v: _ms_str(v)),
                )
                break

        for pref in ("external", "gateway", "dns"):
            if pref in self._jitter_history and self._jitter_history[pref]:
                jitter_val = self._jitter_history[pref][-1]
                self._kpi_jitter.set_value(
                    _ms_str(jitter_val),
                    self._calc_avg_max_str(self._jitter_history[pref], lambda v: _ms_str(v)),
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
        now = time.time()

        # Визначити початок часового вікна
        period_seconds = _PERIODS.get(self._active_period, 0)
        if self._active_period == "custom":
            since_ts = self._custom_since_ts
            until_ts = self._custom_until_ts if self._custom_until_ts > 0 else now
            diff = max(1.0, until_ts - since_ts)
            if diff <= 120:
                bucket_s = 2.0
            elif diff <= 3600:
                bucket_s = 30.0
            elif diff <= 86400:
                bucket_s = 300.0
            else:
                bucket_s = 3600.0
        elif self._active_period == "all":
            since_ts = 0.0
            until_ts = now
            bucket_s = 3600.0
        elif period_seconds > 0:
            since_ts = now - period_seconds
            until_ts = now
            bucket_map = {
                "1min":  5.0,
                "15min": 30.0,
                "1hour": 60.0,
                "1day":  900.0,
            }
            bucket_s = bucket_map.get(self._active_period, 60.0)
        else:
            return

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
                    _bps_str(avg_rx),
                    _("avg {avg} · max {max}").format(avg=_bps_str(avg_rx), max=_bps_str(max_rx)),
                )
                self._kpi_tx.set_value(
                    _bps_str(avg_tx),
                    _("avg {avg} · max {max}").format(avg=_bps_str(avg_tx), max=_bps_str(max_tx)),
                )

                # Відобразити на графіках трафіку та утилізації
                ts_list = [r["bucket"] for r in agg]
                rx_list = [r.get("avg_rx", 0) or 0 for r in agg]
                tx_list = [r.get("avg_tx", 0) or 0 for r in agg]
                self._chart_traffic.set_historical_data(ts_list, rx_list, tx_list)

                capacity = self._link_capacity_bps()
                if capacity > 0:
                    pct_list = [min(max(rx, tx) / capacity * 100.0, 100.0)
                                for rx, tx in zip(rx_list, tx_list)]
                    self._chart_utilization.set_historical_data(ts_list, pct_list)
        except Exception:
            pass

        # Завантажити статистику RTT, Jitter, Loss
        for target_label in ("external", "gateway", "dns"):
            try:
                agg = self._db.get_aggregated_metrics(f"ping:{target_label}", since_ts, bucket_s)
                if agg:
                    avg_rtt = sum(r.get("avg_rtt", 0) or 0 for r in agg) / len(agg)
                    max_rtt = max((r.get("max_rtt", 0) or 0 for r in agg), default=0)
                    avg_loss = sum(r.get("avg_loss", 0) or 0 for r in agg) / len(agg)

                    ts_list = [r["bucket"] for r in agg]
                    rtt_list = [r.get("avg_rtt", 0) or 0 for r in agg]
                    loss_list = [r.get("avg_loss", 0) or 0 for r in agg]

                    self._chart_latency.set_historical_data(target_label, ts_list, rtt_list)
                    self._chart_loss.set_historical_data(target_label, ts_list, loss_list)

                    if target_label == "external" or (target_label == "gateway" and "external" not in self._rtt_history):
                        self._kpi_rtt.set_value(
                            _ms_str(avg_rtt),
                            _("avg {avg} · max {max}").format(avg=_ms_str(avg_rtt), max=_ms_str(max_rtt)),
                        )
                        self._kpi_loss.set_value(
                            _pct_str(avg_loss),
                            _("avg {avg}").format(avg=_pct_str(avg_loss)),
                        )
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
        return _("avg {avg} · max {max}").format(avg=fmt_fn(avg), max=fmt_fn(mx))

    def set_device_count(self, count: int) -> None:
        """Оновити KPI-картку кількості пристроїв."""
        self._kpi_dev.set_value(str(count))

    # ------------------------------------------------------------------
    # Загальний стан мережі (F-6.1 - F-6.3, версія 0.4.5)
    # ------------------------------------------------------------------

    def period_range(self, now: Optional[float] = None) -> tuple:
        """(since, until) вибраного періоду; «реальний час» - остання година, «увесь час» - з початку."""
        now = time.time() if now is None else now
        if self._active_period == "custom" and self._custom_since_ts:
            return self._custom_since_ts, (self._custom_until_ts or now)
        if self._active_period == "all":
            return 0.0, now
        seconds = _PERIODS.get(self._active_period, 0) or 3600
        return now - seconds, now

    _STATE_TTL_S = 2.0

    def network_state(self, now: Optional[float] = None) -> Dict[str, object]:
        """
        Пристрої онлайн, канали, несправні канали, попередження й аварії та середня утилізація за період.
        Результат кешується на 2 с (підказка карток оновлюється раз на секунду й питає кілька разів).
        """
        key = (self._active_period, self._traffic_source, self._custom_since_ts, self._custom_until_ts,
               self._link_capacity_bps())
        cached = getattr(self, "_state_cache", None)
        if now is None and cached is not None and cached[0] == key and time.monotonic() - cached[1] < self._STATE_TTL_S:
            return cached[2]
        state = self._compute_network_state(now)
        if now is None:
            self._state_cache = (key, time.monotonic(), state)
        return state

    def _compute_network_state(self, now: Optional[float] = None) -> Dict[str, object]:
        from netops.core.models import LinkState, NodeState, NodeType

        since, until = self.period_range(now)
        nodes = self._graph.get_all_nodes()
        links = [l for l in self._graph.get_all_links() if not (l.extra or {}).get("virtual")]
        faulty = [l for l in links if l.state in (LinkState.WARNING, LinkState.CRITICAL, LinkState.DOWN)]
        try:
            counts = self._db.count_events(since, until)
        except Exception:
            counts = {}
        avg_util = None
        capacity = self._link_capacity_bps()
        if capacity > 0:
            source_id = "local:all_ifaces" if self._traffic_source == "local" else "router:wan"
            try:
                summary = self._db.metric_summary(source_id, since, until)
                avg_bps = max(summary.get("avg_rx") or 0, summary.get("avg_tx") or 0)
                if summary.get("count"):
                    avg_util = min(avg_bps / capacity * 100.0, 100.0)
            except Exception:
                avg_util = None
        return {
            "devices": sum(1 for n in nodes if n.state == NodeState.ONLINE and not n.is_virtual
                           and n.node_type not in (NodeType.HOP, NodeType.INTERNET, NodeType.ROUTER)),
            "links": len(links),
            "faulty": len(faulty),
            "down": sum(1 for l in faulty if l.state == LinkState.DOWN),
            "warnings": int(counts.get("WARNING", 0)),
            "critical": int(counts.get("CRITICAL", 0)),
            "avg_util": avg_util,
        }

    # --- трафік пристроїв і протоколів (0.4.6) -----------------------------------------------------

    def set_client_traffic(self, tracker) -> None:
        """Трекер трафіку клієнтів роутера (core.client_traffic) від головного вікна."""
        self._client_traffic = tracker
        self.refresh_breakdowns()

    def _node_name(self, mac: str) -> str:
        node = self._graph.get_node(mac)
        return node.display_name() if node is not None else mac

    def top_devices(self, limit: int = 10) -> list:
        """[(назва, rx, tx)] за вибраний період (реальний час - остання година)."""
        if self._client_traffic is None:
            return []
        since, until = self.period_range()
        return [(self._node_name(mac), rx, tx) for mac, rx, tx in self._client_traffic.top(since, limit, until)]

    def refresh_breakdowns(self) -> None:
        """Оновити вікна «Топ пристроїв» і «Трафік за протоколами» (лише видимі; протоколи - сигнал захопленню)."""
        from netops.core.protocol_stats import protocol_stats

        stats = protocol_stats()
        stats.wanted = "protocols" in self._visible_chart_keys and self.isVisible()
        if "top_devices" in self._visible_chart_keys:
            rows = self.top_devices()
            message = ""
            if not rows:
                if self._client_traffic is not None and self._client_traffic.available:
                    message = _("Collecting data: traffic appears after the second reading of the router "
                                "counters (about a minute).")
                else:
                    message = _("The router does not report traffic per device. Supported: MikroTik, "
                                "OpenWrt (Wi-Fi clients), Keenetic, UniFi, ASUS (firmware 388+).")
            self._chart_top.set_rows(rows, message)
        if "protocols" in self._visible_chart_keys:
            data = stats.recent()
            message = ""
            if not sum(data.values()):
                ok = bool(self._settings.get("packet_capture_enabled", False))
                message = _("Waiting for packets…") if ok else _(
                    "Turn on «Real packet capture» in the settings (requires Npcap): the breakdown is built "
                    "from packet headers of this PC.")
            self._chart_protocols.set_data(data, message)

    # --- рядки розширеної інформації для карток (показуються біля мишки) ---------------------------

    def _period_title(self) -> str:
        if self._active_period == "realtime":
            return _("last hour")
        return _(_PERIOD_TITLES.get(self._active_period, "")) if self._active_period in _PERIOD_TITLES else ""

    def _source_title(self) -> str:
        return _("Local PC") if self._traffic_source == "local" else _("Router WAN")

    def _traffic_details(self, direction: str) -> list:
        """Прийом / передача: зараз, середнє й максимум, джерело, ємність, утилізація зараз."""
        local = self._traffic_source == "local"
        history = (self._rx_history if direction == "rx" else self._tx_history) if local else ()
        if local:
            current = history[-1] if history else None
        else:
            current = self._router_rx if direction == "rx" else self._router_tx
        lines = [_("Download") if direction == "rx" else _("Upload"),
                 _("Source: {v}").format(v=self._source_title()),
                 _("Now: {v}").format(v=_bps_str(current or 0))]
        values = [v for v in history if v is not None]
        if values:
            lines.append(_("Average: {v}").format(v=_bps_str(sum(values) / len(values))))
            lines.append(_("Maximum: {v}").format(v=_bps_str(max(values))))
        capacity = self._link_capacity_bps()
        lines.append(_("Link capacity: {v}").format(v=_bps_str(capacity) if capacity else _("unknown")))
        if capacity and current is not None:
            lines.append(_("Utilization now: {v}").format(v=_pct_str(min(current / capacity * 100, 100.0))))
        return lines

    def _event_lines(self) -> list:
        state = self.network_state()
        period = self._period_title()
        return [_("Warnings ({period}): {n}").format(period=period, n=state["warnings"]),
                _("Critical ({period}): {n}").format(period=period, n=state["critical"])]

    def _ping_details(self, kind: str) -> list:
        """RTT / jitter / втрати окремо для шлюзу, DNS і інтернету: зараз, середнє, максимум."""
        title = {"rtt": "RTT", "jitter": _("Jitter"), "loss": _("Packet Loss")}[kind]
        source = {"rtt": self._rtt_history, "jitter": self._jitter_history, "loss": self._loss_history}[kind]
        fmt = _pct_str if kind == "loss" else _ms_str
        names = {"gateway": _("Gateway"), "dns": "DNS", "external": _("Internet")}
        lines = [title]
        for label in ("gateway", "dns", "external"):
            values = [v for v in source.get(label, ()) if v is not None]
            if not values:
                continue
            lines.append(_("{target}: {now} (avg {avg} · max {max})").format(
                target=names[label], now=fmt(values[-1]), avg=fmt(sum(values) / len(values)),
                max=fmt(max(values))))
        if len(lines) == 1:
            lines.append(_("No measurements yet"))
        if kind == "loss":
            lines += self._event_lines()
        return lines

    def _devices_details(self) -> list:
        from netops.core.models import NodeState, NodeType

        nodes = [n for n in self._graph.get_all_nodes()
                 if not n.is_virtual and n.node_type not in (NodeType.HOP, NodeType.INTERNET, NodeType.ROUTER)]
        lines = [_("Devices"),
                 _("Online: {n}").format(n=sum(1 for n in nodes if n.state == NodeState.ONLINE)),
                 _("Offline: {n}").format(n=sum(1 for n in nodes if n.state == NodeState.OFFLINE)),
                 _("Known in total: {n}").format(n=len(nodes)),
                 _("Marked as own: {n}").format(n=sum(1 for n in nodes if self._graph.is_trusted(n.id)))]
        top = self.top_devices(limit=3)
        if top:
            lines.append(_("Most traffic ({period}):").format(period=self._period_title()))
            lines += [f"  {name}: ↓ {format_bytes(rx)} ↑ {format_bytes(tx)}" for name, rx, tx in top]
        return lines

    def _utilization_details(self) -> list:
        """Утилізація: зараз, середня за період, ємність, канали й несправні канали, події за період."""
        state = self.network_state()
        lines = [_("Utilization"), _("Source: {v}").format(v=self._source_title())]
        if self._util_history:
            lines.append(_("Now: {v}").format(v=_pct_str(self._util_history[-1])))
        avg = state["avg_util"]
        lines.append(_("Average ({period}): {v}").format(
            period=self._period_title(), v="—" if avg is None else _pct_str(avg)))
        capacity = self._link_capacity_bps()
        lines.append(_("Link capacity: {v}").format(v=_bps_str(capacity) if capacity else _("unknown")))
        lines.append(_("Links: {n}").format(n=state["links"]))
        faulty = str(state["faulty"]) + (_(" (failures: {n})").format(n=state["down"]) if state["down"] else "")
        lines.append(_("Faulty links: {n}").format(n=faulty))
        return lines + self._event_lines()

