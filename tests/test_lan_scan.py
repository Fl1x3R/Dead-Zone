"""
tests/test_lan_scan.py
======================
Модульні тести для LanScanCollector (F-1.4). Тиждень 3.
"""
from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from netops.collectors.lan_scan import (
    LanScanCollector,
    _get_arp_table,
    _get_local_network,
    _guess_node_type,
    _lookup_vendor,
    _ping_host,
    _resolve_hostname,
)
from netops.core.models import Node, NodeState, NodeType


# ---------------------------------------------------------------------------
# _lookup_vendor
# ---------------------------------------------------------------------------

class TestLookupVendor:
    def test_known_oui_apple(self):
        # OUI a4c361 → Apple
        result = _lookup_vendor("a4:c3:61:00:11:22")
        assert result == "Apple"

    def test_known_oui_tplink(self):
        result = _lookup_vendor("f4:f2:6d:aa:bb:cc")
        assert result == "TP-Link"

    def test_known_oui_samsung(self):
        result = _lookup_vendor("00:17:99:01:02:03")
        assert result == "Samsung"

    def test_unknown_oui(self):
        result = _lookup_vendor("ff:ee:dd:cc:bb:aa")
        assert result == "Невідомий"

    def test_empty_mac(self):
        result = _lookup_vendor("")
        assert result == "Невідомий"

    def test_mac_with_dashes(self):
        # MAC з дефісами
        result = _lookup_vendor("a4-c3-61-00-11-22")
        assert result == "Apple"

    def test_mac_lowercase(self):
        result = _lookup_vendor("a4:c3:61:00:11:22")
        assert result == "Apple"


# ---------------------------------------------------------------------------
# _guess_node_type
# ---------------------------------------------------------------------------

class TestGuessNodeType:
    def test_router_by_vendor(self):
        assert _guess_node_type("TP-Link", "") == NodeType.ROUTER
        assert _guess_node_type("ASUS", "") == NodeType.ROUTER
        assert _guess_node_type("D-Link", "") == NodeType.ROUTER

    def test_router_by_hostname(self):
        assert _guess_node_type("Невідомий", "router.home") == NodeType.ROUTER

    def test_phone_by_vendor_samsung(self):
        assert _guess_node_type("Samsung", "android-123") == NodeType.PHONE

    def test_phone_by_vendor_xiaomi(self):
        assert _guess_node_type("Xiaomi", "") == NodeType.PHONE

    def test_phone_by_hostname(self):
        assert _guess_node_type("Невідомий", "iPhone-14") == NodeType.PHONE

    def test_tv_by_hostname(self):
        assert _guess_node_type("Невідомий", "samsung-smart-tv") == NodeType.TV

    def test_iot_raspberry(self):
        assert _guess_node_type("Raspberry Pi", "") == NodeType.IOT

    def test_iot_amazon(self):
        assert _guess_node_type("Amazon", "") == NodeType.IOT

    def test_unknown_default(self):
        assert _guess_node_type("Невідомий", "desktop-xyz") == NodeType.PC

    def test_unknown_no_clue(self):
        result = _guess_node_type("Невідомий", "")
        assert result == NodeType.UNKNOWN


# ---------------------------------------------------------------------------
# _get_arp_table
# ---------------------------------------------------------------------------

class TestGetArpTable:
    def test_parse_typical_windows_arp(self):
        arp_output = (
            "\n"
            "Інтерфейс: 192.168.1.100 --- 0x5\n"
            "  Адреса Інтернету      Фізична адреса         Тип\n"
            "  192.168.1.1           aa-bb-cc-dd-ee-ff     dynamic\n"
            "  192.168.1.2           11-22-33-44-55-66     dynamic\n"
            "  192.168.1.255         ff-ff-ff-ff-ff-ff     static\n"
        )
        with patch("subprocess.check_output", return_value=arp_output):
            table = _get_arp_table()

        assert "192.168.1.1" in table
        assert table["192.168.1.1"] == "AA:BB:CC:DD:EE:FF"
        assert "192.168.1.2" in table
        assert table["192.168.1.2"] == "11:22:33:44:55:66"

    def test_parse_empty_output(self):
        with patch("subprocess.check_output", return_value=""):
            table = _get_arp_table()
        assert table == {}

    def test_subprocess_error(self):
        with patch("subprocess.check_output", side_effect=Exception("err")):
            table = _get_arp_table()
        assert table == {}


# ---------------------------------------------------------------------------
# _resolve_hostname
# ---------------------------------------------------------------------------

class TestResolveHostname:
    def test_resolved_name(self):
        with patch("socket.getfqdn", return_value="mydevice.local"):
            result = _resolve_hostname("192.168.1.10", timeout=1.0)
        assert result == "mydevice.local"

    def test_unresolved_returns_none(self):
        # getfqdn повертає сам IP якщо не знайдено — очікуємо None
        with patch("socket.getfqdn", return_value="192.168.1.10"):
            result = _resolve_hostname("192.168.1.10", timeout=1.0)
        assert result is None

    def test_exception_returns_none(self):
        with patch("socket.getfqdn", side_effect=Exception("err")):
            result = _resolve_hostname("192.168.1.1", timeout=1.0)
        assert result is None


# ---------------------------------------------------------------------------
# _get_local_network
# ---------------------------------------------------------------------------

class TestGetLocalNetwork:
    def test_returns_cidr_string(self):
        import psutil
        mock_addrs = {
            "Ethernet": [
                MagicMock(
                    family=__import__("socket").AF_INET,
                    address="192.168.1.100",
                    netmask="255.255.255.0",
                )
            ]
        }
        with patch("psutil.net_if_addrs", return_value=mock_addrs):
            result = _get_local_network()
        assert result == "192.168.1.0/24"

    def test_ignores_loopback(self):
        import socket as _socket
        mock_addrs = {
            "Loopback Pseudo-Interface 1": [
                MagicMock(
                    family=_socket.AF_INET,
                    address="127.0.0.1",
                    netmask="255.0.0.0",
                )
            ]
        }
        with patch("psutil.net_if_addrs", return_value=mock_addrs):
            result = _get_local_network()
        assert result == ""

    def test_ignores_link_local(self):
        import socket as _socket
        mock_addrs = {
            "Ethernet": [
                MagicMock(
                    family=_socket.AF_INET,
                    address="169.254.1.1",
                    netmask="255.255.0.0",
                )
            ]
        }
        with patch("psutil.net_if_addrs", return_value=mock_addrs):
            result = _get_local_network()
        assert result == ""


# ---------------------------------------------------------------------------
# LanScanCollector — unit test collect()
# ---------------------------------------------------------------------------

class TestLanScanCollector:
    def test_collect_emits_devices_found(self):
        """collect() повинен емітувати devices_found зі списком Node."""
        collector = LanScanCollector(network="192.168.1.0/24", interval_s=60)
        received = []
        collector.devices_found.connect(lambda nodes: received.extend(nodes))

        with (
            patch("netops.collectors.lan_scan._ping_host", return_value=True),
            patch(
                "netops.collectors.lan_scan._get_arp_table",
                return_value={"192.168.1.1": "AA:BB:CC:DD:EE:FF"},
            ),
            patch("netops.collectors.lan_scan._resolve_hostname", return_value=None),
        ):
            # Скануємо лише 2 хости для швидкості
            import ipaddress
            hosts = list(ipaddress.IPv4Network("192.168.1.0/30").hosts())
            with patch("ipaddress.IPv4Network.hosts", return_value=hosts):
                collector.collect()

        assert len(received) > 0
        for node in received:
            assert isinstance(node, Node)
            assert node.state == NodeState.ONLINE

    def test_collect_no_alive_hosts(self):
        """Якщо пінг не проходить — сигнал не емітується."""
        collector = LanScanCollector(network="192.168.1.0/30", interval_s=60)
        received = []
        collector.devices_found.connect(lambda nodes: received.extend(nodes))

        with patch("netops.collectors.lan_scan._ping_host", return_value=False):
            collector.collect()

        assert received == []

    def test_collect_invalid_network(self):
        """Невалідна мережа — не кидає виняток."""
        collector = LanScanCollector(network="not_a_network", interval_s=60)
        # Не повинен кидати
        collector.collect()

    def test_node_mac_populated(self):
        """MAC-адреса береться з ARP-таблиці."""
        collector = LanScanCollector(network="10.0.0.0/30", interval_s=60)
        received = []
        collector.devices_found.connect(lambda nodes: received.extend(nodes))

        with (
            patch("netops.collectors.lan_scan._ping_host", return_value=True),
            patch(
                "netops.collectors.lan_scan._get_arp_table",
                return_value={"10.0.0.1": "AA:BB:CC:DD:EE:FF", "10.0.0.2": "11:22:33:44:55:66"},
            ),
            patch("netops.collectors.lan_scan._resolve_hostname", return_value=None),
        ):
            collector.collect()

        macs = {n.ip: n.mac for n in received}
        assert macs.get("10.0.0.1") == "AA:BB:CC:DD:EE:FF"
        assert macs.get("10.0.0.2") == "11:22:33:44:55:66"
