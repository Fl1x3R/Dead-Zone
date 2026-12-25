"""
gui/cards.py
============
Спільні деталі сторінок «Налаштування» й «Рекомендації»: темна картка (як KPI-картки дашборду)
перемикач замість прапорця, якого на темному тлі не було видно, і меню з позначкою, що переїжджає.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QCheckBox, QFrame, QHBoxLayout, QLabel, QVBoxLayout

from netops.gui.animations import ACCENT, SPAN_MS, SqueezeSpan, clamp01, mix, tween
from netops.gui.theme import Colors, themed_pixmap

TITLE_STYLE = (f"color: {Colors.TEXT_DIM}; font-size: 13px; font-weight: 800; "
               "font-family: 'Montserrat', sans-serif; background: transparent; border: none;")
NAME_STYLE = (f"color: {Colors.TEXT}; font-size: 13px; font-weight: 600; "
              "font-family: 'Montserrat', sans-serif; background: transparent; border: none;")
NOTE_STYLE = (f"color: {Colors.TEXT_DIM}; font-size: 11px; font-weight: 500; "
              "font-family: 'Montserrat', sans-serif; background: transparent; border: none;")


def card_style(name: str, accent: str = "") -> str:
    """Стиль рамки картки; accent - кольорова смужка ліворуч."""
    left = f"border-left: 4px solid {accent};" if accent else ""
    return (f"QFrame#{name} {{ background-color: {Colors.SURFACE_RAISED}; border: 1px solid {Colors.BORDER_SOFT}; "
            f"border-radius: 8px; {left} }}")


class Card(QFrame):
    """Картка із заголовком; вміст додається в body."""

    def __init__(self, icon=None, accent: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("pageCard")
        self.setStyleSheet(card_style("pageCard", accent))
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 12, 16, 14)
        self.body.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(8)
        if icon is not None:
            picture = QLabel()
            picture.setPixmap(themed_pixmap(icon).scaled(
                16, 16, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            picture.setStyleSheet("background: transparent; border: none;")
            head.addWidget(picture)
        self.title = QLabel()
        self.title.setStyleSheet(TITLE_STYLE)
        self.title.setWordWrap(True)
        head.addWidget(self.title, stretch=1)
        self.body.addLayout(head)


class ToggleSwitch(QCheckBox):
    """QCheckBox у вигляді перемикача: вимкнений теж видно. Назва - у рядку поруч, а не в самому перемикачі."""

    _SIZE = QSize(38, 20)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self._SIZE)
        self._on: Optional[bool] = None            # стан, до якого їде кнопка
        self._span = SqueezeSpan()
        self._t = 1.0
        self._anim = tween(self, SPAN_MS, self._set_t)

    def _set_t(self, value: float) -> None:
        self._t = value
        self.update()

    def _follow(self) -> None:
        """Стан міг змінитися будь-як (клік, код, зокрема з заблокованими сигналами) - кнопка їде до нового."""
        on = self.isChecked()
        if on == self._on:
            return
        first, self._on = self._on is None, on
        if first or not self.isVisible():
            self._span.snap(float(on), float(on))
            self._t = 1.0
            return
        self._span.go(float(on), float(on), self._t * SPAN_MS / 1000)
        self._t = 0.0
        self._anim.stop()
        self._anim.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._on = None                            # сторінка відкрилась - без руху від старого стану

    def sizeHint(self) -> QSize:
        return self._SIZE

    def hitButton(self, pos: QPoint) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event) -> None:
        self._follow()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.4)
        a, b = self._span.at(self._t * SPAN_MS / 1000)
        level = clamp01((a + b) / 2)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        border = QColor(Colors.TEXT) if self.hasFocus() else mix(QColor(Colors.BORDER_SOFT), QColor(Colors.ACCENT), level)
        painter.setPen(QPen(border, 1))
        painter.setBrush(mix(QColor(Colors.APP_BG), QColor(ACCENT), level))
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        knob = rect.height() - 6
        travel = rect.width() - knob - 6
        x1, x2 = rect.left() + 3 + travel * a, rect.left() + 3 + knob + travel * b
        low = knob * 0.22 * clamp01((x2 - x1) / knob - 1.0) / 2       # розтягнута в дорозі - нижча
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(mix(QColor(Colors.TEXT_DIM), QColor(Colors.TEXT), level))
        height = knob - 2 * low
        painter.drawRoundedRect(QRectF(x1, rect.top() + 3 + low, x2 - x1, height), height / 2, height / 2)


class SlidingNav(QFrame):
    """Меню, у якому червона позначка вибраного пункту переїжджає між кнопками, розтягуючись і стискаючись."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._current: Optional[QAbstractButton] = None
        self._span = SqueezeSpan()
        self._t = 1.0
        self._anim = tween(self, SPAN_MS, self._set_t)

    def follow(self, button: QAbstractButton) -> None:
        """Позначка переїде до кнопки, коли її буде вибрано."""
        button.toggled.connect(lambda on, b=button: self._go(b) if on else None)

    def _edges(self) -> tuple:
        if self._current is None:
            return 0.0, 0.0
        if self._t >= 1.0:                          # у спокої - завжди точно під кнопкою, хоч би як змінився розмір
            box = self._current.geometry()
            return float(box.top()), float(box.top() + box.height())
        return self._span.at(self._t * SPAN_MS / 1000)

    def _go(self, button: QAbstractButton) -> None:
        if button is self._current:
            return
        if self._t >= 1.0:
            self._span.snap(*self._edges())
        first, elapsed = self._current is None, self._t * SPAN_MS / 1000
        self._current = button
        self._anim.stop()
        self._t = 1.0
        if self.isVisible() and not first:
            box = button.geometry()
            self._span.go(float(box.top()), float(box.top() + box.height()), elapsed)
            self._t = 0.0
            self._anim.start()
        self.update()

    def _set_t(self, value: float) -> None:
        self._t = value
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._current is None:
            return
        box, (top, bottom) = self._current.geometry(), self._edges()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        fill = QColor(ACCENT)
        fill.setAlpha(64)
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(box.left(), top, box.width(), bottom - top), 6, 6)
        painter.setBrush(QColor(ACCENT))
        edge = box.right() - 2 if self.layoutDirection() == Qt.LayoutDirection.RightToLeft else box.left()
        painter.drawRoundedRect(QRectF(edge, top + 5, 3, max(0.0, bottom - top - 10)), 1.5, 1.5)
