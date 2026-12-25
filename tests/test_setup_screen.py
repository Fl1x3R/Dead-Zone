"""Екран після завантаження: вибір мови (морф), список інших мов, показ пакетів."""
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from netops.config.settings import Settings
from netops.gui.animations import LiquidToggle
from netops.gui.setup_screen import OTHER_LANGUAGES, PRIMARY_LANGUAGES, SetupScreen
from netops.i18n import LANGUAGES, LOCALE_DIR, current_language, set_language


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


class FakeSettings:
    def __init__(self, **data) -> None:
        self.data = dict(data)
        self.saves = 0

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def save(self):
        self.saves += 1


@pytest.fixture
def fake(monkeypatch):
    settings = FakeSettings()
    monkeypatch.setattr(Settings, "instance", classmethod(lambda cls: settings))
    return settings


def test_sixteen_other_languages_without_russian():
    codes = [code for code, _name in OTHER_LANGUAGES]
    assert len(codes) == len(set(codes)) == 16
    assert "ru" not in codes and "uk" not in codes and "en" not in codes
    assert set(LANGUAGES) == set(codes) | {"uk", "en"}
    for code in codes:
        assert (LOCALE_DIR / code / "LC_MESSAGES" / "deadzone.mo").is_file(), code


def test_language_choice_switches_interface_and_signals(qapp, fake):
    screen = SetupScreen()
    chosen = []
    screen.language_chosen.connect(chosen.append)
    screen._morph._choose("en")
    assert chosen == ["en"] and current_language() == "en"
    assert screen._btn_continue.text() == "Continue"
    screen._morph._choose("uk")
    assert screen._btn_continue.text() == "Продовжити"


@pytest.mark.parametrize("code, button, direction", [
    ("es", "Continuar", Qt.LayoutDirection.LeftToRight),
    ("ar", "متابعة", Qt.LayoutDirection.RightToLeft),
    ("ur", "جاری رکھیں", Qt.LayoutDirection.RightToLeft),
])
def test_other_language_switches_interface_and_direction(qapp, fake, code, button, direction):
    screen = SetupScreen()
    chosen = []
    screen.language_chosen.connect(chosen.append)
    try:
        screen._cmb_other._on_activated(screen._cmb_other.findData(code))
        assert chosen == [code] and current_language() == code
        assert screen._btn_continue.text() == button
        assert screen._morph.code() == "" and screen._cmb_other.currentData() == code
        assert qapp.layoutDirection() == direction
        screen._morph._choose("en")             # назад до однієї з двох основних
        assert screen._morph.code() == "en" and screen._cmb_other.currentIndex() == 0
        assert qapp.layoutDirection() == Qt.LayoutDirection.LeftToRight
    finally:
        set_language("uk")
        qapp.setLayoutDirection(Qt.LayoutDirection.LeftToRight)


def test_auto_is_default_and_locks_slider_then_choice_is_saved(qapp, fake):
    screen = SetupScreen()
    assert screen._btn_auto.isChecked() and not screen._slider.isEnabled()
    screen._btn_auto.setChecked(False)
    screen._slider.setValue(35)
    confirmed = []
    screen.confirmed.connect(lambda: confirmed.append(1))
    screen.confirm()
    screen.confirm()
    assert fake.data == {"packet_display_percent": 35, "packet_auto_fps": False, "setup_completed": True}
    assert confirmed == [1] and fake.saves == 1


def test_blob_moves_from_one_language_to_the_other(qapp):
    morph = LiquidToggle(PRIMARY_LANGUAGES, "uk")
    morph.resize(560, 62)
    left, right = morph._slots()
    start = morph.blob_span()
    assert start == pytest.approx((left.left(), left.right()))
    morph.select("en", animate=False)
    morph._span.snap(0.0, 0.0)
    morph._span.go(1.0, 1.0)
    widths = [(lambda s: s[1] - s[0])(morph.blob_span(i / 100)) for i in range(101)]
    peak = widths.index(max(widths))
    assert widths[peak] > left.width() * 1.2              # у дорозі повзунок розтягнутий на обидві мови
    assert min(widths[peak:]) < left.width() * 0.97       # біля краю стискається
    morph._t = 1.0
    assert morph.blob_span() == pytest.approx((right.left(), right.right()))
