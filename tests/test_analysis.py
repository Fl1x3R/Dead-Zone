"""
Тести аналізу: навантаження каналів, вузьке місце (min-cut), режим «що, якби», рекомендації (F-2.3, F-5.x).
Граф будується без БД (db=None), тому тести не торкаються data/netops.db.
"""
from netops.analysis.graph import NetworkGraph
from netops.analysis.recommendations import RecommendationEngine
from netops.core.models import LinkState, Node, NodeState, NodeType
from netops.i18n import set_language

GW_MAC = "AA:BB:CC:00:00:01"
PC_MAC = "AA:BB:CC:00:00:02"
HOP1 = "10.0.0.1"
HOP2 = "8.8.8.8"


def _network() -> NetworkGraph:
    g = NetworkGraph()
    g.build_topology_from_lan(
        [
            Node(id=GW_MAC, node_type=NodeType.ROUTER, ip="192.168.1.1", mac=GW_MAC,
                 state=NodeState.ONLINE, extra={"is_gateway": True}),
            Node(id=PC_MAC, node_type=NodeType.PC, ip="192.168.1.10", mac=PC_MAC,
                 state=NodeState.ONLINE, extra={"is_self": True, "iface": "Wi-Fi"}),
        ],
        gateway_ip="192.168.1.1",
    )
    paths = {
        "8.8.8.8": [
            Node(id=HOP1, node_type=NodeType.HOP, ip=HOP1,
                 extra={"hop": 1, "rtt_ms": 5.0, "target": "8.8.8.8"}),
            Node(id=HOP2, node_type=NodeType.HOP, ip=HOP2,
                 extra={"hop": 2, "rtt_ms": 12.0, "target": "8.8.8.8"}),
        ]
    }
    g.build_topology_from_paths(paths, gateway_ip="192.168.1.1")
    return g


def test_wan_link_points_to_internet():
    g = _network()
    wan = g.wan_link_id()
    assert wan is not None
    assert wan.endswith("->internet")


def test_min_cut_finds_wan_bottleneck():
    g = _network()
    g.set_link_capacity(g.wan_link_id(), 100e6)
    value, cut = g.min_cut_to_internet()
    assert value == 100e6
    assert any(v == "internet" for _u, v in cut)


def test_min_cut_unknown_capacity_returns_none():
    g = _network()  # жодної відомої ємності
    value, _cut = g.min_cut_to_internet()
    assert value is None


def test_set_link_load_sets_state_by_threshold():
    g = _network()
    wan = g.wan_link_id()
    g.set_link_capacity(wan, 100e6)
    g.set_link_load(wan, 0, 80e6, warn_pct=70, crit_pct=90)
    assert g.get_link(wan).state == LinkState.WARNING
    g.set_link_load(wan, 0, 95e6, warn_pct=70, crit_pct=90)
    assert g.get_link(wan).state == LinkState.CRITICAL
    g.set_link_load(wan, 0, 10e6, warn_pct=70, crit_pct=90)
    assert g.get_link(wan).state == LinkState.OK


def test_what_if_parallel_link_doubles_flow():
    g = _network()
    wan = g.wan_link_id()
    link = g.get_link(wan)
    g.set_link_capacity(wan, 100e6)
    result = g.what_if_add_parallel(link.src_id, link.dst_id, 100e6)
    assert result["flow_before_bps"] == 100e6
    assert result["flow_after_bps"] == 200e6
    # Граф не змінився
    assert g.get_link(wan).capacity_bps == 100e6


def test_recommendations_report_overload_with_effect():
    g = _network()
    wan = g.wan_link_id()
    g.set_link_capacity(wan, 100e6)
    g.set_link_load(wan, 0, 95e6)
    recs = RecommendationEngine(g).get_recommendations()
    assert any("завантаження 95%" in r for r in recs)
    assert any("до інтернету" in r for r in recs)
    set_language("en")
    recs_en = RecommendationEngine(g).get_recommendations()
    assert any("utilization 95%" in r for r in recs_en)
    assert not any("завантаження" in r for r in recs_en)


def test_what_if_text_mentions_both_utilizations():
    g = _network()
    wan = g.wan_link_id()
    g.set_link_capacity(wan, 100e6)
    g.set_link_load(wan, 0, 50e6)
    link = g.get_link(wan)
    text = RecommendationEngine(g).what_if_text(link.src_id, link.dst_id, 100e6)
    assert "50%" in text
    assert "→" in text
    set_language("en")
    text_en = RecommendationEngine(g).what_if_text(link.src_id, link.dst_id, 100e6)
    assert "Current load" in text_en and "Мбіт" not in text_en


def test_bottlenecks_returns_list_of_nodes():
    g = _network()
    result = g.bottlenecks()
    assert isinstance(result, list)
