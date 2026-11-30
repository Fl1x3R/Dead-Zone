"""Сторінка налаштувань: збереження, перевірка порогів, автозбереження при виході, кнопка ⚙ у головному вікні."""
import sys

import pytest
from PySide6.QtWidgets import QApplication

from netops.config.settings import Settings
from netops.gui.settings_tab import SettingsTab
from netops.i18n import current_language


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


class FakeSettings:
    """Підміна Settings: тест не чіпає config/settings.json користувача."""

    def __init__(self) -> None:
        self.data = {"router_ip": "192.168.0.1", "warn_pct": 70.0, "crit_pct": 90.0, "interval_traffic_s": 1.0,
                     "interval_ping_s": 1.0, "debounce_n": 3, "wan_capacity_mbps": 0,
                     "speedtest_enabled": True, "packet_capture_enabled": False, "router_method": "upnp"}
        self.secrets = {"snmp_community": "public"}
        self.saves = 0
        self.secrets_in_credential_manager = True

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def get_secret(self, key, default=""):
        return self.secrets.get(key, default)

    def set_secret(self, key, value):
        self.secrets[key] = value

    def save(self):
        self.saves += 1


@pytest.fixture
def fake(monkeypatch):
    settings = FakeSettings()
    monkeypatch.setattr(Settings, "instance", classmethod(lambda cls: settings))
    return settings


def test_page_shows_stored_values(qapp, fake):
    tab = SettingsTab()
    assert tab._txt_gw.text() == "192.168.0.1"
    assert tab._spn_warn.value() == 70 and tab._spn_crit.value() == 90
    assert tab._lbl_probe_status.text() == "Метод: upnp"


def test_save_button_persists_and_signals_once(qapp, fake):
    tab = SettingsTab()
    emitted = []
    tab.saved.connect(lambda: emitted.append(1))
    tab._spn_wan.setValue(250)
    tab._txt_snmp.setText("private")
    tab._on_save_clicked()
    assert fake.data["wan_capacity_mbps"] == 250
    assert fake.secrets["snmp_community"] == "private"
    assert emitted == [1] and fake.saves == 1
    tab._on_save_clicked()          # без змін: нічого не пишеться й сигнал не повторюється
    assert emitted == [1] and fake.saves == 1


def test_invalid_thresholds_are_rejected(qapp, fake):
    tab = SettingsTab()
    tab._spn_warn.setValue(80)
    tab._spn_crit.setValue(60)
    assert tab._commit(show_errors=False) is False
    assert fake.data["warn_pct"] == 70.0 and fake.saves == 0


def test_leaving_the_page_autosaves_valid_changes(qapp, fake):
    tab = SettingsTab()
    emitted = []
    tab.saved.connect(lambda: emitted.append(1))
    tab.show()
    tab._spn_wan.setValue(100)
    tab.hide()
    assert fake.data["wan_capacity_mbps"] == 100 and emitted == [1]


def test_leaving_the_page_discards_invalid_changes(qapp, fake):
    tab = SettingsTab()
    tab.show()
    tab._spn_warn.setValue(95)
    tab._spn_crit.setValue(50)
    tab.hide()
    assert fake.data["warn_pct"] == 70.0
    assert tab._spn_warn.value() == 70 and tab._spn_crit.value() == 90


def test_language_buttons_switch_interface_language(qapp, fake):
    tab = SettingsTab()
    changed = []
    tab.language_changed.connect(changed.append)
    tab._select_lang("en")
    assert changed == ["en"] and current_language() == "en"
    assert tab._btn_probe.text() == "Probe now"
    tab._select_lang("uk")
    assert tab._btn_probe.text() == "Зондувати зараз"


def test_gear_button_opens_settings_page_and_returns(qapp):
    from netops.gui.main_window import MainWindow

    win = MainWindow()
    try:
        win._tabs.setCurrentIndex(1)
        win._btn_settings_topbar.click()
        assert win._tabs.currentWidget() is win._tab_settings
        assert win._lbl_active_title.text() == "SETTINGS"
        assert win._btn_settings_topbar.isVisibleTo(win)          # кнопка ⚙ нікуди не зникла
        win._btn_settings_topbar.click()                          # повторне натискання - назад
        assert win._tabs.currentIndex() == 1
        assert win._tabs.count() == 6 and not win._tabs.tabBar().isVisible()
    finally:
        win.close()


def test_active_title_matches_every_page(qapp):
    """Заголовок у верхній смузі відповідає сторінці, зокрема після додавання вкладки «Пристрої»."""
    from netops.gui.main_window import MainWindow

    win = MainWindow()
    try:
        expected = {
            win._tab_dashboard: "DASHBOARD", win._tab_topology: "TOPOLOGY", win._tab_devices: "DEVICES",
            win._tab_events: "EVENTS", win._tab_recommendations: "RECOMMENDATIONS",
            win._tab_settings: "SETTINGS",
        }
        for widget, title in expected.items():
            win._tabs.setCurrentWidget(widget)
            assert win._lbl_active_title.text() == title
    finally:
        win.close()
