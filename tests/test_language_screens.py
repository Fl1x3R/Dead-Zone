"""Етапи 4-5: привітання після вибору мови та перемикач мов у налаштуваннях (LiquidToggle)."""
import sys

import pytest
from PySide6.QtWidgets import QApplication

from netops.gui.animations import LiquidToggle
from netops.gui.setup_screen import PRIMARY_LANGUAGES, SetupScreen
from netops.gui.settings_tab import SettingsTab
from netops.i18n import _, set_language


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.mark.parametrize("lang, greeting", [("uk", "Ласкаво просимо"), ("en", "Welcome")])
def test_confirm_morphs_title_into_greeting_in_chosen_language(qapp, lang, greeting):
    set_language(lang)
    screen = SetupScreen()
    screen.resize(1000, 700)
    screen.show()
    screen.confirm()
    assert _("Welcome") == greeting
    assert screen._title.text() == greeting
    assert screen._subtitle.text() == ""
    assert screen.isVisible()            # екран ще не зник: спершу привітання
    set_language("uk")


def test_confirm_squeezes_screen_out_only_after_greeting(qapp, monkeypatch):
    set_language("en")
    screen = SetupScreen()
    screen.show()
    started = []
    monkeypatch.setattr("netops.gui.setup_screen.squeeze_out", lambda *a, **k: started.append(a[1]) or None)
    screen.confirm()
    assert started == []                 # одразу після підтвердження ще не зникає
    screen._start_fade()
    assert started == [450]
    set_language("uk")


def test_settings_language_toggle_switches_language(qapp):
    set_language("uk")
    tab = SettingsTab()
    assert isinstance(tab._lang_toggle, LiquidToggle)
    assert tab._lang_toggle.code() == "uk"
    tab._select_lang("en")
    assert tab._lang_toggle.code() == "en"
    set_language("uk")


def test_settings_toggle_options_match_setup_screen(qapp):
    tab = SettingsTab()
    assert tab._lang_toggle._options == PRIMARY_LANGUAGES
    set_language("uk")
