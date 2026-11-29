"""Офлайн-таблиця торгових назв моделей (Apple): без мережі, невідомий код лишається як є."""
from netops.collectors import lan_scan
from netops.core.model_names import friendly_model_name


def test_known_apple_code_becomes_trade_name():
    assert friendly_model_name("iPhone15,4") == "iPhone 15"
    assert friendly_model_name("MacBookPro18,1") == 'MacBook Pro 16" (2021, M1 Pro)'


def test_unknown_code_and_empty_string_are_returned_unchanged():
    assert friendly_model_name("SomeFutureDevice99,9") == "SomeFutureDevice99,9"
    assert friendly_model_name("") == ""


def test_lan_scan_build_node_applies_friendly_name(monkeypatch):
    """_build_node перетворює код моделі на торгову назву перед записом у Node.extra."""
    monkeypatch.setattr(lan_scan._OUI, "lookup", lambda mac: "Apple")
    node = lan_scan._build_node(
        {"ip": "192.168.0.7", "mac": "AA:00:00:00:00:07"}, "192.168.0.1", {}, {}, {},
        {"192.168.0.7": {"model": "iPhone15,4", "services": set()}}, {}, "eth", 0.0,
    )
    assert node.extra["model"] == "iPhone 15"
    assert node.extra["model_source"] == "mDNS"
