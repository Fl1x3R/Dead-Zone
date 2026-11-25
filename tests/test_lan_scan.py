"""
Тести сканера LAN (collectors/lan_scan.py): MAC-утиліти, класифікація, оцінка ОС за TTL,
додаткові підмережі, OUI-таблиця. Мережі не опитуються: лише чисті функції.
"""
from netops.collectors.lan_scan import (
    OuiDatabase,
    _extra_network_hosts,
    _is_unicast_mac,
    _os_from_ttl,
    classify_node,
    is_randomized_mac,
    normalize_mac,
)
from netops.core.models import NodeType


class TestMac:
    def test_normalize(self):
        assert normalize_mac("aa-bb-cc-dd-ee-ff") == "AA:BB:CC:DD:EE:FF"
        assert normalize_mac("aabb.ccdd.eeff") == "AA:BB:CC:DD:EE:FF"

    def test_invalid_returns_empty(self):
        assert normalize_mac("zz") == ""
        assert normalize_mac("") == ""

    def test_randomized_bit(self):
        assert is_randomized_mac("02:00:00:00:00:01") is True
        assert is_randomized_mac("00:11:22:33:44:55") is False

    def test_unicast_filter(self):
        assert _is_unicast_mac("00:11:22:33:44:55") is True
        assert _is_unicast_mac("FF:FF:FF:FF:FF:FF") is False
        assert _is_unicast_mac("01:00:5E:00:00:01") is False  # multicast


class TestOsFromTtl:
    def test_ranges(self):
        assert _os_from_ttl(64).startswith("Linux")
        assert _os_from_ttl(128).startswith("Windows")
        assert _os_from_ttl(255).startswith("Network equipment")   # msgid; перекладається під час показу

    def test_no_ttl(self):
        assert _os_from_ttl(None) == ""


class TestClassify:
    def test_gateway_is_router(self):
        assert classify_node(vendor="", hostname="", ports=set(), services=set(),
                             ssdp_type="", is_gateway=True) == NodeType.ROUTER

    def test_iphone_is_phone(self):
        assert classify_node(vendor="Apple", hostname="iphone-14", ports=set(), services=set(),
                             ssdp_type="", is_gateway=False) == NodeType.PHONE

    def test_desktop_is_pc(self):
        assert classify_node(vendor="", hostname="desktop-xyz", ports=set(), services=set(),
                             ssdp_type="", is_gateway=False) == NodeType.PC

    def test_raspberry_is_iot(self):
        assert classify_node(vendor="Raspberry Pi", hostname="", ports=set(), services=set(),
                             ssdp_type="", is_gateway=False) == NodeType.IOT

    def test_tv_token(self):
        assert classify_node(vendor="Samsung", hostname="samsung-tv", ports=set(), services=set(),
                             ssdp_type="", is_gateway=False) == NodeType.TV

    def test_unknown(self):
        assert classify_node(vendor="", hostname="", ports=set(), services=set(),
                             ssdp_type="", is_gateway=False) == NodeType.UNKNOWN


class TestExtraNetworks:
    def test_hosts_excluding_own_ip(self):
        hosts = _extra_network_hosts(["192.168.50.0/29"], exclude="192.168.50.1", skip=set())
        assert len(hosts) == 5
        assert "192.168.50.1" not in hosts

    def test_skip_known(self):
        hosts = _extra_network_hosts(["192.168.50.0/29"], exclude="", skip={"192.168.50.2"})
        assert "192.168.50.2" not in hosts

    def test_invalid_network_ignored(self):
        assert _extra_network_hosts(["not-a-net"], exclude="", skip=set()) == []


class TestOui:
    def test_fallback_vendor(self, tmp_path):
        db = OuiDatabase(path=tmp_path / "missing.csv")
        assert db.lookup("A4:C3:61:00:11:22") == "Apple"

    def test_unknown_vendor(self, tmp_path):
        db = OuiDatabase(path=tmp_path / "missing.csv")
        assert db.lookup("FF:EE:DD:00:00:00") == ""
