"""Драйвери роутерів на фікстурах (по дві версії прошивки), вибір драйвера і деградація.

Фікстури складено за публічною документацією API (див. поле _source у кожному файлі), а не записано
з живих роутерів; неофіційні вебінтерфейси позначено експериментальними."""
import pytest

from netops.collectors.router.drivers import registry
from netops.collectors.router.drivers.asus import AsusDriver
from netops.collectors.router.drivers.base import ClientInfo, DriverError, RouterDriver, normalize_mac
from netops.collectors.router.drivers.keenetic import KeeneticDriver, keenetic_password_hash
from netops.collectors.router.drivers.mikrotik import MikrotikDriver
from netops.collectors.router.drivers.netgear import NetgearDriver, parse_attach_device
from netops.collectors.router.drivers.openwrt import OpenWrtDriver
from netops.collectors.router.drivers.tenda import TendaDriver
from netops.collectors.router.drivers.tr064 import Tr064Driver
from netops.collectors.router.drivers.unifi import UnifiDriver
from tests.router_fixtures import serve


@pytest.fixture(scope="session")
def httpserver_listen_address():
    # «localhost» на Windows спершу пробує ::1 і чекає ~2 с на кожне з'єднання
    return ("127.0.0.1", 0)


def make(cls, httpserver, password="secret", username="admin", **kw) -> RouterDriver:
    return cls("127.0.0.1", username, password, base_url=httpserver.url_for("").rstrip("/"), timeout=3, **kw)


def by_mac(clients):
    return {c.mac: c for c in clients}


def test_normalize_mac():
    assert normalize_mac("aa-bb-cc-dd-ee-0f") == "AA:BB:CC:DD:EE:0F"
    assert normalize_mac("aabb.ccdd.ee0f") == "AA:BB:CC:DD:EE:0F"
    assert normalize_mac("bridge") == "" and normalize_mac("") == ""


# --- MikroTik -------------------------------------------------------------------------------------
def test_mikrotik_7_10_wireless_package(httpserver):
    serve(httpserver, "mikrotik_7.10")
    d = make(MikrotikDriver, httpserver)
    assert d.detect()
    clients = by_mac(d.clients())
    assert d.info == {"model": "hAP ac2", "firmware": "7.10.2 (stable)"}
    laptop, tablet = clients["02:11:22:33:44:01"], clients["02:11:22:33:44:02"]
    assert (laptop.hostname, laptop.port_name, laptop.medium) == ("laptop", "ether3", "wired")
    assert (tablet.hostname, tablet.medium, tablet.signal_dbm) == ("Kitchen tablet", "wifi", -61)   # коментар важливіший
    assert clients["02:11:22:33:44:03"].active is False
    assert "48:8F:5A:00:00:01" not in clients                       # власний MAC моста
    assert d.wan_counters() == (9876543210, 1234567890)


def test_mikrotik_7_15_wifi_package(httpserver):
    serve(httpserver, "mikrotik_7.15")
    d = make(MikrotikDriver, httpserver)
    clients = by_mac(d.clients())
    phone = clients["02:AA:00:00:00:01"]
    assert (phone.port_name, phone.medium, phone.signal_dbm) == ("wifi1", "wifi", -48)
    assert clients["02:AA:00:00:00:02"].port_name == "ether2"
    assert d.wan_counters() == (500, 400)                            # WAN = pppoe-out1


# --- OpenWrt --------------------------------------------------------------------------------------
@pytest.mark.parametrize("fixture, wifi_mac, wifi_dev, wan", [
    ("openwrt_21.02", "02:BB:00:00:00:02", "wlan1", (7340032, 1048576)),
    ("openwrt_23.05", "02:CC:00:00:00:02", "phy0-ap0", (123, 45)),
])
def test_openwrt_versions(httpserver, fixture, wifi_mac, wifi_dev, wan):
    serve(httpserver, fixture)
    d = make(OpenWrtDriver, httpserver, username="")
    assert d.detect() and d.username == "root"
    clients = by_mac(d.clients())
    assert (clients[wifi_mac].port_name, clients[wifi_mac].medium) == (wifi_dev, "wifi")
    assert d.wan_counters() == wan
    assert d.info["firmware"].startswith("OpenWrt")


def test_openwrt_hints_add_names(httpserver):
    serve(httpserver, "openwrt_21.02")
    clients = by_mac(make(OpenWrtDriver, httpserver).clients())
    assert clients["02:BB:00:00:00:03"].hostname == "printer" and clients["02:BB:00:00:00:03"].ip == "192.168.1.20"
    assert clients["02:BB:00:00:00:02"].hostname == "pixel-7"


def test_openwrt_wrong_password_is_auth_error(httpserver):
    serve(httpserver, "openwrt_21.02")
    status = registry.probe_driver(make(OpenWrtDriver, httpserver, password="wrong"))
    assert status.state == registry.LOGIN_FAILED


# --- Keenetic -------------------------------------------------------------------------------------
def test_keenetic_password_hash_matches_documented_scheme():
    import hashlib
    md5 = hashlib.md5(b"admin:Keenetic Giga:secret").hexdigest()
    assert keenetic_password_hash("admin", "secret", "Keenetic Giga", "CH") == hashlib.sha256(("CH" + md5).encode()).hexdigest()


def test_keenetic_3_9(httpserver):
    serve(httpserver, "keenetic_3.9")
    d = make(KeeneticDriver, httpserver)
    assert d.detect()
    clients = by_mac(d.clients())
    phone = clients["02:DD:00:00:00:01"]
    assert (phone.hostname, phone.port_name, phone.medium, phone.signal_dbm, phone.active) == \
        ("android-1234", "MyWiFi", "wifi", -52, True)
    old = clients["02:DD:00:00:00:02"]
    assert (old.hostname, old.ip, old.active) == ("Old PC", "", False)
    assert d.wan_counters() == (1000000, 200000)
    assert d.info["model"] == "Keenetic Giga"


def test_keenetic_4_1(httpserver):
    serve(httpserver, "keenetic_4.1")
    d = make(KeeneticDriver, httpserver)
    clients = by_mac(d.clients())
    assert (clients["02:EE:00:00:00:01"].hostname, clients["02:EE:00:00:00:01"].port_name) == ("Work PC", "LAN 2")
    assert clients["02:EE:00:00:00:02"].medium == "wifi"
    assert d.wan_counters() is None                                # немає статистики - None, а не виняток


# --- UniFi ----------------------------------------------------------------------------------------
def test_unifi_classic_controller(httpserver):
    serve(httpserver, "unifi_classic_7")
    d = make(UnifiDriver, httpserver)
    assert d.detect() and d._prefix == ""
    clients = by_mac(d.clients())
    assert (clients["02:F0:00:00:00:01"].port_name, clients["02:F0:00:00:00:01"].signal_dbm) == ("Office", -61)
    pc = clients["02:F0:00:00:00:02"]
    assert (pc.hostname, pc.port_name, pc.medium) == ("Reception PC", "USW-24 #5", "wired")


def test_unifi_os_console_sends_csrf(httpserver):
    serve(httpserver, "unifi_os_8")
    d = make(UnifiDriver, httpserver)
    clients = d.clients()                                          # detect викликається з login
    assert d._prefix == "/proxy/network" and d.session.headers["X-CSRF-Token"] == "csrf-123"
    assert [c.hostname for c in clients] == ["MacBook"]


# --- TR-064 ---------------------------------------------------------------------------------------
def test_tr064_fritz_6_per_index(httpserver):
    serve(httpserver, "tr064_fritz_6")
    d = make(Tr064Driver, httpserver)
    assert d.detect() and d.info == {"model": "FRITZ!Box 7490", "firmware": "113.06.36"}
    clients = by_mac(d.clients())
    assert (clients["02:12:00:00:00:01"].hostname, clients["02:12:00:00:00:01"].medium) == ("Pixel-6", "wifi")
    assert clients["02:12:00:00:00:02"].active is False
    assert d.wan_counters() == (4000000, 300000)


def test_tr064_fritz_7_host_list(httpserver):
    serve(httpserver, "tr064_fritz_7")
    d = make(Tr064Driver, httpserver)
    clients = by_mac(d.clients())
    laptop = clients["02:13:00:00:00:01"]
    assert (laptop.hostname, laptop.port_name, laptop.medium) == ("Work-Laptop", "LAN 2", "wired")
    assert clients["02:13:00:00:00:02"].port_name == "Wi-Fi"
    assert d.wan_counters() is None                                # у описі немає WANCommonInterfaceConfig


# --- експериментальні -----------------------------------------------------------------------------
@pytest.mark.parametrize("fixture, mac, expected", [
    ("asus_386", "02:A5:00:00:00:01", ("Galaxy", "5 GHz", "wifi", -55, True)),
    ("asus_386", "02:A5:00:00:00:02", ("Gaming PC", "LAN", "wired", None, True)),
    ("asus_388", "02:A6:00:00:00:01", ("Pixel", "6 GHz", "wifi", -40, True)),
    ("asus_388", "02:A6:00:00:00:02", ("old-tv", "LAN", "wired", None, False)),
])
def test_asus(httpserver, fixture, mac, expected):
    serve(httpserver, fixture)
    d = make(AsusDriver, httpserver)
    assert d.experimental and d.detect()
    c = by_mac(d.clients())[mac]
    assert (c.hostname, c.port_name, c.medium, c.signal_dbm, c.active) == expected


def test_asus_wan_counters_are_hex(httpserver):
    serve(httpserver, "asus_386")
    assert make(AsusDriver, httpserver).wan_counters() == (0x1000, 0x200)


@pytest.mark.parametrize("fixture, model, count", [("netgear_v1", "R7000", 2), ("netgear_v2", "WNR2000v5", 1)])
def test_netgear(httpserver, fixture, model, count):
    serve(httpserver, fixture)
    d = make(NetgearDriver, httpserver)
    assert d.detect() and d.info["model"] == model
    assert len(d.clients()) == count                               # v2: SOAPLogin 501 -> Authenticate


def test_netgear_attach_device_parsing():
    clients = parse_attach_device("2@1;192.168.1.2;phone;02:4E:00:00:00:01;wireless;72;80;Allow"
                                  "@2;192.168.1.3;<unknown>;02:4E:00:00:00:02;wired;;;Allow")
    assert [(c.hostname, c.medium) for c in clients] == [("phone", "wifi"), ("", "wired")]
    assert clients[0].extra == {"quality_pct": 80}


def test_tenda_ac_with_password(httpserver):
    serve(httpserver, "tenda_ac")
    d = make(TendaDriver, httpserver)
    assert d.detect()
    clients = by_mac(d.clients())
    assert (clients["02:7E:00:00:00:01"].hostname, clients["02:7E:00:00:00:01"].medium) == ("Redmi-Note", "wifi")
    assert (clients["02:7E:00:00:00:02"].hostname, clients["02:7E:00:00:00:02"].medium) == ("Office PC", "wired")


def test_tenda_without_password(httpserver):
    serve(httpserver, "tenda_f3")
    d = make(TendaDriver, httpserver, password="")
    assert d.detect()
    assert [(c.mac, c.medium) for c in d.clients()] == [("02:7F:00:00:00:01", "wifi")]


def _serve_tenda_modern(httpserver, password="secret", sign="0123456789abcdef"):
    """Нова прошивка Tenda (RX2 Pro): JSON-вхід з MD5 ВЕЛИКИМИ, stok у шляху, відповідь AES-CBC ключем sign.
    Формат взято з вебінтерфейсу RX2 Pro V1.0 (chunk-common.js) і перевірено на справжньому роутері."""
    import base64
    import hashlib
    import json as _json

    from werkzeug.wrappers import Response

    from netops.core.aes import cbc_encrypt

    payload = {"deviceList": [{"nodeName": "Кухня", "devModel": "RX2ProV1.0",
        "onlineList": [
            {"mac": "02:00:00:00:00:a1", "ip": "192.168.0.161", "hostname": "мама", "connectType": "2.4G", "rssi": "0",
             "downSpeed": "170", "upSpeed": "5"},
            {"mac": "2c:f0:5d:00:00:01", "ip": "192.168.0.162", "hostname": "PC", "connectType": "wire", "rssi": "0"},
            {"mac": "02:00:00:00:00:05", "ip": "192.168.0.170", "hostname": "Tab", "connectType": "5G", "rssi": "-61"}],
        "offlineList": [
            {"mac": "02:00:00:00:00:b2", "ip": "0.0.0.0", "hostname": "02:00:00:00:00:B2", "connectType": "unknow",
             "offline": 1}],
        "guestList": []}]}
    encrypted = base64.b64encode(cbc_encrypt(_json.dumps(payload, ensure_ascii=False).encode(), sign.encode(),
                                             b"EU5H62G9ICGRNI43")).decode()

    def auth(request):
        ok = request.get_json().get("password") == hashlib.md5(password.encode()).hexdigest().upper()
        body = {"errCode": 0, "stok": "STOK1", "sign": sign} if ok else {"errCode": 4}
        return Response(_json.dumps(body), content_type="text/html")

    httpserver.expect_request("/goform/loginInfo").respond_with_json(
        {"loginInfo": {"isLimit": False, "maxLimit": 3, "leftTimes": 5, "isLocked": False, "time": 0}})
    httpserver.expect_request("/login/Auth", method="POST").respond_with_handler(auth)
    httpserver.expect_request("/;stok=STOK1/goform/getModules").respond_with_json({"data": encrypted})


def test_tenda_modern_firmware_decrypts_device_list(httpserver):
    _serve_tenda_modern(httpserver)
    d = make(TendaDriver, httpserver)
    assert d.detect() and d._modern
    clients = by_mac(d.clients())
    assert d.info["model"] == "RX2ProV1.0"
    assert (clients["02:00:00:00:00:A1"].hostname, clients["02:00:00:00:00:A1"].port_name) == ("мама", "2.4 GHz")
    assert (clients["2C:F0:5D:00:00:01"].medium, clients["2C:F0:5D:00:00:01"].port_name) == ("wired", "LAN")
    assert clients["02:00:00:00:00:05"].signal_dbm == -61
    offline = clients["02:00:00:00:00:B2"]
    assert (offline.active, offline.hostname, offline.ip) == (False, "", "")     # MAC замість імені відкинуто
    speed = clients["02:00:00:00:00:A1"].as_dict()                                # КБ/с -> біт/с
    assert (speed["rx_bps"], speed["tx_bps"], speed["rx_bytes"]) == (170 * 8192, 5 * 8192, None)
    assert clients["2C:F0:5D:00:00:01"].rx_bps is None and offline.rx_bps is None


def test_tenda_modern_wrong_password_and_missing_password(httpserver):
    _serve_tenda_modern(httpserver)
    assert registry.probe_driver(make(TendaDriver, httpserver, password="wrong")).state == registry.LOGIN_FAILED
    assert registry.probe_driver(make(TendaDriver, httpserver, password="")).state == registry.NEEDS_LOGIN


def test_aes_matches_fips197_vector():
    from netops.core.aes import _expand_key, cbc_decrypt, cbc_encrypt, decrypt_block, encrypt_block

    key, plain = bytes(range(16)), bytes.fromhex("00112233445566778899aabbccddeeff")
    cipher = encrypt_block(plain, _expand_key(key))
    assert cipher.hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"
    assert decrypt_block(cipher, _expand_key(key)) == plain
    assert encrypt_block(plain, _expand_key(bytes(range(32)))).hex() == "8ea2b7ca516745bfeafc49904b496089"
    iv = b"EU5H62G9ICGRNI43"
    assert cbc_decrypt(cbc_encrypt("привіт".encode(), key, iv), key, iv).decode() == "привіт"
    with pytest.raises(ValueError):
        cbc_decrypt(cbc_encrypt(b"x", key, iv), bytes(16), iv)       # не той ключ - помилка, а не сміття


# --- вибір драйвера й деградація -----------------------------------------------------------------
def _select(httpserver, **kw):
    """select_driver з усіма драйверами крім SNMP (UDP), спрямованими на тестовий сервер."""
    base = httpserver.url_for("").rstrip("/")

    def make_driver(cls, host, username, password, community="public", timeout=2):
        return cls(host, username, password, base_url=base, timeout=timeout, community=community)

    classes = tuple(c for c in registry.DRIVER_CLASSES if c.name != "snmp")
    return registry.select_driver("127.0.0.1", classes=classes, make=make_driver, **kw)


def test_select_finds_keenetic_and_reports_skipped(httpserver):
    serve(httpserver, "keenetic_4.1")
    driver, statuses = _select(httpserver, username="admin", password="secret")
    assert driver is not None and driver.name == "keenetic"
    states = {s.name: s.state for s in statuses}
    assert states["mikrotik"] == registry.NOT_DETECTED and states["keenetic"] == registry.ACTIVE
    assert "asus" not in states                                    # перебір зупинився на першому робочому


def test_select_without_password_explains_what_is_missing(httpserver):
    serve(httpserver, "keenetic_4.1")
    driver, statuses = _select(httpserver, password="")
    assert driver is None
    states = {s.name: s.state for s in statuses}
    assert states["keenetic"] == registry.NEEDS_LOGIN
    assert states["tenda"] == registry.DISABLED                    # експериментальні без дозволу не пробуються
    keenetic = next(s for s in statuses if s.name == "keenetic")
    assert "логін" in keenetic.describe().lower()


def test_experimental_only_when_allowed(httpserver):
    serve(httpserver, "tenda_f3")
    driver, _statuses = _select(httpserver, allow_experimental=True)
    assert driver is not None and driver.name == "tenda" and driver.experimental


def test_disabled_experimental_driver_is_named_without_login(httpserver, monkeypatch):
    """Роутер Tenda, експериментальні драйвери вимкнені: входу немає, але налаштування кажуть, що дозволити."""
    from PySide6.QtWidgets import QApplication
    from netops.gui.settings_tab import SettingsTab

    app = QApplication.instance() or QApplication([])
    serve(httpserver, "tenda_f3")

    def no_login(self):
        raise AssertionError("вхід без дозволу")

    monkeypatch.setattr(registry.TendaDriver, "login", no_login)
    driver, statuses = _select(httpserver, username="admin", password="secret")
    assert driver is None
    assert [s.name for s in statuses if s.detected] == ["tenda"]
    assert next(s for s in statuses if s.name == "tenda").state == registry.DISABLED

    tab = SettingsTab()
    tab.set_driver_status(statuses)
    text = tab._lbl_driver_status.text()
    assert "Tenda: " in text and "дозвольте експериментальні драйвери" in text
    assert "ASUS" not in text                       # решта вимкнених драйверів не засмічує екран
    tab.deleteLater()
    app.processEvents()


def test_no_extra_detection_when_router_is_known(httpserver, monkeypatch):
    """Тип роутера вже відомий (бракує лише пароля) - зайвих запитів від вимкнених драйверів немає."""
    serve(httpserver, "keenetic_4.1")
    monkeypatch.setattr(registry.TendaDriver, "detect", lambda self: pytest.fail("зайвий запит"))
    _driver, statuses = _select(httpserver, password="")
    assert not any(s.detected for s in statuses)


def test_explicit_mode_and_off(httpserver):
    serve(httpserver, "tenda_f3")
    driver, statuses = _select(httpserver, mode="tenda")           # явний вибір - навіть без дозволу
    assert driver.name == "tenda" and [s.name for s in statuses] == ["tenda"]
    assert registry.select_driver("127.0.0.1", mode="off") == (None, [])


def test_preferred_driver_checked_first(httpserver):
    serve(httpserver, "keenetic_4.1")
    _driver, statuses = _select(httpserver, password="secret", preferred="keenetic")
    assert [s.name for s in statuses] == ["keenetic"]


class _Flaky(RouterDriver):
    name = "flaky"
    title = "Flaky"
    requires_login = False

    def __init__(self, fail_times, experimental=False):
        super().__init__("10.0.0.1")
        self.fail_times = fail_times
        self.experimental = experimental

    def detect(self):
        return True

    def clients(self):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise DriverError("timeout")
        return [ClientInfo(mac="02:00:00:00:00:99", hostname="x")]


def test_collector_degrades_after_repeated_errors():
    col = registry.RouterDriverCollector(_Flaky(fail_times=5), max_failures=3)
    assert col.poll_once() == (None, None) and col.poll_once() == (None, None)
    data, failed = col.poll_once()
    assert data is None and failed.state == registry.FAILED and failed.detail == "timeout"


def test_collector_recovers_and_resets_failures():
    col = registry.RouterDriverCollector(_Flaky(fail_times=2), max_failures=3)
    col.poll_once(), col.poll_once()
    data, failed = col.poll_once()
    assert failed is None and data["source"] == "flaky"
    assert data["clients"][0]["hostname"] == "x" and col._failures == 0


def test_experimental_collector_disabled_on_first_error():
    col = registry.RouterDriverCollector(_Flaky(fail_times=1, experimental=True))
    _data, failed = col.poll_once()
    assert failed is not None


def test_driver_code_crash_does_not_escape():
    class Broken(_Flaky):
        def clients(self):
            raise KeyError("boom")

    assert registry.probe_driver(Broken(0)).state == registry.FAILED
    _data, failed = registry.RouterDriverCollector(Broken(0), max_failures=1).poll_once()
    assert failed.detail == "KeyError"
