"""Мобільні мережі (0.4.4, етап 3): LTE-драйвери на фікстурах, netsh mbn, лімітне з'єднання,
телефон як точка доступу, IPv6-only / 464XLAT, лічильник мобільних даних.

Мережа, WinRT і netsh не викликаються: функції вартості, маршрутів і модему підмінено."""
import socket
from datetime import datetime

import pytest

from netops.collectors import connection as conn
from netops.collectors.router.drivers import registry
from netops.collectors.router.drivers.base import MobileSignal, RouterDriver, parse_number, signal_quality
from netops.collectors.router.drivers.huawei import HuaweiHilinkDriver, hilink_password
from netops.collectors.router.drivers.netgear_lte import NetgearLteDriver
from netops.collectors.router.drivers.zte import ZteDriver
from netops.collectors.traceroute import _parse_tracert_line
from netops.core.data_usage import OVER, WARN, DataUsageMeter, format_bytes, month_bounds
from tests.router_fixtures import serve


@pytest.fixture(scope="session")
def httpserver_listen_address():
    return ("127.0.0.1", 0)


def make(cls, httpserver, password="secret", username="admin") -> RouterDriver:
    return cls("127.0.0.1", username, password, base_url=httpserver.url_for("").rstrip("/"), timeout=3)


def by_mac(clients):
    return {c.mac: c for c in clients}


# --- спільне --------------------------------------------------------------------------------------
def test_parse_number_and_quality():
    assert parse_number("-95dBm") == -95.0 and parse_number(">=30dB") == 30.0 and parse_number("") is None
    assert parse_number("-11,5 dB") == -11.5 and parse_number(True) is None
    assert signal_quality({"rsrp": -75, "sinr": 22}) == "excellent"
    assert signal_quality({"rsrp": -95, "sinr": 22}) == "fair"          # оцінка - за гіршим показником
    assert signal_quality({"rsrp": -110}) == "poor"
    assert signal_quality({"signal_pct": 65}) == "good" and signal_quality({}) == ""


# --- Huawei HiLink --------------------------------------------------------------------------------
def test_hilink_password_type_4():
    assert hilink_password("admin", "secret", "tok123") == \
        "NDAxZWVmOWNiMTA3MzBjNjkwN2YzZGU1NTQ1ODUzY2JjNzg2MzIwNmUzZWQzNzY1MjRkYWRlMTk4YjY2Yjk0Nw=="


def test_huawei_b525_login_clients_signal(httpserver):
    serve(httpserver, "huawei_b525")
    d = make(HuaweiHilinkDriver, httpserver)
    assert d.detect() and d.info["model"] == "B525s-23a"
    clients = by_mac(d.clients())
    phone, pc = clients["02:4E:00:00:00:01"], clients["02:4E:00:00:00:02"]
    assert (phone.hostname, phone.ip, phone.medium, phone.port_name) == \
        ("Mom's phone", "192.168.8.100", "wifi", "5GHz")               # ім'я з роутера важливіше
    assert (pc.medium, pc.port_name, pc.active) == ("wired", "LAN", False)
    sig = d.mobile_signal()
    assert (sig.operator, sig.network_type, sig.band) == ("Kyivstar", "LTE", "B3")
    assert (sig.rsrp, sig.rsrq, sig.sinr, sig.rssi) == (-95.0, -11.0, 8.0, -67.0)
    assert sig.signal_pct == 80 and sig.connected is True and sig.roaming is False
    assert sig.data_session == 1_200_000 and sig.data_month == 5_500_000_000


def test_huawei_wrong_password(httpserver):
    serve(httpserver, "huawei_b525")
    d = make(HuaweiHilinkDriver, httpserver, password="wrong")
    assert d.detect()
    assert registry.probe_driver(d).state == registry.LOGIN_FAILED


def test_huawei_without_password_still_gives_signal(httpserver):
    """Без пароля клієнтів не видно (100003), але драйвер працює: сигнал і оператор доступні."""
    serve(httpserver, "huawei_b525")
    d = make(HuaweiHilinkDriver, httpserver, password="")
    assert registry.probe_driver(d).state == registry.ACTIVE
    assert d.clients() == []
    sig = d.mobile_signal()
    assert sig.operator == "Kyivstar" and sig.data_month is None        # місячний лічильник - лише після входу


def test_huawei_e3372_usb_modem(httpserver):
    serve(httpserver, "huawei_e3372")
    d = make(HuaweiHilinkDriver, httpserver, password="")
    assert d.detect()
    assert d.clients() == []                                           # у модему немає Wi-Fi/LAN
    sig = d.mobile_signal()
    assert (sig.operator, sig.network_type, sig.band, sig.rsrp, sig.sinr) == ("lifecell", "LTE", "", -108.0, 30.0)
    assert sig.roaming is True and sig.signal_pct == 40 and sig.data_month is None


# --- ZTE ------------------------------------------------------------------------------------------
def test_zte_mf79u_base64_login(httpserver):
    serve(httpserver, "zte_mf79u")
    d = make(ZteDriver, httpserver)
    assert d.detect() and d.info["firmware"] == "BD_MF79UV1.0.0B05"
    d.ensure_login()
    clients = by_mac(d.clients())
    assert clients["02:5A:00:00:00:01"].hostname == "iPad" and clients["02:5A:00:00:00:01"].medium == "wifi"
    sig = d.mobile_signal()
    assert (sig.operator, sig.network_type, sig.band, sig.rsrp, sig.sinr) == ("Vodafone UA", "LTE", "B20", -97.0, 6.5)
    assert sig.connected is True and sig.roaming is False
    assert sig.data_session == 10_000 and sig.data_month == 1_000_000


def test_zte_mf286d_ld_login_and_5g(httpserver):
    serve(httpserver, "zte_mf286d")
    d = make(ZteDriver, httpserver)
    assert registry.probe_driver(d).state == registry.ACTIVE
    clients = by_mac(d.clients())
    assert clients["02:5B:00:00:00:01"].medium == "wifi" and clients["02:5B:00:00:00:02"].port_name == "LAN"
    sig = d.mobile_signal()
    assert (sig.network_type, sig.band, sig.sinr, sig.rsrp) == ("5G NSA", "B3+n78", 15.0, -88.0)
    assert sig.data_session is None and sig.data_month == 1000


def test_zte_wrong_password(httpserver):
    serve(httpserver, "zte_mf286d")
    d = make(ZteDriver, httpserver, password="nope")
    assert registry.probe_driver(d).state == registry.LOGIN_FAILED


# --- NETGEAR Nighthawk M --------------------------------------------------------------------------
def test_netgear_mr1100_guest(httpserver):
    serve(httpserver, "netgear_mr1100")
    d = make(NetgearLteDriver, httpserver, password="")
    assert d.detect() and d.info["model"] == "MR1100"
    assert d.clients() == []
    sig = d.mobile_signal()
    assert (sig.operator, sig.network_type, sig.band, sig.rsrp, sig.sinr) == ("Vodafone UA", "LTE", "B7", -94.0, None)
    assert sig.signal_pct == 80 and sig.data_month == 1234567890


def test_netgear_mr2100_admin(httpserver):
    serve(httpserver, "netgear_mr2100")
    d = make(NetgearLteDriver, httpserver)
    assert registry.probe_driver(d).state == registry.ACTIVE
    clients = by_mac(d.clients())
    assert clients["02:6C:00:00:00:01"].medium == "wifi" and clients["02:6C:00:00:00:02"].medium == "wired"
    sig = d.mobile_signal()
    assert sig.network_type == "5G NSA" and sig.roaming is True and sig.sinr == 17.0


def test_netgear_mr2100_wrong_password(httpserver):
    serve(httpserver, "netgear_mr2100")
    d = make(NetgearLteDriver, httpserver, password="nope")
    assert registry.probe_driver(d).state == registry.LOGIN_FAILED


# --- вибір драйвера і колектор --------------------------------------------------------------------
def _select(httpserver, **kw):
    base = httpserver.url_for("").rstrip("/")

    def factory(cls, host, username, password, timeout, community):
        return cls(host, username, password, timeout=timeout, community=community, base_url=base)

    return registry.select_driver("127.0.0.1", "admin", "secret", make=factory, timeout=2, **kw)


def test_lte_router_found_only_with_experimental(httpserver):
    serve(httpserver, "huawei_b525")
    driver, statuses = _select(httpserver)
    assert driver is None
    assert {s.name: s.state for s in statuses}["huawei_hilink"] == registry.DISABLED
    driver, _ = _select(httpserver, allow_experimental=True)
    assert driver is not None and driver.name == "huawei_hilink"


def test_collector_polls_signal_more_often_than_clients(httpserver):
    serve(httpserver, "huawei_b525")
    d = make(HuaweiHilinkDriver, httpserver)
    collector = registry.RouterDriverCollector(d, interval_s=60, signal_interval_s=20)
    assert collector.interval_s == 20
    payloads = [collector.poll_once()[0] for _ in range(4)]
    assert ["clients" in p for p in payloads] == [True, False, False, True]
    assert all(p["mobile"]["operator"] == "Kyivstar" for p in payloads)


def test_collector_without_signal_keeps_interval():
    class Dummy(RouterDriver):
        name = "dummy"
        capabilities = frozenset({"clients"})

        def clients(self):
            return []

    collector = registry.RouterDriverCollector(Dummy("h"), interval_s=60)
    assert collector.interval_s == 60
    data, failed = collector.poll_once()
    assert data["clients"] == [] and "mobile" not in data and failed is None


def test_mobile_signal_empty():
    assert MobileSignal().empty and not MobileSignal(operator="X").empty


# --- netsh mbn ------------------------------------------------------------------------------------
NETSH_EN = """
There is 1 interface on the system:

    Name               : Cellular
    Description        : Generic Mobile Broadband Adapter
    GUID               : {0f0d1a2b-0000-0000-0000-000000000000}
    Physical Address   : 00:a0:c6:00:00:00
    State              : Connected
    Device type        : Mobile Broadband device is embedded in the system
    Cellular class     : GSM
    Device Id          : 356700000000000
    Manufacturer       : Quectel
    Model              : EM120R-GL
    Firmware Version   : EM120RGLAPR02A07M4G
    Provider Name      : Kyivstar
    Roaming            : Not roaming
    Signal             : 74%
    RSSI / RSCP        : 22 (-69 dBm)
"""

NETSH_UK = """
У системі є 1 інтерфейс:

    Ім'я               : Стільниковий зв'язок
    Стан               : Підключено
    Модель             : Snapdragon X12
    Ім'я постачальника : Vodafone UA
    Роумінг            : Роумінг
    Сигнал             : 41%
    RSSI / RSCP        : 9 (-95 dBm)
"""


def test_parse_netsh_mbn_english():
    (iface,) = conn.parse_netsh_mbn(NETSH_EN)
    assert iface["name"] == "Cellular" and iface["provider"] == "Kyivstar" and iface["model"] == "EM120R-GL"
    assert iface["connected"] is True and iface["roaming"] is False
    assert (iface["signal_pct"], iface["rssi_dbm"]) == (74, -69)


def test_parse_netsh_mbn_ukrainian():
    (iface,) = conn.parse_netsh_mbn(NETSH_UK)
    assert iface["provider"] == "Vodafone UA" and iface["connected"] is True and iface["roaming"] is True
    assert (iface["signal_pct"], iface["rssi_dbm"]) == (41, -95)


def test_parse_netsh_mbn_two_interfaces_and_none():
    text = NETSH_EN + NETSH_EN.replace("Cellular", "Cellular 2").replace("State              : Connected",
                                                                         "State              : Disconnected")
    first, second = conn.parse_netsh_mbn(text)
    assert first["connected"] is True and second["name"] == "Cellular 2" and second["connected"] is False
    assert conn.parse_netsh_mbn("Mobile Broadband Service (wwansvc) is not running.") == []
    assert conn.parse_netsh_mbn("There is no Mobile Broadband interface") == []


# --- лімітне з'єднання й хотспот ------------------------------------------------------------------
def test_detect_hotspot():
    assert conn.detect_hotspot("192.168.43.1") == conn.HOTSPOT_ANDROID
    assert conn.detect_hotspot("172.20.10.1") == conn.HOTSPOT_IPHONE
    assert conn.detect_hotspot(None, "172.20.10.5") == conn.HOTSPOT_IPHONE
    assert conn.detect_hotspot("192.168.0.1") == "" and conn.detect_hotspot("garbage") == ""


@pytest.mark.parametrize("info, mode, expected", [
    (conn.ConnectionInfo(kind="wifi", metered=False), "auto", False),
    (conn.ConnectionInfo(kind="wifi", metered=True), "auto", True),
    (conn.ConnectionInfo(kind="ethernet", metered=False, roaming=True), "auto", True),
    (conn.ConnectionInfo(kind="wifi", metered=None, hotspot="android"), "auto", True),     # Windows не знає
    (conn.ConnectionInfo(kind="wifi", metered=False, hotspot="iphone"), "auto", True),     # телефон - бережемо дані
    (conn.ConnectionInfo(kind="wwan", metered=None), "auto", True),
    (conn.ConnectionInfo(kind="ethernet", metered=None), "auto", False),
    (conn.ConnectionInfo(kind="wwan", metered=True), "off", False),
    (conn.ConnectionInfo(kind="ethernet", metered=False), "on", True),
])
def test_is_metered(info, mode, expected):
    assert info.is_metered(mode) is expected


def _monitor(profile=None, families=None, nat64=False, wwan=None, gateway="192.168.0.1"):
    calls = {"wwan": 0}

    def wwan_fn():
        calls["wwan"] += 1
        return wwan or []

    mon = conn.ConnectionMonitor(
        gateway=lambda: gateway, interval_s=30,
        profile_fn=lambda: profile,
        families_fn=lambda: families or {"ipv4": True, "ipv6": False, "clat": False, "v4_source": "192.168.0.5"},
        nat64_fn=lambda: nat64, wwan_fn=wwan_fn)
    return mon, calls


def test_monitor_reports_only_changes():
    profile = {"kind": "wifi", "profile_name": "Home", "cost_type": "unrestricted", "metered": False,
               "roaming": False, "over_data_limit": False, "approaching_data_limit": False}
    mon, calls = _monitor(profile=profile)
    first = mon.poll_once()
    assert first.kind == "wifi" and first.profile_name == "Home" and first.metered is False
    assert mon.poll_once() is None                       # нічого не змінилось
    profile["metered"], profile["cost_type"] = True, "fixed"
    assert mon.poll_once().is_metered()
    assert calls["wwan"] == 0                            # netsh не запускається без мобільного профілю


def test_monitor_wwan_from_netsh_without_winrt():
    mon, calls = _monitor(profile=None, wwan=conn.parse_netsh_mbn(NETSH_EN), gateway="10.0.0.1")
    info = mon.poll_once()
    assert info.kind == "wwan" and info.wwan[0]["provider"] == "Kyivstar" and info.is_metered()
    assert calls["wwan"] == 1


def test_monitor_hotspot_by_gateway():
    mon, _ = _monitor(gateway="172.20.10.1")
    info = mon.poll_once()
    assert info.hotspot == conn.HOTSPOT_IPHONE and info.mobile


def test_monitor_restart_reports_again():
    mon, _ = _monitor()
    assert mon.poll_once() is not None and mon.poll_once() is None
    mon._last = None                                     # start_collecting робить те саме
    assert mon.poll_once() is not None


# --- IPv6-only / 464XLAT --------------------------------------------------------------------------
def test_ip_families_ipv6_only():
    def route(family, target):
        return None if family == socket.AF_INET else "2a02:2378:1000::5"

    fam = conn.ip_families(route)
    assert fam == {"ipv4": False, "ipv6": True, "clat": False, "v4_source": ""}
    assert conn.ConnectionInfo(ipv4=fam["ipv4"], ipv6=fam["ipv6"]).ipv6_only


def test_ip_families_464xlat_clat():
    def route(family, target):
        return "192.0.0.2" if family == socket.AF_INET else "2a02:2378:1000::5"

    fam = conn.ip_families(route)
    assert fam["ipv4"] and fam["clat"] and fam["ipv6"]
    assert not conn.ConnectionInfo(ipv4=True, ipv6=True, clat=True).ipv6_only


def test_ip_families_link_local_ipv6_is_not_internet():
    fam = conn.ip_families(lambda f, t: "192.168.0.5" if f == socket.AF_INET else "fe80::1%12")
    assert fam["ipv4"] and not fam["ipv6"]


def test_detect_nat64():
    assert conn.detect_nat64(lambda name: ["64:ff9b::c000:aa", "64:ff9b::c000:ab"])
    assert not conn.detect_nat64(lambda name: [])
    assert not conn.detect_nat64(lambda name: ["2001:db8::1"])


def test_tracert_ipv6_lines():
    assert _parse_tracert_line("  1    <1 ms    <1 ms    <1 ms  2a02:2378:1000::1")["ip"] == "2a02:2378:1000::1"
    hop = _parse_tracert_line("  3    12 ms    14 ms     *     2001:4860:0:1::5d1")
    assert hop["ip"] == "2001:4860:0:1::5d1" and hop["rtt_ms"] == 13 and round(hop["loss_pct"]) == 33
    assert _parse_tracert_line("  2     *        *        *     Request timed out.")["ip"] is None
    assert _parse_tracert_line("  1     1 ms    <1 ms    <1 ms  192.168.0.1")["ip"] == "192.168.0.1"


def test_ping_collector_set_targets_resets_jitter():
    from netops.collectors.ping import PingCollector, _TargetState

    pc = PingCollector(targets={"gateway": "192.168.0.1", "dns": "1.1.1.1"})
    pc._states["dns"] = _TargetState(prev_rtt=12.0, jitter=3.0)
    pc._states["gateway"] = _TargetState(prev_rtt=1.0)
    pc.set_targets({"gateway": "192.168.0.1", **conn.IPV6_TARGETS})
    assert pc.targets["dns"] == "2606:4700:4700::1111" and pc.targets["external"] == "2001:4860:4860::8888"
    assert pc._states["dns"].prev_rtt is None and pc._states["gateway"].prev_rtt == 1.0   # шлюз не змінився


# --- лічильник мобільних даних --------------------------------------------------------------------
class _MemDb:
    def __init__(self):
        self.rows = {}

    def add_data_usage(self, day, rx, tx):
        r = self.rows.setdefault(day, [0, 0])
        r[0] += rx
        r[1] += tx

    def data_usage(self, first, last):
        sel = [v for d, v in self.rows.items() if first <= d <= last]
        return sum(v[0] for v in sel), sum(v[1] for v in sel)


def _ts(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").timestamp()


def test_meter_counts_bytes_and_months():
    db = _MemDb()
    m = DataUsageMeter(db, flush_every_s=1e9)
    m.add_rates(0, 0, now=_ts("2026-11-30 23:59:58"))
    m.add_rates(8_000_000, 8_000_000, now=_ts("2026-11-30 23:59:59"))      # 1 МБ + 1 МБ за секунду
    assert m.totals(now=_ts("2026-11-30 23:59:59")) == {"today": 2_000_000, "month": 2_000_000}
    m.add_rates(8_000_000, 0, now=_ts("2026-12-01 00:00:00"))               # новий місяць
    m.flush()
    assert db.rows["2026-11-30"] == [1_000_000, 1_000_000] and db.rows["2026-12-01"] == [1_000_000, 0]
    assert m.totals(now=_ts("2026-12-01 00:00:01"))["month"] == 1_000_000


def test_meter_ignores_gaps_and_pause():
    m = DataUsageMeter(_MemDb())
    m.add_rates(8e6, 0, now=1000.0)
    m.add_rates(8e6, 0, now=1100.0)          # 100 с без даних (сон ПК) - рахується не більше 5 с
    assert m.totals(now=1100.0)["today"] == 5_000_000
    m.reset_clock()
    m.add_rates(8e6, 0, now=1200.0)          # перший виклик після паузи нічого не додає
    assert m.totals(now=1200.0)["today"] == 5_000_000


def test_meter_limit_levels_once_per_month():
    m = DataUsageMeter(_MemDb(), limit_mb=10, warn_pct=80, flush_every_s=1e9)
    now = _ts("2026-11-10 12:00:00")
    m.add_rates(0, 0, now=now)
    assert m.check_limit(now) is None
    m.add_rates(8 * 1.7e6, 0, now=now + 5)   # 8.5 МБ - понад 80 %
    assert m.check_limit(now + 5) == WARN and m.check_limit(now + 6) is None
    m.add_rates(8 * 0.4e6, 0, now=now + 10)  # 10.5 МБ
    assert m.check_limit(now + 10) == OVER and m.check_limit(now + 11) is None
    assert DataUsageMeter(_MemDb(), limit_mb=0).check_limit() is None


def test_month_bounds_and_format():
    assert month_bounds(_ts("2026-12-15 10:00:00")) == ("2026-12-01", "2026-12-31")
    assert month_bounds(_ts("2028-02-03 10:00:00")) == ("2028-02-01", "2028-02-29")
    assert format_bytes(1_270_000_000).endswith("GB") or format_bytes(1_270_000_000).endswith("ГБ")
    assert format_bytes(512).split()[0] == "512"


def test_database_data_usage(tmp_path):
    from netops.core.database import Database

    db = Database(tmp_path / "t.db")
    db.open()
    db.add_data_usage("2026-11-30", 100, 50)
    db.add_data_usage("2026-11-30", 1, 1)
    db.add_data_usage("2026-12-01", 7, 0)
    assert db.data_usage("2026-11-01", "2026-11-30") == (101, 51)
    assert db.data_usage("2026-12-01", "2026-12-31") == (7, 0)
    db.close()
