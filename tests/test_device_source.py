"""Пристрій як джерело дашборда (F-3.1, 0.7.0): список джерел, вибір, виміри ping, трафік з лічильників роутера."""
import sys
import time

import pytest
from PySide6.QtWidgets import QApplication

from netops.analysis.graph import NetworkGraph
from netops.core.client_traffic import ClientTrafficTracker
from netops.core.database import Database
from netops.core.models import Metric, Node, NodeState, NodeType
from netops.gui.dashboard import DashboardTab, _bps_str, _ms_str

GATEWAY = "192.168.0.1"
MAC_GW = "AA:00:00:00:00:01"
MAC_A = "AA:00:00:00:00:A1"
MAC_B = "AA:00:00:00:00:B2"
MAC_C = "AA:00:00:00:00:C3"
MAC_SELF = "AA:00:00:00:00:D4"
TARGETS = ("gateway", "dns", "external")


def _node(mac, ip, name, **changes):
    data = dict(id=mac, node_type=NodeType.PHONE, ip=ip, mac=mac, hostname=name, state=NodeState.ONLINE, extra={})
    data.update(changes)
    return Node(**data)


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "source.db") as database:
        yield database


@pytest.fixture
def graph(db):
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([
        _node(MAC_GW, GATEWAY, "zz-router", node_type=NodeType.ROUTER, extra={"is_gateway": True}),
        _node(MAC_B, "192.168.0.12", "Beta"),
        _node(MAC_A, "192.168.0.11", "alpha"),
        _node(MAC_C, "192.168.0.14", "camera"),
        _node(MAC_SELF, "192.168.0.13", "my-pc", extra={"is_self": True}),
    ], gateway_ip=GATEWAY)
    return graph


@pytest.fixture
def dash(qapp, db, graph):
    tab = DashboardTab(db, graph)
    tab._period_timer.stop()
    yield tab
    qapp.removeEventFilter(tab)
    tab.deleteLater()


def _sources(dash):
    combo = dash._source_combo
    return [combo.itemData(i) for i in range(combo.count())]


def _choose(dash, source):
    dash._source_combo.setCurrentIndex(dash._source_combo.findData(source))


def _value(card):
    return card._val_lbl.text()


def _metric(mac, rtt=12.0, loss=0.0, jitter=1.0, ts=None):
    return Metric(id=f"ping:{mac}", ts=time.time() if ts is None else ts, rtt_ms=rtt, loss_pct=loss, jitter_ms=jitter)


def _shown(chart):
    """Канали, які видно і на графіку, і в легенді."""
    curves = {key for key, curve in chart._curves.items() if curve.isVisible()}
    legend = {key for key, item in chart._legend.items.items() if not item.isHidden()}
    assert curves == legend
    return curves


def _device_points(chart):
    return list(chart._data["device"])


# --- список джерел ---------------------------------------------------------------------------------


def test_sources_are_sorted_by_name(dash):
    assert _sources(dash) == ["local", "router", MAC_A, MAC_B, MAC_C, MAC_GW]       # цього ПК у списку немає


def test_watched_devices_go_first_even_offline(dash, graph):
    graph.set_watched(MAC_C, True)
    graph.mark_node_offline(MAC_C)
    graph.mark_node_offline(MAC_A)
    dash.refresh_sources()
    assert _sources(dash) == ["local", "router", MAC_C, MAC_B, MAC_GW]


def test_refresh_keeps_the_selection(dash, graph):
    _choose(dash, MAC_B)
    dash.on_device_ping(MAC_B, _metric(MAC_B))
    graph.set_watched(MAC_C, True)                       # список перебудовується, порядок інший
    graph.mark_node_offline(MAC_B)                       # вибраний пристрій лишається, навіть коли зник
    dash.refresh_sources()
    assert dash.source_device() == MAC_B and dash._source_combo.currentData() == MAC_B
    assert _device_points(dash._chart_latency) == [12.0]                            # графік не почався заново


def test_removed_device_returns_to_this_pc(dash, graph):
    _choose(dash, MAC_B)
    graph.remove_node(MAC_B)
    dash.refresh_sources()
    assert dash.source_device() == "" and dash._source_combo.currentData() == "local"
    assert _shown(dash._chart_latency) == set(TARGETS)


# --- вибір пристрою --------------------------------------------------------------------------------


def test_select_device_replaces_the_targets(dash):
    dash.select_device(MAC_A)
    assert dash.source_device() == MAC_A and dash._source_combo.currentData() == MAC_A
    for chart in (dash._chart_latency, dash._chart_jitter, dash._chart_loss):
        assert _shown(chart) == {"device"} and chart._legend.items["device"].text() == "alpha"


def test_select_offline_device(dash, graph):
    graph.mark_node_offline(MAC_A)
    dash.refresh_sources()
    assert MAC_A not in _sources(dash)
    dash.select_device(MAC_A)
    assert dash.source_device() == MAC_A and dash._source_combo.currentData() == MAC_A


def test_select_unknown_device_changes_nothing(dash):
    dash.select_device(MAC_B)
    dash.select_device("немає такого")
    assert dash.source_device() == MAC_B and dash._source_combo.currentData() == MAC_B


def test_another_device_starts_a_new_chart(dash):
    dash.select_device(MAC_A)
    dash.on_device_ping(MAC_A, _metric(MAC_A))
    dash.select_device(MAC_B)
    for chart in (dash._chart_latency, dash._chart_loss):
        assert _device_points(chart) == [] and chart._legend.items["device"].value_text() == "—"
    assert _value(dash._kpi_rtt) == _value(dash._kpi_jitter) == _value(dash._kpi_loss) == "—"


# --- виміри ----------------------------------------------------------------------------------------


def test_ping_is_saved_but_shown_only_for_the_selected(dash, db):
    dash.select_device(MAC_A)
    dash.on_device_ping(MAC_A, _metric(MAC_A, rtt=12.0))
    dash.on_device_ping(MAC_B, _metric(MAC_B, rtt=99.0))
    assert [m.rtt_ms for m in db.get_metrics(f"ping:{MAC_A}", 0)] == [12.0]
    assert [m.rtt_ms for m in db.get_metrics(f"ping:{MAC_B}", 0)] == [99.0]
    assert _device_points(dash._chart_latency) == [12.0]
    assert _value(dash._kpi_rtt) == _ms_str(12.0) and _value(dash._kpi_loss) == "0.0%"


def test_ping_without_a_selected_device_only_goes_to_the_database(dash, db):
    dash.on_device_ping(MAC_A, _metric(MAC_A))
    assert len(db.get_metrics(f"ping:{MAC_A}", 0)) == 1
    assert _value(dash._kpi_rtt) == "—" and "device" not in dash._chart_latency._data


def test_lost_packets_of_the_device_are_marked(dash):
    dash.select_device(MAC_A)
    dash.on_ping_metric(Metric(id="ping:dns", loss_pct=50.0))                       # втрати інтернету - не його
    assert len(dash._chart_traffic._loss_times) == 0
    dash.on_device_ping(MAC_A, _metric(MAC_A, rtt=None, loss=100.0, jitter=None))
    assert len(dash._chart_traffic._loss_times) == 1
    assert dash._chart_latency._legend.items["device"].value_text() == "—"
    assert _value(dash._kpi_loss) == "100.0%"


def test_usual_targets_do_not_touch_the_device_cards(dash):
    dash.select_device(MAC_A)
    dash.on_device_ping(MAC_A, _metric(MAC_A, rtt=12.0))
    dash.on_ping_metric(Metric(id="ping:external", rtt_ms=40.0, jitter_ms=2.0, loss_pct=0.0))
    assert _value(dash._kpi_rtt) == _ms_str(12.0) and _shown(dash._chart_latency) == {"device"}


def test_gateway_as_a_device_uses_its_usual_measurements(dash):
    dash.select_device(MAC_GW)
    dash.on_ping_metric(Metric(id="ping:gateway", rtt_ms=3.0, jitter_ms=0.5, loss_pct=0.0))
    assert _device_points(dash._chart_latency) == [3.0] and _value(dash._kpi_rtt) == _ms_str(3.0)


# --- повернення до цього ПК ------------------------------------------------------------------------


def test_returning_to_local_restores_the_targets(dash):
    dash.on_ping_metric(Metric(id="ping:external", rtt_ms=40.0, jitter_ms=2.0, loss_pct=0.0))
    dash.on_iface_metrics({"eth": Metric(id="eth", rx_bps=5e6, tx_bps=1e6)})
    dash._chart_latency._legend.items["dns"].click()     # користувач сховав DNS
    dash.select_device(MAC_A)
    dash.on_device_ping(MAC_A, _metric(MAC_A, rtt=12.0))
    _choose(dash, "local")
    assert dash.source_device() == "" and _value(dash._kpi_rtt) == _ms_str(40.0)
    assert _value(dash._kpi_rx) == _bps_str(5e6) and _value(dash._kpi_tx) == _bps_str(1e6)
    for chart in (dash._chart_jitter, dash._chart_loss):
        assert _shown(chart) == set(TARGETS)
    visible = {k for k, c in dash._chart_latency._curves.items() if c.isVisible()}
    assert visible == {"gateway", "external"}            # вимкнений канал лишився вимкненим
    assert list(dash._chart_latency._data["external"]) == [40.0]


def test_returning_to_local_does_not_keep_the_device_latency(dash):
    """Немає ні шлюзу, ні інтернету: картки не видають затримку пристрою за затримку цього ПК."""
    dash.select_device(MAC_A)
    dash.on_device_ping(MAC_A, _metric(MAC_A, rtt=12.0))
    _choose(dash, "local")
    assert _value(dash._kpi_rtt) == "—"


# --- трафік ----------------------------------------------------------------------------------------


def test_traffic_is_a_dash_without_router_counters(dash, db):
    dash.on_iface_metrics({"eth": Metric(id="eth", rx_bps=5e6, tx_bps=1e6)})
    dash.select_device(MAC_A)
    dash.on_iface_metrics({"eth": Metric(id="eth", rx_bps=7e6, tx_bps=2e6)})        # трафік ПК - не його трафік
    assert _value(dash._kpi_rx) == _value(dash._kpi_tx) == "—"
    assert dash._kpi_util._val_lbl.text() == "—"
    assert dash._chart_traffic._legend.items["rx"].value_text() == "—"
    dash.set_client_traffic(ClientTrafficTracker(db))
    dash.on_iface_metrics({"eth": Metric(id="eth", rx_bps=7e6, tx_bps=2e6)})
    assert _value(dash._kpi_rx) == "—"


def test_traffic_from_router_counters(dash, db):
    tracker = ClientTrafficTracker(db)
    now = time.time()
    tracker.update([{"mac": MAC_A, "rx_bytes": 0, "tx_bytes": 0}], now=now - 10)
    tracker.update([{"mac": MAC_A, "rx_bytes": 10_000_000, "tx_bytes": 2_500_000}], now=now)
    dash.set_client_traffic(tracker)
    dash.select_device(MAC_A)
    assert _value(dash._kpi_rx) == _bps_str(8e6) and _value(dash._kpi_tx) == _bps_str(2e6)
    dash.select_device(MAC_B)
    assert _value(dash._kpi_rx) == "—"


# --- період ----------------------------------------------------------------------------------------


def _set_period(dash, code):
    dash._period_combo.setCurrentIndex(dash._period_combo.findData(code))


def test_period_view_of_a_device(dash, db):
    now = time.time()
    for ago, rtt in ((600, 10.0), (300, 30.0)):
        db.insert_metric(_metric(MAC_A, rtt=rtt, ts=now - ago))
    db.insert_metric(_metric(MAC_B, rtt=500.0, ts=now - 300))
    db.insert_metric(Metric(id="ping:external", ts=now - 300, rtt_ms=700.0, loss_pct=0.0))
    db.insert_metric(Metric(id="local:all_ifaces", ts=now - 300, rx_bps=9e6, tx_bps=9e6))
    dash.select_device(MAC_A)
    _set_period(dash, "1hour")
    assert _value(dash._kpi_rtt) == _ms_str(20.0) and _ms_str(30.0) in dash._kpi_rtt._sub_lbl.text()
    assert list(dash._chart_latency._curves["device"].getData()[1]) == [10.0, 30.0]
    assert _value(dash._kpi_rx) == "—"                   # лічильників немає, а трафік ПК - не його
    dash.on_device_ping(MAC_A, _metric(MAC_A, rtt=99.0))
    assert _value(dash._kpi_rtt) == _ms_str(20.0)        # живий вимір не перебиває період


def test_period_traffic_of_a_device(dash, db):
    now = time.time()
    hour = int(now // 3600) * 3600 - 2 * 3600            # повна година, що вже минула
    db.add_client_traffic(MAC_A, hour, 4_500_000, 450_000)
    dash.select_device(MAC_A)
    _set_period(dash, "1day")
    assert _value(dash._kpi_rx) == _bps_str(4_500_000 * 8 / 3600)
    assert _value(dash._kpi_tx) == _bps_str(450_000 * 8 / 3600)


def test_period_latency_ignores_the_time_without_answers(dash, db):
    """Поки пристрій був вимкнений, затримки немає: вона не 0 мс і не зменшує середнє."""
    now = time.time()
    db.insert_metric(_metric(MAC_A, rtt=20.0, ts=now - 1200))
    db.insert_metric(_metric(MAC_A, rtt=None, loss=100.0, jitter=None, ts=now - 600))
    dash.select_device(MAC_A)
    _set_period(dash, "1hour")
    assert _value(dash._kpi_rtt) == _ms_str(20.0) and _value(dash._kpi_loss) == "50.0%"


def test_source_change_reloads_the_period(dash, db):
    now = time.time()
    db.insert_metric(_metric(MAC_A, rtt=10.0, ts=now - 300))
    db.insert_metric(_metric(MAC_B, rtt=50.0, ts=now - 300))
    _set_period(dash, "1hour")
    dash.select_device(MAC_A)
    assert _value(dash._kpi_rtt) == _ms_str(10.0)
    dash.select_device(MAC_B)
    assert _value(dash._kpi_rtt) == _ms_str(50.0)
