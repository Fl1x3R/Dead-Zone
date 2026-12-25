"""
gui/titlebar.py
===============
Заголовок вікна, який малює Windows, - кольору програми, а не чорний системний. Працює у Windows 11;
Windows 10 цього не вміє, і заголовок там лишається системним.
"""
from __future__ import annotations

import ctypes

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import QWidget

from netops.gui.theme import Colors

_CAPTION_COLOR, _TEXT_COLOR = 35, 36        # DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR


def _colorref(color: str) -> int:
    c = QColor(color)
    return c.red() | c.green() << 8 | c.blue() << 16


def paint(widget) -> None:
    """Пофарбувати заголовок widget, якщо це вікно або діалог з рамкою Windows."""
    if not isinstance(widget, QWidget) or not widget.isWindow():
        return
    if (widget.windowType() not in (Qt.WindowType.Window, Qt.WindowType.Dialog)
            or widget.windowFlags() & Qt.WindowType.FramelessWindowHint
            or QGuiApplication.platformName() != "windows"):
        return
    for attribute, color in ((_CAPTION_COLOR, Colors.APP_BG), (_TEXT_COLOR, Colors.TEXT_PRIMARY)):
        value = ctypes.c_uint(_colorref(color))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(widget.winId())), attribute, ctypes.byref(value), ctypes.sizeof(value))
