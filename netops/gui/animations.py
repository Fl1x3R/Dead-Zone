"""Reusable morphing wipes for navigation and window transitions."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QVariantAnimation, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from netops.gui.theme import Colors


class MorphOverlay(QWidget):
    """Animate a growing rounded shape over a widget, then reveal its new state."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._progress = 0.0
        self._origin = QPointF()
        self._on_finished = None
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(460)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._animation.valueChanged.connect(self._on_value_changed)
        self._animation.finished.connect(self._finish)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

    def start(self, origin: QPointF | None = None, on_finished=None) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.setGeometry(parent.rect())
        self._origin = origin if origin is not None else QPointF(self.width() / 2, self.height() / 2)
        self._on_finished = on_finished
        self._progress = 0.0
        self.show()
        self.raise_()
        self._animation.stop()
        self._animation.start()

    def _finish(self) -> None:
        self.hide()
        callback = self._on_finished
        self._on_finished = None
        if callback is not None:
            callback()

    def _on_value_changed(self, value) -> None:
        self._progress = float(value)
        self.update()

    def paintEvent(self, event) -> None:
        if self._progress <= 0:
            return
        p = self._progress
        max_width = self.width() * 1.65
        max_height = self.height() * 1.65
        width = 14 + (max_width - 14) * p
        height = 14 + (max_height - 14) * p
        bounds = QRectF(
            self._origin.x() - width / 2,
            self._origin.y() - height / 2,
            width,
            height,
        )
        radius = 7 + (min(self.width(), self.height()) * 0.36 - 7) * (1 - p)
        alpha = 220 if p <= 0.72 else int(220 * (1 - p) / 0.28)
        path = QPainterPath()
        path.addRoundedRect(bounds, radius, radius)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor(Colors.ACCENT)
        accent.setAlpha(max(0, alpha))
        painter.setPen(QPen(accent, 2))
        painter.setBrush(QColor(Colors.SURFACE_RAISED))
        painter.drawPath(path)

    def mousePressEvent(self, event) -> None:
        event.accept()
