"""Модель у звітах, завантаження без SHA256 заборонене."""
import csv
import sys

import pytest
from PySide6.QtWidgets import QApplication

from netops.analysis.graph import NetworkGraph
from netops.analysis.report import export_csv, export_html
from netops.core.database import Database
from netops.core.models import Node, NodeState, NodeType


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def _graph_with_tv():
    graph = NetworkGraph()
    graph.update_node(Node(id="AA:00:00:00:00:09", node_type=NodeType.TV, ip="192.168.0.20",
                           mac="AA:00:00:00:00:09", vendor="Sony", hostname="living-room",
                           state=NodeState.ONLINE, extra={"model": "BRAVIA 4K"}))
    return graph


def test_csv_report_has_model_column(tmp_path):
    with Database(tmp_path / "r.db") as db:
        export_csv(tmp_path / "out", _graph_with_tv(), db)
    with (tmp_path / "out" / "nodes.csv").open(encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh, delimiter=";"))
    header, body = rows[0], rows[1]
    # заголовки перекладені, тож перевіряємо позиції: id, type, ip, mac, vendor, name, model, state, last_seen
    assert len(header) == len(body) == 9
    assert body[5] == "living-room"
    assert body[6] == "BRAVIA 4K"


def test_html_report_shows_model_and_escapes_it(tmp_path):
    graph = _graph_with_tv()
    node = graph.get_node("AA:00:00:00:00:09")
    node.extra["model"] = "<script>x</script>"
    graph.update_node(node)
    with Database(tmp_path / "r.db") as db:
        path = export_html(tmp_path / "report.html", graph, db, recommendations=[])
    text = path.read_text(encoding="utf-8")
    assert "BRAVIA" not in text
    assert "<script>x</script>" not in text and "&lt;script&gt;x&lt;/script&gt;" in text


def test_download_refused_without_checksum(qapp, monkeypatch, tmp_path):
    from netops.gui import instal

    def boom(*a, **k):
        raise AssertionError("мережевий запит не мав відбутися")

    monkeypatch.setattr(instal.urllib.request, "urlopen", boom)
    failures = []
    thread = instal.DownloadThread("https://example.invalid/x.exe", str(tmp_path / "addon.exe"), None)
    thread.failed.connect(failures.append)
    thread.run()                                   # без запуску потоку: сигнал приходить синхронно
    from netops.i18n import _

    assert failures == [_("Download refused: no checksum to verify the file")]
    assert not (tmp_path / "addon.exe.part").exists()
