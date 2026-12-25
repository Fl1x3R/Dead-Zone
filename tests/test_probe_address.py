"""«Зондувати зараз» перевіряє вписану адресу, не змінюючи роботу з поточним шлюзом. Без мережі."""
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

import netops.gui.main_window as main_window_module
from netops.gui.main_window import MainWindow

GATEWAY = "192.168.0.1"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def win(qapp, monkeypatch):
    window = MainWindow()
    window._gateway_ip = GATEWAY
    window._connection.hotspot = ""
    window.probed, window.drivers, window.collectors = [], [], []
    monkeypatch.setattr(main_window_module._ProbeThread, "start", lambda self: window.probed.append(self._gw))
    monkeypatch.setattr(window, "_start_driver_detection", lambda: window.drivers.append(True))
    monkeypatch.setattr(window, "_start_router_collector", window.collectors.append)
    monkeypatch.setattr(main_window_module, "detect_hotspot", lambda gw: "")
    yield window
    window._quitting = True
    window.close()


def answer(win, method="upnp"):
    win._probe_thread.probe_finished.emit(SimpleNamespace(
        method=method, gateway_ip=win._probe_thread._gw, make_collector=lambda interval_s: "collector"))


def ask(win, address):
    """Те саме, що натискання «Зондувати зараз»: сторінка показує «Зондування…» і просить головне вікно."""
    win._tab_settings._probe_busy = True
    win._on_probe_router(address)


def test_other_address_only_shows_the_result(win):
    win._settings.set("router_method", "snmp")
    ask(win, " 10.0.0.1 ")
    assert win.probed == ["10.0.0.1"]
    answer(win)
    tab = win._tab_settings
    assert not tab._probe_busy and tab._probe_method == "upnp"
    assert win._gateway_ip == GATEWAY and win._settings.get("router_method") == "snmp"
    assert win.drivers == [] and win.collectors == []


@pytest.mark.parametrize("address", ["", GATEWAY])
def test_current_gateway_works_as_before(win, address):
    ask(win, address)
    answer(win)
    assert win.probed == [GATEWAY] and win.drivers == [True] and win.collectors == ["collector"]
    assert win._settings.get("router_method") == "upnp" and not win._tab_settings._probe_busy


def test_sidebar_button_probes_the_gateway(win):
    win._btn_probe.click()                           # clicked передає bool, а не адресу
    assert win.probed == [GATEWAY]


def test_second_probe_waits_for_the_first(win):
    ask(win, "")
    ask(win, "10.0.0.1")
    assert win.probed == [GATEWAY]
    answer(win, "snmp")                              # відповідь шлюзу застосовано, але сторінка ще чекає свою
    assert win.collectors == ["collector"] and win._tab_settings._probe_busy
    assert win.probed == [GATEWAY, "10.0.0.1"]
    answer(win, "http_api")
    assert not win._tab_settings._probe_busy and win._tab_settings._probe_method == "http_api"
    assert win._settings.get("router_method") == "snmp" and win.collectors == ["collector"]


def test_failed_probe_clears_the_busy_state(win):
    ask(win, "10.0.0.1")
    win._probe_thread.probe_finished.emit(None)
    assert not win._tab_settings._probe_busy and win._tab_settings._probe_method == "none"


def test_no_gateway_clears_the_busy_state(win, monkeypatch):
    win._gateway_ip = ""
    monkeypatch.setattr(win, "_detect_physical_gateway", lambda: "")
    ask(win, "")
    assert win.probed == [] and not win._tab_settings._probe_busy
