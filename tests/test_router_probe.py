"""Зонд роутера (баг №3): UPnP через unicast, HTTP API лише з лічильниками, збережений метод першим,
SNMP на сучасному API, запис налаштувань лише в головному потоці."""
import socket
import sys

import pytest
from PySide6.QtCore import QCoreApplication

from netops.collectors.router import probe as probe_mod
from netops.collectors.router.http_api import HttpApiCollector
from netops.collectors.router.probe import ProbeResult, RouterProbe
from netops.config.settings import Settings


@pytest.fixture(scope="module")
def qapp():
    app = QCoreApplication.instance() or QCoreApplication(sys.argv)
    yield app


@pytest.fixture
def fake_settings(monkeypatch):
    class Fake:
        def __init__(self):
            self.data, self.secrets, self.sets = {}, {}, []

        def get(self, key, default=None):
            return self.data.get(key, default)

        def set(self, key, value):
            self.sets.append(key)
            self.data[key] = value

        def save(self):
            pass

        def get_secret(self, key, default=""):
            return self.secrets.get(key, default)

    fake = Fake()
    monkeypatch.setattr(Settings, "instance", classmethod(lambda cls: fake))
    return fake


class FakeSocket:
    """Сокет-заглушка: відповіді (адреса, дані) віддаються по черзі, далі - тайм-аут."""
    replies: list = []
    sent: list = []

    def __init__(self, *args, **kwargs):
        self.closed = False

    def setsockopt(self, *args):
        pass

    def settimeout(self, value):
        pass

    def sendto(self, data, addr):
        FakeSocket.sent.append(addr)

    def recvfrom(self, size):
        if not FakeSocket.replies:
            raise socket.timeout()
        return FakeSocket.replies.pop(0)

    def close(self):
        self.closed = True


def _ssdp(ip, location):
    data = (f"HTTP/1.1 200 OK\r\nST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n"
            f"LOCATION: {location}\r\n\r\n").encode()
    return data, (ip, 1900)


def test_ssdp_takes_only_gateway_answer(monkeypatch):
    FakeSocket.replies = [_ssdp("192.168.0.50", "http://192.168.0.50:80/tv.xml"),   # чужий пристрій
                          _ssdp("192.168.0.1", "http://192.168.0.1:5500/rootDesc.xml")]
    FakeSocket.sent = []
    monkeypatch.setattr(probe_mod.socket, "socket", FakeSocket)
    loc = RouterProbe("192.168.0.1", timeout=1.0)._ssdp_location()
    assert loc == "http://192.168.0.1:5500/rootDesc.xml"
    assert ("192.168.0.1", 1900) in FakeSocket.sent          # unicast на шлюз є
    assert ("239.255.255.250", 1900) in FakeSocket.sent      # і мультикаст теж


def test_ssdp_without_gateway_answer_returns_none(monkeypatch):
    FakeSocket.replies = [_ssdp("192.168.0.50", "http://192.168.0.50/x.xml")]
    monkeypatch.setattr(probe_mod.socket, "socket", FakeSocket)
    assert RouterProbe("192.168.0.1", timeout=0.6)._ssdp_location() is None


def test_saved_method_is_checked_first_and_skips_full_probe(fake_settings, monkeypatch):
    calls = []
    monkeypatch.setattr(RouterProbe, "_probe_upnp",
                        lambda self: (calls.append("upnp"), (True, {"control_url": "u"}, ""))[1])
    monkeypatch.setattr(RouterProbe, "_probe_snmp",
                        lambda self: (calls.append("snmp"), (False, {}, "x"))[1])
    result = RouterProbe("192.168.0.1").run(saved_method="upnp")
    assert result.method == "upnp" and calls == ["upnp"]


def test_failed_saved_method_falls_back_to_full_probe(fake_settings, monkeypatch):
    calls = []
    monkeypatch.setattr(RouterProbe, "_probe_upnp",
                        lambda self: (calls.append("upnp"), (False, {}, "timeout"))[1])
    monkeypatch.setattr(RouterProbe, "_probe_snmp",
                        lambda self: (calls.append("snmp"), (False, {}, "no answer"))[1])
    monkeypatch.setattr(RouterProbe, "_probe_http_api",
                        lambda self: (calls.append("http_api"), (True, {"base_url": "b"}, ""))[1])
    result = RouterProbe("192.168.0.1").run(saved_method="upnp")
    assert result.method == "http_api"
    assert calls == ["upnp", "snmp", "http_api"]           # збережений - першим, без повторів
    assert any("saved UPnP" in e for e in result.errors)


def test_http_api_is_rejected_without_wan_counters(fake_settings, monkeypatch):
    monkeypatch.setattr(HttpApiCollector, "read_once", lambda self: (None, None))
    ok, info, err = RouterProbe("192.168.0.1")._probe_http_api()
    assert ok is False and "no WAN counters" in err


def test_http_api_is_accepted_only_with_counters(fake_settings, monkeypatch):
    monkeypatch.setattr(HttpApiCollector, "read_once", lambda self: (100, 200))
    ok, info, _err = RouterProbe("192.168.0.1")._probe_http_api()
    assert ok is True and info["base_url"] == "http://192.168.0.1"


def test_probe_order_upnp_then_snmp_then_http(fake_settings, monkeypatch):
    calls = []
    for name in ("upnp", "snmp", "http_api"):
        monkeypatch.setattr(RouterProbe, f"_probe_{name}",
                            lambda self, n=name: (calls.append(n), (False, {}, "no"))[1])
    result = RouterProbe("192.168.0.1").run()
    assert result.method == "none"
    assert calls == ["upnp", "snmp", "http_api"]


def test_snmp_uses_current_api_and_reports_real_errors(fake_settings):
    """pysnmp 7 є (get_cmd), тож відповіді немає через тайм-аут, а не «pysnmp не встановлено»."""
    ok, _info, err = RouterProbe("127.0.0.1", snmp_port=9, timeout=0.5)._probe_snmp()
    assert ok is False
    assert "not installed" not in err


def test_probe_thread_does_not_write_settings(qapp, fake_settings, monkeypatch):
    from netops.gui.main_window import _ProbeThread

    monkeypatch.setattr(RouterProbe, "run",
                        lambda self, saved_method=None: ProbeResult(gateway_ip="192.168.0.1", method="upnp"))
    thread = _ProbeThread("192.168.0.1", "upnp")
    got = []
    thread.probe_finished.connect(got.append)
    thread.run()                                    # у тому самому потоці: перевіряємо, що запису немає
    assert got and got[0].method == "upnp"
    assert fake_settings.sets == []


def test_collector_interval_follows_argument():
    result = ProbeResult(gateway_ip="192.168.0.1", method="upnp",
                         details={"control_url": "http://192.168.0.1:5500/ctl/CmnIfCfg"})
    assert result.make_collector().interval_s == 1.0
    assert result.make_collector(interval_s=2.5).interval_s == 2.5
