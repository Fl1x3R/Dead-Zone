"""Сповіщення в треї лише про незнайомі пристрої: подія завжди в журналі, спливає вибірково."""
import sys

import pytest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from netops.core.models import Event, EventLevel, EventType
from netops.gui.main_window import MainWindow

MAC = "AA:00:00:00:00:F1"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def win(qapp):
    window = MainWindow()
    yield window
    window.close()


def test_tray_popup_gated_by_trust_and_setting(win):
    from netops.core.models import Node, NodeState, NodeType

    win._graph.update_node(Node(id=MAC, node_type=NodeType.PHONE, mac=MAC, ip="192.168.0.50",
                                hostname="phone", state=NodeState.ONLINE))
    calls = []
    win._tray = type("FakeTray", (), {"showMessage": lambda self, *a: calls.append(a)})()

    discovered = Event(level=EventLevel.INFO, event_type=EventType.NODE_DISCOVERED, obj_id=MAC,
                      description="x")

    # 1) Типово (налаштування вимкнене): як і раніше - жодного спливання для INFO-події.
    win._settings.set("notify_only_unknown_devices", False)
    win._notify_tray(discovered)
    assert calls == []

    # 2) Налаштування увімкнене, пристрій не позначений «своїм»: спливає.
    win._settings.set("notify_only_unknown_devices", True)
    win._notify_tray(discovered)
    assert len(calls) == 1
    assert calls[0][2] == QSystemTrayIcon.MessageIcon.Information

    # 3) Той самий пристрій, але позначений «своїм»: знову тихо.
    win._graph.set_trusted(MAC, True)
    win._notify_tray(discovered)
    assert len(calls) == 1   # нового виклику не додалось

    # 4) WARNING-подія (напр. пристрій зник) спливає завжди, незалежно від довіри й налаштування.
    offline = Event(level=EventLevel.WARNING, event_type=EventType.NODE_OFFLINE, obj_id=MAC, description="y")
    win._notify_tray(offline)
    assert len(calls) == 2
    assert calls[1][2] == QSystemTrayIcon.MessageIcon.Warning


def test_on_event_routes_info_device_events_to_tray(win):
    """Справжній шлях подій (_on_event), а не лише _notify_tray: INFO про незнайомий пристрій спливає."""
    from netops.core.models import Node, NodeState, NodeType

    mac = "AA:00:00:00:00:F2"
    win._graph.update_node(Node(id=mac, node_type=NodeType.PHONE, mac=mac, ip="192.168.0.51",
                                hostname="phone2", state=NodeState.ONLINE))
    calls = []
    win._tray = type("FakeTray", (), {"showMessage": lambda self, *a: calls.append(a)})()
    win._settings.set("notify_only_unknown_devices", True)

    win._on_event(Event(level=EventLevel.INFO, event_type=EventType.NODE_DISCOVERED, obj_id=mac,
                        description="x"))
    assert len(calls) == 1

    # Звичайна INFO-подія (не про пристрій) - лише в журнал
    win._on_event(Event(level=EventLevel.INFO, event_type=EventType.SYSTEM, obj_id="", description="y"))
    assert len(calls) == 1


def test_main_window_uses_isolated_database(win):
    """Тести не повинні писати в data/netops.db користувача."""
    from pathlib import Path
    real_root = Path(__file__).resolve().parent.parent
    assert not win._db.path.resolve().is_relative_to(real_root)
