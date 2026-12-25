"""Зміна адреси роутера (0.7.0): усе, що стосується старої адреси, відкидається, а вікно не чекає на старий роутер."""
import sys
import threading
import time

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Signal
from PySide6.QtWidgets import QApplication

from netops.collectors.base import BaseCollector
from netops.collectors.ping import PingCollector
from netops.core.client_traffic import ClientTrafficTracker
from netops.gui.main_window import MainWindow

MAC = "AA:00:00:00:00:A1"


@pytest.fixture
def win():
    _app = QApplication.instance() or QApplication(sys.argv)
    window = MainWindow()
    yield window
    window._quitting = window._session_ending = True
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class SlowCollector(BaseCollector):
    """Роутер не відповідає: запит триває, поки його не відпустять."""

    data_ready = Signal(object)

    def __init__(self) -> None:
        super().__init__(interval_s=60)
        self.busy, self.release = threading.Event(), threading.Event()

    def collect(self) -> None:
        self.busy.set()
        self.release.wait(20)
        self.data_ready.emit("late")


def _pump(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    return condition()


def test_busy_collector_is_retired_without_waiting(win):
    collector, received = SlowCollector(), []
    collector.data_ready.connect(received.append)
    collector.start_collecting()
    assert collector.busy.wait(5)
    started = time.monotonic()
    win._retire(collector)
    assert time.monotonic() - started < 1.0                 # раніше вікно завмирало до 5 с
    assert win._retired == [collector] and collector.isRunning()
    collector.release.set()
    assert _pump(lambda: win._retired == [])
    assert not collector.isRunning() and received == []     # запізніла відповідь нікуди не потрапила


def test_stopped_collector_is_not_kept(win):
    win._retire(SlowCollector())
    assert win._retired == []


def test_ping_of_the_old_address_is_dropped(monkeypatch):
    collector, metrics = PingCollector(targets={"gateway": "192.168.0.1"}), []
    collector.data_ready.connect(metrics.append)

    def ping(ip):
        collector.set_targets({"gateway": "10.0.0.1"})      # адресу змінено, поки триває вимір
        return 1.0, 0.0, [1.0]

    monkeypatch.setattr(collector, "_ping", ping)
    collector.collect()
    assert metrics == []
    collector.collect()
    assert [m.id for m in metrics] == ["ping:gateway"]


def test_counters_of_another_router_are_not_a_difference():
    tracker = ClientTrafficTracker()
    tracker.update([{"mac": MAC, "rx_bytes": 1_000, "tx_bytes": 0}], now=100.0)
    tracker.reset()
    assert not tracker.available
    assert tracker.update([{"mac": MAC, "rx_bytes": 50_000_000, "tx_bytes": 0}], now=160.0) == {}
    assert tracker.rate(MAC, now=160.0) is None
