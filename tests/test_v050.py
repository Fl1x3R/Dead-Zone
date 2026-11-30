"""
Версія 0.5.0: базова лінія й аномалії, прогноз заповнення каналу, огляд Wi-Fi, перевірка DNS,
новий пристрій уночі. Мережа й netsh не викликаються (DNS - підставний UDP-сервер на 127.0.0.1).
"""
import socket
import struct
import sys
import threading
import time

import pytest
from PySide6.QtWidgets import QApplication

from netops.analysis.forecast import daily_peaks, forecast_from_peaks, forecast_text, wan_forecast
from netops.collectors import dns_check, wifi
from netops.core.baseline import AnomalyDetector, Baseline, quantile
from netops.core.database import Database
from netops.core.models import EventType, Metric


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    d.open()
    yield d
    d.close()


def _hourly(db, metric_id, hour, rtt=None, bps=None, p95=None):
    with db._cursor() as cur:
        cur.execute("INSERT OR REPLACE INTO metric_hourly VALUES (?,?,?,?,?,?,?,?,?)",
                    (metric_id, float(hour), 100, rtt, p95 or rtt, 0.0 if rtt else None, bps, bps, bps))


def _history(db, metric_id, now, days=14, rtt=20.0, bps=None):
    base = int(now // 3600) * 3600
    for h in range(1, days * 24 + 1):
        _hourly(db, metric_id, base - h * 3600, rtt=rtt, bps=bps)


# --- базова лінія й аномалії ----------------------------------------------------------------------
def test_quantile():
    assert quantile([1, 2, 3, 4, 5], 0.5) == 3 and quantile([0, 10], 0.95) == pytest.approx(9.5)


def test_aggregate_hours_only_full_new_hours(db):
    now = 1_800_000_000.0 + 1800                                     # пів на годину
    start = int(now // 3600) * 3600
    for i in range(10):
        db.insert_metric(Metric(id="ping:dns", ts=start - 3600 + i, rtt_ms=10 + i, loss_pct=0))
        db.insert_metric(Metric(id="router:wan", ts=start - 3600 + i, rx_bps=1e6 * i, tx_bps=0))
        db.insert_metric(Metric(id="ping:dns", ts=start + i, rtt_ms=99))        # поточна година - не рахується
    assert db.aggregate_hours(now) == 2
    assert db.aggregate_hours(now) == 0                                          # повторно - нічого
    row = db.hourly_rows("ping:dns", start - 7200, now)[0]
    assert row["n"] == 10 and row["rtt_median"] == pytest.approx(14.5)
    assert db.hourly_rows("router:wan", start - 7200, now)[0]["bps_max"] == pytest.approx(9e6)


def test_baseline_needs_history_and_uses_same_hour(db):
    now = time.time()
    b = Baseline(db)
    assert b.usual("ping:external", "rtt", now) is None
    _history(db, "ping:external", now, days=14, rtt=20.0)
    b.invalidate()
    median, upper = b.usual("ping:external", "rtt", now)
    assert median == pytest.approx(20) and upper == pytest.approx(40)          # медіана + поріг 20 мс


def test_anomaly_needs_n_samples_and_does_not_repeat(db):
    now = time.time()
    _history(db, "ping:external", now, rtt=20.0)
    seen = []
    d = AnomalyDetector(Baseline(db), lambda *a: seen.append(a), samples=3)
    for _i in range(2):
        d.check("ping:external", "rtt", 500, now)
    assert not seen
    for _i in range(5):
        d.check("ping:external", "rtt", 500, now)
    assert len(seen) == 1 and seen[0][:2] == ("ping:external", "rtt")
    for _i in range(3):                                                        # норма - знову готовий
        d.check("ping:external", "rtt", 21, now)
    for _i in range(3):
        d.check("ping:external", "rtt", 500, now)
    assert len(seen) == 2
    d.check("ping:external", "rtt", None, now)
    d.check("ping:unknown", "rtt", 900, now)                                    # без історії - мовчить


# --- прогноз -------------------------------------------------------------------------------------
def test_forecast_on_known_line():
    peaks = [(100 + i, 20 + i * 1.0) for i in range(14)]          # +1 % на добу, сьогодні 33 %
    f = forecast_from_peaks(peaks)
    assert f.current_pct == pytest.approx(33) and f.slope_pct_week == pytest.approx(7)
    assert f.weeks == pytest.approx((90 - 33) / 7)
    assert forecast_text(f)
    assert forecast_from_peaks(peaks[:5]) is None                                # замало днів
    assert forecast_from_peaks([(i, 30.0) for i in range(14)]) is None           # не росте
    assert forecast_from_peaks([(i, 30 + i * 0.001) for i in range(14)]) is None   # понад два роки
    assert forecast_from_peaks([(i, 95.0) for i in range(14)]).weeks == 0


def test_wan_forecast_from_hourly(db):
    now = time.time()
    base = int(now // 3600) * 3600
    for d in range(14, 0, -1):
        _hourly(db, "router:wan", base - d * 86400, bps=(20 + (14 - d)) * 1e6)
    f = wan_forecast(db, 100e6, now)
    assert f is not None and f.slope_pct_week == pytest.approx(7, rel=0.2)
    assert wan_forecast(db, 0, now) is None
    assert len(daily_peaks(db.hourly_rows("router:wan", 0, now), 100e6)) == 14


# --- Wi-Fi ----------------------------------------------------------------------------------------
NETWORKS_EN = """
Interface name : Wi-Fi
There are 4 networks currently visible.

SSID 1 : Home
    Network type            : Infrastructure
    Authentication          : WPA2-Personal
    Encryption              : CCMP
    BSSID 1                 : aa:bb:cc:00:00:01
         Signal             : 90%
         Radio type         : 802.11n
         Channel            : 6
    BSSID 2                 : aa:bb:cc:00:00:02
         Signal             : 60%
         Radio type         : 802.11ac
         Band               : 5 GHz
         Channel            : 36

SSID 2 : Neighbour1
    BSSID 1                 : aa:bb:cc:00:00:11
         Signal             : 50%
         Channel            : 6

SSID 3 : Neighbour2
    BSSID 1                 : aa:bb:cc:00:00:12
         Signal             : 40%
         Channel            : 5

SSID 4 : Neighbour3
    BSSID 1                 : aa:bb:cc:00:00:13
         Signal             : 30%
         Channel            : 7
"""

NETWORKS_UK = """
SSID 1 : Дім
    BSSID 1                 : 11:22:33:44:55:66
         Сигнал             : 71%
         Тип радіо          : 802.11n
         Канал              : 11
"""

INTERFACE_EN = """
    Name                   : Wi-Fi
    State                  : connected
    SSID                   : Home
    AP BSSID               : aa:bb:cc:00:00:01
    Channel                : 6
    Band                   : 2.4 GHz
    Signal                 : 55%
"""

INTERFACE_UK = """
    Ім'я                   : Wi-Fi
    SSID                   : Дім
    BSSID                  : 11:22:33:44:55:66
    Канал                  : 11
    Сигнал                 : 80%
"""


def test_parse_networks_english_and_ukrainian():
    nets = wifi.parse_networks(NETWORKS_EN)
    assert len(nets) == 5
    assert (nets[0]["ssid"], nets[0]["channel"], nets[0]["signal_pct"], nets[0]["band"]) == ("Home", 6, 90, "2.4")
    assert nets[1]["band"] == "5" and nets[2]["ssid"] == "Neighbour1"
    uk = wifi.parse_networks(NETWORKS_UK)
    assert (uk[0]["ssid"], uk[0]["channel"], uk[0]["signal_pct"]) == ("Дім", 11, 71)
    assert wifi.parse_networks("There is no wireless interface") == []


def test_parse_interface():
    own = wifi.parse_interface(INTERFACE_EN)
    assert (own["ssid"], own["channel"], own["signal_pct"], own["band"]) == ("Home", 6, 55, "2.4")
    uk = wifi.parse_interface(INTERFACE_UK)
    assert uk["signal_pct"] == 80 and uk["band"] == "2.4"
    assert wifi.parse_interface("The Wireless AutoConfig Service (wlansvc) is not running.") is None


def test_wifi_recommendations():
    from netops.i18n import set_language

    set_language("en")
    nets, own = wifi.parse_networks(NETWORKS_EN), wifi.parse_interface(INTERFACE_EN)
    tips = wifi.recommend(nets, own)
    assert any("channel 1 (1 networks)" in t for t in tips)  # канал 6 зайнятий трьома, 1 і 11 вільніші
    assert any("5 GHz" in t for t in tips)                   # власна мережа є і на 5 ГГц
    weak = dict(own, signal_pct=20, channel=1)
    assert any("20" in t for t in wifi.recommend([], weak))
    assert wifi.recommend(nets, None) == []


def test_wifi_collector_scans_rarely():
    calls = []

    def runner(args):
        calls.append(args[1])
        return INTERFACE_EN if args[1] == "interfaces" else NETWORKS_EN

    c = wifi.WifiCollector(networks_every=3, runner=runner)
    results = [c.poll_once() for _i in range(4)]
    assert calls.count("interfaces") == 4 and calls.count("networks") == 2
    assert len(results[2]["networks"]) == 5
    c2 = wifi.WifiCollector(runner=lambda a: "")
    assert c2.poll_once() == {"own": None, "networks": []}


# --- DNS ------------------------------------------------------------------------------------------
def _dns_server(delay=0.0, answer=True):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(3)

    def serve():
        try:
            data, addr = sock.recvfrom(512)
            txid = struct.unpack(">H", data[:2])[0]
            time.sleep(delay)
            sock.sendto(struct.pack(">HH", 0x1111, 0x8180) + data[4:], addr)     # чужий ідентифікатор
            if answer:
                sock.sendto(struct.pack(">HH", txid, 0x8180) + data[4:], addr)
        finally:
            sock.close()

    threading.Thread(target=serve, daemon=True).start()
    return sock.getsockname()[1]


def test_dns_query_against_local_server():
    port = _dns_server(delay=0.05)
    ms = dns_check.query_ms("127.0.0.1", "example.com", port=port)
    assert ms is not None and ms >= 40
    port = _dns_server(answer=False)
    assert dns_check.query_ms("127.0.0.1", "example.com", timeout=0.4, port=port) is None


def test_dns_measure_and_recommend():
    delays = {"192.168.0.1": 120.0, "1.1.1.1": 10.0, "8.8.8.8": 15.0}
    results = dns_check.measure("192.168.0.1", query=lambda s, n: delays[s])
    assert results["192.168.0.1"] == 120.0
    tips = dns_check.recommend("192.168.0.1", results)
    assert tips and "1.1.1.1" in tips[0]
    assert dns_check.recommend("192.168.0.1", {"192.168.0.1": 20.0, "1.1.1.1": 12.0}) == []
    assert dns_check.recommend("192.168.0.1", {"192.168.0.1": None, "1.1.1.1": 9.0})
    assert dns_check.recommend("192.168.0.1", {"192.168.0.1": 5.0, "1.1.1.1": None}) == []
    assert dns_check.recommend(None, results) == []


# --- головне вікно --------------------------------------------------------------------------------
@pytest.fixture
def win(qapp):
    from netops.gui.main_window import MainWindow

    window = MainWindow()
    yield window
    window._quitting = True
    window.close()


def test_window_anomaly_event_and_tips(win):
    now = time.time()
    _history(win._db, "ping:external", now, rtt=20.0)
    win._baseline.invalidate()
    for _i in range(win._anomalies.samples):
        win._on_ping_metric_alerts(Metric(id="ping:external", ts=now, rtt_ms=900.0, loss_pct=0.0))
    events = [e for e in win._db.get_events(0) if e.event_type == EventType.ANOMALY]
    assert len(events) == 1
    win._on_wifi({"own": wifi.parse_interface(INTERFACE_EN), "networks": wifi.parse_networks(NETWORKS_EN)})
    win._on_dns({"router": "r", "results": {"r": 200.0, "1.1.1.1": 10.0}})
    recs = win._tab_recommendations._engine.get_recommendations()
    assert any("1.1.1.1" in r for r in recs) and any("Wi-Fi" in r for r in recs)
    assert win._tab_dashboard._chart_wifi.points()[-1][1] == 55


def test_new_device_at_night_marked(win, monkeypatch):
    from netops.core.models import Node, NodeState, NodeType

    monkeypatch.setattr(win, "_is_night", lambda: True)
    win._on_devices_found([Node(id="AA:00:00:00:00:77", node_type=NodeType.PHONE, mac="AA:00:00:00:00:77",
                                ip="192.168.0.77", hostname="stranger", state=NodeState.ONLINE)])
    ev = [e for e in win._db.get_events(0) if e.event_type == EventType.NODE_DISCOVERED]
    assert ev and "ev_device_new_night" in ev[0].description and ev[0].level.value == "WARNING"


def test_is_night_uses_quiet_hours(win, monkeypatch):
    monkeypatch.setattr(time, "strftime", lambda fmt, *a: "13:00" if fmt == "%H:%M" else "x")
    assert not win._is_night()
    win._settings.set("notifications", {"quiet_hours": {"enabled": True, "start": "12:00", "end": "14:00"}})
    assert win._is_night()


def test_month_report_has_forecast(db, tmp_path):
    from netops.analysis.graph import NetworkGraph
    from netops.analysis.report import build_period_report, export_period_html

    now = time.time()
    base = int(now // 3600) * 3600
    for d in range(20, 0, -1):
        _hourly(db, "router:wan", base - d * 86400, bps=(30 + (20 - d) * 1.5) * 1e6)
    report = build_period_report(db, NetworkGraph(), 30, now, capacity_bps=100e6)
    assert report.forecast and report.forecast in export_period_html(tmp_path / "m.html", report).read_text("utf-8")
    assert build_period_report(db, NetworkGraph(), 7, now, capacity_bps=100e6).forecast == ""
