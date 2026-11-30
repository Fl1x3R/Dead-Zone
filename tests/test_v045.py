"""
Версія 0.4.5 (відповідність ТЗ): відмова й відновлення каналу (F-2.4, F-4.3, F-4.4), журнал подій
з фільтрами (F-4.6), панель загального стану (F-6.1 - F-6.3), альтернативні маршрути (F-5.5),
«що, якби» з вузлами (F-2.6), інтервали в налаштуваннях (F-1.7), iperf3 (F-1.6), підсумок soak (T-9).
"""
import sys
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from netops.analysis.graph import NetworkGraph
from netops.analysis.recommendations import RecommendationEngine
from netops.collectors.speedtest import Iperf3Error, find_iperf3, parse_iperf3_json
from netops.config.settings import Settings
from netops.core.database import Database
from netops.core.event_engine import EventEngine
from netops.core.models import (
    Event, EventLevel, EventType, Link, LinkState, LinkType, Metric, Node, NodeState, NodeType,
)
from netops.gui.events import EventsTab
from netops.gui.main_window import MainWindow
from netops.core.messages import encode_msg

GW = "192.168.0.1"
SELF = "AA:00:00:00:00:0E"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    d.open()
    yield d
    d.close()


@pytest.fixture
def win(qapp):
    Settings.instance().set("router_ip", GW)
    window = MainWindow()
    events = []
    original = window._on_event
    window._on_event = lambda e: (events.append(e), original(e))
    window.events = events
    g = window._graph
    g.update_node(Node(id=SELF, node_type=NodeType.PC, ip="192.168.0.5", mac=SELF, state=NodeState.ONLINE,
                       extra={"is_self": True}))
    g.update_link(Link(id=f"lan:{g.gateway_id}->{SELF}", src_id=g.gateway_id, dst_id=SELF,
                       link_type=LinkType.ETHERNET, capacity_bps=1e9, state=LinkState.OK))
    g.update_node(Node(id="internet", node_type=NodeType.INTERNET, state=NodeState.ONLINE))
    g.update_link(Link(id=f"{g.gateway_id}->internet", src_id=g.gateway_id, dst_id="internet",
                       link_type=LinkType.WAN, capacity_bps=1e8, state=LinkState.OK))
    yield window
    window._quitting = True
    window.close()


def _ping(win, label, loss):
    win._on_ping_metric_alerts(Metric(id=f"ping:{label}", ts=time.time(), rtt_ms=None if loss >= 100 else 5.0,
                                      loss_pct=loss))


def _cycle(win, gateway=0.0, dns=0.0, external=0.0):
    _ping(win, "gateway", gateway)
    _ping(win, "dns", dns)
    _ping(win, "external", external)


def _events(win, *types):
    """Події, записані в журнал (EventEngine викликає справжній _on_event вікна)."""
    return [e for e in reversed(win._db.get_events(0)) if not types or e.event_type in types]


def _lan_link(win):
    return win._graph.get_link(f"lan:{win._graph.gateway_id}->{SELF}")


# --- відмова й відновлення ------------------------------------------------------------------------
def test_gateway_failure_and_recovery(win):
    for _i in range(3):
        _cycle(win)
    assert not _events(win, EventType.LINK_DOWN, EventType.LINK_UP)
    for _i in range(2):
        _cycle(win, gateway=100, dns=100, external=100)
    assert _lan_link(win).state != LinkState.DOWN                  # ще не debounce_n вимірів
    _cycle(win, gateway=100, dns=100, external=100)
    assert _lan_link(win).state == LinkState.DOWN
    downs = _events(win, EventType.LINK_DOWN)
    assert len(downs) == 1 and downs[0].level == EventLevel.CRITICAL and "ev_gw_down" in downs[0].description
    # Без шлюзу інтернет не оцінюється - окремої «відмови WAN» немає
    assert win._graph.get_link(win._graph.wan_link_id()).state != LinkState.DOWN

    for _i in range(3):
        _cycle(win)
    assert _lan_link(win).state != LinkState.DOWN
    ups = _events(win, EventType.LINK_UP)
    assert len(ups) == 1 and "ev_gw_up" in ups[0].description


def test_wan_failure_only_when_gateway_answers(win):
    for _i in range(3):
        _cycle(win, dns=100, external=100)
    wan = win._graph.get_link(win._graph.wan_link_id())
    assert wan.state == LinkState.DOWN and _lan_link(win).state != LinkState.DOWN
    assert _events(win, EventType.LINK_DOWN)[0].obj_id == "wan"
    for _i in range(3):
        _cycle(win, dns=100, external=0)                            # одна з цілей відповідає - інтернет є
    assert wan.state != LinkState.DOWN
    assert any("ev_wan_up" in e.description for e in _events(win))


def test_load_does_not_hide_failure(win):
    for _i in range(3):
        _cycle(win, gateway=100, dns=100, external=100)
    link = _lan_link(win)
    win._graph.set_link_load(link.id, 1e6, 1e6)                     # дані інтерфейсу не скасовують відмову
    assert win._graph.get_link(link.id).state == LinkState.DOWN


def test_phone_hotspot_never_reports_gateway_failure(win):
    win._connection.hotspot = "android"
    for _i in range(4):
        _cycle(win, gateway=100)
    assert not _events(win, EventType.LINK_DOWN)


def test_event_engine_reachability_quiet_start():
    events = []
    engine = EventEngine(events.append, debounce_n=2)

    def make(up):
        return Event(level=EventLevel.INFO, event_type=EventType.LINK_UP if up else EventType.LINK_DOWN,
                     obj_id="x", description="")

    assert engine.check_reachability("x", True, make) is None
    assert engine.check_reachability("x", True, make) is True and events == []
    engine.check_reachability("x", False, make)
    assert engine.check_reachability("x", False, make) is False
    assert [e.event_type for e in events] == [EventType.LINK_DOWN]


def test_topology_draws_failure(qapp):
    from PySide6.QtCore import Qt

    from netops.gui.topology import EdgeItem, NodeItem

    a, b = Node(id="a", node_type=NodeType.ROUTER), Node(id="b", node_type=NodeType.PC)
    link = Link(id="a->b", src_id="a", dst_id="b", state=LinkState.DOWN)
    edge = EdgeItem(NodeItem(a, None), NodeItem(b, None), link)
    assert edge.pen().style() == Qt.PenStyle.DotLine
    assert edge.label_item().toPlainText() == "відмова"


# --- журнал подій ---------------------------------------------------------------------------------
def _event(level, etype, desc, ts=None, obj="o"):
    return Event(ts=ts or time.time(), level=level, event_type=etype, obj_id=obj, description=desc)


def test_events_tab_filters_and_search(qapp, db):
    old = time.time() - 3 * 86400
    db.insert_event(_event(EventLevel.CRITICAL, EventType.LINK_DOWN, encode_msg("ev_wan_down"), obj="wan"))
    db.insert_event(_event(EventLevel.INFO, EventType.NODE_DISCOVERED,
                           encode_msg("ev_device_new", name="Galaxy-S21", vendor="Samsung"), ts=old))
    db.insert_event(_event(EventLevel.WARNING, EventType.LATENCY,
                           encode_msg("ev_rtt_warn", target="dns", rtt="200", thr="150")))
    tab = EventsTab(db)
    assert len(tab.visible_events()) == 3                           # типово - 30 днів
    tab._cmb_level.setCurrentIndex(tab._cmb_level.findData("CRITICAL"))
    assert [e.obj_id for e in tab.visible_events()] == ["wan"]
    tab._reset_filters()
    tab._cmb_category.setCurrentIndex(tab._cmb_category.findData("device_new"))
    assert len(tab.visible_events()) == 1
    tab._cmb_period.setCurrentIndex(tab._cmb_period.findData("day"))
    assert tab.visible_events() == []                               # подія три дні тому
    tab._reset_filters()
    tab._search.setText("galaxy")                                   # пошук у перекладеному описі
    assert len(tab.visible_events()) == 1
    tab._search.setText("інтернет")
    assert [e.obj_id for e in tab.visible_events()] == ["wan"]
    assert "1" in tab._lbl_count.text() and "3" in tab._lbl_count.text()


def test_events_tab_new_event_respects_filter(qapp, db):
    tab = EventsTab(db)
    tab._cmb_level.setCurrentIndex(tab._cmb_level.findData("CRITICAL"))
    tab.add_event(_event(EventLevel.INFO, EventType.SYSTEM, "info"))
    tab.add_event(_event(EventLevel.CRITICAL, EventType.LINK_DOWN, "crit"))
    assert [e.description for e in tab.visible_events()] == ["crit"]
    tab._reset_filters()
    assert len(tab.visible_events()) == 2


def test_events_tab_clear_asks_and_deletes(qapp, db):
    db.insert_event(_event(EventLevel.INFO, EventType.SYSTEM, "x"))
    tab = EventsTab(db)
    tab.confirm_clear = lambda: False
    tab._clear()
    assert len(db.get_events(0)) == 1 and len(tab.visible_events()) == 1
    tab.confirm_clear = lambda: True
    tab._clear()
    assert db.get_events(0) == [] and tab.visible_events() == []


# --- панель стану ---------------------------------------------------------------------------------
def test_dashboard_network_state(win):
    for _i in range(3):
        _cycle(win, dns=100, external=100)                          # WAN у відмові
    win._db.insert_event(_event(EventLevel.WARNING, EventType.LATENCY, "w"))
    tab = win._tab_dashboard
    tab._capacity_bps["local"] = 1e8
    now = time.time()
    for i in range(5):
        win._db.insert_metric(Metric(id="local:all_ifaces", ts=now - 10 - i, rx_bps=5e7, tx_bps=1e6))
    state = tab.network_state()
    assert state["devices"] >= 1 and state["links"] >= 2
    assert state["faulty"] >= 1 and state["down"] == 1
    assert state["warnings"] >= 1 and state["critical"] >= 1
    assert state["avg_util"] == pytest.approx(50.0)
    assert not hasattr(tab, "_lbl_state")                           # окремого рядка стану більше немає
    util = tab._kpi_util.details()
    assert util[0] == "Утилізація" and any("Несправних каналів: 1" in line for line in util)
    assert any("відмов: 1" in line for line in util) and any("50" in line for line in util)
    assert any("Аварій" in line for line in tab._kpi_loss.details())


def test_kpi_cards_show_details_near_mouse(win):
    from PySide6.QtCore import QPoint

    tab = win._tab_dashboard
    tab.on_ping_metric(Metric(id="ping:gateway", rtt_ms=3.0, jitter_ms=0.5, loss_pct=0.0))
    tab.on_ping_metric(Metric(id="ping:external", rtt_ms=30.0, jitter_ms=2.0, loss_pct=0.0))
    rtt = tab._kpi_rtt.details()
    assert rtt[0] == "RTT" and any(line.startswith("Шлюз") for line in rtt) \
        and any(line.startswith("Інтернет") for line in rtt)
    tab.on_iface_metrics({"eth": Metric(id="iface:eth", rx_bps=8e6, tx_bps=1e6)})
    rx = tab._kpi_rx.details()
    assert rx[0] == "Прийом" and any("Локальний ПК" in line for line in rx)
    assert tab._kpi_dev.details()[0] == tab._kpi_dev._title_lbl.text()
    tab._kpi_rtt._show_details(QPoint(100, 100))
    popup = tab._kpi_rtt.popup()
    assert popup.isVisible() and popup.lines() == rtt and popup.width() > 50
    popup.hide()


def test_kpi_details_not_recomputed_on_mouse_move(win):
    """Рух мишки лише пересуває підказку: дані рахуються при наведенні й таймером раз на секунду."""
    from PySide6.QtCore import QEvent, QPoint, QPointF
    from PySide6.QtGui import QMouseEvent

    card = win._tab_dashboard._kpi_util
    calls = []
    card.set_details(lambda: calls.append(1) or ["Утилізація", "Зараз: 1%"])
    card._show_details(QPoint(100, 100))
    popup = card.popup()
    for i in range(50):
        pos = QPointF(10 + i, 10)
        card.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, pos, QPointF(200 + i, 200), Qt.MouseButton.NoButton,
                                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert len(calls) == 1 and popup.isVisible() and popup.x() > 200
    card._refresh_active()                                           # тік таймера
    assert len(calls) == 2
    card._hide_details()
    assert not popup.isVisible() and card._timer is not None and not card._timer.isActive()


def test_network_state_is_cached(win, monkeypatch):
    tab = win._tab_dashboard
    calls = []
    monkeypatch.setattr(tab._db, "count_events", lambda *a: calls.append(1) or {})
    for _i in range(5):
        tab.network_state()
    assert len(calls) == 1


def test_status_messages_go_to_journal(win):
    from PySide6.QtWidgets import QStatusBar

    assert not win.findChildren(QStatusBar)                                  # рядка стану немає
    win._lbl_status.setText("Знайдено 5 пристроїв у LAN")
    win._lbl_status.setText("Знайдено 5 пристроїв у LAN")                   # повтор не дублюється
    win._on_collector_error("Speed test unavailable")
    system = _events(win, EventType.SYSTEM)
    texts = [e.description for e in system]
    assert texts.count("Знайдено 5 пристроїв у LAN") == 1
    warn = [e for e in system if e.description == "Speed test unavailable"]
    assert warn and warn[0].level == EventLevel.WARNING
    assert win._tab_events.visible_events()[0].description == "Speed test unavailable"


def test_events_tab_date_range_and_time_search(qapp, db):
    from datetime import datetime

    from PySide6.QtCore import QDateTime

    ts1 = datetime(2026, 11, 28, 10, 15).timestamp()
    ts2 = datetime(2026, 11, 29, 18, 40).timestamp()
    db.insert_event(_event(EventLevel.INFO, EventType.SYSTEM, "first", ts=ts1))
    db.insert_event(_event(EventLevel.INFO, EventType.SYSTEM, "second", ts=ts2))
    tab = EventsTab(db)
    tab._events = db.get_events(0)                                  # фіксовані дати поза 30-денним вікном тесту
    tab._cmb_period.setCurrentIndex(tab._cmb_period.findData("custom"))
    assert all(not w.isHidden() for w in tab._range_widgets)
    tab._dt_from.setDateTime(QDateTime.fromSecsSinceEpoch(int(datetime(2026, 11, 29, 0, 0).timestamp())))
    tab._dt_to.setDateTime(QDateTime.fromSecsSinceEpoch(int(datetime(2026, 11, 29, 23, 59).timestamp())))
    assert [e.description for e in tab.visible_events()] == ["second"]
    tab._dt_from.setDateTime(QDateTime.fromSecsSinceEpoch(int(datetime(2026, 11, 28, 10, 15).timestamp())))
    tab._dt_to.setDateTime(QDateTime.fromSecsSinceEpoch(int(datetime(2026, 11, 28, 10, 15).timestamp())))
    assert [e.description for e in tab.visible_events()] == ["first"]          # хвилина включно
    tab._cmb_period.setCurrentIndex(tab._cmb_period.findData("custom"))
    tab._dt_from.setDateTime(QDateTime.fromSecsSinceEpoch(0))
    tab._dt_to.setDateTime(QDateTime.currentDateTime())
    tab._search.setText("29.11.2026 18:4")                          # пошук за датою й часом
    assert [e.description for e in tab.visible_events()] == ["second"]
    tab._search.setText("10:15")
    assert [e.description for e in tab.visible_events()] == ["first"]
    tab._reset_filters()
    assert all(w.isHidden() for w in tab._range_widgets)


# --- альтернативні маршрути й «що, якби» ----------------------------------------------------------
def _star_graph():
    g = NetworkGraph()
    g.set_gateway(GW)
    gw = g.gateway_id
    g.update_node(Node(id="hop:1", node_type=NodeType.HOP, state=NodeState.ONLINE))
    g.update_node(Node(id="internet", node_type=NodeType.INTERNET, state=NodeState.ONLINE))
    g.update_link(Link(id="w1", src_id=gw, dst_id="hop:1", link_type=LinkType.WAN, capacity_bps=1e8))
    g.update_link(Link(id="w2", src_id="hop:1", dst_id="internet", link_type=LinkType.WAN, capacity_bps=1e8))
    return g, gw


def test_alternative_paths_long_routes():
    g, gw = _star_graph()
    prev = "hop:1"
    for i in range(2, 12):                                          # 11 хопів - довше за старий cutoff 5
        g.update_node(Node(id=f"hop:{i}", node_type=NodeType.HOP))
        g.update_link(Link(id=f"h{i}", src_id=prev, dst_id=f"hop:{i}"))
        prev = f"hop:{i}"
    g.update_link(Link(id="last", src_id=prev, dst_id="internet"))
    assert len(g.alternative_paths(gw, "internet")) == 2
    assert g.alternative_paths("nope", "internet") == []


def test_single_route_recommendation():
    g, _gw = _star_graph()
    recs = RecommendationEngine(g).get_recommendations()
    assert any("один маршрут" in r for r in recs)


def test_what_if_node_backup_uplink():
    g, gw = _star_graph()
    before = g.network_summary()
    node_id = g.add_virtual_node("LTE", NodeType.ROUTER, gw, 1e9, uplink_bps=5e7)
    after = g.network_summary()
    assert (before["routes"], after["routes"]) == (1, 2)
    assert after["flow_bps"] == pytest.approx(before["flow_bps"] + 5e7)
    text = RecommendationEngine(g).what_if_node_text("LTE", before, after)
    assert "1 → 2" in text
    node = g.get_node(node_id)
    assert node.is_virtual and node_id.startswith("whatif:")
    assert not any("один маршрут" in r for r in RecommendationEngine(g).get_recommendations())
    assert g.clear_virtual() == 1 and g.get_node(node_id) is None
    assert g.network_summary() == before


def test_what_if_node_from_tab_not_saved(win, monkeypatch):
    tab = win._tab_recommendations
    changed = []
    tab.graph_changed.connect(lambda: changed.append(1))
    tab.ask_what_if_node = lambda candidates: {
        "name": "Mesh", "node_type": NodeType.ROUTER, "connect_to": candidates[0].id,
        "capacity_bps": 1e9, "uplink_bps": 0.0}
    tab._run_what_if_node()
    assert changed and win._graph.virtual_nodes()
    assert "Mesh" in tab._lbl_analysis_body.text()
    assert all(not n.id.startswith("whatif:") for n in win._db.get_all_nodes())
    from netops.gui.devices_tab import _lan_nodes
    assert all(not n.is_virtual for n in _lan_nodes(win._graph))
    tab._clear_what_if()
    assert not win._graph.virtual_nodes()


def test_detail_panel_shows_routes(qapp):
    from netops.gui.topology import NodeDetailPanel

    panel = NodeDetailPanel()
    panel.routes_fn = lambda node_id: [["a", "internet"]]
    panel.show_node(Node(id="a", node_type=NodeType.ROUTER))
    assert "Маршрутів до інтернету" in panel._detail_text.toPlainText()
    assert "без резерву" in panel._detail_text.toPlainText()


# --- інтервали в налаштуваннях --------------------------------------------------------------------
def test_intervals_applied_without_restart(win):
    s = win._settings
    s.set("interval_lan_scan_s", 120.0)
    s.set("interval_tracert_s", 600.0)
    s.set("interval_ping_s", 3.0)
    win._apply_runtime_settings()
    assert win._lan_scan_collector.interval_s == 120.0
    assert win._traceroute_collector.interval_s == 600.0 and win._ping_collector.interval_s == 3.0


def test_settings_tab_has_interval_fields(qapp):
    from netops.gui.settings_tab import SettingsTab

    tab = SettingsTab()
    tab._spn_lan.setValue(90)
    tab._spn_route.setValue(900)
    values = tab._collect()
    assert values["interval_lan_scan_s"] == 90.0 and values["interval_tracert_s"] == 900.0


# --- iperf3 і soak --------------------------------------------------------------------------------
def test_parse_iperf3_json():
    text = '{"end": {"sum_sent": {"bits_per_second": 4.2e7}, "sum_received": {"bits_per_second": 9.1e7}}}'
    assert parse_iperf3_json(text, reverse=True) == 9.1e7
    assert parse_iperf3_json(text, reverse=False) == 4.2e7
    with pytest.raises(Iperf3Error):
        parse_iperf3_json('{"error": "unable to connect to server"}', reverse=True)
    with pytest.raises(Iperf3Error):
        parse_iperf3_json("garbage", reverse=True)


def test_find_iperf3(tmp_path, monkeypatch):
    exe = tmp_path / "iperf3.exe"
    exe.write_bytes(b"")
    assert find_iperf3(str(exe)) == str(exe)
    assert find_iperf3(str(tmp_path / "missing.exe")) is None
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert find_iperf3("") is None


def test_speedtest_uses_iperf3_when_configured(monkeypatch):
    import netops.collectors.speedtest as st

    Settings.instance().set("iperf3_server", "iperf.local:5201")
    monkeypatch.setattr(st, "find_iperf3", lambda path: "iperf3.exe")
    calls = []
    monkeypatch.setattr(st, "run_iperf3", lambda exe, server, reverse: calls.append(reverse) or (9e7 if reverse else 4e7))
    collector = st.SpeedtestCollector()
    collector._running = True
    results = []
    collector.result_ready.connect(results.append)
    collector.collect()
    assert calls == [True, False]
    assert results == [{"bps": 9e7, "upload_bps": 4e7, "method": "iperf3"}]


def test_soak_summary():
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent / "tools"))
    import soak

    rows = [{"elapsed_s": 60, "cpu_pct": 50.0, "rss_mb": 500.0}]            # розігрів - не враховується
    rows += [{"elapsed_s": 120 + i * 60, "cpu_pct": 2.0, "rss_mb": 150.0 + i} for i in range(10)]
    s = soak.summarize(rows)
    assert s["samples"] == 10 and s["cpu_avg"] == pytest.approx(2.0) and s["ok"]
    leak = [{"elapsed_s": 120 + i * 60, "cpu_pct": 2.0, "rss_mb": 150.0 + i * 10} for i in range(10)]
    assert not soak.summarize(leak)["ok"]
