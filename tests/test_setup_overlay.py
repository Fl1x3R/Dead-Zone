"""Екран вибору мови всередині головного вікна: не окремий діалог, «auto» замість числа."""
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from netops.config.settings import Settings
from netops.gui.setup_screen import SetupScreen


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


@pytest.fixture
def no_save(monkeypatch):
    monkeypatch.setattr(Settings.instance(), "save", lambda: None)
    monkeypatch.setattr(Settings.instance(), "_data", dict(Settings.instance()._data))


def test_percent_label_shows_auto_word(qapp, no_save):
    screen = SetupScreen()
    screen._btn_auto.setChecked(False)
    screen._slider.setValue(35)
    assert screen._lbl_percent.text() == "35%"
    screen._btn_auto.setChecked(True)
    assert screen._lbl_percent.text() == "auto"
    screen._btn_auto.setChecked(False)
    assert screen._lbl_percent.text() == "35%"


def test_screen_is_part_of_main_window_so_window_can_be_moved(qapp, no_save):
    from netops.gui.main_window import MainWindow

    win = MainWindow()
    try:
        screen = win.show_setup_screen()
        win.show()
        assert not screen.isWindow()                                   # не окреме вікно
        assert win.windowModality() == Qt.WindowModality.NonModal
        assert QApplication.activeModalWidget() is None                # вікно програми не заблоковане
        win.resize(1300, 800)
        qapp.processEvents()
        assert screen.geometry() == win.rect()                         # повністю закриває вміст
        assert not win.centralWidget().isEnabled()
        screen.confirm()
        assert win.centralWidget().isEnabled()
    finally:
        win.close()
