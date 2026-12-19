"""
Нові драйвери роутерів (бета): Xiaomi Mi Router / Redmi (MiWiFi) і Mercusys MR (протокол TP-Link LuCI).
Роутери - імітатори за відкритими клієнтами (tests/router_fixtures.py), не живі пристрої.
"""
import hashlib

import pytest

from netops.collectors.router.drivers import registry
from netops.collectors.router.drivers.mercusys import MercusysDriver
from netops.collectors.router.drivers.tplink import TplinkDriver
from netops.collectors.router.drivers.xiaomi import PUBLIC_KEY, XiaomiDriver, password_hash
from tests.router_fixtures import serve


@pytest.fixture(scope="session")
def httpserver_listen_address():
    return ("127.0.0.1", 0)


def make(cls, httpserver, password="secret", username=""):
    return cls("127.0.0.1", username, password, base_url=httpserver.url_for("").rstrip("/"), timeout=3)


def by_mac(clients):
    return {c.mac: c for c in clients}


# --- Xiaomi ---------------------------------------------------------------------------------------
def test_xiaomi_password_hash_scheme():
    nonce = "0_aa:bb_1700000000_42"
    inner = hashlib.sha1(("secret" + PUBLIC_KEY).encode()).hexdigest()
    assert password_hash("secret", PUBLIC_KEY, nonce) == hashlib.sha1((nonce + inner).encode()).hexdigest()
    inner256 = hashlib.sha256(("secret" + PUBLIC_KEY).encode()).hexdigest()
    assert password_hash("secret", PUBLIC_KEY, nonce, "sha256") == \
        hashlib.sha256((nonce + inner256).encode()).hexdigest()


def test_xiaomi_4a_clients_traffic_and_wan(httpserver):
    fx = serve(httpserver, "xiaomi_r4a")
    d = make(XiaomiDriver, httpserver)
    assert d.detect()
    assert registry.probe_driver(d).state == registry.ACTIVE
    assert d.info == {"model": "R4A", "firmware": "3.0.27"}
    c = by_mac(d.clients())
    phone, pc, nameless, guest = (c["02:5A:00:00:00:0%d" % i] for i in range(1, 5))
    assert (phone.hostname, phone.ip, phone.port_name, phone.medium) == \
        ("Redmi-Note-12", "192.168.31.101", "5 GHz", "wifi")
    assert (pc.hostname, pc.medium, pc.port_name) == ("DESKTOP-4A", "wired", "LAN")   # oname, коли name порожній
    assert nameless.hostname == "" and nameless.port_name == "2.4 GHz"                # ім'я = MAC -> немає імені
    assert guest.port_name == "Wi-Fi guest" and guest.ip == ""
    assert (phone.rx_bytes, phone.tx_bytes) == (52428800, 1048576)
    assert guest.rx_bytes is None
    assert d.wan_counters() == (987654321, 123456789)
    nonce = fx["_xiaomi_attempts"][0]
    assert nonce.startswith("0_xq-r4a-0001_")                                         # deviceId зі сторінки


def test_xiaomi_newer_firmware_falls_back_to_sha256(httpserver):
    fx = serve(httpserver, "xiaomi_ax3000t")
    d = make(XiaomiDriver, httpserver, password="pa$$w0rd")
    assert d.detect()
    assert registry.probe_driver(d).state == registry.ACTIVE
    assert len(fx["_xiaomi_attempts"]) == 2                     # SHA-1 відхилено, SHA-256 прийнято - і все
    assert d.info["model"] == "xiaomi.router.ra82"
    c = by_mac(d.clients())
    assert c["02:5B:00:00:00:01"].port_name == "5 GHz game"
    assert c["02:5B:00:00:00:02"].extra.get("access_point") is True
    assert c["02:5B:00:00:00:01"].rx_bytes is None                   # status недоступний - без трафіку, без помилки
    assert d.wan_counters() is None


def test_xiaomi_wrong_password_two_attempts_only(httpserver):
    fx = serve(httpserver, "xiaomi_r4a")
    d = make(XiaomiDriver, httpserver, password="wrong")
    assert registry.probe_driver(d).state == registry.LOGIN_FAILED
    assert len(fx["_xiaomi_attempts"]) == 2


def test_xiaomi_needs_password_and_is_experimental(httpserver):
    serve(httpserver, "xiaomi_r4a")
    assert registry.probe_driver(make(XiaomiDriver, httpserver, password="")).state == registry.NEEDS_LOGIN
    assert XiaomiDriver.experimental and XiaomiDriver in registry.DRIVER_CLASSES


def test_xiaomi_not_detected_on_other_routers(httpserver):
    serve(httpserver, "tplink_archer_c6")
    assert not make(XiaomiDriver, httpserver).detect()


# --- Mercusys -------------------------------------------------------------------------------------
def test_mercusys_mr70x(httpserver):
    serve(httpserver, "mercusys_mr70x")
    d = make(MercusysDriver, httpserver)
    assert d.detect()
    assert registry.probe_driver(d).state == registry.ACTIVE and d.info["model"] == "MR70X"
    c = by_mac(d.clients())
    assert (c["02:7E:00:00:00:01"].medium, c["02:7E:00:00:00:01"].hostname) == ("wired", "Gaming-PC")
    assert c["02:7E:00:00:00:02"].port_name == "5 GHz"
    assert c["02:7E:00:00:00:04"].port_name == "2.4 GHz guest"


def test_mercusys_sends_web_ui_headers(httpserver):
    serve(httpserver, "mercusys_mr70x")
    d = make(MercusysDriver, httpserver)
    assert d.session.headers["Referer"].endswith("/webpages/index.html")
    assert d.session.headers["Origin"] == d.base_url


def test_mercusys_not_claimed_for_tplink_and_checked_before_it(httpserver):
    serve(httpserver, "tplink_archer_c6")
    assert not make(MercusysDriver, httpserver).detect()        # сторінка без бренду -> лишається TP-Link
    assert make(TplinkDriver, httpserver).detect()
    order = list(registry.DRIVER_CLASSES)
    assert order.index(MercusysDriver) < order.index(TplinkDriver)


def test_mercusys_wrong_password(httpserver):
    serve(httpserver, "mercusys_mr70x")
    assert registry.probe_driver(make(MercusysDriver, httpserver, password="nope")).state == registry.LOGIN_FAILED


# --- D-Link HNAP ----------------------------------------------------------------------------------
from netops.collectors.router.drivers.cudy import CudyDriver, parse_devices  # noqa: E402
from netops.collectors.router.drivers.dlink import DlinkHnapDriver  # noqa: E402
from netops.collectors.router.drivers.huawei_ont import HuaweiOntDriver, parse_user_devices  # noqa: E402
from netops.collectors.router.drivers.huawei_wifi import HuaweiWifiDriver  # noqa: E402
from netops.collectors.router.drivers.zte_ont import ZteOntDriver  # noqa: E402


@pytest.fixture
def hnap_headers(monkeypatch):
    """Тестовий сервер werkzeug відкидає заголовки з «_»; справжні D-Link приймають HNAP_AUTH - пропускаємо його."""
    from werkzeug.serving import WSGIRequestHandler

    original = WSGIRequestHandler.make_environ

    def make_environ(self):
        environ = original(self)
        if self.headers.get("HNAP_AUTH"):
            environ["HTTP_HNAP_AUTH"] = self.headers["HNAP_AUTH"]
        return environ

    monkeypatch.setattr(WSGIRequestHandler, "make_environ", make_environ)


@pytest.mark.usefixtures("hnap_headers")
def test_dlink_hnap_login_and_clients(httpserver):
    serve(httpserver, "dlink_dir842")
    d = make(DlinkHnapDriver, httpserver)
    assert d.detect() and d.info == {"model": "DIR-842", "firmware": "3.13"}
    assert registry.probe_driver(d).state == registry.ACTIVE
    c = by_mac(d.clients())
    assert set(c) == {"02:D1:00:00:00:01", "02:D1:00:00:00:02", "02:D1:00:00:00:03"}     # OFFLINE - не в мережі
    assert (c["02:D1:00:00:00:01"].hostname, c["02:D1:00:00:00:01"].port_name) == ("Pixel-7", "5 GHz")
    assert (c["02:D1:00:00:00:02"].medium, c["02:D1:00:00:00:02"].hostname) == ("wired", "DESKTOP-DL")
    assert c["02:D1:00:00:00:03"].port_name == "2.4 GHz"


@pytest.mark.usefixtures("hnap_headers")
def test_dlink_wrong_password(httpserver):
    serve(httpserver, "dlink_dir842")
    assert registry.probe_driver(make(DlinkHnapDriver, httpserver, password="nope")).state == registry.LOGIN_FAILED


# --- Huawei WiFi AX -------------------------------------------------------------------------------
def test_huawei_wifi_scram_login_and_hosts(httpserver):
    serve(httpserver, "huawei_ax3")
    d = make(HuaweiWifiDriver, httpserver)
    assert d.detect()
    assert registry.probe_driver(d).state == registry.ACTIVE
    assert d.info == {"model": "WS7200", "firmware": "10.0.5.18"}
    c = by_mac(d.clients())
    assert "02:A3:00:00:00:04" not in c                                                 # Active = false
    phone = c["02:A3:00:00:00:01"]
    assert (phone.hostname, phone.port_name, phone.signal_dbm) == ("Dad's phone", "5 GHz", -48)
    assert (c["02:A3:00:00:00:02"].medium, c["02:A3:00:00:00:02"].hostname) == ("wired", "NAS")
    assert c["02:A3:00:00:00:03"].port_name == "2.4 GHz guest"


def test_huawei_wifi_wrong_password(httpserver):
    serve(httpserver, "huawei_ax3")
    assert registry.probe_driver(make(HuaweiWifiDriver, httpserver, password="nope")).state == registry.LOGIN_FAILED


# --- Cudy -----------------------------------------------------------------------------------------
def test_cudy_salt_token_login_and_device_table(httpserver):
    serve(httpserver, "cudy_wr1300")
    d = make(CudyDriver, httpserver)
    assert d.detect() and d.info["model"] == "WR1300 V4.0"
    assert registry.probe_driver(d).state == registry.ACTIVE
    c = by_mac(d.clients())
    assert (c["02:CD:00:00:00:01"].hostname, c["02:CD:00:00:00:01"].ip, c["02:CD:00:00:00:01"].port_name) == \
        ("Galaxy-S23", "192.168.10.101", "5 GHz")
    assert (c["02:CD:00:00:00:02"].medium, c["02:CD:00:00:00:02"].hostname) == ("wired", "DESKTOP-CU")
    assert c["02:CD:00:00:00:03"].hostname == "" and c["02:CD:00:00:00:03"].port_name == "2.4 GHz"


def test_cudy_newer_firmware_rsa_login(httpserver):
    serve(httpserver, "cudy_wr3000_rsa")
    d = make(CudyDriver, httpserver, password="pa$$w0rd")
    assert registry.probe_driver(d).state == registry.ACTIVE
    assert [x.hostname for x in d.clients()] == ["iPad"]


def test_cudy_wrong_password(httpserver):
    serve(httpserver, "cudy_wr1300")
    assert registry.probe_driver(make(CudyDriver, httpserver, password="nope")).state == registry.LOGIN_FAILED


def test_cudy_legacy_div_layout():
    page = ('<table><tr><td><div id="cbi-1-ipmac">192.168.10.9\n02:CF:00:00:00:09</div></td>'
            '<td><div id="cbi-1-hostname">Laptop<br/>2.4G</div></td></tr></table>')
    (row,) = parse_devices(page)
    assert (row.mac, row.ip, row.hostname, row.port_name) == ("02:CF:00:00:00:09", "192.168.10.9", "Laptop", "2.4 GHz")


# --- ZTE ONT --------------------------------------------------------------------------------------
def test_zte_f670l_login_and_clients(httpserver):
    serve(httpserver, "zte_f670l")
    d = make(ZteOntDriver, httpserver)
    assert d.detect()
    assert registry.probe_driver(d).state == registry.ACTIVE
    c = by_mac(d.clients())
    assert (c["02:F6:00:00:00:01"].medium, c["02:F6:00:00:00:01"].port_name) == ("wired", "LAN1")
    assert (c["02:F6:00:00:00:02"].hostname, c["02:F6:00:00:00:02"].medium) == ("iPhone", "wifi")
    assert c["02:F6:00:00:00:03"].ip == "192.168.1.4"


def test_zte_ont_wrong_password(httpserver):
    serve(httpserver, "zte_f670l")
    assert registry.probe_driver(make(ZteOntDriver, httpserver, password="nope")).state == registry.LOGIN_FAILED


# --- Huawei ONT -----------------------------------------------------------------------------------
def test_huawei_ont_form_login_and_userdevices(httpserver):
    serve(httpserver, "huawei_hg8145v5")
    d = make(HuaweiOntDriver, httpserver, username="root")
    assert d.detect()
    assert registry.probe_driver(d).state == registry.ACTIVE
    c = by_mac(d.clients())
    assert set(c) == {"02:8A:00:00:00:01", "02:8A:00:00:00:02"}                          # Offline - пропущено
    phone = c["02:8A:00:00:00:01"]
    assert (phone.ip, phone.hostname, phone.port_name, phone.medium) == \
        ("192.168.100.2", "Redmi-Note", "SSID1", "wifi")                                 # \x2e, \x3a розкодовано
    assert c["02:8A:00:00:00:02"].medium == "wired"


def test_huawei_ont_cookie_login_variant(httpserver):
    fx = serve(httpserver, "huawei_hg8245h_cookie")
    d = make(HuaweiOntDriver, httpserver, password="admin123", username="telecomadmin")
    assert registry.probe_driver(d).state == registry.ACTIVE
    assert fx["_ont_attempts"] == [False, True]                                           # дві спроби, не більше
    assert [x.hostname for x in d.clients()] == ["PC-1"]


def test_huawei_ont_wrong_password(httpserver):
    fx = serve(httpserver, "huawei_hg8145v5")
    d = make(HuaweiOntDriver, httpserver, password="nope", username="root")
    assert registry.probe_driver(d).state == registry.LOGIN_FAILED
    assert len(fx["_ont_attempts"]) == 2


def test_huawei_ont_parser_handles_parentheses_in_names():
    (rec,) = parse_user_devices('new Array(new USERDevice("a","1.1.1.1","m","LAN1","b","c","Online",'
                                '"d","e","TV (kitchen)","f"),null);')
    assert rec[9] == "TV (kitchen)" and len(rec) == 11


# --- реєстр ---------------------------------------------------------------------------------------
def test_new_drivers_registered_experimental_and_not_confused(httpserver):
    serve(httpserver, "tplink_archer_c6")
    for cls in (DlinkHnapDriver, HuaweiWifiDriver, CudyDriver, ZteOntDriver, HuaweiOntDriver, XiaomiDriver):
        assert cls in registry.DRIVER_CLASSES and cls.experimental
        assert not make(cls, httpserver).detect(), cls.name
