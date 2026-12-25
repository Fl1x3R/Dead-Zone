"""
gui/wheel_guard.py
==================
Коліщатко мишки гортає сторінку, а не змінює значення полів, списків і повзунків під курсором.
blocks_wheel() - правило для всієї програми разом з діалогами (фільтр подій головного вікна);
WheelGuard - те саме для окремої сторінки, коли вона живе без головного вікна.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractSlider, QAbstractSpinBox, QComboBox, QScrollBar, QWidget


_FIELDS = (QAbstractSpinBox, QComboBox, QAbstractSlider)


def blocks_wheel(watched, event) -> bool:
    """Подія - коліщатко над полем: позначити неприйнятою, щоб її отримала сторінка під полем."""
    if event.type() != QEvent.Type.Wheel or not isinstance(watched, _FIELDS) or isinstance(watched, QScrollBar):
        return False
    event.ignore()
    return True


class WheelGuard(QObject):
    """Коліщатко над полем не змінює значення, а йде далі до сторінки й гортає її."""

    def protect(self, root: QWidget) -> None:
        for cls in _FIELDS:
            for widget in root.findChildren(cls):
                if isinstance(widget, QScrollBar):
                    continue                                    # смуги прокрутки гортаються як завжди
                widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)   # без фокусу від коліщатка
                widget.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()             # не прийнято - Qt передає подію батьківському віджету
            return True
        return False
