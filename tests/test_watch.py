"""Стеження за пристроями (0.7.0): колектор, пороги движка сповіщень, цілі й уявні вузли графа."""
import json
import threading
from types import SimpleNamespace

import pytest

import netops.collectors.watch as watch_module
from netops.analysis.graph import WATCH_LIMIT, NetworkGraph
from netops.collectors.ping import PingCollector
from netops.collectors.watch import WatchCollector
from netops.core.database import Database
from netops.core.event_engine import EventEngine
from netops.core.models import EventLevel, EventType, Metric, Node, NodeState, NodeType

GW, PC = "AA:00:00:00:00:01", "AA:00:00:00:00:02"
A, B = "AA:00:00:00:00:0A", "AA:00:00:00:00:0B"
GW_IP, A_IP, B_IP = "192.168.0.1", "192.168.0.10", "192.168.0.11"
OK, SILENT = (5.0, 0.0, [4.0, 5.0, 6.0]), (None, 100.0, [])


# --- WatchCollector -----------------------------------------------------------------------------------
@pytest.fixture
def net(monkeypatch):
    """Підмінена мережа: ping - {ip: відповідь _ping}, arp - {ip: MAC}; arp_calls - кого питали через ARP."""
    state = SimpleNamespace(ping={}, arp={}, arp_calls=[])

    def send_arp(ip, *_args):
        state.arp_calls.append(ip)
        return state.arp.get(ip)

    monkeypatch.setattr(PingCollector, "_ping", lambda self, ip: state.ping.get(ip, SILENT))
    monkeypatch.setattr(watch_module, "_send_arp", send_arp)
    return state


@pytest.fixture
def collector():
    """Колектор без потоку: цикл викликає сам тест."""
    c = WatchCollector()
    c._running = True
    c.results = []
    c.result_ready.connect(c.results.append)
    return c


def _cycle(collector):
    collector.results.clear()
    collector.collect()
    return {r.mac: r for r in collector.results}


def test_icmp_reply_gives_metric(net, collector):
    net.ping[A_IP] = OK
    collector.set_watch({A: A_IP})
    result = _cycle(collector)[A]
    assert result.reachable is True
    assert (result.metric.id, result.metric.rtt_ms, result.metric.loss_pct) == (f"ping:{A}", 5.0, 0.0)
    assert result.metric.jitter_ms is not None


def test_silent_on_ping_but_arp_same_mac_is_present_without_metric(net, collector):
    net.arp[A_IP] = A
    collector.set_watch({A: A_IP})
    result = _cycle(collector)[A]
    assert result.reachable is True and result.metric is None


@pytest.mark.parametrize("arp_answer", [None, B])
def test_no_ping_and_no_own_arp_is_unreachable(net, collector, arp_answer):
    net.arp[A_IP] = arp_answer            # ніхто або вже інший пристрій на цій адресі
    collector.set_watch({A: A_IP})
    result = _cycle(collector)[A]
    assert result.reachable is False and result.metric is None


def test_device_that_once_replied_gets_full_loss(net, collector):
    net.ping[A_IP] = OK
    collector.set_watch({A: A_IP})
    _cycle(collector)
    net.ping[A_IP] = SILENT
    result = _cycle(collector)[A]
    assert result.reachable is False
    assert (result.metric.rtt_ms, result.metric.loss_pct) == (None, 100.0)
    net.arp[A_IP] = A                     # ARP є - пристрій у мережі, але втрати справжні
    result = _cycle(collector)[A]
    assert result.reachable is True and result.metric.loss_pct == 100.0


def test_replied_in_previous_session_counts_loss_at_once(net, collector):
    collector.set_watch({A: A_IP, B: B_IP}, replied=[A])
    results = _cycle(collector)
    assert results[A].metric.loss_pct == 100.0
    assert results[B].metric is None


def test_empty_ip_is_unreachable_and_nothing_is_sent(net, collector, monkeypatch):
    pinged = []
    monkeypatch.setattr(PingCollector, "_ping", lambda self, ip: pinged.append(ip) or OK)
    collector.set_watch({A: ""}, replied=[A])
    result = _cycle(collector)[A]
    assert result.reachable is False and result.metric is None
    assert pinged == [] and net.arp_calls == []


def test_ping_reply_takes_precedence_over_arp(net, collector):
    net.ping[A_IP], net.arp[A_IP] = OK, B
    collector.set_watch({A: A_IP})
    assert _cycle(collector)[A].reachable is True
    assert net.arp_calls == []


def test_devices_are_checked_in_parallel(net, collector, monkeypatch):
    targets = {f"AA:00:00:00:01:{i:02X}": f"192.168.0.{100 + i}" for i in range(WATCH_LIMIT)}
    barrier = threading.Barrier(len(targets), timeout=10)    # пройде лише тоді, коли всі ping одночасно

    def ping(self, ip):
        barrier.wait()
        return OK

    monkeypatch.setattr(PingCollector, "_ping", ping)
    collector.set_watch(targets)
    results = _cycle(collector)
    assert set(results) == set(targets) and all(r.reachable for r in results.values())


def test_set_watch_replaces_targets_and_wakes_only_for_new(net, collector):
    collector.set_watch({A: A_IP})
    assert collector._wake.is_set()
    collector._wake.clear()
    collector.set_watch({A: B_IP})                           # змінилась лише адреса
    assert collector.targets == {A: B_IP} and not collector._wake.is_set()
    collector.set_watch({B: B_IP})
    assert collector._wake.is_set() and set(_cycle(collector)) == {B}
    collector.set_watch({})
    assert _cycle(collector) == {}


def test_target_removed_during_check_is_not_reported(net, collector, monkeypatch):
    def ping(self, ip):
        self.set_watch({})
        return OK

    collector.set_watch({A: A_IP})
    monkeypatch.setattr(PingCollector, "_ping", ping)
    assert _cycle(collector) == {}


def test_start_without_targets_does_not_pick_default_ones(net, monkeypatch):
    c = WatchCollector(interval_s=0.01)
    monkeypatch.setattr(c, "start", lambda: None)            # без потоку
    c.start_collecting()
    assert c.collecting and c.targets == {}


# --- EventEngine ----------------------------------------------------------------------------------------
@pytest.fixture
def engine():
    events = []
    e = EventEngine(on_event=events.append, debounce_n=2)
    e.events = events
    return e


def _feed(engine, times=2, rtt=None, loss=None, **kwargs):
    engine.events.clear()
    for _i in range(times):
        engine.check_metric(Metric(id=f"ping:{A}", rtt_ms=rtt, loss_pct=loss), **kwargs)
    return list(engine.events)


def _params(event):
    return json.loads(event.description[len("msg:"):])


def test_metric_event_has_device_name_and_object(engine):
    [event] = _feed(engine, rtt=200, name="Принтер", obj_id=A)
    assert (event.obj_id, event.event_type, event.level) == (A, EventType.LATENCY, EventLevel.WARNING)
    assert _params(event) == {"k": "ev_rtt_warn", "p": {"target": "Принтер", "rtt": "200", "thr": "150"}}


def test_own_rtt_threshold_replaces_both_common(engine):
    assert _feed(engine, rtt=900, rtt_warn_ms=1000) == []    # вище спільного критичного, нижче власного
    [event] = _feed(engine, rtt=5000, rtt_warn_ms=1000)
    assert event.level == EventLevel.WARNING and _params(event)["p"]["thr"] == "1000"
    [event] = _feed(engine, rtt=20, rtt_warn_ms=1000)
    assert event.level == EventLevel.INFO and _params(event)["k"] == "ev_rtt_ok"


def test_own_threshold_may_be_lower_than_common(engine):
    [event] = _feed(engine, rtt=30, rtt_warn_ms=20)
    assert event.level == EventLevel.WARNING


def test_own_loss_threshold_replaces_both_common(engine):
    assert _feed(engine, loss=40, loss_warn_pct=50) == []
    [event] = _feed(engine, loss=100, loss_warn_pct=50)
    assert (event.event_type, event.level) == (EventType.LOSS, EventLevel.WARNING)
    assert _params(event)["p"]["thr"] == "50"


def test_own_rtt_threshold_leaves_loss_common(engine):
    [event] = _feed(engine, rtt=900, loss=20, rtt_warn_ms=1000)
    assert (event.event_type, event.level) == (EventType.LOSS, EventLevel.CRITICAL)


def test_check_metric_without_new_arguments_is_unchanged(engine):
    [event] = _feed(engine, rtt=200)
    assert event.obj_id == f"ping:{A}" and event.level == EventLevel.WARNING
    assert _params(event)["p"] == {"target": A, "rtt": "200", "thr": "150"}
    [event] = _feed(engine, rtt=500)
    assert event.level == EventLevel.CRITICAL and _params(event)["p"]["thr"] == "400"
    [event] = _feed(engine, loss=5)
    assert event.level == EventLevel.WARNING and _params(event)["p"]["thr"] == "3"
    assert _feed(engine, times=1, loss=100) == []            # дебаунсинг
    assert _feed(engine, times=5, loss=5) == []              # той самий рівень не повторюється


def test_forget_starts_counting_again(engine):
    assert len(_feed(engine, rtt=200, loss=5)) == 2
    assert _feed(engine, rtt=200, loss=5) == []
    engine.forget(f"ping:{A}")
    assert _feed(engine, times=1, rtt=200, loss=5) == []
    assert len(_feed(engine, times=1, rtt=200, loss=5)) == 2


def test_forget_reachability_only_of_given_objects(engine):
    make = lambda up: None                                   # noqa: E731
    for _i in range(2):
        engine.check_reachability(f"watch:{A}", False, make)
        engine.check_reachability(f"watch:{B}", False, make)
    engine.forget(f"watch:{A}", "невідомий")
    assert engine.reachability(f"watch:{A}") is None
    assert engine.reachability(f"watch:{B}") is False


# --- граф: стеження ---------------------------------------------------------------------------------------
@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "watch.db") as database:
        yield database


def _node(mac, ip, **extra):
    return Node(id=mac, mac=mac, ip=ip, node_type=NodeType.PC, state=NodeState.ONLINE, extra=extra)


def _lan():
    return [_node(GW, GW_IP, is_gateway=True), _node(PC, "192.168.0.2", is_self=True),
            _node(A, A_IP), _node(B, B_IP)]


@pytest.fixture
def graph(db):
    g = NetworkGraph(db)
    g.build_topology_from_lan(_lan(), GW_IP)
    return g


def test_set_watched_is_saved_and_cancelled(graph, db):
    assert graph.set_watched(A, True).id == A
    assert graph.is_watched(A) and not graph.is_watched(B)
    assert graph.watch_targets() == {A: A_IP}
    assert NetworkGraph(db)._overrides[A].watched is True    # переживає перезапуск
    graph.set_watched(A, False)
    assert graph.watch_targets() == {} and db.get_device_override(A) is None


def test_cancelled_watch_keeps_other_overrides(graph, db):
    graph.set_custom_name(A, "Принтер")
    graph.set_watched(A, True)
    graph.set_watched(A, False)
    assert db.get_device_override(A).custom_name == "Принтер"


def test_this_pc_and_non_lan_nodes_cannot_be_watched(graph):
    for node_id in (PC, "internet", "немає"):
        assert graph.can_watch(node_id) is False
        assert graph.set_watched(node_id, True) is None
    assert graph.watch_targets() == {}
    assert graph.can_watch(GW) is True


def test_watch_limit(graph):
    macs = [f"AA:00:00:00:01:{i:02X}" for i in range(WATCH_LIMIT)]
    graph.build_topology_from_lan([_node(m, f"192.168.0.{100 + i}") for i, m in enumerate(macs)], GW_IP)
    assert all(graph.set_watched(m, True) for m in macs)
    assert graph.can_watch(A) is False and graph.set_watched(A, True) is None
    assert graph.can_watch(macs[0]) is True                  # за ним уже стежать
    saved = graph.set_overrides(A, name="Ноутбук", node_type=None, notes="", trusted=True, watch={"watched": True})
    assert saved.display_name() == "Ноутбук" and not graph.is_watched(A)
    graph.set_watched(macs[0], False)
    assert graph.set_watched(A, True) is not None
    assert len(graph.watch_targets()) == WATCH_LIMIT


def test_address_taken_by_another_device_is_empty(graph):
    graph.set_watched(A, True)
    graph.build_topology_from_lan([_node(B, A_IP)], GW_IP)   # DHCP віддав адресу A пристрою B
    assert graph.address_of(A) == "" and graph.address_of(B) == A_IP
    assert graph.watch_targets() == {A: ""}
    graph.build_topology_from_lan([_node(A, "192.168.0.50")], GW_IP)
    assert graph.watch_targets() == {A: "192.168.0.50"}
    assert graph.address_of("немає") == "" and graph.address_of("internet") == ""


def test_unknown_nodes_without_trusted_gateway_and_this_pc(graph):
    c = "AA:00:00:00:00:0C"
    graph.build_topology_from_lan([_node(c, "192.168.0.12")], GW_IP)
    graph.get_node(A).last_seen, graph.get_node(B).last_seen, graph.get_node(c).last_seen = 100, 300, 200
    assert [n.id for n in graph.unknown_nodes()] == [B, c, A]
    graph.mark_node_offline(B)
    assert [n.id for n in graph.unknown_nodes()] == [c, A, B]    # онлайн - першими
    graph.set_trusted(c, True)
    assert [n.id for n in graph.unknown_nodes()] == [A, B]


# --- граф: зміна адреси роутера ------------------------------------------------------------------------------
def test_change_gateway_moves_client_links(graph):
    graph.apply_router_clients([{"mac": A, "port_name": "LAN1", "medium": "wired"}])
    assert graph.get_link(f"fdb:{GW}->{A}") is not None
    graph.change_gateway(B_IP)
    assert (graph.gateway_id, graph.gateway_ip) == (B, B_IP)
    assert {(lk.src_id, lk.dst_id) for lk in graph.get_all_links()} == {(B, GW), (B, PC), (B, A)}
    assert graph.get_node(GW) is not None                    # старий роутер лишається пристроєм


def test_change_gateway_removes_old_placeholder():
    g = NetworkGraph()
    g.build_topology_from_lan([_node(A, A_IP)], GW_IP)
    assert g.gateway_id == f"ip:{GW_IP}"
    g.change_gateway("192.168.0.254")
    assert g.gateway_id == "ip:192.168.0.254"
    assert g.get_node(f"ip:{GW_IP}") is None and g.node_id_for_ip(GW_IP) is None
    assert g.find_link(g.gateway_id, A) is not None


def test_change_gateway_to_same_address_keeps_links(graph):
    graph.apply_router_clients([{"mac": A, "port_name": "LAN1", "medium": "wired"}])
    before = {lk.id for lk in graph.get_all_links()}
    graph.change_gateway(GW_IP)
    assert {lk.id for lk in graph.get_all_links()} == before


# --- граф: уявні вузли «що, якби» ------------------------------------------------------------------------------
def _parents(graph, node_id):
    return [lk.src_id for lk in graph.get_all_links() if lk.dst_id == node_id]


def test_virtual_nodes_survive_restart(graph, db):
    lte = graph.add_virtual_node("LTE", NodeType.ROUTER, GW, 1e9, uplink_bps=5e7)
    mesh = graph.add_virtual_node("Mesh", NodeType.SWITCH, A, 3e8)
    leaf = graph.add_virtual_node("", NodeType.PC, mesh, 1e8)     # приєднаний до іншого уявного
    assert db.get_all_nodes() == []                          # не серед справжніх пристроїв

    g = NetworkGraph(db)
    g.restore_from_db()
    g.build_topology_from_lan(_lan(), GW_IP)
    assert [n.id for n in g.virtual_nodes()] == [lte, mesh, leaf]
    assert (_parents(g, lte), _parents(g, mesh), _parents(g, leaf)) == ([GW], [A], [mesh])
    assert g.get_node(lte).hostname == "LTE" and g.get_node(mesh).node_type == NodeType.SWITCH
    assert g.find_link(GW, lte).capacity_bps == 1e9
    assert g.find_link(lte, "internet").capacity_bps == 5e7
    assert g.add_virtual_node("Ще", NodeType.PC, GW, 1e8) not in (lte, mesh, leaf)


def test_virtual_node_waits_at_gateway_for_missing_device(graph, db):
    mesh = graph.add_virtual_node("Mesh", NodeType.SWITCH, A, 3e8)
    g = NetworkGraph(db)
    g.restore_from_db()
    assert g.virtual_nodes() == []                           # приєднати ще нема до чого
    g.set_gateway(GW_IP)
    assert _parents(g, mesh) == [f"ip:{GW_IP}"]
    g.build_topology_from_lan(_lan(), GW_IP)
    assert _parents(g, mesh) == [A]


def test_virtual_node_follows_gateway(graph):
    lte = graph.add_virtual_node("LTE", NodeType.ROUTER, GW, 1e9)
    graph.change_gateway("192.168.0.254")
    assert _parents(graph, lte) == ["ip:192.168.0.254"]
    new_gw = "AA:00:00:00:00:FE"                             # адреса-заглушка стала MAC
    graph.build_topology_from_lan([_node(new_gw, "192.168.0.254")], "192.168.0.254")
    assert _parents(graph, lte) == [new_gw]


def test_clear_virtual_is_final(graph, db):
    links = {lk.id for lk in graph.get_all_links()}
    graph.add_virtual_node("LTE", NodeType.ROUTER, GW, 1e9, uplink_bps=5e7)
    graph.add_virtual_node("Mesh", NodeType.ROUTER, A, 1e9)
    assert graph.clear_virtual() == 2
    assert graph.virtual_nodes() == [] and {lk.id for lk in graph.get_all_links()} == links
    graph.build_topology_from_lan(_lan(), GW_IP)             # наступний скан їх не повертає
    assert graph.virtual_nodes() == [] and db.get_virtual_nodes() == []
    g = NetworkGraph(db)
    g.restore_from_db()
    g.set_gateway(GW_IP)
    assert g.virtual_nodes() == [] and g.clear_virtual() == 0
