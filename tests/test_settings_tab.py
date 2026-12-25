"""Сторінка налаштувань: збереження лише кнопкою, попередження про незбережене, пульсація, коліщатко, кнопка ⚙."""
import sys

import pytest
from PySide6.QtCore import QPoint, QPointF, QTime, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QComboBox, QMessageBox, QScrollArea, QSlider,
)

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


def test_hiding_the_page_saves_nothing_and_keeps_the_edits(qapp, fake):
    """Зберігає лише кнопка: сховане (згорнуте) вікно нічого не пише, а правки чекають на екрані."""
    tab = SettingsTab()
    emitted = []
    tab.saved.connect(lambda: emitted.append(1))
    tab.show()
    tab._spn_wan.setValue(100)
    tab.hide()
    assert fake.data["wan_capacity_mbps"] == 0 and emitted == [] and fake.saves == 0
    tab.show()
    assert tab._spn_wan.value() == 100 and tab._btn_save.is_pulsing()
    tab.hide()


def test_probe_and_language_do_not_write_settings(qapp, fake):
    tab = SettingsTab()
    tab._txt_gw.setText("10.0.0.1")
    tab._on_probe_click()
    tab._select_lang("en")
    assert fake.saves == 0 and fake.data["router_ip"] == "192.168.0.1" and "language" not in fake.data
    assert tab.has_unsaved_changes()
    tab._on_save_clicked()
    assert fake.data["language"] == "en" and fake.data["router_ip"] == "10.0.0.1" and fake.saves == 1


def test_probe_uses_the_typed_address(qapp, fake):
    tab = SettingsTab()
    asked = []
    tab.probe_requested.connect(asked.append)
    tab._txt_gw.setText(" 10.0.0.1 ")
    tab._btn_probe.click()
    assert asked == ["10.0.0.1"] and tab._probe_busy
    tab.set_probe_result("upnp")
    for bad in ("10.0.0", "router", "10.0.0.300"):
        tab._txt_gw.setText(bad)
        tab._btn_probe.click()
        assert len(asked) == 1 and not tab._probe_busy
        assert "IPv4" in tab._lbl_probe_status.text()
    tab._txt_gw.setText("")                                      # порожнє поле - адресу визначає програма
    tab._btn_probe.click()
    assert asked == ["10.0.0.1", ""]
    tab.set_probe_result("snmp")
    assert "snmp" in tab._lbl_probe_status.text() and fake.saves == 0


def test_detected_gateway_is_not_a_user_change(qapp, fake):
    tab = SettingsTab()
    tab.set_gateway_ip("192.168.50.1")
    assert tab._txt_gw.text() == "192.168.50.1" and not tab.has_unsaved_changes()
    tab._txt_gw.setText("10.0.0.7")
    tab.set_gateway_ip("192.168.50.1")
    assert tab._txt_gw.text() == "10.0.0.7" and tab.has_unsaved_changes()


def _click_in_warning(text):
    """Натиснути кнопку в справжньому вікні попередження, щойно воно відкриється; повертає його текст."""
    seen = []

    def click():
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox)
        seen.append(box.text())
        next(b for b in box.buttons() if b.text() == text).click()

    QTimer.singleShot(0, click)
    return seen


def test_warning_menu_save_discard_cancel(qapp, fake):
    tab = SettingsTab()
    assert tab.confirm_leave()                                   # без змін - без запитань
    tab._spn_wan.setValue(100)
    seen = _click_in_warning("Скасувати")
    assert not tab.confirm_leave() and tab._spn_wan.value() == 100 and fake.saves == 0
    assert "не зберегли" in seen[0]
    _click_in_warning("Не зберігати")
    assert tab.confirm_leave() and tab._spn_wan.value() == 0 and fake.saves == 0
    assert not tab._btn_save.is_pulsing()
    tab._spn_wan.setValue(200)
    _click_in_warning("Зберегти")
    assert tab.confirm_leave() and fake.data["wan_capacity_mbps"] == 200


def test_discard_returns_the_previous_language(qapp, fake):
    tab = SettingsTab()
    tab._select_lang("en")
    tab.discard_changes()
    assert current_language() == "uk" and tab._btn_save.text() == "Зберегти" and not tab.has_unsaved_changes()


def test_save_with_invalid_thresholds_does_not_leave(qapp, fake, monkeypatch):
    tab = SettingsTab()
    tab._spn_warn.setValue(95)
    tab._spn_crit.setValue(50)
    monkeypatch.setattr(tab, "_ask_unsaved", lambda: "save")
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    assert not tab.confirm_leave() and fake.data["warn_pct"] == 70.0


def test_save_button_pulses_only_while_there_are_changes(qapp, fake):
    tab = SettingsTab()
    tab.show()
    save = tab._btn_save
    assert not save.is_pulsing()
    edits = [
        lambda: tab._spn_ping.setValue(tab._spn_ping.value() + 1), tab._chk_dns.toggle, tab._chk_experimental.toggle,
        lambda: tab._txt_router_pass.setText("x"), lambda: tab._cmb_sound.setCurrentIndex(2),
        lambda: tab._sld_divisor.setValue(7), lambda: tab._tm_quiet_end.setTime(QTime(3, 21)), tab._btn_auto.toggle,
        lambda: tab._select_lang("en"),
    ]
    for edit in edits:
        edit()
        assert save.is_pulsing()
        tab.discard_changes()
        assert not save.is_pulsing()
    tab._spn_wan.setValue(5)
    levels = set()
    for _ in range(12):
        QTest.qWait(50)
        levels.add(round(save._level, 1))
    assert len(levels) >= 4                                      # яскравість справді змінюється
    tab._spn_wan.setValue(0)                                     # повернули старе значення вручну
    assert not save.is_pulsing()
    QTest.qWait(500)                                             # кнопка гасне плавно, а не миттєво
    assert save._level == 0.0
    tab._spn_wan.setValue(5)
    save.click()
    assert not save.is_pulsing() and tab._lbl_saved.text() == "Налаштування збережено"
    tab.hide()


@pytest.fixture
def only_page_guard(monkeypatch):
    """Вікно з іншого тесту, якщо воно ще живе, захищає поля всього застосунку; тут перевіряється захист самої сторінки."""
    import netops.gui.main_window as main_window_module
    monkeypatch.setattr(main_window_module, "blocks_wheel", lambda *_args: False)


def test_wheel_scrolls_the_page_and_never_changes_values(qapp, fake, only_page_guard):
    """Події йдуть через вікно (QTest.wheelEvent), як від справжньої мишки: лише так Qt передає їх батькам."""
    tab = SettingsTab()
    tab.resize(800, 400)
    tab.show()
    area = tab.findChild(QScrollArea)
    bar = area.verticalScrollBar()

    def wheel(field, delta):
        area.ensureWidgetVisible(field)
        qapp.processEvents()
        before = bar.value()
        QTest.wheelEvent(tab.windowHandle(), QPointF(field.mapTo(tab, field.rect().center())), QPoint(0, delta))
        qapp.processEvents()
        return bar.value() - before

    fields = [w for cls in (QAbstractSpinBox, QComboBox, QSlider) for w in tab._content.findChildren(cls)]
    assert len(fields) >= 25
    values = tab._collect()
    for field in fields:
        for focused in (False, True):
            if focused:
                field.setFocus()
            moved = [wheel(field, delta) for delta in (120, -120)]
            assert tab._collect() == values, field
            assert any(moved), field                             # гортається сторінка
    assert not tab.has_unsaved_changes()

    tab._spn_ping.removeEventFilter(tab._wheel_guard)            # контроль: без захисту тест бачить зміну
    wheel(tab._spn_ping, 120)
    assert tab._collect() != values
    tab.hide()


@pytest.fixture
def window(qapp):
    from netops.gui.main_window import MainWindow

    win = MainWindow()
    win._tray = None
    yield win
    win._session_ending = True                                   # прибирання - без запитань
    win.close()


def test_window_cross_asks_about_unsaved_settings(window, monkeypatch):
    answers = []
    monkeypatch.setattr(window._tab_settings, "_ask_unsaved", lambda: answers.append(1) or "cancel")
    window.show()
    window._open_settings()
    window._tab_settings._spn_wan.setValue(321)
    assert window.close() is False and window.isVisible() and answers == [1]
    window.quit_app()                                            # «Вихід» з трея питає так само
    assert window.isVisible() and answers == [1, 1] and window._quitting is False
    monkeypatch.setattr(window._tab_settings, "_ask_unsaved", lambda: "discard")
    assert window.close() is True and Settings.instance().get("wan_capacity_mbps") == 0


def test_window_cross_without_changes_does_not_ask(window, monkeypatch):
    monkeypatch.setattr(window._tab_settings, "_ask_unsaved", lambda: pytest.fail("зайве запитання"))
    window.show()
    window._open_settings()
    assert window.close() is True


def test_session_end_closes_without_asking_or_saving(window, monkeypatch):
    monkeypatch.setattr(window._tab_settings, "_ask_unsaved", lambda: pytest.fail("запитання під час виходу з Windows"))
    window.show()
    window._open_settings()
    window._tab_settings._spn_wan.setValue(321)
    window._on_session_end()
    assert window.close() is True and Settings.instance().get("wan_capacity_mbps") == 0


def test_leaving_the_page_asks_and_language_is_not_written(window, monkeypatch):
    tab = window._tab_settings
    window.show()
    window._open_settings()
    tab._select_lang("en")
    assert Settings.instance().get("language", "uk") == "uk"     # головне вікно теж не записує
    monkeypatch.setattr(tab, "_ask_unsaved", lambda: "cancel")
    window._on_side_menu_item_clicked(1)
    window._btn_settings_topbar.click()
    assert window._tabs.currentWidget() is tab and current_language() == "en"
    monkeypatch.setattr(tab, "_ask_unsaved", lambda: "discard")
    window._on_side_menu_item_clicked(1)
    assert window._tabs.currentIndex() == 1 and current_language() == "uk"
    assert window._tab_settings._btn_save.text() == "Зберегти"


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
