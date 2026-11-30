"""
Головне вікно в мобільних мережах (0.4.4, етап 3): на лімітному з'єднанні speedtest зупинено, а traceroute
рідший; телефон як точка доступу - без зонда роутера і без «помилки»; IPv6-only - ping і traceroute через
IPv6; лічильник мобільних даних і сповіщення про ліміт. Стан підключення подається вручну (без WinRT/netsh).
"""
import sys

import pytest
from PySide6.QtWidgets import QApplication

from netops.collectors.connection import IPV6_TARGETS, ConnectionInfo
from netops.core.models import EventType, Metric
from netops.gui.main_window import MainWindow


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def win(qapp):
    window = MainWindow()
    events = []
    original = window._on_event
    window._on_event = lambda e: (events.append(e), original(e))
    window.events = events
    yield window
    window._quitting = True
    window.close()


def test_speedtest_waits_for_connection_state(win):
    """До першого стану підключення speedtest не стартує (міг би завантажити 10 МБ мобільних даних)."""
    assert win._speedtest_collector is not None and not win._speedtest_collector.collecting


def test_unmetered_starts_speedtest_metered_stops_it(win):
    win._on_connection_changed(ConnectionInfo(kind="ethernet", metered=False))
    assert win._speedtest_collector.collecting
    assert win._traceroute_collector.interval_s == win._tracert_interval
    assert win._info_data.parentWidget().isHidden()

    win._on_connection_changed(ConnectionInfo(kind="wifi", metered=True, cost_type="fixed"))
    assert not win._speedtest_collector.collecting
    assert win._traceroute_collector.interval_s == win._tracert_interval * 4
    assert not win._info_data.parentWidget().isHidden()
    assert "лімітне" in win._info_conn.text()
    assert [e.event_type for e in win.events] == [EventType.CONNECTION]

    win._on_connection_changed(ConnectionInfo(kind="wifi", metered=False))
    assert win._speedtest_collector.collecting and len(win.events) == 2


def test_never_metered_mode_overrides_windows(win):
    win._settings.set("metered_mode", "off")
    win._on_connection_changed(ConnectionInfo(kind="wwan", metered=True))
    assert win._speedtest_collector.collecting


def test_metered_without_saving_keeps_speedtest(win):
    win._settings.set("metered_save_traffic", False)
    win._on_connection_changed(ConnectionInfo(kind="wifi", metered=True))
    assert win._metered and win._speedtest_collector.collecting
    assert win._traceroute_collector.interval_s == win._tracert_interval


def test_hotspot_skips_router_probe_without_error(win, monkeypatch):
    started = []
    monkeypatch.setattr("netops.gui.main_window._ProbeThread.start", lambda self: started.append("probe"))
    win._gateway_ip = "192.168.43.1"
    win._on_probe_router()
    assert started == []
    assert win._conn_msgid == "Phone hotspot"
    assert win._tab_settings._driver_statuses == []                  # не «жоден драйвер не працює»
    win._on_connection_changed(ConnectionInfo(kind="wifi", metered=None))
    assert win._connection.hotspot == "android" and win._metered     # Windows не знає - телефон лімітний
    assert "не помилка" in win._tab_settings._lbl_connection.text()


def test_ipv6_only_switches_ping_and_traceroute(win):
    v4_ping = win._ping_collector.targets
    win._on_connection_changed(ConnectionInfo(kind="wwan", ipv4=False, ipv6=True, metered=True))
    assert win._ping_collector.targets["dns"] == IPV6_TARGETS["dns"]
    assert "gateway" not in win._ping_collector.targets or ":" in win._ping_collector.targets["gateway"]
    assert all(":" in t for t in win._traceroute_collector.targets)
    assert any(e.event_type == EventType.CONNECTION and "ev_ipv6_only" in e.description for e in win.events)

    win._on_connection_changed(ConnectionInfo(kind="wwan", ipv4=True, ipv6=True, clat=True, metered=True))
    assert win._ping_collector.targets == v4_ping                      # 464XLAT: IPv4 знову працює
    assert "464XLAT" in win._tab_settings._lbl_connection.text()


def test_mobile_data_counter_and_limit_event(win):
    win._settings.set("mobile_data_limit_mb", 1)
    win._apply_runtime_settings()
    win._on_connection_changed(ConnectionInfo(kind="wwan", metered=True))
    metrics = {"Cellular": Metric(id="iface:Cellular", ts=0, rx_bps=8_000_000, tx_bps=0)}
    win._data_meter.add_rates(0, 0, now=1000.0)
    win._data_meter.add_rates(8_000_000, 0, now=1001.0)                # 1 МБ - ліміт вичерпано
    win._data_ui_ts = 0
    win._count_mobile_data(metrics)
    limit_events = [e for e in win.events if e.event_type == EventType.DATA_LIMIT]
    assert len(limit_events) == 1 and "ev_data_over" in limit_events[0].description
    assert "МБ" in win._info_data.text()


def test_lte_signal_from_driver_shown_in_sidebar(win):
    win._on_router_clients({"router": "192.168.8.1", "source": "huawei_hilink",
                            "mobile": {"operator": "Kyivstar", "network_type": "LTE", "band": "B3",
                                       "rsrp": -95.0, "rsrq": -11.0, "sinr": 8.0, "rssi": -67.0,
                                       "signal_pct": 80, "roaming": False, "data_month": 5_500_000_000}})
    assert not win._info_signal.parentWidget().isHidden()
    assert win._info_signal.text().startswith("LTE · B3 · -95 дБм")
    assert "Kyivstar" in win._info_signal.toolTip() and "ГБ" in win._info_signal.toolTip()


def test_wwan_modem_signal_without_driver(win):
    win._on_connection_changed(ConnectionInfo(kind="wwan", metered=True, wwan=[
        {"name": "Cellular", "connected": True, "provider": "lifecell", "signal_pct": 74, "rssi_dbm": -69,
         "cellular_class": "GSM", "roaming": False}]))
    assert win._mobile_signal["source"] == "wwan" and win._mobile_signal["operator"] == "lifecell"
    assert "-69 дБм" in win._info_signal.text()
