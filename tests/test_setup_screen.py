"""Екран після завантаження: вибір мови (морф), список запланованих мов, показ пакетів."""
import sys

import pytest
from PySide6.QtWidgets import QApplication

from netops.config.settings import Settings
from netops.gui.animations import LiquidToggle
from netops.gui.setup_screen import PLANNED_LANGUAGES, PRIMARY_LANGUAGES, SetupScreen
from netops.i18n import current_language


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


def test_sixteen_planned_languages_without_russian():
    codes = [code for code, _name in PLANNED_LANGUAGES]
    assert len(codes) == len(set(codes)) == 16
    assert "ru" not in codes and "uk" not in codes and "en" not in codes


def test_language_choice_switches_interface_and_signals(qapp, fake):
    screen = SetupScreen()
    chosen = []
    screen.language_chosen.connect(chosen.append)
    screen._morph._choose("en")
    assert chosen == ["en"] and current_language() == "en"
    assert screen._btn_continue.text() == "Continue"
    screen._morph._choose("uk")
    assert screen._btn_continue.text() == "Продовжити"


def test_planned_language_is_only_announced(qapp, fake):
    screen = SetupScreen()
    screen._on_other_language(3)
    assert current_language() == "uk"
    assert PLANNED_LANGUAGES[2][1] in screen._lbl_soon.text()
    assert screen._cmb_other.currentIndex() == 0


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
    morph._t = 0.5                       # посередині переходу крапля розтягнута на обидві мови
    x1, x2 = morph.blob_span()
    assert x2 - x1 > left.width() * 1.2
    morph._t = 1.0
    assert morph.blob_span() == pytest.approx((right.left(), right.right()))
