"""
Головне вікно 0.7.0: стеження за пристроями, події про нові й повернені пристрої, зміна адреси роутера
без перезапуску, резервна копія, натискання сповіщення. Без мережі та без вікон, що чекають на користувача.
"""
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import netops.gui.main_window as main_window_module
from netops.collectors.watch import WatchResult
from netops.config.settings import Settings
from netops.core import backup
from netops.core.messages import render_msg
from netops.core.models import Event, EventLevel, EventType, Metric, Node, NodeState, NodeType
from netops.gui.main_window import MainWindow

GATEWAY = "192.168.0.1"
NEW_GATEWAY = "10.0.0.1"
MAC_GW = "AA:00:00:00:00:01"
MAC_A = "AA:00:00:00:00:A1"
MAC_B = "AA:00:00:00:00:B2"
DEBOUNCE = 3


class FakeTray:
    def __init__(self) -> None:
        self.calls = []

    def showMessage(self, *args) -> None:
        self.calls.append(args)

    def hide(self) -> None:
        pass

    def setToolTip(self, text) -> None:
        pass


class FakeDriver:
    name, info = "fake", ""

    def __init__(self) -> None:
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def make_window(qapp, monkeypatch):
    """Фабрика вікон: друге вікно з тією самою базою - це перезапуск програми."""
    def unexpected(*_args, **_kwargs):
        raise AssertionError("несподіваний діалог")

    for name in ("information", "question", "warning", "critical", "exec"):
        monkeypatch.setattr(QMessageBox, name, unexpected)
    for name in ("getSaveFileName", "getOpenFileName"):
        monkeypatch.setattr(QFileDialog, name, unexpected)
    monkeypatch.setattr(MainWindow, "_is_night", lambda self: False)      # текст події не залежить від години
    probed, drivers = [], []
    monkeypatch.setattr(main_window_module._ProbeThread, "start", lambda self: probed.append(self._gw))
    monkeypatch.setattr(main_window_module._DriverThread, "start", lambda self: drivers.append(self._gw))
    settings = Settings.instance()
    settings.set("router_ip", GATEWAY)
    settings.set("debounce_n", DEBOUNCE)
    opened = []

    def make():
        window = MainWindow()
        window._status_timer.stop()                       # _sync_watch викликають самі тести
        window._tray = FakeTray()
        window.probed, window.drivers = probed, drivers
        opened.append(window)
        return window

    def close(window):
        opened.remove(window)
        window._quitting = window._session_ending = True
        window.close()
        # Потоків уже немає; незнищені вікна сповільнюють створення кожного наступного на секунду
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    make.close = close
    yield make
    for window in list(opened):
        close(window)


@pytest.fixture
def win(make_window):
    return make_window()


def _node(mac, ip, name=None, **changes):
    data = dict(id=mac, node_type=NodeType.PHONE, ip=ip, mac=mac, vendor="Samsung", hostname=name,
                state=NodeState.ONLINE, extra={})
    data.update(changes)
    return Node(**data)


ROUTER = dict(name="router", node_type=NodeType.ROUTER, extra={"is_gateway": True})


def _lan(*devices):
    """Скан мережі: роутер і вказані пристрої."""
    return [_node(MAC_GW, GATEWAY, **ROUTER), *devices]


def _phone(**changes):
    return _node(MAC_A, "192.168.0.11", "phone-a", **changes)


def _tv(**changes):
    return _node(MAC_B, "192.168.0.12", "tv-b", **changes)


def _events(win, *types):
    """Події з бази, від найдавнішої; лише вказаних типів."""
    rows = win._db._conn.execute("SELECT event_type, obj_id, description FROM events ORDER BY rowid").fetchall()
    return [(EventType(r[0]), r[1], render_msg(r[2])) for r in rows if EventType(r[0]) in types]


def _known(win, *devices):
    """Перший скан позаду: журнал і сповіщення починаються з чистого аркуша."""
    win._on_devices_found(_lan(*devices))
    win._db.delete_events()
    win._tray.calls.clear()
    win._tray_target = ("", "")


def _result(mac=MAC_A, up=True, rtt=10.0, loss=0.0):
    metric = Metric(id=f"ping:{mac}", rtt_ms=rtt if up else None, loss_pct=loss if up else 100.0)
    return WatchResult(mac, up, metric)


def _repeat(win, count, **kwargs):
    for _i in range(count):
        win._on_watch_result(_result(**kwargs))


# --- цілі стеження ---------------------------------------------------------------------------------


def test_watch_targets_follow_the_graph(win):
    _known(win, _phone(), _tv())
    win._sync_watch()
    assert win._watch_collector.targets == {}
    win._graph.set_watched(MAC_A, True)
    win._sync_watch()
    assert win._watch_collector.targets == {MAC_A: "192.168.0.11"}
    win._on_devices_found(_lan(_node(MAC_A, "192.168.0.77", "phone-a"), _tv()))
    win._sync_watch()
    assert win._watch_collector.targets == {MAC_A: "192.168.0.77"}        # нова адреса за тим самим MAC
    win._graph.set_watched(MAC_A, False)
    win._sync_watch()
    assert win._watch_collector.targets == {}


def test_open_page_and_dashboard_device_are_measured_too(win):
    _known(win, _phone(), _tv())
    win.show()
    win._on_device_activated(MAC_A)
    assert win._tabs.currentWidget() is win._tab_devices
    assert win._watch_collector.targets == {MAC_A: "192.168.0.11"} and win._watched_ids == set()
    win._show_on_dashboard(MAC_B)                          # сторінку пристрою сховано, вибрано інший
    assert win._watch_collector.targets == {MAC_B: "192.168.0.12"}


def test_gateway_and_this_pc_are_not_measured_twice(win):
    _known(win, _phone(extra={"is_self": True}))
    win.show()
    for node_id in (MAC_GW, MAC_A):
        win._on_device_activated(node_id)
        assert win._tab_devices.open_device_id() == node_id and win._watch_collector.targets == {}


def test_collector_is_told_who_answered_before(win, monkeypatch):
    _known(win, _phone(), _tv())
    win._db.insert_metric(Metric(id=f"ping:{MAC_A}", rtt_ms=5.0, loss_pct=0.0))
    calls = []
    monkeypatch.setattr(win._watch_collector, "set_watch", lambda targets, replied: calls.append(sorted(replied)))
    for mac in (MAC_A, MAC_B):
        win._graph.set_watched(mac, True)
    win._sync_watch()
    win._sync_watch()                                      # без змін колектор не чіпають
    assert calls == [[MAC_A]]


# --- результати стеження ---------------------------------------------------------------------------


@pytest.fixture
def watching(win):
    _known(win, _phone(), _tv())
    win._graph.set_watched(MAC_A, True)
    win._sync_watch()
    return win


def test_gone_and_back_with_debounce(watching):
    win = watching
    _repeat(win, DEBOUNCE)
    assert _events(win, EventType.WATCH) == []             # від початку в мережі - нема про що повідомляти
    _repeat(win, DEBOUNCE - 1, up=False)
    assert _events(win, EventType.WATCH) == [] and win._tray.calls == []
    _repeat(win, 5, up=False)
    assert len(_events(win, EventType.WATCH)) == 1 and len(win._tray.calls) == 1
    _repeat(win, DEBOUNCE - 1)
    assert len(_events(win, EventType.WATCH)) == 1
    _repeat(win, 5)
    events = _events(win, EventType.WATCH)
    assert [e[1] for e in events] == [MAC_A, MAC_A] and all("phone-a" in e[2] for e in events)
    assert events[0][2] != events[1][2] and len(win._tray.calls) == 2


def test_one_lost_check_is_not_an_event(watching):
    for _i in range(4):
        _repeat(watching, DEBOUNCE - 1, up=False)
        _repeat(watching, 1)
    assert _events(watching, EventType.WATCH) == []


def test_unwatching_forgets_the_count(watching):
    win = watching
    _repeat(win, DEBOUNCE - 1, up=False)
    win._graph.set_watched(MAC_A, False)
    win._sync_watch()
    win._graph.set_watched(MAC_A, True)
    win._sync_watch()
    _repeat(win, DEBOUNCE - 1, up=False)
    assert _events(win, EventType.WATCH) == []


def test_own_thresholds_replace_the_common_ones(watching):
    win = watching
    _repeat(win, DEBOUNCE, rtt=100.0)                      # спільний поріг - 150 мс
    assert _events(win, EventType.LATENCY, EventType.LOSS) == []
    win._graph._set_override(MAC_A, watch_rtt_ms=50.0, watch_loss_pct=30.0)
    _repeat(win, DEBOUNCE, rtt=100.0, loss=20.0)           # втрати вищі за спільний поріг, але нижчі за власний
    events = _events(win, EventType.LATENCY, EventType.LOSS)
    assert [(e[0], e[1]) for e in events] == [(EventType.LATENCY, MAC_A)] and "phone-a" in events[0][2]
    _repeat(win, DEBOUNCE, rtt=9000.0, loss=20.0)          # власний поріг має лише один рівень
    assert len(_events(win, EventType.LATENCY)) == 1


def test_common_thresholds_apply_without_own(watching):
    _repeat(watching, DEBOUNCE, rtt=200.0)
    assert len(_events(watching, EventType.LATENCY)) == 1


def test_unwatched_device_is_measured_without_alerts(win):
    _known(win, _phone())
    _repeat(win, 5, up=False)
    _repeat(win, 5, rtt=5000.0, loss=60.0)
    assert len(win._db.get_metrics(f"ping:{MAC_A}", 0)) == 10
    assert _events(win, EventType.WATCH, EventType.LATENCY, EventType.LOSS) == [] and win._tray.calls == []


@pytest.fixture
def silent_phone(watching, monkeypatch):
    """Справжній цикл колектора без мережі: телефон мовчить; хто відповідає на ARP і ping - у наборах."""
    import netops.collectors.watch as watch_module

    net = SimpleNamespace(arp=set(), ping=set())
    collector = watching._watch_collector
    monkeypatch.setattr(watch_module, "emit_packet", lambda *args, **kwargs: None)
    monkeypatch.setattr(watch_module, "_send_arp", lambda ip: MAC_GW if ip in net.arp else None)
    monkeypatch.setattr(collector, "_ping",
                        lambda ip: (1.0, 0.0, [1.0] * 3) if ip in net.ping else (None, 100.0, []))
    collector._replied.add(MAC_A)
    collector._running = True
    net.check = lambda count: [collector.collect() for _i in range(count)]
    yield net
    collector._running = False


def test_no_alert_while_the_gateway_is_silent(watching, silent_phone):
    """Не чути й роутера: від мережі відрізано цей ПК, а не телефон."""
    win = watching
    silent_phone.check(6)
    assert _events(win, EventType.WATCH) == [] and win._tray.calls == []
    assert len(win._db.get_metrics(f"ping:{MAC_A}", 0)) == 6               # виміри однаково збережено
    silent_phone.ping.add(GATEWAY)
    silent_phone.check(DEBOUNCE)
    assert len(_events(win, EventType.WATCH)) == 1


def test_router_that_ignores_ping_does_not_silence_the_alert(watching, silent_phone):
    silent_phone.arp.add(GATEWAY)
    watching._check_link_failures(Metric(id="ping:gateway", loss_pct=100.0))
    silent_phone.check(DEBOUNCE)
    assert len(_events(watching, EventType.WATCH)) == 1

def test_device_without_ping_replies_is_still_watched(watching):
    """Мовчить на ping, але є в ARP: вимірів немає, а зникнення видно."""
    win = watching
    for _i in range(DEBOUNCE):
        win._on_watch_result(WatchResult(MAC_A, True))
    for _i in range(DEBOUNCE):
        win._on_watch_result(WatchResult(MAC_A, False))
    assert len(_events(win, EventType.WATCH)) == 1 and win._db.get_metrics(f"ping:{MAC_A}", 0) == []


def test_result_for_a_removed_device_is_ignored(win):
    win._on_watch_result(_result("AA:00:00:00:00:99", up=False))
    assert _events(win, EventType.WATCH) == []


def test_watched_device_has_no_ordinary_offline_and_back_events(watching):
    win = watching
    for _i in range(4):
        win._on_devices_found(_lan())                      # зникли обидва, стежать лише за одним
    assert win._graph.get_node(MAC_A).state == NodeState.OFFLINE
    assert [e[1] for e in _events(win, EventType.NODE_OFFLINE)] == [MAC_B]
    win._on_devices_partial(_lan(_phone(), _tv()))
    win._on_devices_found(_lan(_phone(), _tv()))
    assert [e[1] for e in _events(win, EventType.NODE_ONLINE)] == [MAC_B]


# --- нові й повернені пристрої ---------------------------------------------------------------------


def test_new_device_from_a_partial_scan_is_announced_once(win):
    """Швидкий результат ARP уже додав вузол у граф, тож повний скан не бачив його новим - подія губилась."""
    _known(win, _phone())
    win._on_devices_partial(_lan(_phone(), _node(MAC_B, "192.168.0.12")))
    assert _events(win, EventType.NODE_DISCOVERED) == []   # імені ще немає
    win._on_devices_found(_lan(_phone(), _tv()))
    events = _events(win, EventType.NODE_DISCOVERED)
    assert [e[1] for e in events] == [MAC_B] and "tv-b" in events[0][2]
    assert len(win._tray.calls) == 1
    win._on_devices_partial(_lan(_phone(), _tv()))
    win._on_devices_found(_lan(_phone(), _tv()))
    assert len(_events(win, EventType.NODE_DISCOVERED)) == 1


def test_returned_device_from_a_partial_scan_is_announced_once(win):
    _known(win, _phone())
    for _i in range(3):
        win._on_devices_found(_lan())
    win._on_devices_partial(_lan(_phone()))
    win._on_devices_found(_lan(_phone()))
    win._on_devices_found(_lan(_phone()))
    assert [e[1] for e in _events(win, EventType.NODE_OFFLINE, EventType.NODE_ONLINE)] == [MAC_A, MAC_A]
    assert _events(win, EventType.NODE_DISCOVERED) == []


def test_first_scan_gives_one_popup_and_a_full_log(win):
    devices = _lan(_phone(), _tv())
    win._on_devices_partial(devices)
    win._on_devices_found(devices)
    assert {e[1] for e in _events(win, EventType.NODE_DISCOVERED)} == {MAC_A, MAC_B}
    assert len(win._tray.calls) == 1 and "2" in win._tray.calls[0][1]


@pytest.mark.parametrize("count, popups", [(3, 3), (4, 1)])
def test_many_new_devices_give_one_popup(win, count, popups):
    _known(win, _phone())
    new = [_node(f"BB:00:00:00:00:{i:02X}", f"192.168.0.{50 + i}", f"new-{i}") for i in range(count)]
    win._on_devices_found(_lan(_phone(), *new))
    assert len(_events(win, EventType.NODE_DISCOVERED)) == count and len(win._tray.calls) == popups


def test_restart_does_not_announce_known_devices(make_window):
    first = make_window()
    first._on_devices_found(_lan(_phone(), _tv()))
    make_window.close(first)

    win = make_window()
    assert win._graph.get_node(MAC_A).state == NodeState.OFFLINE           # відновлено з бази
    win._db.delete_events()
    win._on_devices_partial(_lan(_phone(), _tv()))
    win._on_devices_found(_lan(_phone(), _tv()))
    assert _events(win, EventType.NODE_ONLINE, EventType.NODE_DISCOVERED) == [] and win._tray.calls == []
    # Справді новий після перезапуску - звичайна подія, а не «перший скан»
    win._on_devices_found(_lan(_phone(), _tv(), _node("BB:00:00:00:00:01", "192.168.0.50", "guest")))
    assert len(_events(win, EventType.NODE_DISCOVERED)) == 1 and "guest" in win._tray.calls[0][1]


def test_new_device_from_the_router_is_announced_once(win):
    _known(win, _phone())
    win._on_router_clients({"source": "snmp", "clients": [{"mac": MAC_B, "ip": "192.168.0.12", "hostname": "tv-b"}]})
    win._on_devices_partial(_lan(_phone(), _tv()))
    win._on_devices_found(_lan(_phone(), _tv()))
    assert [e[1] for e in _events(win, EventType.NODE_DISCOVERED)] == [MAC_B]


# --- нова адреса роутера ---------------------------------------------------------------------------


@pytest.fixture
def scans(win, monkeypatch):
    calls = []
    monkeypatch.setattr(win._lan_scan_collector, "trigger_now", lambda: calls.append(True))
    return calls


def _collector(log):
    return SimpleNamespace(stop_collecting=lambda: log.append("stop"), start_collecting=lambda: log.append("start"))


def test_new_router_address_works_without_restart(win, scans):
    stopped = []
    win._router_collector, win._driver_collector = _collector(stopped), _collector(stopped)
    win._ping_loss["gateway"] = 100.0
    win._settings.set("router_ip", NEW_GATEWAY)
    win._apply_runtime_settings()
    assert win._gateway_ip == win._graph.gateway_ip == NEW_GATEWAY
    assert win._ping_collector.targets["gateway"] == NEW_GATEWAY and "external" in win._ping_collector.targets
    assert win._info_gateway.text() == NEW_GATEWAY and "gateway" not in win._ping_loss
    assert win._watch_collector.gateway() == NEW_GATEWAY
    assert stopped == ["stop", "stop"] and win._router_collector is None and win._driver_collector is None
    assert win.probed == [NEW_GATEWAY] and win.drivers == [NEW_GATEWAY] and scans == [True]
    assert win._graph.get_node(f"ip:{GATEWAY}") is None    # заглушка старої адреси зникла
    win._apply_runtime_settings()                          # повторне «Зберегти» нічого не перезапускає
    assert win.probed == [NEW_GATEWAY] and scans == [True]


def test_cleared_address_is_detected_again(win, scans, monkeypatch):
    monkeypatch.setattr(win, "_detect_physical_gateway", lambda: "192.168.5.1")
    win._settings.set("router_ip", "")
    win._apply_router_address()
    assert win._gateway_ip == "192.168.5.1" and win.probed == ["192.168.5.1"]


@pytest.mark.parametrize("address", ["не адреса", "", f" {GATEWAY} "])
def test_useless_address_changes_nothing(win, scans, monkeypatch, address):
    monkeypatch.setattr(win, "_detect_physical_gateway", lambda: "")
    win._settings.set("router_ip", address)
    win._apply_router_address()
    assert win._gateway_ip == GATEWAY and win.probed == [] and scans == []


def test_address_changed_during_pause_is_probed_on_resume(win, scans):
    win.toggle_pause()
    win._settings.set("router_ip", NEW_GATEWAY)
    win._apply_runtime_settings()
    assert win._gateway_ip == NEW_GATEWAY and win.probed == win.drivers == scans == []
    win.toggle_pause()
    assert win.probed == [NEW_GATEWAY] and set(win.drivers) == {NEW_GATEWAY}
    win.toggle_pause()
    win.toggle_pause()
    assert win.probed == [NEW_GATEWAY]                     # зонд після паузи - лише раз


def _old_thread(win, driver_running=False):
    """Перебір драйверів, який почався ще для старої адреси."""
    waited = []
    thread = SimpleNamespace(_gw=GATEWAY, cancelled=False, isRunning=lambda: driver_running, wait=waited.append)
    win._driver_thread = thread
    return thread, waited


def test_stale_driver_result_is_dropped(win, scans):
    thread, waited = _old_thread(win, driver_running=True)
    win._change_gateway(NEW_GATEWAY)
    assert thread.cancelled and win.drivers == []          # старий перебір ще триває
    thread.isRunning = lambda: False
    driver = FakeDriver()
    win._on_driver_selected(driver, [])
    assert driver.closed == 1 and win._driver_collector is None and waited
    assert win.drivers == [NEW_GATEWAY]                    # і почався перебір для нової адреси


def test_late_answer_of_a_replaced_search_is_dropped(win, scans):
    """Для нової адреси вже шукає інший потік: запізнілий результат не займає його місце."""
    old, _waited = _old_thread(win)
    win._change_gateway(NEW_GATEWAY)
    current = win._driver_thread
    assert current is not old and win.drivers == [NEW_GATEWAY]
    driver = FakeDriver()
    win._on_driver_selected(driver, [], old)
    assert driver.closed == 1 and win._driver_collector is None
    assert win._driver_thread is current and win.drivers == [NEW_GATEWAY]


def test_stale_driver_result_during_pause(win, scans):
    thread, _waited = _old_thread(win, driver_running=True)
    win._paused = True
    win._change_gateway(NEW_GATEWAY)
    thread.isRunning = lambda: False
    driver = FakeDriver()
    win._on_driver_selected(driver, [])
    assert driver.closed == 1 and win._driver_collector is None and win.drivers == []
    win.toggle_pause()
    assert set(win.drivers) == {NEW_GATEWAY}


def test_stale_probe_result_is_not_applied(win, scans, monkeypatch):
    started = []
    monkeypatch.setattr(win, "_start_router_collector", started.append)
    win._on_probe_router()                                 # зонд старої адреси
    win._change_gateway(NEW_GATEWAY)
    assert win.probed == [GATEWAY]
    answer = SimpleNamespace(method="upnp", gateway_ip=GATEWAY, make_collector=lambda interval_s: "old")
    win._on_probe_finished(answer)
    assert started == [] and win._settings.get("router_method") == "auto"
    assert win.probed == [GATEWAY, NEW_GATEWAY]
    answer.make_collector = lambda interval_s: "new"
    win._on_probe_finished(answer)
    assert started == ["new"]


# --- резервна копія --------------------------------------------------------------------------------


@pytest.fixture
def backups(win, monkeypatch):
    """Робота копії - у цьому ж потоці; стан зі сторінки налаштувань - у списку."""
    monkeypatch.setattr(main_window_module._BackupThread, "start", lambda self: self.run())
    log = []
    monkeypatch.setattr(win._tab_settings, "set_backup_status",
                        lambda text, busy=False: log.append((text, busy)))
    return log


def _make_copy(win, path, monkeypatch):
    monkeypatch.setattr(win, "_ask_backup_path", lambda save, name="": str(path))
    win._on_backup_requested()


def test_backup_is_created(win, backups, tmp_path, monkeypatch):
    names = []
    path = tmp_path / "copy.dzbackup"
    monkeypatch.setattr(win, "_ask_backup_path", lambda save, name="": names.append((save, name)) or str(path))
    win._on_backup_requested()
    assert backup.read_manifest(path)["app"] == "Dead Zone"
    assert names[0][0] is True and names[0][1].endswith(backup.SUFFIX)
    assert backups[0][1] is True and backups[-1][1] is False and str(path) in backups[-1][0]


def test_backup_cancelled_or_failed(win, backups, tmp_path, monkeypatch):
    _make_copy(win, "", monkeypatch)
    assert backups == []
    _make_copy(win, tmp_path / "немає теки" / "copy.dzbackup", monkeypatch)
    assert len(backups) == 2 and backups[-1][0] and "copy" not in backups[-1][0] and not backups[-1][1]


def test_backup_result_arrives_in_the_gui_thread(win, tmp_path, monkeypatch):
    """Справжній потік: сторінку налаштувань змінює лише головний."""
    threads = []
    monkeypatch.setattr(win._tab_settings, "set_backup_status",
                        lambda text, busy=False: threads.append((threading.get_ident(), busy)))
    _make_copy(win, tmp_path / "copy.dzbackup", monkeypatch)
    assert win._backup_thread.wait(20_000)
    deadline = time.monotonic() + 5
    while len(threads) < 2 and time.monotonic() < deadline:
        QApplication.processEvents()
    assert threads == [(threading.get_ident(), True), (threading.get_ident(), False)]


@pytest.fixture
def restore(win, backups, tmp_path, monkeypatch):
    """Готова копія та підмінені запитання; quit - чи попросила програма закритись."""
    path = tmp_path / "copy.dzbackup"
    _make_copy(win, path, monkeypatch)
    backups.clear()
    log = SimpleNamespace(path=path, answer=True, asked=[], told=[], quit=[], status=backups, started=[], starts=True)
    monkeypatch.setattr(win, "_confirm_restore", lambda date: log.asked.append(date) or log.answer)
    monkeypatch.setattr(win, "_tell_restore_ready", lambda: log.told.append(True))
    monkeypatch.setattr(win, "quit_app", lambda: log.quit.append(win._session_ending))
    monkeypatch.setattr(win, "_start_again", lambda: log.started.append(list(log.quit)) or log.starts)
    app = QApplication.instance()
    monkeypatch.setattr(app, "quit", lambda: log.quit.append("app"), raising=False)
    yield log
    if hasattr(win, "_handover_timer"):
        win._handover_timer.stop()
    if hasattr(win, "_restore_screen"):
        win._restore_screen.finish()
    app.setQuitOnLastWindowClosed(True)


def test_restore_prepares_the_copy_and_starts_again(win, restore):
    win._on_restore_requested()
    pending = backup.pending_dir(win._data_root())
    assert (pending / "netops.db").is_file() and (pending / "settings.json").is_file()
    assert time.strftime("%d.%m.%Y") in restore.asked[0]
    assert restore.started == [[True]]       # спершу закрилось це вікно (без запитання про незбережені поля)
    assert restore.told == [] and restore.quit == [True]
    assert not pending.is_relative_to(Path(__file__).resolve().parent.parent)


def test_loading_screen_stays_until_the_new_program_takes_the_data(win, restore):
    win._on_restore_requested()
    screen, pending = win._restore_screen, backup.pending_dir(win._data_root())
    _pump(0.4)
    assert screen.isVisible() and screen.parentWidget() is None and win._handover_timer.isActive()
    assert "app" not in restore.quit                              # копію ще не взято - екран лишається
    pending.rename(pending.with_name("taken"))
    _pump(1.2)
    assert restore.quit == [True, "app"] and not win._handover_timer.isActive()
    assert not screen.isVisible()                                 # інакше Qt скасував би вихід


def test_program_that_cannot_restart_asks_to_start_it_by_hand(win, restore):
    restore.starts = False
    win._on_restore_requested()
    assert restore.told == [True] and restore.quit == [True, "app"] and not win._restore_screen.isVisible()


def _pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def test_restore_declined_changes_nothing(win, restore):
    restore.answer = False
    win._on_restore_requested()
    assert len(restore.asked) == 1 and restore.told == restore.quit == restore.status == []
    assert not backup.pending_dir(win._data_root()).exists()


def test_restore_rejects_a_foreign_file(win, restore):
    restore.path.write_bytes(b"not a zip")
    win._on_restore_requested()
    assert restore.asked == restore.told == restore.quit == [] and restore.status[-1][0]


def test_failed_restore_does_not_quit(win, restore, monkeypatch):
    def broken(*_args):
        raise backup.BackupError("Something went wrong. See the log for details.")
    monkeypatch.setattr(backup, "stage_restore", broken)
    win._on_restore_requested()
    assert restore.told == restore.quit == restore.started == [] and not win._session_ending
    deadline = time.monotonic() + 5
    while win._restore_screen.isVisible() and time.monotonic() < deadline:
        _pump(0.05)
    assert not win._restore_screen.isVisible()                    # екран зник, помилку видно в налаштуваннях
    assert restore.status[-1][0] and restore.status[-1][1] is False


# --- натискання сповіщення -------------------------------------------------------------------------


def test_click_on_a_new_device_opens_the_unknown_list(win):
    _known(win, _phone())
    win._on_devices_found(_lan(_phone(), _tv()))
    win._on_tray_message_clicked()
    assert win.isVisible() and win._tabs.currentWidget() is win._tab_devices
    assert win._tab_devices._btn_unknown.isChecked() and MAC_B in win._tab_devices._unknown.rows
    assert win._tab_devices.open_device_id() == ""


def test_click_on_a_watched_device_opens_its_page(watching):
    _repeat(watching, DEBOUNCE, up=False)
    watching._on_tray_message_clicked()
    assert watching.isVisible() and watching._tab_devices.open_device_id() == MAC_A


def test_click_on_another_message_does_nothing(watching):
    win = watching
    before = win._tabs.currentWidget()
    win._on_tray_message_clicked()                         # сповіщень ще не було
    _repeat(win, DEBOUNCE, up=False)
    win._on_event(Event(level=EventLevel.CRITICAL, event_type=EventType.LINK_DOWN, obj_id="wan", description="x"))
    win._on_tray_message_clicked()                         # останнє - про інтернет, а не про пристрій
    assert not win.isVisible() and win._tabs.currentWidget() is before


def test_click_respects_unsaved_settings(watching, monkeypatch):
    win = watching
    win._tabs.setCurrentWidget(win._tab_settings)
    monkeypatch.setattr(win._tab_settings, "confirm_leave", lambda: False)
    _repeat(win, DEBOUNCE, up=False)
    win._on_tray_message_clicked()
    assert win._tabs.currentWidget() is win._tab_settings
    monkeypatch.setattr(win._tab_settings, "confirm_leave", lambda: True)
    win._on_tray_message_clicked()
    assert win._tab_devices.open_device_id() == MAC_A
