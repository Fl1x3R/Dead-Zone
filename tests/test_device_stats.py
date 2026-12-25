"""Показники одного пристрою (0.7.0): затримка, доступність, трафік; режими сповіщень зі старих налаштувань."""
import json

import pytest

import netops.config.settings as settings_module
from netops.analysis.device_stats import DeviceStats, device_stats, metric_id
from netops.analysis.graph import NetworkGraph
from netops.core.client_traffic import ClientTrafficTracker
from netops.core.database import Database
from netops.core.models import Event, EventLevel, EventType, Metric, Node, NodeState, NodeType
from netops.core.notify_policy import upgrade_modes

GW, PC, A, B = (f"AA:00:00:00:00:0{i}" for i in (1, 2, "A", "B"))
T0 = 360_000_000.0      # рівно початок години й хвилини

# Типові режими версій 0.5.0-0.6.0 і 0.4.4-0.4.5 (тоді ще не було "anomaly")
MODES_060 = {"device_new": "log", "device_online": "log", "device_offline": "popup", "link_load": "popup",
             "latency": "popup", "loss": "popup", "data_usage": "popup", "anomaly": "popup",
             "speedtest": "log", "system": "log"}
MODES_044 = {key: value for key, value in MODES_060.items() if key != "anomaly"}


@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "stats.db") as database:
        yield database


@pytest.fixture
def graph(db):
    g = NetworkGraph(db)
    g.build_topology_from_lan(
        [Node(id=mac, mac=mac, ip=ip, node_type=NodeType.PC, state=NodeState.ONLINE)
         for mac, ip in ((GW, "192.168.0.1"), (A, "192.168.0.10"), (B, "192.168.0.11"))], "192.168.0.1")
    return g


def _ping(db, ts, rtt, loss=0.0, key=f"ping:{A}"):
    db.insert_metric(Metric(id=key, ts=ts, rtt_ms=rtt, loss_pct=loss))


# --- device_stats ---------------------------------------------------------------------------------------------
def test_metric_id_of_gateway_and_device(graph):
    assert metric_id(graph, A) == f"ping:{A}"
    assert metric_id(graph, GW) == "ping:gateway"
    graph.set_watched(GW, True)
    assert metric_id(graph, GW) == f"ping:{GW}"


def test_latency_and_loss(db, graph):
    _ping(db, T0 - 10, 999)                                  # до проміжку
    _ping(db, T0 + 1, 10)
    _ping(db, T0 + 30, 30)
    _ping(db, T0 + 70, None, loss=100.0)
    _ping(db, T0 + 5, 500, key=f"ping:{B}")                  # інший пристрій
    stats = device_stats(db, graph, A, T0, T0 + 600)
    assert stats.points == [(T0, 20, 0), (T0 + 60, None, 100)]
    assert (stats.rtt_avg, stats.rtt_max) == (20, 30)
    assert stats.loss_avg == pytest.approx(100 / 3)


def test_first_point_is_not_before_period(db, graph):
    _ping(db, T0 + 40, 10)
    assert device_stats(db, graph, A, T0 + 30, T0 + 600).points[0][0] == T0 + 30


def test_only_lost_packets_have_no_rtt(db, graph):
    _ping(db, T0 + 1, None, loss=100.0)
    stats = device_stats(db, graph, A, T0, T0 + 600)
    assert (stats.rtt_avg, stats.rtt_max, stats.loss_avg) == (None, None, 100)


def test_metrics_after_period_are_not_included(db, graph):
    _ping(db, T0 + 1, 10)
    _ping(db, T0 + 700, 900)
    stats = device_stats(db, graph, A, T0, T0 + 600)
    assert stats.rtt_avg == 10
    assert stats.rtt_max == 10
    assert stats.points == [(T0, 10, 0)]


def test_events_of_device_within_period(db, graph):
    for ts, mac in ((T0 - 5, A), (T0 + 5, A), (T0 + 6, B), (T0 + 50, A)):
        db.insert_event(Event(ts=ts, level=EventLevel.INFO, event_type=EventType.WATCH, obj_id=mac))
    assert [e.ts for e in device_stats(db, graph, A, T0, T0 + 600).events] == [T0 + 50, T0 + 5]


def test_events_after_period_are_not_included(db, graph):
    for ts in (T0 + 5, T0 + 700):
        db.insert_event(Event(ts=ts, level=EventLevel.INFO, event_type=EventType.WATCH, obj_id=A))
    assert [e.ts for e in device_stats(db, graph, A, T0, T0 + 600).events] == [T0 + 5]


def test_availability_counts_only_monitored_time(db, graph):
    db.update_presence({PC, A}, ts=T0)
    db.update_presence({PC}, ts=T0 + 1800)
    db.close_presence(ts=T0 + 3600)                          # далі програма не працювала
    stats = device_stats(db, graph, A, T0, T0 + 7200)
    assert stats.monitored == [(T0, T0 + 3600)] and stats.online == [(T0, T0 + 1800)]
    assert (stats.monitored_s, stats.online_s, stats.availability) == (3600, 1800, 50)


def test_online_intervals_are_clipped(db, graph):
    db.update_presence({A}, ts=T0)                           # досі онлайн
    stats = device_stats(db, graph, A, T0 + 100, T0 + 400)
    assert stats.online == [(T0 + 100, T0 + 400)] and stats.availability == 100
    assert device_stats(db, graph, A, T0 - 500, T0 - 100).online == []


def test_empty_period(db, graph):
    stats = device_stats(db, graph, A, T0, T0 + 600)
    assert (stats.points, stats.traffic, stats.events, stats.monitored) == ([], [], [], [])
    assert (stats.rtt_avg, stats.rtt_max, stats.loss_avg, stats.availability) == (None, None, None, None)
    assert DeviceStats(0, 10, monitored=[(0, 10)]).availability == 0


def test_traffic_of_device(db, graph):
    db.add_client_traffic(A, T0 + 10, 1000, 200)
    db.add_client_traffic(B, T0 + 10, 7, 7)
    assert device_stats(db, graph, A, T0, T0 + 600).traffic == [(T0, 1000, 200)]


# --- Database ---------------------------------------------------------------------------------------------------
def test_monitored_intervals_merge_devices_and_keep_gaps(db):
    db.update_presence({A}, ts=100)
    db.update_presence({A, B}, ts=150)
    db.update_presence({B}, ts=200)
    db.close_presence(ts=300)
    db.update_presence({A}, ts=500)                          # і досі
    assert db.monitored_intervals(0, 1000) == [(100, 300), (500, 1000)]
    assert db.monitored_intervals(120, 250) == [(120, 250)]
    assert db.monitored_intervals(300, 500) == []


def test_monitored_interval_nested_in_longer_one(db):
    db.update_presence({PC}, ts=100)
    db.update_presence({PC, A}, ts=200)
    db.update_presence({PC}, ts=300)
    db.close_presence(ts=900)
    assert db.monitored_intervals(0, 1000) == [(100, 900)]


def test_has_replies(db):
    assert db.has_replies(f"ping:{A}") is False
    _ping(db, T0, None, loss=100.0)
    _ping(db, T0, 5, key=f"ping:{B}")
    assert db.has_replies(f"ping:{A}") is False
    _ping(db, T0 + 1, 5)
    assert db.has_replies(f"ping:{A}") is True


def test_client_traffic_hours(db):
    for ts, rx, tx in ((T0 - 1, 1, 1), (T0 + 10, 100, 10), (T0 + 20, 50, 5), (T0 + 3700, 7, 0), (T0 + 7300, 9, 9)):
        db.add_client_traffic(A, ts, rx, tx)
    db.add_client_traffic(B, T0 + 10, 999, 999)
    assert db.client_traffic_hours(A, T0, T0 + 7000) == [(T0, 150, 15), (T0 + 3600, 7, 0)]
    assert db.client_traffic_hours(A, T0 + 1800, T0 + 3000) == [(T0, 150, 15)]     # година, що перетинає проміжок
    assert db.client_traffic_hours("немає", T0, T0 + 7000) == []


# --- ClientTrafficTracker.rate --------------------------------------------------------------------------------------
def test_rate_needs_two_measurements_and_expires():
    tracker = ClientTrafficTracker()
    assert tracker.rate(A, now=T0) is None
    tracker.update([{"mac": A.lower(), "rx_bytes": 1000, "tx_bytes": 0}], now=T0)
    assert tracker.rate(A, now=T0) is None
    tracker.update([{"mac": A.lower(), "rx_bytes": 2000, "tx_bytes": 500}], now=T0 + 10)
    assert tracker.rate(A, now=T0 + 10) == (800, 400)
    assert tracker.rate(A, now=T0 + 310) == (800, 400)
    assert tracker.rate(A, now=T0 + 311) is None             # роутер давно не оновлював
    assert tracker.rate(A, now=T0 + 60, max_age_s=30) is None


def test_rate_of_idle_and_vanished_client():
    tracker = ClientTrafficTracker()
    for i in range(3):
        clients = [{"mac": A, "rx_bytes": 5000, "tx_bytes": 5000}]
        if i < 2:
            clients.append({"mac": B, "rx_bytes": i * 1000, "tx_bytes": 0})
        tracker.update(clients, now=T0 + i * 200)
    assert tracker.rate(A, now=T0 + 400) == (0, 0)
    assert tracker.rate(B, now=T0 + 400) == (40, 0)
    assert tracker.rate(B, now=T0 + 600) is None


# --- режими сповіщень зі старих налаштувань ----------------------------------------------------------------------------
def test_untouched_old_modes_get_new_defaults():
    upgraded = upgrade_modes(dict(MODES_060))
    assert upgraded == {**MODES_060, "device_new": "popup", "device_watch": "popup"}


def test_untouched_modes_of_044_get_new_defaults():
    """Файл, збережений до 0.5.0, не має "anomaly", хоча користувач нічого не вибирав."""
    assert upgrade_modes(dict(MODES_044))["device_new"] == "popup"


def test_changed_old_modes_stay_as_chosen():
    chosen = {**MODES_060, "latency": "off"}
    assert upgrade_modes(dict(chosen)) == {**chosen, "device_watch": "popup"}


def test_new_modes_are_not_touched():
    modes = {**MODES_060, "device_watch": "off"}             # новий пристрій «лише журнал» - вибір у 0.7.0
    assert upgrade_modes(dict(modes)) == modes


def _load(stored):
    settings_module._SETTINGS_FILE.write_text(json.dumps(stored), encoding="utf-8")
    settings_module.Settings._instance = None
    return settings_module.Settings.instance()


def test_settings_upgrade_old_modes_on_load():
    settings = _load({"notifications": {"modes": MODES_060, "sound": "windows"}})
    notifications = settings.get("notifications")
    assert notifications["modes"] == {**MODES_060, "device_new": "popup", "device_watch": "popup"}
    assert notifications["sound"] == "windows"
    notifications["modes"]["device_new"] = "log"             # вибір у 0.7.0 переживає перезапуск
    settings.save()
    settings_module.Settings._instance = None
    assert settings_module.Settings.instance().get("notifications")["modes"]["device_new"] == "log"


def test_settings_keep_changed_modes_on_load():
    modes = _load({"notifications": {"modes": {**MODES_060, "device_offline": "off"}}}).get("notifications")["modes"]
    assert (modes["device_new"], modes["device_offline"], modes["device_watch"]) == ("log", "off", "popup")


@pytest.mark.parametrize("broken", [None, [], {"modes": None}, {"modes": []}, {}])
def test_settings_with_broken_notifications_still_load(broken):
    settings = _load({"language": "de", "notifications": broken})
    assert settings.get("language") == "de"
