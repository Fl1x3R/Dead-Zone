"""Скидання налаштувань (✕): початкові значення, меню мови знову при запуску; збереження лише змін."""
import json
import sys

import pytest
from PySide6.QtWidgets import QApplication

import netops.config.settings as settings_module
from netops.config.settings import Settings
from netops.gui.settings_tab import SettingsTab
from netops.gui.animations import LiquidToggle
from netops.gui.setup_screen import PRIMARY_LANGUAGES, SetupScreen
from netops.i18n import current_language


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    """Справжній клас Settings на тимчасових файлах (config користувача не чіпається)."""
    monkeypatch.setattr(settings_module, "_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(settings_module, "_SECRETS_FILE", tmp_path / "secrets.json")
    monkeypatch.setattr(Settings, "_instance", None)
    return Settings.instance(), tmp_path


def _stored(path):
    return json.loads((path / "settings.json").read_text(encoding="utf-8"))


def test_setup_choice_survives_restart(qapp, isolated, monkeypatch):
    _settings, path = isolated
    screen = SetupScreen()
    screen._btn_auto.setChecked(False)
    screen._slider.setValue(40)
    screen.confirm()

    monkeypatch.setattr(Settings, "_instance", None)      # «наступний запуск»
    again = Settings.instance()
    assert again.get("setup_completed") is True
    assert again.get("packet_display_percent") == 40 and again.get("packet_auto_fps") is False


def test_reset_restores_defaults_and_brings_language_menu_back(qapp, isolated, monkeypatch):
    settings, path = isolated
    for key, value in {"setup_completed": True, "language": "en", "warn_pct": 40.0,
                       "packet_display_percent": 20, "router_ip": "10.0.0.1"}.items():
        settings.set(key, value)
    settings.set_secret("snmp_community", "private")
    settings.set_secret("router_password", "keep-me")

    tab = SettingsTab("192.168.0.1")
    saved, languages = [], []
    tab.saved.connect(lambda: saved.append(1))
    tab.language_changed.connect(languages.append)
    monkeypatch.setattr(tab, "_confirm_reset", lambda: True)
    tab.show()
    tab._on_reset_clicked()
    tab.hide()                       # вихід зі сторінки не повинен переписати щойно скинуті значення

    data = _stored(path)
    assert data["setup_completed"] is False
    assert data["language"] == "uk" and data["warn_pct"] == 70.0 and data["router_ip"] == ""
    assert "packet_display_percent" not in data and "packet_auto_fps" not in data
    assert settings.get_secret("snmp_community") == "public"
    assert settings.get_secret("router_password") == "keep-me"
    assert saved == [1] and languages == ["uk"] and current_language() == "uk"
    assert tab._spn_warn.value() == 70 and tab._sld_divisor.value() == 100


def test_reset_can_be_cancelled(qapp, isolated, monkeypatch):
    settings, _path = isolated
    settings.set("warn_pct", 40.0)
    tab = SettingsTab()
    monkeypatch.setattr(tab, "_confirm_reset", lambda: False)
    tab._on_reset_clicked()
    assert settings.get("warn_pct") == 40.0


def test_droplets_spread_during_transition_and_vanish_at_ends(qapp):
    morph = LiquidToggle(PRIMARY_LANGUAGES, "uk")
    morph.resize(560, morph.minimumHeight())
    assert morph.droplets() == []
    morph.select("en", animate=False)
    assert morph.droplets() == []
    morph._t = 0.5
    drops = morph.droplets()
    assert len(drops) >= 10
    center = morph.height() / 2
    assert any(y < center - morph._HEIGHT / 2 for _x, y, _r, _a in drops)     # розтікаються вгору
    assert any(y > center + morph._HEIGHT / 2 for _x, y, _r, _a in drops)     # і вниз
    assert all(0 <= x <= morph.width() and 0 <= y <= morph.height() for x, y, _r, _a in drops)
