"""NetworkGraph: пріоритет перевизначень користувача, «свій» пристрій, м'яка підказка про збіг."""
import pytest

from netops.analysis.graph import NetworkGraph
from netops.core.database import Database
from netops.core.models import Node, NodeState, NodeType

MAC = "AA:00:00:00:00:02"


@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "overrides.db") as database:
        yield database


def _scan(**changes):
    data = dict(id=MAC, node_type=NodeType.PHONE, ip="192.168.0.9", mac=MAC, vendor="Samsung",
                hostname="galaxy-a52", state=NodeState.ONLINE, extra={})
    data.update(changes)
    return Node(**data)


def test_custom_type_wins_over_scanner_heuristic_and_can_be_reverted(db):
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([_scan()])
    assert graph.get_node(MAC).node_type == NodeType.PHONE

    graph.set_custom_type(MAC, NodeType.IOT)
    assert graph.get_node(MAC).node_type == NodeType.IOT

    graph.build_topology_from_lan([_scan()])          # повторний скан не змінює перевизначений тип
    assert graph.get_node(MAC).node_type == NodeType.IOT

    graph.set_custom_type(MAC, None)                  # скасування повертає тип сканера
    assert graph.get_node(MAC).node_type == NodeType.PHONE


def test_overrides_survive_db_reload_and_apply_to_restored_offline_node(db):
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([_scan()])
    graph.set_overrides(MAC, name="Телефон мами", node_type=NodeType.IOT, notes="кухня", trusted=True)
    db.upsert_node(graph.get_node_for_storage(MAC))

    restarted = NetworkGraph(db)
    restarted.restore_from_db()
    node = restarted.get_node(MAC)
    assert node.display_name() == "Телефон мами" and node.node_type == NodeType.IOT
    assert restarted.is_trusted(MAC) is True
    assert restarted.get_override(MAC).notes == "кухня"


def test_storage_node_has_no_user_overrides(db):
    """У таблицю nodes пишуться дані сканера; назва/тип/нотатки/довіра - лише в device_overrides."""
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([_scan(extra={"model": "SM-A525F"})])
    graph.set_overrides(MAC, name="Телефон мами", node_type=NodeType.IOT, notes="кухня", trusted=True)

    stored = graph.get_node_for_storage(MAC)
    assert stored.node_type == NodeType.PHONE
    assert stored.extra == {"model": "SM-A525F"}
    assert stored.display_name() == "galaxy-a52"


def test_cleared_custom_type_does_not_stick_after_restart(db):
    """Скасований власний тип не повертається з БД після перезапуску, навіть якщо сканер дає UNKNOWN."""
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([_scan()])
    graph.set_custom_type(MAC, NodeType.IOT)
    db.upsert_node(graph.get_node_for_storage(MAC))

    restarted = NetworkGraph(db)
    restarted.restore_from_db()
    restarted.set_custom_type(MAC, None)
    restarted.build_topology_from_lan([_scan(node_type=NodeType.UNKNOWN)])
    assert restarted.get_node(MAC).node_type == NodeType.PHONE


def test_non_lan_and_macless_nodes_cannot_be_overridden(db):
    graph = NetworkGraph(db)
    graph.set_gateway("192.168.0.1")                  # створює вузол «ip:...» (без MAC) і «Інтернет»
    assert graph.can_rename("internet") is False
    assert graph.can_rename("ip:192.168.0.1") is False
    assert graph.set_custom_name("internet", "x") is None
    assert graph.set_trusted("ip:192.168.0.1", True) is None


def test_mark_all_known_as_trusted_skips_already_trusted_and_non_lan(db):
    other = "AA:00:00:00:00:03"
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([_scan(), _scan(id=other, mac=other, ip="192.168.0.10")])
    graph.set_trusted(MAC, True)

    marked = graph.mark_all_known_as_trusted()
    assert marked == [other]
    assert graph.is_trusted(MAC) is True and graph.is_trusted(other) is True


def test_possible_match_hints_without_merging_nodes(db):
    old_mac = "AA:00:00:00:00:04"
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([_scan(id=old_mac, mac=old_mac, vendor="Private address",
                                         hostname="galaxy-a52", node_type=NodeType.PHONE)])
    graph.build_topology_from_lan([], count_misses=True)   # пристрій зникає -> offline (гістерезис 3 скани)
    for _ in range(3):
        graph.build_topology_from_lan([])

    new_mac = "7E:00:00:00:00:05"   # інший MAC (приватна адреса змінилась), те саме ім'я й тип
    graph.build_topology_from_lan([_scan(id=new_mac, mac=new_mac, vendor="Private address",
                                         hostname="galaxy-a52", node_type=NodeType.PHONE)])
    assert graph.possible_match(new_mac) == old_mac
    assert graph.get_node(old_mac).id != graph.get_node(new_mac).id   # вузли не злиті

    assert graph.possible_match(old_mac) is None               # підказка лише для щойно виявленого
