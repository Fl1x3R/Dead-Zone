"""Прорідження пакетів у відсотках і режим «Авто» (ціль 45 кадрів/с)."""
import sys

import pytest
from PySide6.QtWidgets import QApplication

from netops.analysis.graph import NetworkGraph
from netops.gui.topology import MAX_PERCENT, MIN_PERCENT, _TARGET_FPS, TopologyTab, initial_percent


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


@pytest.fixture
def tab(qapp):
    t = TopologyTab(NetworkGraph())
    t.set_packet_percent(100)
    yield t
    t.set_auto(False)


def _emit(tab, count):
    """Подати count подій у шину топології (через _on_packet) і повернути, скільки потрапило в чергу."""
    tab._pkt_queue.clear()
    for _ in range(count):
        tab._on_packet({"src": "SELF", "dst": "INTERNET", "proto": "tcp", "size": 64, "real": True})
    return len(tab._pkt_queue)


def test_percent_share_is_exact(tab):
    tab.set_packet_percent(30)
    assert _emit(tab, 100) == 30          # 30 % з 100 подій
    tab.set_packet_percent(100)
    assert _emit(tab, 50) == 50


def test_slider_and_label_show_percent(tab):
    tab.set_packet_percent(40)
    assert tab._sld_divisor.value() == 40
    assert tab._lbl_div_value.text() == "40%"


def test_slow_frames_lower_percent_smoothly(tab):
    tab.set_auto(True)
    tab._view.frames = _TARGET_FPS // 2       # половина цілі - різко зменшуємо, але не до мінімуму
    tab._auto_tick()
    assert MIN_PERCENT < tab._percent < 100
    assert tab._percent == 50


def test_fast_frames_raise_percent(tab):
    tab.set_auto(True)
    tab.set_packet_percent(40)
    tab._view.frames = _TARGET_FPS + 30
    tab._auto_tick()
    assert tab._percent > 40


def test_frames_inside_band_keep_percent(tab):
    tab.set_auto(True)
    tab.set_packet_percent(60)
    tab._view.frames = _TARGET_FPS + 2
    tab._auto_tick()
    assert tab._percent == 60


def test_percent_stays_within_limits(tab):
    tab.set_auto(True)
    for _ in range(200):
        tab._view.frames = 1
        tab._auto_tick()
    assert tab._percent == MIN_PERCENT
    for _ in range(200):
        tab._view.frames = 1000
        tab._auto_tick()
    assert tab._percent == MAX_PERCENT


def test_auto_locks_the_slider(tab):
    tab.set_auto(True)
    assert not tab._sld_divisor.isEnabled()
    tab.set_auto(False)
    assert tab._sld_divisor.isEnabled()


def test_auto_does_nothing_when_off(tab):
    tab.set_auto(False)
    tab.set_packet_percent(25)
    tab._view.frames = 0
    tab._auto_tick()
    assert tab._percent == 25


def test_old_one_over_n_setting_is_converted():
    class S(dict):
        def get(self, key, default=None):
            return self[key] if key in self else default
    assert initial_percent(S(packet_display_divisor=4)) == 25
    assert initial_percent(S(packet_display_divisor=3)) == 33
    assert initial_percent(S(packet_display_percent=70, packet_display_divisor=4)) == 70
    assert initial_percent(S()) == 100
