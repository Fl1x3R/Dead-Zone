"""Пасивний DHCP (розбір пакетів, підказка про ОС) і застосування імен з роутера/DHCP у графі."""
import sys

import pytest
from PySide6.QtCore import QCoreApplication

pytest.importorskip("scapy")
from scapy.layers.dhcp import BOOTP, DHCP  # noqa: E402
from scapy.layers.inet import IP, UDP  # noqa: E402
from scapy.layers.l2 import Ether  # noqa: E402

from netops.analysis.graph import NetworkGraph  # noqa: E402
from netops.collectors.dhcp_sniff import DhcpSnifferCollector, os_hint, parse_dhcp  # noqa: E402
from netops.core.models import Node, NodeState, NodeType  # noqa: E402

MAC = "02:42:00:00:00:07"


def dhcp_packet(msg_type, options, mac=MAC, yiaddr="0.0.0.0"):
    chaddr = bytes.fromhex(mac.replace(":", "")) + b"\x00" * 10
    return (Ether(src=mac, dst="ff:ff:ff:ff:ff:ff") / IP(src="0.0.0.0", dst="255.255.255.255")
            / UDP(sport=68, dport=67) / BOOTP(chaddr=chaddr, yiaddr=yiaddr)
            / DHCP(options=[("message-type", msg_type)] + options + ["end"]))


def test_parse_windows_request():
    pkt = dhcp_packet("request", [("requested_addr", "192.168.0.50"), ("hostname", b"DESKTOP-7Q2"),
                                  ("vendor_class_id", b"MSFT 5.0"), ("param_req_list", [1, 3, 6, 15, 31, 33])])
    info = parse_dhcp(pkt)
    assert info == {"mac": MAC, "ip": "192.168.0.50", "hostname": "DESKTOP-7Q2", "vendor_class": "MSFT 5.0",
                    "fingerprint": "1,3,6,15,31,33", "os": "Windows", "msg": "request"}


def test_parse_android_discover_and_ignore_offer():
    pkt = dhcp_packet("discover", [("hostname", b"Pixel-7"), ("vendor_class_id", b"android-dhcp-14")])
    assert parse_dhcp(pkt)["os"] == "Android"
    assert parse_dhcp(dhcp_packet("offer", [])) is None             # відповідь сервера - не про клієнта


def test_ack_gives_ip_but_not_server_options():
    info = parse_dhcp(dhcp_packet("ack", [("hostname", b"router")], yiaddr="192.168.0.77"))
    assert info["ip"] == "192.168.0.77" and info["hostname"] == ""


@pytest.mark.parametrize("vendor, fp, host, expected", [
    ("udhcp 1.30.1", "", "", "Linux"),
    ("dhcpcd-9.4.1:Linux-5.15:aarch64", "", "", "Linux"),
    ("", "1,121,3,6,15,119,252,95,44,46", "", "Apple"),
    ("", "", "iPhone-Olena", "Apple"),
    ("", "", "printer", ""),
])
def test_os_hint(vendor, fp, host, expected):
    assert os_hint(vendor, fp, host) == expected


def test_sniffer_handle_throttles_repeats():
    QCoreApplication.instance() or QCoreApplication(sys.argv)
    sniffer = DhcpSnifferCollector(repeat_after_s=60)
    got = []
    sniffer.lease_seen.connect(got.append)
    pkt = dhcp_packet("request", [("hostname", b"tv")])
    assert sniffer.handle(pkt) is not None and sniffer.handle(pkt) is None
    assert [g["hostname"] for g in got] == ["tv"]


def _graph():
    g = NetworkGraph(None)
    g.build_topology_from_lan([
        Node(id="AA:00:00:00:00:01", node_type=NodeType.ROUTER, mac="AA:00:00:00:00:01", ip="192.168.0.1",
             state=NodeState.ONLINE, extra={"is_gateway": True}),
        Node(id=MAC, node_type=NodeType.UNKNOWN, mac=MAC, ip="192.168.0.50", state=NodeState.ONLINE),
    ], gateway_ip="192.168.0.1")
    return g


def test_dhcp_hint_names_node_and_survives_rescan():
    g = _graph()
    g.apply_dhcp_hint({"mac": MAC, "hostname": "DESKTOP-7Q2", "vendor_class": "MSFT 5.0", "os": "Windows"})
    node = g.get_node(MAC)
    assert node.hostname == "DESKTOP-7Q2" and node.extra["os_hint"] == "Windows"
    # Наступний ARP-скан без імені не стирає дані DHCP
    g.build_topology_from_lan([Node(id=MAC, node_type=NodeType.UNKNOWN, mac=MAC, ip="192.168.0.50",
                                    state=NodeState.ONLINE)], gateway_ip="192.168.0.1")
    assert g.get_node(MAC).hostname == "DESKTOP-7Q2" and g.get_node(MAC).extra["dhcp_vendor"] == "MSFT 5.0"


def test_dhcp_hint_before_node_appears():
    g = _graph()
    other = "02:42:00:00:00:08"
    assert g.apply_dhcp_hint({"mac": other, "hostname": "tablet"}) is None
    g.build_topology_from_lan([Node(id=other, node_type=NodeType.UNKNOWN, mac=other, ip="192.168.0.60",
                                    state=NodeState.ONLINE)], gateway_ip="192.168.0.1", count_misses=False)
    assert g.get_node(other).hostname == "tablet"


def test_dhcp_name_does_not_replace_known_name():
    g = _graph()
    g.update_node(Node(id=MAC, node_type=NodeType.UNKNOWN, mac=MAC, ip="192.168.0.50", hostname="living-room-tv",
                       state=NodeState.ONLINE))
    g.apply_dhcp_hint({"mac": MAC, "hostname": "android-123"})
    assert g.get_node(MAC).hostname == "living-room-tv"


def test_router_clients_names_and_links_only_with_port():
    g = _graph()
    with_port, lease_only, offline = MAC, "02:42:00:00:00:09", "02:42:00:00:00:0A"
    g.apply_router_clients([
        {"mac": with_port, "ip": "192.168.0.50", "hostname": "laptop", "port_name": "ether3", "medium": "wired"},
        {"mac": lease_only, "ip": "192.168.0.61", "hostname": "nas", "port_name": "", "medium": "unknown"},
        {"mac": offline, "ip": "192.168.0.62", "hostname": "old", "active": False},
    ], source="keenetic")
    assert g.get_node(with_port).hostname == "laptop"
    assert g.get_node(with_port).extra["router_source"] == "keenetic"
    assert g.get_node(lease_only).hostname == "nas"                  # ім'я є, вузол доданий
    assert g.get_node(offline) is None                               # неактивний і невідомий - не додаємо
    fdb = {lk.dst_id for lk in g.get_all_links() if lk.id.startswith("fdb:")}
    assert fdb == {with_port}                                        # підтверджений зв'язок лише з портом
