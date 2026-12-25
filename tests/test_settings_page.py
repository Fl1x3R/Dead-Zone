"""Нова сторінка налаштувань (0.7.0): меню розділів, рядки з поясненнями, перемикачі, одиниці виміру."""
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel

import netops
from netops.gui.cards import ToggleSwitch
from netops.gui.settings_tab import _SECTIONS, SettingsTab, _Row
from netops.i18n import LANGUAGES, set_language


@pytest.fixture
def tab():
    app = QApplication.instance() or QApplication(sys.argv)
    # Справжній шрифт програми: без нього кожна літера - квадрат 11 px, і ширина тексту нічого не означає; як і в програмі - до вікна
    assert QFontDatabase.addApplicationFont(str(Path(netops.__file__).parent / "assets" / "fonts" / "Montserrat.ttf")) >= 0
    page = SettingsTab("192.168.0.1")
    page.resize(1200, 700)
    page.show()
    app.processEvents()
    yield page
    page.discard_changes()
    page.close()
    set_language("uk")


def _wait(ready, seconds=3.0):
    """Чекати кінця руху; якщо не дочекались - впаде перевірка, що йде далі."""
    end = time.time() + seconds
    while not ready() and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def _top(tab, key):
    head = tab._section_heads[key]
    return head.mapTo(tab._scroll.viewport(), QPoint(0, 0)).y()


def test_menu_scrolls_to_every_section(tab):
    bar = tab._scroll.verticalScrollBar()
    for key, _title, _icon in _SECTIONS:
        tab._nav_buttons[key].click()
        _wait(lambda: not tab._gliding)
        assert tab._nav_buttons[key].isChecked()
        assert 0 <= _top(tab, key) < tab._scroll.viewport().height()       # заголовок розділу на екрані
        assert _top(tab, key) <= 40 or bar.value() == bar.maximum()


def test_menu_follows_scrolling(tab):
    bar = tab._scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert tab._nav_buttons["data"].isChecked()
    bar.setValue(0)
    assert tab._nav_buttons["general"].isChecked()


def test_menu_hides_on_a_narrow_page(tab):
    assert tab._nav.isVisible()
    tab.resize(700, 700)
    assert not tab._nav.isVisible()


def test_every_checkbox_is_a_visible_switch_with_a_name(tab):
    boxes = tab._content.findChildren(QCheckBox)
    assert len(boxes) >= 12
    for box in boxes:
        assert isinstance(box, ToggleSwitch) and box.text()
        off = box.grab().toImage()
        assert len({off.pixel(x, 10) for x in range(off.width())}) > 2      # вимкнений теж намальований


def test_click_on_the_row_toggles_the_switch(tab):
    row = tab._chk_dns.parentWidget()
    assert isinstance(row, _Row)
    before = tab._chk_dns.isChecked()
    QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=QPoint(20, 10))
    assert tab._chk_dns.isChecked() is not before and tab.has_unsaved_changes()
    QTest.mouseClick(tab._chk_dns, Qt.MouseButton.LeftButton)              # сам перемикач - один раз, не двічі
    assert tab._chk_dns.isChecked() is before
    autostart_row = tab._chk_autostart.parentWidget()
    assert not tab._chk_autostart.isEnabled()
    QTest.mouseClick(autostart_row, Qt.MouseButton.LeftButton, pos=QPoint(20, 10))
    assert not tab._chk_autostart.isChecked()


@pytest.mark.parametrize("lang", LANGUAGES)
def test_texts_fit_in_every_language(tab, lang):
    """На найменшому вікні програми жоден рядок не ширший за сторінку, а текст не обрізаний по висоті."""
    set_language(lang)
    tab.retranslate_ui()
    tab.resize(1200, 700)
    for _ in range(3):
        QApplication.processEvents()
    assert tab._scroll.widget().width() <= tab._scroll.viewport().width()
    for label in tab._content.findChildren(QLabel):
        if label.isVisible() and label.text() and label.wordWrap():
            assert label.height() >= label.heightForWidth(label.width()), (lang, label.text())
        elif label.isVisible() and label.text():
            assert label.width() >= label.sizeHint().width(), (lang, label.text())
    for button in tab._content.findChildren(type(tab._btn_probe)):
        assert button.width() >= button.sizeHint().width(), (lang, button.text())


def test_units_and_names_follow_the_language(tab):
    assert tab._spn_rtt_warn.suffix() == " мс" and tab._spn_ping.suffix() == " с"
    set_language("en")
    tab.retranslate_ui()
    assert tab._spn_rtt_warn.suffix() == " ms" and tab._spn_ping.suffix() == " s"
    assert tab._spn_ping.accessibleName() == "Ping"
