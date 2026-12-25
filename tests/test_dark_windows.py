"""Діалоги й меню - у кольорах програми: прозорий фон сторінки не робить їх чорними. Заголовок вікна."""
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from netops.analysis.graph import NetworkGraph
from netops.gui import titlebar
from netops.gui.recommendations import RecommendationsTab
from netops.gui.settings_tab import SettingsTab
from netops.gui.theme import Colors


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def _corner(widget):
    image = widget.grab().toImage()
    return image.pixelColor(6, image.height() - 6).name()


def test_settings_question_has_the_program_background(qapp):
    page = SettingsTab()
    page.show()
    box = QMessageBox(QMessageBox.Icon.NoIcon, "Dead Zone", "?", parent=page)
    box.show()
    qapp.processEvents()
    assert _corner(box) == Colors.APP_BG
    box.close()
    page.close()


def test_test_menu_has_the_program_background(qapp):
    page = RecommendationsTab(NetworkGraph())
    page.show()
    menu = page._what_if_menu
    menu.popup(page.mapToGlobal(page.rect().center()))
    qapp.processEvents()
    assert _corner(menu) == Colors.APP_BG
    menu.close()
    page.close()


def test_title_bar_is_painted_only_on_framed_windows(qapp, monkeypatch):
    calls = []

    class Dwm:
        @staticmethod
        def DwmSetWindowAttribute(_hwnd, attribute, value, _size):
            calls.append((attribute, value._obj.value))

    monkeypatch.setattr(titlebar.QGuiApplication, "platformName", lambda: "windows")
    monkeypatch.setattr(titlebar.ctypes.windll, "dwmapi", Dwm, raising=False)
    window, child = QWidget(), QWidget()
    child.setParent(window)
    frameless = QWidget(None, Qt.WindowType.FramelessWindowHint)
    for widget in (child, frameless, QColor()):
        titlebar.paint(widget)
    assert calls == []
    titlebar.paint(window)
    assert calls == [(35, 0x272625), (36, 0xC9C9CA)]
