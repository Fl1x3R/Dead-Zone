"""Екран завантаження: «Ласкаво просимо» вміщується в картку будь-якою мовою й не показується,
якщо далі йде екран вибору мови."""
import sys

import pytest
from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtWidgets import QApplication

from netops.gui.loading_screen import LoadingScreen, fitted_font
from netops.gui.theme import Fonts
from netops.i18n import _, set_language


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.mark.parametrize("lang", ["uk", "en"])
@pytest.mark.parametrize("width", [1400, 700, 420])
def test_welcome_title_fits_card(qapp, lang, width):
    set_language(lang)
    title = _("WELCOME")
    card_width = min(760, width - 48)            # ширина картки в кінці анімації (paintEvent)
    font = fitted_font(Fonts.DISPLAY, QFont.Weight.ExtraBold, title, 64, card_width - 64, 88)
    assert QFontMetricsF(font).horizontalAdvance(title) <= card_width - 64


def test_fitted_font_keeps_size_when_text_fits(qapp):
    assert fitted_font(Fonts.BODY, QFont.Weight.DemiBold, "OK", 12, 500, 40).pointSize() == 12
    long_text = "ДУЖЕ ДОВГИЙ ПЕРЕКЛАД ПРИВІТАННЯ " * 4
    assert fitted_font(Fonts.DISPLAY, QFont.Weight.ExtraBold, long_text, 64, 300, 88).pointSize() < 64


def test_welcome_paints_without_overflow(qapp):
    screen = LoadingScreen()
    screen.resize(600, 500)
    screen._mode, screen._transition_progress = "welcome", 1.0
    screen.grab()                                 # малювання на кінцевому кадрі не падає
    screen.finish()


def test_skip_welcome_goes_straight_to_reveal(qapp):
    screen = LoadingScreen()
    screen.show_welcome(lambda: None, skip_welcome=True)
    assert screen._mode == "reveal"
    screen.finish()


def test_welcome_shown_without_setup_screen(qapp):
    screen = LoadingScreen()
    screen.show_welcome(lambda: None)
    assert screen._mode == "welcome"
    screen.finish()
