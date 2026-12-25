"""Сторінка «Рекомендації»: показники мережі, картки порад, «що, якби» й розкладка (0.7.0)."""
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QLabel

import netops
from netops.analysis.graph import NetworkGraph
from netops.analysis.recommendations import RecommendationEngine
from netops.core.models import Link, Node, NodeType
from netops.gui.recommendations import RecommendationsTab
from netops.i18n import LANGUAGES, set_language

GW = "AA:00:00:00:00:01"


@pytest.fixture
def qapp():
    set_language("uk")
    yield QApplication.instance() or QApplication(sys.argv)
    set_language("uk")


def _network(name="phone"):
    graph = NetworkGraph(None)
    graph.build_topology_from_lan([
        Node(id=GW, node_type=NodeType.ROUTER, ip="192.168.0.1", mac=GW, hostname="router"),
        Node(id="AA:00:00:00:00:02", node_type=NodeType.PHONE, ip="192.168.0.2", mac="AA:00:00:00:00:02",
             hostname=name)], gateway_ip="192.168.0.1")
    graph.update_node(Node(id="hop:1", node_type=NodeType.HOP))
    graph.update_node(Node(id="internet", node_type=NodeType.INTERNET))
    graph.update_link(Link(id="w1", src_id=graph.gateway_id, dst_id="hop:1", capacity_bps=100e6))
    graph.update_link(Link(id="w2", src_id="hop:1", dst_id="internet", capacity_bps=100e6))
    return graph


def _tab(qapp, graph, width=1200):
    tab = RecommendationsTab(graph)
    tab.resize(width, 800)
    tab.show()
    qapp.processEvents()
    return tab


def _values(tab):
    return [card._val_lbl.text() for card in tab._kpis]


def test_texts_and_advice_are_the_same_list():
    engine = RecommendationEngine(_network())
    engine.insight_providers = [lambda: ["wifi"], lambda: 1 / 0, lambda: ["dns"]]
    advice = engine.get_advice()
    assert engine.get_recommendations() == [a.text for a in advice]
    assert [a.text for a in advice][-2:] == ["wifi", "dns"]          # збій одного джерела не губить інших


def test_unknown_values_are_dashes_not_zeros(qapp):
    tab = _tab(qapp, NetworkGraph(None))
    assert _values(tab) == ["—"] * 4
    tab.close()


def test_analysis_shows_a_card_for_each_advice(qapp):
    tab = _tab(qapp, _network())
    flow, routes, _spof, advice = _values(tab)
    assert "100" in flow and routes == "1" and advice == "—"         # ще не аналізували
    tab._btn_analyze.click()
    texts = tab._engine.get_recommendations()
    assert texts and len(tab._advice_cards) == len(texts) and _values(tab)[3] == str(len(texts))
    assert [c.findChildren(QLabel)[1].text() for c in tab._advice_cards] == texts
    assert not tab._lbl_analysis_body.isVisible()
    set_language("en")
    tab.retranslate_ui()
    assert [c.findChildren(QLabel)[1].text() for c in tab._advice_cards] == tab._engine.get_recommendations() != texts
    tab.close()


def test_device_name_is_not_markup(qapp):
    tab = _tab(qapp, _network())
    tab.set_insights([lambda: ["<b>Cafe</b>"]])
    tab._run_analysis()
    label = tab._advice_cards[-1].findChildren(QLabel)[1]
    assert label.text() == "<b>Cafe</b>" and label.textFormat() == Qt.TextFormat.PlainText
    tab.close()


def test_what_if_replaces_the_cards_and_clear_returns_the_hint(qapp):
    graph = _network()
    tab = _tab(qapp, graph)
    tab._run_analysis()
    tab.ask_what_if_node = lambda _c: {"name": "LTE", "node_type": NodeType.ROUTER, "connect_to": graph.gateway_id,
                                       "capacity_bps": 1e9, "uplink_bps": 5e7}
    tab._run_what_if_node()
    assert tab._advice_cards == [] and "LTE" in tab._lbl_analysis_body.text() and tab._lbl_analysis_body.isVisible()
    assert _values(tab)[1] == "2" and _values(tab)[3] == "—"
    assert "LTE" in tab._kpi_routes._sub_lbl.text()                  # видно, що пораховано з уявним вузлом
    tab._clear_what_if()
    assert tab._analysis_state == "hint" and _values(tab)[1] == "1" and tab._kpi_routes._sub_lbl.text() == ""
    tab.close()


def test_no_problems_message(qapp, monkeypatch):
    tab = _tab(qapp, _network())
    monkeypatch.setattr(tab._engine, "get_advice", lambda: [])
    tab._run_analysis()
    assert tab._lbl_analysis_body.isVisible() and _values(tab)[3] == "0"
    tab.close()


def test_two_columns_only_when_wide(qapp):
    tab = _tab(qapp, _network(), 1200)
    first, second = tab._cards[:2]
    assert first.y() == second.y() and abs(first.width() - second.width()) <= 1
    tab.resize(700, 800)
    qapp.processEvents()
    assert second.y() > first.y() and first.x() == second.x()
    tab.close()


def test_useless_second_link_is_not_advised(qapp):
    """Дві ділянки по 100 Мбіт/с поспіль: другий канал на одній з них швидкості не додає."""
    graph = _network()
    texts = RecommendationEngine(graph).get_recommendations()
    assert any("100" in t for t in texts) and not any("підніме" in t for t in texts)
    graph.update_link(Link(id="w1", src_id=graph.gateway_id, dst_id="hop:1", capacity_bps=1e9))
    assert any("підніме" in t and "200" in t for t in RecommendationEngine(graph).get_recommendations())


def test_no_points_of_failure_is_not_red(qapp, monkeypatch):
    tab = _tab(qapp, _network())
    for count, red in ((0, False), (2, True)):
        monkeypatch.setattr(tab._graph, "network_summary", lambda c=count: {"flow_bps": 1e8, "routes": 1, "spof": c})
        tab._refresh_kpis()
        assert ("#c01414" in tab._kpi_spof.styleSheet()) is red and ("#c01414" in tab._kpi_spof._val_lbl.styleSheet()) is red
    tab.close()


@pytest.mark.parametrize("lang", LANGUAGES)
def test_texts_fit_in_every_language(qapp, lang):
    # Справжній шрифт програми: без нього кожна літера - квадрат 11 px, і ширина тексту нічого не означає
    assert QFontDatabase.addApplicationFont(str(Path(netops.__file__).parent / "assets" / "fonts" / "Montserrat.ttf")) >= 0
    set_language(lang)
    tab = _tab(qapp, _network(), 1200)
    tab._run_analysis()
    for _ in range(3):
        qapp.processEvents()
    for label in tab._content.findChildren(QLabel):
        if not label.isVisible() or not label.text():
            continue
        if label.wordWrap():
            assert label.height() >= label.heightForWidth(label.width()), (lang, label.text())
        else:
            assert label.width() >= label.sizeHint().width(), (lang, label.text())
    tab.close()
