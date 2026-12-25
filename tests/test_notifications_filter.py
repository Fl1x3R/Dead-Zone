"""
Сповіщення й трей у головному вікні: режими типів подій, «лише незнайомі», вимкнені типи не пишуться
в журнал, пороги затримки, закриття в трей, пауза моніторингу.
"""
import sys

import pytest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from netops.core.models import Event, EventLevel, EventType, Metric, Node, NodeState, NodeType
from netops.core.notify_policy import DEFAULT_NOTIFICATIONS
from netops.gui.main_window import MainWindow

MAC = "AA:00:00:00:00:F1"


class FakeTray:
    def __init__(self) -> None:
        self.calls = []

    def showMessage(self, *args) -> None:
        self.calls.append(args)

    def hide(self) -> None:
        pass

    def setToolTip(self, text) -> None:
        pass


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def win(qapp):
    window = MainWindow()
    window._tray = FakeTray()
    yield window
    window._quitting = True
    window.close()


def _modes(win, **modes):
    cfg = {"modes": dict(DEFAULT_NOTIFICATIONS["modes"], **modes)}
    win._settings.set("notifications", cfg)


def _phone(win, mac=MAC):
    win._graph.update_node(Node(id=mac, node_type=NodeType.PHONE, mac=mac, ip="192.168.0.50",
                                hostname="phone", state=NodeState.ONLINE))


def test_device_popups_follow_mode_and_trust(win):
    _phone(win)
    calls = win._tray.calls
    discovered = Event(level=EventLevel.INFO, event_type=EventType.NODE_DISCOVERED, obj_id=MAC, description="x")

    # 1) Режим «Лише журнал» - не спливає
    _modes(win, device_new="log")
    win._notify_tray(discovered)
    assert calls == []

    # 2) Типово (з 0.7.0 - «Сповіщення») + «лише незнайомі», пристрій не свій - спливає
    win._settings.set("notifications", None)
    win._settings.set("notify_only_unknown_devices", True)
    win._notify_tray(discovered)
    assert len(calls) == 1 and calls[0][2] == QSystemTrayIcon.MessageIcon.Information

    # 3) Той самий пристрій позначено своїм - тихо
    win._graph.set_trusted(MAC, True)
    win._notify_tray(discovered)
    assert len(calls) == 1

    # 4) Пристрій зник (WARNING) - спливає за типовим режимом
    win._notify_tray(Event(level=EventLevel.WARNING, event_type=EventType.NODE_OFFLINE, obj_id=MAC, description="y"))
    assert len(calls) == 2 and calls[1][2] == QSystemTrayIcon.MessageIcon.Warning


def test_on_event_routes_through_policy(win):
    _phone(win, "AA:00:00:00:00:F2")
    _modes(win, device_new="popup")
    win._on_event(Event(level=EventLevel.INFO, event_type=EventType.NODE_DISCOVERED, obj_id="AA:00:00:00:00:F2",
                        description="x"))
    assert len(win._tray.calls) == 1
    win._on_event(Event(level=EventLevel.INFO, event_type=EventType.SYSTEM, obj_id="", description="y"))
    assert len(win._tray.calls) == 1   # системне - лише журнал


def test_disabled_event_type_is_not_logged(win):
    _modes(win, speedtest="off")
    logged = []
    win._tab_events.add_event = logged.append
    win._on_event(Event(level=EventLevel.INFO, event_type=EventType.SPEED_RESULT, obj_id="", description="z"))
    assert logged == [] and win._tray.calls == []


def test_high_latency_raises_event_after_debounce(win):
    logged = []
    win._tab_events.add_event = logged.append
    win._settings.set("notifications", {"rtt_warn_ms": 100, "rtt_crit_ms": 300})
    win._apply_runtime_settings()
    for _i in range(int(win._settings.get("debounce_n", 3))):
        win._on_ping_metric_alerts(Metric(id="ping:external", rtt_ms=180.0, loss_pct=0.0))
    assert [e.event_type for e in logged] == [EventType.LATENCY]
    assert logged[0].level == EventLevel.WARNING
    assert len(win._tray.calls) == 1


def test_close_to_tray_hides_instead_of_quitting(win, monkeypatch):
    stopped = []
    with monkeypatch.context() as m:     # не monkeypatch.undo(): воно зняло б і ізоляцію з conftest.py
        m.setattr(win, "_stop_collectors", lambda: stopped.append(True))
        win._settings.set("close_to_tray", True)
        win.show()
        win.close()
        assert not win.isVisible() and stopped == []       # колектори не зупинено - моніторинг триває
        assert len(win._tray.calls) == 1                   # одноразова підказка про трей
        win.show()
        win.close()
        assert len(win._tray.calls) == 1 and stopped == []


def test_session_end_really_quits_despite_close_to_tray(win):
    """Вихід з Windows або оновлення інсталятором: вікно закривається, а не ховається в трей."""
    win._settings.set("close_to_tray", True)
    win._on_session_end()
    win.show()
    assert win.close() and win._tray.calls == []


def test_pause_stops_collectors_and_closes_presence(win, monkeypatch):
    calls = []
    with monkeypatch.context() as m:     # закриття вікна в фікстурі має справді зупинити потоки колекторів
        m.setattr(win, "_stop_collectors", lambda: calls.append("stop"))
        m.setattr(win, "_start_collectors", lambda: calls.append("start"))
        win._db.update_presence({MAC})
        win.toggle_pause()
        assert calls == ["stop"] and win._paused
        assert win._db._conn.execute("SELECT COUNT(*) FROM presence WHERE end_ts IS NULL").fetchone()[0] == 0
        win.toggle_pause()
        assert calls == ["stop", "start"] and not win._paused


def test_main_window_uses_isolated_database(win):
    """Тести не повинні писати в data/netops.db користувача."""
    from pathlib import Path
    real_root = Path(__file__).resolve().parent.parent
    assert not win._db.path.resolve().is_relative_to(real_root)
