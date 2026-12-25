"""
Версія 0.4.6: трафік окремих пристроїв з лічильників роутера (F-3.6, F-1.2), трафік за протоколами,
PDF-звіт (F-6.6), драйвер TP-Link Archer (RSA + AES, на імітаторі роутера).
"""
import sys
import time

import pytest
from PySide6.QtWidgets import QApplication

from netops.collectors.router.drivers import registry
from netops.collectors.router.drivers.asus import AsusDriver
from netops.collectors.router.drivers.base import CLIENT_TRAFFIC, RouterDriver
from netops.collectors.router.drivers.keenetic import KeeneticDriver
from netops.collectors.router.drivers.mikrotik import MikrotikDriver
from netops.collectors.router.drivers.openwrt import OpenWrtDriver
from netops.collectors.router.drivers.tplink import TplinkDriver, aes_decrypt_b64, aes_encrypt_b64
from netops.collectors.router.drivers.unifi import UnifiDriver
from netops.core.client_traffic import ClientTrafficTracker
from netops.core.database import Database
from netops.core.protocol_stats import DNS, GAMES, HTTP, HTTPS, OTHER, QUIC, ProtocolStats, classify
from tests.router_fixtures import serve


@pytest.fixture(scope="session")
def httpserver_listen_address():
    return ("127.0.0.1", 0)


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    d.open()
    yield d
    d.close()


def make(cls, httpserver, password="secret", username="admin") -> RouterDriver:
    return cls("127.0.0.1", username, password, base_url=httpserver.url_for("").rstrip("/"), timeout=5)


def by_mac(clients):
    return {c.mac: c for c in clients}


# --- лічильники клієнтів у драйверах --------------------------------------------------------------
def test_mikrotik_wireless_bytes_and_kid_control(httpserver):
    serve(httpserver, "mikrotik_7.10")
    c = by_mac(make(MikrotikDriver, httpserver).clients())
    assert (c["02:11:22:33:44:02"].rx_bytes, c["02:11:22:33:44:02"].tx_bytes) == (52428800, 10485760)
    assert c["02:11:22:33:44:01"].rx_bytes is None                    # дротовий без Kid Control
    httpserver.clear()
    serve(httpserver, "mikrotik_7.15")
    c = by_mac(make(MikrotikDriver, httpserver).clients())
    assert (c["02:AA:00:00:00:02"].rx_bytes, c["02:AA:00:00:00:02"].tx_bytes) == (1048576, 2147483648)
    assert CLIENT_TRAFFIC in MikrotikDriver.capabilities


@pytest.mark.parametrize("fixture, mac, rx, tx", [
    ("openwrt_21.02", "02:BB:00:00:00:02", 9000000, 3000000),
    ("openwrt_23.05", "02:CC:00:00:00:02", 2345678, 123456789),
])
def test_openwrt_assoclist_bytes(httpserver, fixture, mac, rx, tx):
    serve(httpserver, fixture)
    c = by_mac(make(OpenWrtDriver, httpserver, username="").clients())
    assert (c[mac].rx_bytes, c[mac].tx_bytes) == (rx, tx)            # tx точки доступу = завантажено клієнтом


@pytest.mark.parametrize("fixture", ["keenetic_3.9", "keenetic_4.1"])
def test_keenetic_hotspot_bytes(httpserver, fixture):
    serve(httpserver, fixture)
    clients = make(KeeneticDriver, httpserver).clients()
    first = clients[0]
    assert (first.rx_bytes, first.tx_bytes) == (50000000, 4000000)


@pytest.mark.parametrize("fixture", ["unifi_classic_7", "unifi_os_8"])
def test_unifi_sta_bytes(httpserver, fixture):
    serve(httpserver, fixture, base="")
    d = make(UnifiDriver, httpserver)
    assert d.detect()
    first = d.clients()[0]
    assert (first.rx_bytes, first.tx_bytes) == (900000000, 30000000)


def test_asus_total_bytes_only_on_new_firmware(httpserver):
    serve(httpserver, "asus_388")
    c = by_mac(make(AsusDriver, httpserver).clients())
    assert (c["02:A6:00:00:00:01"].rx_bytes, c["02:A6:00:00:00:01"].tx_bytes) == (123456789, 9876543)
    assert c["02:A6:00:00:00:02"].rx_bytes is None


# --- трекер і БД ---------------------------------------------------------------------------------
def test_tracker_deltas_resets_and_hours(db):
    tr = ClientTrafficTracker(db)
    t0 = 1_800_000_000.0                                              # рівно початок години
    assert tr.update([{"mac": "aa:bb:cc:dd:ee:01", "rx_bytes": 1000, "tx_bytes": 100}], now=t0) == {}
    deltas = tr.update([{"mac": "AA:BB:CC:DD:EE:01", "rx_bytes": 9000, "tx_bytes": 500}], now=t0 + 60)
    assert deltas == {"AA:BB:CC:DD:EE:01": (8000, 400)}
    assert tr.rates["AA:BB:CC:DD:EE:01"] == pytest.approx((8000 * 8 / 60, 400 * 8 / 60))
    tr.update([{"mac": "AA:BB:CC:DD:EE:01", "rx_bytes": 300, "tx_bytes": 0}], now=t0 + 3600)   # скидання
    assert db.client_traffic_totals(t0, t0 + 7200)["AA:BB:CC:DD:EE:01"] == (8300, 400)
    assert db.client_traffic_totals(t0 + 3600, t0 + 7200)["AA:BB:CC:DD:EE:01"] == (300, 0)
    tr.update([{"mac": "AA:BB:CC:DD:EE:02", "rx_bytes": None}], now=t0)  # без лічильників - не враховується
    assert tr.available and "AA:BB:CC:DD:EE:02" not in tr._last


def test_tracker_estimates_volume_from_speed(db):
    """Роутер дає лише швидкість (Tenda): обсяг = швидкість на час між опитуваннями; довга перерва не рахується."""
    tr, t0, mac = ClientTrafficTracker(db), 1_800_000_000.0, "AA:BB:CC:DD:EE:03"

    def poll(at, rx, tx):
        return tr.update([{"mac": mac, "rx_bytes": None, "tx_bytes": None, "rx_bps": rx, "tx_bps": tx}], now=t0 + at)

    assert poll(0, 8000.0, 800.0) == {} and tr.available and tr.rate(mac, t0) == (8000.0, 800.0)
    assert poll(60, 16000.0, 0.0) == {mac: (120_000, 0)}
    assert poll(120, 0.0, 8000.0) == {mac: (0, 60_000)} and tr.rate(mac, t0 + 120) == (0.0, 8000.0)
    assert poll(3600 * 5, 1e9, 1e9) == {mac: (0, 0)}                  # ПК спав п'ять годин
    assert db.client_traffic_totals(t0, t0 + 86400)[mac] == (120_000, 60_000)


def test_tracker_top(db):
    tr = ClientTrafficTracker(db)
    now = time.time()
    db.add_client_traffic("A", now, 10, 0)
    db.add_client_traffic("B", now, 500, 500)
    db.add_client_traffic("C", now - 3 * 86400, 10_000, 0)            # поза добою
    assert [mac for mac, _rx, _tx in tr.top(now - 86400)] == ["B", "A"]


# --- протоколи -----------------------------------------------------------------------------------
@pytest.mark.parametrize("transport, sport, dport, expected", [
    ("tcp", 51000, 443, HTTPS), ("udp", 443, 51000, QUIC), ("udp", 51000, 53, DNS), ("tcp", 51000, 853, DNS),
    ("tcp", 80, 51000, HTTP), ("udp", 3074, 3074, GAMES), ("udp", 27015, 51000, GAMES), ("tcp", 51000, 22, OTHER),
])
def test_classify(transport, sport, dport, expected):
    assert classify(transport, sport, dport) == expected


def test_protocol_stats_window():
    st = ProtocolStats(window_s=60)
    st.add(HTTPS, 1000, now=1000.0)
    st.add(HTTPS, 500, now=1030.0)
    st.add(DNS, 80, now=1059.0)
    assert st.recent(now=1059.0)[HTTPS] == 1500 and st.recent(now=1059.0)[DNS] == 80
    assert st.recent(seconds=10, now=1059.0)[HTTPS] == 0
    st.add(QUIC, 10, now=1200.0)                                       # старі кошики відкидаються
    assert st.recent(now=1200.0)[HTTPS] == 0 and st.total()[HTTPS] == 1500


def test_capture_counts_every_packet_and_samples_animation(monkeypatch):
    pytest.importorskip("scapy")
    from scapy.layers.inet import IP, TCP, UDP

    import netops.collectors.capture as cap
    from netops.core.protocol_stats import protocol_stats

    protocol_stats().reset()
    collector = cap.PacketCaptureCollector(max_per_s=1)
    collector._local = {"192.168.0.5"}
    emitted = []
    monkeypatch.setattr(cap, "emit_packet", lambda *a, **kw: emitted.append(a))
    monkeypatch.setattr(cap.bus(), "enabled", True)
    for _i in range(5):
        collector._handle(IP(src="192.168.0.5", dst="142.250.1.1") / UDP(sport=50000, dport=443))
    collector._handle(IP(src="192.168.0.5", dst="1.1.1.1") / TCP(sport=50001, dport=443))
    recent = protocol_stats().recent()
    assert recent[QUIC] > 0 and recent[HTTPS] > 0
    assert len(emitted) == 1                                          # анімація - з вибіркою
    protocol_stats().reset()


# --- звіт і PDF ----------------------------------------------------------------------------------
def test_period_report_traffic_and_pdf(qapp, db, tmp_path):
    from netops.analysis.graph import NetworkGraph
    from netops.analysis.report import build_period_report, export_pdf_from_html, export_period_html
    from netops.core.models import Node, NodeState, NodeType

    g = NetworkGraph()
    g.update_node(Node(id="AA:00:00:00:00:01", node_type=NodeType.PHONE, mac="AA:00:00:00:00:01",
                       hostname="Phone", state=NodeState.ONLINE))
    db.add_client_traffic("AA:00:00:00:00:01", time.time() - 60, 5_000_000, 1_000_000)
    report = build_period_report(db, g, 7)
    assert report.has_traffic and report.devices[0].rx_bytes == 5_000_000
    html_path = export_period_html(tmp_path / "r.html", report)
    text = html_path.read_text(encoding="utf-8")
    assert "Завантажено" in text and "5.0 МБ" in text
    pdf = export_pdf_from_html(export_period_html, tmp_path / "r.pdf", report)
    data = pdf.read_bytes()
    assert data.startswith(b"%PDF") and b"/Type /Page" in data and len(data) > 2000


# --- дашборд і таблиця пристроїв ------------------------------------------------------------------
@pytest.fixture
def win(qapp):
    from netops.gui.main_window import MainWindow

    window = MainWindow()
    yield window
    window._quitting = True
    window.close()


def test_router_clients_feed_traffic_everywhere(win):
    mac = "02:AA:00:00:00:01"
    data = {"router": "r", "source": "mikrotik",
            "clients": [{"mac": mac, "ip": "192.168.88.10", "hostname": "iPhone", "port_name": "wifi1",
                         "medium": "wifi", "active": True, "signal_dbm": -48, "rx_bytes": 1000, "tx_bytes": 10}]}
    win._on_router_clients(data)
    data["clients"][0].update(rx_bytes=3_001_000, tx_bytes=200_010)
    win._on_router_clients(data)
    tab = win._tab_dashboard
    tab._visible_chart_keys |= {"top_devices"}
    tab.refresh_breakdowns()
    assert tab._chart_top.rows() == [("iPhone", 3_000_000, 200_000)]
    devices = win._tab_devices
    devices.refresh()
    row = next(r for r in range(devices._model.rowCount()) if devices._model.node_at(r).id == mac)
    col = list(__import__("netops.gui.devices_tab", fromlist=["_COLUMNS"])._COLUMNS).index("traffic_24h")
    assert "3.0 МБ" in devices._model.data(devices._model.index(row, col))


def test_top_devices_explains_missing_data(win):
    tab = win._tab_dashboard
    tab._visible_chart_keys |= {"top_devices", "protocols"}
    tab.refresh_breakdowns()
    assert tab._chart_top.rows() == [] and "MikroTik" in tab._chart_top.message()
    assert "Npcap" in tab._chart_protocols.message()
    assert "top_devices" not in tab._settings.get("dashboard_visible_charts", ["traffic"])   # типово приховано


def test_unchecked_chart_windows_stay_hidden_and_checked_ones_show_content(win, qapp):
    """Вікна, не вибрані в меню, не показуються порожніми; увімкнені з меню показують вміст."""
    tab = win._tab_dashboard
    win.show()
    qapp.processEvents()
    for key in ("top_devices", "protocols"):
        assert not tab._chart_windows[key].isVisible(), key
        tab._chart_actions[key].setChecked(True)
        qapp.processEvents()
        child = tab._chart_groups[key].layout().itemAt(0).widget()
        assert tab._chart_windows[key].isVisible() and child.isVisible() and child.message(), key


def test_pdf_text_is_readable(qapp, tmp_path):
    """Розмір сторінки в пунктах і в пікселях узгоджений: таблиця не друкується крихітною при 1200 dpi."""
    from PySide6.QtPdf import QPdfDocument

    from netops.analysis.report import _prepare_for_pdf, html_to_pdf

    html_text = ('<!doctype html><html><head><title>T</title><style>body {}</style></head><body>'
                 '<table><tr><th>Назва</th><th>IP</th></tr>'
                 + "".join(f"<tr><td>пристрій{i}</td><td>10.0.0.{i}</td></tr>" for i in range(60))
                 + "</table></body></html>")
    assert '<thead><tr><th>' in _prepare_for_pdf(html_text) and 'width="100%"' in _prepare_for_pdf(html_text)
    pdf = html_to_pdf(html_text, tmp_path / "t.pdf")
    doc = QPdfDocument()
    doc.load(str(pdf))
    assert doc.pageCount() >= 2                      # 60 рядків читабельним шрифтом не вміщаються на одну
    assert doc.pagePointSize(0).width() > doc.pagePointSize(0).height()           # альбомна


def test_protocol_chart_wants_capture_only_when_visible(win):
    from netops.core.protocol_stats import protocol_stats

    tab = win._tab_dashboard
    tab._visible_chart_keys.discard("protocols")
    tab.refresh_breakdowns()
    assert protocol_stats().wanted is False
    protocol_stats().add(HTTPS, 2000)
    tab._visible_chart_keys.add("protocols")
    tab.refresh_breakdowns()
    assert tab._chart_protocols.data()[HTTPS] >= 2000
    protocol_stats().reset()
    protocol_stats().wanted = False


# --- TP-Link -------------------------------------------------------------------------------------
def test_tplink_crypto_roundtrip():
    key, iv = "1234567890123456", "6543210987654321"
    assert aes_decrypt_b64(aes_encrypt_b64("operation=read", key, iv), key, iv) == "operation=read"


def test_tplink_archer_c6(httpserver):
    serve(httpserver, "tplink_archer_c6")
    d = make(TplinkDriver, httpserver)
    assert d.detect()
    assert registry.probe_driver(d).state == registry.ACTIVE and d.info["model"] == "Archer C6"
    c = by_mac(d.clients())
    assert (c["02:7C:00:00:00:01"].medium, c["02:7C:00:00:00:01"].hostname) == ("wired", "DESKTOP-7")
    assert c["02:7C:00:00:00:02"].port_name == "5 GHz" and c["02:7C:00:00:00:03"].hostname == ""


def test_tplink_archer_ax55_guest_and_6ghz(httpserver):
    serve(httpserver, "tplink_archer_ax55")
    d = make(TplinkDriver, httpserver, password="pa$$w0rd")
    assert registry.probe_driver(d).state == registry.ACTIVE
    c = by_mac(d.clients())
    assert c["02:7D:00:00:00:01"].port_name == "6 GHz"
    assert c["02:7D:00:00:00:02"].port_name == "2.4 GHz guest"


def test_tplink_wrong_password(httpserver):
    serve(httpserver, "tplink_archer_c6")
    d = make(TplinkDriver, httpserver, password="wrong")
    assert registry.probe_driver(d).state == registry.LOGIN_FAILED


def test_tplink_needs_password_and_is_experimental(httpserver):
    serve(httpserver, "tplink_archer_c6")
    assert registry.probe_driver(make(TplinkDriver, httpserver, password="")).state == registry.NEEDS_LOGIN
    assert TplinkDriver.experimental and TplinkDriver in registry.DRIVER_CLASSES


def test_tplink_not_offered_without_cryptography(httpserver, monkeypatch):
    import netops.collectors.router.drivers.tplink as tp

    serve(httpserver, "tplink_archer_c6")
    monkeypatch.setattr(tp, "crypto_available", lambda: False)
    assert not make(TplinkDriver, httpserver).detect()
