"""Звіт за період: час онлайн, нові пристрої, події, середні RTT/втрати; HTML з вбудованим SVG, CSV;
колонка «Онлайн, 7 днів» на сторінці «Пристрої»; пороги затримки й втрат в EventEngine."""
import sys
import time

import pytest
from PySide6.QtWidgets import QApplication

from netops.analysis.graph import NetworkGraph
from netops.analysis.report import build_period_report, export_period_csv, export_period_html
from netops.core.database import Database
from netops.core.event_engine import EventEngine
from netops.core.messages import encode_msg, render_msg
from netops.core.models import Event, EventLevel, EventType, Metric, Node, NodeState, NodeType

NOW = time.time()
A, B = "AA:00:00:00:00:0A", "AA:00:00:00:00:0B"


@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "report.db") as database:
        yield database


@pytest.fixture
def graph(db):
    g = NetworkGraph(db)
    g.build_topology_from_lan([
        Node(id=A, node_type=NodeType.PHONE, mac=A, ip="192.168.0.10", hostname="phone<script>",
             state=NodeState.ONLINE),
        Node(id=B, node_type=NodeType.TV, mac=B, ip="192.168.0.11", hostname="tv", state=NodeState.ONLINE),
    ])
    return g


def test_period_report_collects_uptime_events_and_ping(db, graph):
    db.update_presence({A}, ts=NOW - 2 * 86400)
    db.update_presence(set(), ts=NOW - 86400)              # A був онлайн рівно добу з тижня
    db.insert_event(Event(ts=NOW - 3600, level=EventLevel.INFO, event_type=EventType.NODE_DISCOVERED,
                          obj_id=B, description=encode_msg("ev_device_new", name="tv", vendor="")))
    db.insert_event(Event(ts=NOW - 60, level=EventLevel.WARNING, event_type=EventType.LATENCY, obj_id="ping:dns",
                          description="x"))
    for rtt in (10.0, 30.0):
        db.insert_metric(Metric(id="ping:gateway", ts=NOW - 100, rtt_ms=rtt, loss_pct=0.0))

    rep = build_period_report(db, graph, days=7, now=NOW)
    by_id = {d.node_id: d for d in rep.devices}
    assert by_id[A].online_s == pytest.approx(86400)
    assert by_id[A].share_pct == pytest.approx(100 / 7)
    assert by_id[B].online_s == 0
    assert [name for _ts, name in rep.new_devices] == ["tv"]
    assert rep.event_counts == {"INFO": 1, "WARNING": 1}
    gateway = rep.ping[0]
    assert gateway[1] == pytest.approx(20.0) and gateway[3] == 2
    assert rep.ping[1][3] == 0                              # DNS без вимірів


def test_period_html_is_self_contained_and_escaped(db, graph, tmp_path):
    db.update_presence({A}, ts=NOW - 3600)
    path = export_period_html(tmp_path / "week.html", build_period_report(db, graph, days=7, now=NOW))
    text = path.read_text(encoding="utf-8")
    assert "<svg" in text and "<script>" not in text and "phone&lt;script&gt;" in text
    assert "http://" not in text.replace("http://www.w3.org/2000/svg", "")   # жодних зовнішніх ресурсів


def test_period_csv(db, graph, tmp_path):
    db.update_presence({A}, ts=NOW - 7200)
    files = export_period_csv(tmp_path, build_period_report(db, graph, days=30, now=NOW))
    lines = files[0].read_text(encoding="utf-8-sig").splitlines()
    assert files[0].name == "uptime_30d.csv" and len(lines) == 3
    assert lines[1].split(";")[3] == "2.00"                # години онлайн, від більшого до меншого


def test_devices_tab_shows_and_sorts_week_uptime(db, graph):
    QApplication.instance() or QApplication(sys.argv)
    from netops.gui.devices_tab import _COLUMNS, DevicesTab

    db.update_presence({B}, ts=time.time() - 5400)
    tab = DevicesTab(graph, db=db)
    col = _COLUMNS.index("online_7d")
    from PySide6.QtCore import Qt
    tab._proxy.sort(col, Qt.SortOrder.DescendingOrder)
    top = tab._proxy.index(0, col)
    assert tab._proxy.data(top) == "1 год 30 хв"
    assert tab._model.node_at(tab._proxy.mapToSource(top).row()).id == B


def test_latency_and_loss_events_with_quiet_initial_ok():
    events = []
    engine = EventEngine(on_event=events.append, debounce_n=2, rtt_warn_ms=100, rtt_crit_ms=300,
                         loss_warn_pct=5, loss_crit_pct=20)
    for _i in range(3):
        engine.check_metric(Metric(id="ping:gateway", rtt_ms=20.0, loss_pct=0.0))
    assert events == []                                    # стабільна норма - без подій
    for _i in range(2):
        engine.check_metric(Metric(id="ping:gateway", rtt_ms=350.0, loss_pct=25.0))
    assert [(e.event_type, e.level) for e in events] == [
        (EventType.LATENCY, EventLevel.CRITICAL), (EventType.LOSS, EventLevel.CRITICAL)]
    for _i in range(2):
        engine.check_metric(Metric(id="ping:gateway", rtt_ms=20.0, loss_pct=0.0))
    assert [e.level for e in events[2:]] == [EventLevel.INFO, EventLevel.INFO]   # повернення до норми
    assert render_msg(events[0].description) == "КРИТИЧНА затримка до шлюзу: 350 мс > 300 мс"


def test_unreachable_target_graded_by_loss_only():
    events = []
    engine = EventEngine(on_event=events.append, debounce_n=1)
    engine.check_metric(Metric(id="ping:external", rtt_ms=None, loss_pct=100.0))
    assert [e.event_type for e in events] == [EventType.LOSS]
