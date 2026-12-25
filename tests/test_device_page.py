"""Сторінка пристрою, список незнайомих у «Пристроях» і поля стеження в діалозі редагування (0.7.0)."""
import sys
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox, QPushButton

import netops.gui.device_page as device_page_module
from netops.analysis.graph import WATCH_LIMIT, NetworkGraph
from netops.core.client_traffic import ClientTrafficTracker
from netops.core.database import Database
from netops.core.models import DeviceOverride, Event, EventLevel, EventType, Metric, Node, NodeState, NodeType
from netops.gui.dashboard import _ms_str
from netops.gui.device_edit_dialog import DeviceEditDialog, edit_device
from netops.gui.device_page import DevicePage, _with_gaps
from netops.gui.devices_tab import DevicesTab
from netops.i18n import _, set_language

GATEWAY = "192.168.0.1"
MAC_GW = "AA:00:00:00:00:01"
MAC_A = "AA:00:00:00:00:A1"
MAC_B = "AA:00:00:00:00:B2"
MAC_SELF = "AA:00:00:00:00:C3"


def _node(mac, ip, **changes):
    data = dict(id=mac, node_type=NodeType.PHONE, ip=ip, mac=mac, vendor="Samsung", hostname=f"host-{mac[-2:]}",
                state=NodeState.ONLINE, extra={})
    data.update(changes)
    return Node(**data)


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture(autouse=True)
def _no_dialogs(monkeypatch):
    """Жодне вікно не чекає на користувача: несподіваний діалог - помилка тесту."""
    def unexpected(*_args, **_kwargs):
        raise AssertionError("несподіваний діалог")

    for name in ("information", "question", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, unexpected)
    monkeypatch.setattr(QInputDialog, "getText", unexpected)
    monkeypatch.setattr(DeviceEditDialog, "exec", unexpected)


@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "page.db") as database:
        yield database


@pytest.fixture
def graph(db):
    graph = NetworkGraph(db)
    graph.build_topology_from_lan([
        _node(MAC_GW, GATEWAY, node_type=NodeType.ROUTER, hostname="router", extra={"is_gateway": True}),
        _node(MAC_A, "192.168.0.11", hostname="phone-a", extra={"model": "Galaxy S9"}),
        _node(MAC_B, "192.168.0.12", node_type=NodeType.TV, hostname="tv-b", vendor="Sony"),
        _node(MAC_SELF, "192.168.0.13", node_type=NodeType.PC, hostname="my-pc", extra={"is_self": True}),
    ], gateway_ip=GATEWAY)
    return graph


@pytest.fixture
def page(qapp, graph, db):
    widget = DevicePage(graph, db)
    widget.show_device(MAC_A)
    yield widget
    widget._timer.stop()
    widget.deleteLater()


@pytest.fixture
def tab(qapp, graph, db):
    widget = DevicesTab(graph, db)
    yield widget
    widget.close()
    widget._timer.stop()
    widget.deleteLater()


def _period(page, code):
    page._cmb_period.setCurrentIndex(page._cmb_period.findData(code))


def _value(card):
    return card._val_lbl.text()


def _ping(db, mac, ago_s, rtt=10.0, loss=0.0):
    db.insert_metric(Metric(id=f"ping:{mac}", ts=time.time() - ago_s, rtt_ms=rtt, loss_pct=loss))


# --- сторінка пристрою -----------------------------------------------------------------------------


def test_header_describes_the_device(page, graph):
    assert page.node_id == MAC_A and page._lbl_name.text() == "phone-a"
    about = page._lbl_about.text()
    for part in ("Galaxy S9", "192.168.0.11", MAC_A, "Samsung"):
        assert part in about
    graph.set_custom_name(MAC_A, "Мій телефон")
    graph.set_notes(MAC_A, "кухня")
    page.refresh()
    assert page._lbl_name.text() == "Мій телефон" and "кухня" in page._lbl_about.text()


def test_name_from_the_network_is_plain_text(page, graph):
    graph.build_topology_from_lan([_node(MAC_A, "192.168.0.11", hostname="<b>x</b>")], gateway_ip=GATEWAY)
    page.refresh()
    assert page._lbl_name.text() == "<b>x</b>" and page._lbl_name.textFormat() == Qt.TextFormat.PlainText


def test_missing_device_keeps_the_previous_view(page):
    page.show_device("немає такого")
    assert page._lbl_name.text() == "phone-a"


def test_periods_limit_the_measurements(page, db):
    _ping(db, MAC_A, 600, rtt=10.0)
    _ping(db, MAC_A, 3 * 3600, rtt=20.0)
    _ping(db, MAC_A, 4 * 86400, rtt=60.0)
    for code, avg, top in (("hour", 10.0, 10.0), ("day", 15.0, 20.0), ("week", 30.0, 60.0)):
        _period(page, code)
        assert page.stats.rtt_avg == pytest.approx(avg) and page.stats.rtt_max == pytest.approx(top)
        assert _value(page._kpi_rtt) == _ms_str(avg)
        assert _ms_str(top) in page._kpi_rtt._sub_lbl.text()


def test_kpi_shows_loss_and_availability(page, db):
    now = time.time()
    db.update_presence({MAC_A, MAC_B}, ts=now - 1800)
    db.update_presence({MAC_B}, ts=now - 900)            # далі в мережі лише інший пристрій
    _ping(db, MAC_A, 100, loss=0.0)
    _ping(db, MAC_A, 50, loss=50.0)
    _period(page, "hour")
    assert _value(page._kpi_loss) == "25.0%"
    assert _value(page._kpi_online) == "50.0%"           # від часу роботи програми, а не від усієї години


def test_silent_device_has_loss_but_no_latency(page, db):
    _ping(db, MAC_A, 60, rtt=None, loss=100.0)
    page.refresh()
    assert _value(page._kpi_rtt) == "—" and _value(page._kpi_loss) == "100.0%"
    assert page._lbl_no_ping.isHidden()


def test_text_without_measurements(page, db):
    assert not page._lbl_no_ping.isHidden() and page._lbl_no_ping.text()
    assert [_value(c) for c in (page._kpi_rtt, page._kpi_loss, page._kpi_online)] == ["—"] * 3
    _ping(db, MAC_B, 60)                                 # виміри іншого пристрою не рахуються
    page.refresh()
    assert not page._lbl_no_ping.isHidden()
    _ping(db, MAC_A, 60)
    page.refresh()
    assert page._lbl_no_ping.isHidden()


def test_gateway_page_uses_the_gateway_measurements(page, db):
    db.insert_metric(Metric(id="ping:gateway", ts=time.time() - 60, rtt_ms=3.0, loss_pct=0.0))
    page.show_device(MAC_GW)
    assert _value(page._kpi_rtt) == _ms_str(3.0)


def test_line_breaks_where_nothing_was_measured():
    xs, ys = _with_gaps([(0.0, 1.0), (10.0, 2.0), (100.0, 3.0)], 10.0)
    assert xs == [0.0, 10.0, 20.0, 100.0]
    assert ys[2] != ys[2] and [ys[0], ys[1], ys[3]] == [1.0, 2.0, 3.0]


def test_traffic_is_hidden_without_router_counters(page, db):
    assert page._plot_traffic.isHidden() and not page._lbl_no_traffic.isHidden()
    assert _value(page._kpi_traffic) == "—"
    without = page._lbl_no_traffic.text()
    tracker = ClientTrafficTracker(db)
    page.set_client_traffic(tracker)
    page.refresh()
    assert page._lbl_no_traffic.text() == without        # трекер є, але роутер лічильників не дав
    tracker.update([{"mac": MAC_A, "rx_bytes": 1000, "tx_bytes": 1000}])
    page.refresh()
    assert page._lbl_no_traffic.text() != without and page._plot_traffic.isHidden()


def test_traffic_of_this_device_is_shown(page, db):
    db.add_client_traffic(MAC_B, time.time(), 9_000_000, 0)
    page.refresh()
    assert page._plot_traffic.isHidden()
    db.add_client_traffic(MAC_A, time.time(), 5_000_000, 1_000_000)
    page.refresh()
    assert not page._plot_traffic.isHidden() and page._lbl_no_traffic.isHidden()
    assert _value(page._kpi_traffic).startswith("↓") and list(page._bars_rx.opts["height"]) == [5.0]


def test_only_events_of_this_device(page, db):
    now = time.time()
    for mac, text, ago in ((MAC_A, "своя", 60), (MAC_B, "чужа", 60), (MAC_A, "давня", 7200)):
        db.insert_event(Event(ts=now - ago, level=EventLevel.WARNING, event_type=EventType.NODE_OFFLINE, obj_id=mac,
                              description=text))
    _period(page, "hour")
    assert [page._events.item(r, 3).text() for r in range(page._events.rowCount())] == ["своя"]
    _period(page, "day")
    assert [page._events.item(r, 3).text() for r in range(page._events.rowCount())] == ["своя", "давня"]


def test_watch_and_own_buttons(page, graph):
    changed = []
    page.changed.connect(lambda: changed.append(True))
    page._btn_watch.click()
    assert graph.is_watched(MAC_A) and page._btn_watch.text() == _("Stop watching")
    page._btn_watch.click()
    assert not graph.is_watched(MAC_A) and page._btn_watch.text() == _("Watch")
    page._btn_trust.click()
    assert graph.is_trusted(MAC_A) and page._btn_trust.text() == _("Mark as unknown")
    page._btn_trust.click()
    assert not graph.is_trusted(MAC_A) and len(changed) == 4


def test_watch_limit_message(page, graph, monkeypatch):
    for i in range(WATCH_LIMIT):
        mac = f"BB:00:00:00:00:{i:02X}"
        graph.update_node(_node(mac, f"192.168.0.{100 + i}"))
        assert graph.set_watched(mac, True) is not None
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: shown.append(args[2]))
    page._btn_watch.click()
    assert len(shown) == 1 and str(WATCH_LIMIT) in shown[0]
    assert not graph.is_watched(MAC_A) and page._btn_watch.text() == _("Watch")


def test_this_pc_cannot_be_watched(page):
    page.show_device(MAC_SELF)
    assert not page._btn_watch.isEnabled() and not page._btn_dashboard.isEnabled()
    assert page._btn_trust.isEnabled()


def test_page_signals_carry_the_device(page):
    got = []
    for signal in (page.edit_requested, page.topology_requested, page.dashboard_requested):
        signal.connect(got.append)
    page.back_requested.connect(lambda: got.append("back"))
    for button in (page._btn_edit, page._btn_topology, page._btn_dashboard, page._btn_back):
        button.click()
    assert got == [MAC_A, MAC_A, MAC_A, "back"]


def test_page_refreshes_only_while_visible(page):
    page.show()
    assert page._timer.isActive()
    page.hide()
    assert not page._timer.isActive()


def test_page_changes_language(page):
    before = page._btn_dashboard.text()
    set_language("en")
    page.retranslate_ui()
    assert page._btn_dashboard.text() == "Show on the dashboard" != before
    assert page._cmb_period.itemText(0) == "1 hour" and page._cmb_period.currentData() == "day"


# --- незнайомі пристрої ----------------------------------------------------------------------------


def _button(tab, mac, name):
    return tab._unknown.rows[mac].findChild(QPushButton, name)


def test_unknown_list_has_no_router_and_this_pc(tab):
    assert "2" in tab._btn_unknown.text()
    tab._btn_unknown.click()
    assert tab._views.currentWidget() is tab._unknown and set(tab._unknown.rows) == {MAC_A, MAC_B}
    assert tab._lbl_count.text().endswith("2") and not tab._txt_search.isEnabled()
    tab._btn_unknown.click()
    assert tab._views.currentWidget() is tab._table and tab._txt_search.isEnabled()
    assert tab._lbl_count.text().endswith("4")


def test_mine_button_removes_the_row(tab, graph):
    """Справжнє натискання мишкою: рядок із самою кнопкою зникає під час обробки."""
    tab.show()
    tab.show_unknown()
    QTest.mouseClick(_button(tab, MAC_A, "btnMine"), Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    assert graph.is_trusted(MAC_A) and not graph.is_trusted(MAC_B)
    assert set(tab._unknown.rows) == {MAC_B} and "1" in tab._btn_unknown.text()
    QTest.mouseClick(_button(tab, MAC_B, "btnMine"), Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    assert tab._unknown.rows == {} and tab._lbl_count.text().endswith("0")


def test_rename_button(tab, graph, monkeypatch):
    asked = []
    answers = [("Не те", False), ("Телефон мами", True)]
    monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **kw: asked.append(kw["text"]) or answers.pop(0))
    tab.show_unknown()
    _button(tab, MAC_A, "btnRename").click()
    assert graph.get_node(MAC_A).display_name() == "phone-a"          # скасовано
    _button(tab, MAC_A, "btnRename").click()
    assert graph.get_node(MAC_A).display_name() == "Телефон мами" and asked == ["phone-a", "phone-a"]
    assert not graph.is_trusted(MAC_A) and MAC_A in tab._unknown.rows


def test_details_button_asks_to_open_the_device(tab):
    opened = []
    tab.node_activated.connect(opened.append)
    tab.show_unknown()
    _button(tab, MAC_B, "btnOpen").click()
    assert opened == [MAC_B]


def test_rows_are_rebuilt_only_after_a_change(tab, graph):
    tab.show_unknown()
    row = tab._unknown.rows[MAC_A]
    tab.refresh()
    graph.get_node(MAC_A).last_seen += 5                 # лише час - на екрані нічого не змінилось
    graph.get_node(MAC_B).last_seen += 5
    tab.refresh()
    assert tab._unknown.rows[MAC_A] is row
    graph.set_custom_name(MAC_A, "Інша назва")
    tab.refresh()
    assert tab._unknown.rows[MAC_A] is not row


def test_empty_unknown_list_explains_itself(tab, graph):
    graph.mark_all_known_as_trusted()
    tab.show_unknown()
    assert tab._unknown.rows == {} and tab._unknown.widget().layout().count() == 2      # текст і розпірка


# --- відкриття сторінки у вкладці ------------------------------------------------------------------


def test_open_and_close_device(tab):
    tab.show()
    assert tab.open_device_id() == ""
    tab.open_device(MAC_A)
    assert tab._pages.currentWidget() is tab._device_page and tab.open_device_id() == MAC_A
    page = tab._device_page
    tab.open_device(MAC_B)
    assert tab._device_page is page and tab.open_device_id() == MAC_B
    page._btn_back.click()
    assert tab._pages.currentWidget() is tab._list_page and tab.open_device_id() == ""


def test_hidden_tab_has_no_open_device(tab):
    tab.show()
    tab.open_device(MAC_A)
    tab.hide()
    assert tab.open_device_id() == ""
    tab.show()
    assert tab.open_device_id() == MAC_A


def test_unknown_id_or_no_database_opens_nothing(tab, graph):
    tab.open_device("немає такого")
    assert tab._device_page is None and tab._pages.currentWidget() is tab._list_page
    without_db = DevicesTab(graph)
    without_db.open_device(MAC_A)
    assert without_db._device_page is None


def test_show_unknown_leaves_the_device_page(tab):
    tab.show()
    tab.open_device(MAC_A)
    tab.show_unknown()
    assert tab._pages.currentWidget() is tab._list_page and tab._btn_unknown.isChecked()
    assert set(tab._unknown.rows) == {MAC_A, MAC_B} and tab.open_device_id() == ""


def test_page_actions_reach_the_tab(tab, graph):
    got = []
    tab.topology_requested.connect(lambda i: got.append(("topology", i)))
    tab.dashboard_requested.connect(lambda i: got.append(("dashboard", i)))
    tab.open_device(MAC_A)
    tab._device_page._btn_topology.click()
    tab._device_page._btn_dashboard.click()
    assert got == [("topology", MAC_A), ("dashboard", MAC_A)]
    tab._device_page._btn_trust.click()
    assert "1" in tab._btn_unknown.text()                # таблиця й лічильник оновились одразу


def test_client_traffic_reaches_the_page_in_any_order(tab, db):
    first, second = ClientTrafficTracker(db), ClientTrafficTracker(db)
    tab.set_client_traffic(first)
    tab.open_device(MAC_A)
    assert tab._device_page._client_traffic is first
    tab.set_client_traffic(second)
    assert tab._device_page._client_traffic is second


# --- діалог редагування ----------------------------------------------------------------------------


def test_watch_fields_follow_the_checkbox(qapp, graph):
    dlg = DeviceEditDialog(graph.get_node(MAC_A), None)
    assert not dlg._chk_watch.isChecked() and not dlg._spn_rtt.isEnabled() and not dlg._spn_loss.isEnabled()
    dlg._chk_watch.setChecked(True)
    assert dlg._spn_rtt.isEnabled() and dlg._spn_loss.isEnabled()
    assert dlg.values()["watch"] == {"watched": True, "watch_rtt_ms": None, "watch_loss_pct": None}
    dlg._spn_rtt.setValue(80)
    dlg._spn_loss.setValue(5)
    assert dlg.values()["watch"] == {"watched": True, "watch_rtt_ms": 80.0, "watch_loss_pct": 5.0}


def test_dialog_shows_saved_watch_fields(qapp, graph):
    override = DeviceOverride(mac=MAC_A, watched=True, watch_rtt_ms=120.0, watch_loss_pct=7.0)
    dlg = DeviceEditDialog(graph.get_node(MAC_A), override)
    assert dlg._chk_watch.isChecked() and (dlg._spn_rtt.value(), dlg._spn_loss.value()) == (120, 7)


def test_watch_fields_are_locked_when_watching_is_impossible(qapp, graph):
    dlg = DeviceEditDialog(graph.get_node(MAC_A), None, can_watch=False)
    assert not any(w.isEnabled() for w in (dlg._chk_watch, dlg._spn_rtt, dlg._spn_loss))


def _answer(monkeypatch, fill, code=QDialog.DialogCode.Accepted):
    def run(dialog):
        fill(dialog)
        return code
    monkeypatch.setattr(DeviceEditDialog, "exec", run)


def _fill(dialog):
    dialog._txt_name.setText("Принтер")
    dialog._chk_trusted.setChecked(True)
    dialog._chk_watch.setChecked(True)
    dialog._spn_rtt.setValue(90)


def test_edit_device_saves_everything(qapp, graph, db, monkeypatch):
    _answer(monkeypatch, _fill)
    assert edit_device(graph, MAC_A).display_name() == "Принтер"
    saved = db.get_all_device_overrides()[MAC_A]         # переживає перезапуск
    assert (saved.custom_name, saved.trusted, saved.watched, saved.watch_rtt_ms, saved.watch_loss_pct) == (
        "Принтер", True, True, 90.0, None)


def test_edit_device_cancelled_changes_nothing(qapp, graph, monkeypatch):
    _answer(monkeypatch, _fill, QDialog.DialogCode.Rejected)
    assert edit_device(graph, MAC_A) is None and graph.get_override(MAC_A) is None


def test_edit_device_ignores_what_cannot_be_edited(qapp, graph):
    assert edit_device(graph, "internet") is None        # exec підмінено на помилку: діалогу не було
    assert edit_device(graph, "немає такого") is None


def test_edit_from_the_page_updates_it(tab, monkeypatch):
    _answer(monkeypatch, _fill)
    tab.open_device(MAC_A)
    tab._device_page._btn_edit.click()
    assert tab._device_page._lbl_name.text() == "Принтер"
    assert tab._device_page._btn_watch.text() == _("Stop watching")


def test_duration_text_counts_hours_over_a_day():
    text = device_page_module.duration_text(27 * 3600 + 5 * 60 + 59)
    assert "27" in text and "5" in text and "59" not in text
