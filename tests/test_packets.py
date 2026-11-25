"""
Тести анімації пакетів: шина з лімітом, розбір пакетів scapy, маршрут у графі, частинки на сцені.
Драйвер Npcap не потрібен: пакети будуються в пам'яті.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from netops.analysis.graph import NetworkGraph
from netops.collectors.capture import capture_available, describe_packet
from netops.core.models import Node, NodeState, NodeType
from netops.core.packet_bus import PacketBus, bus
from netops.gui.topology import TopologyTab

LOCAL = {"192.168.0.50"}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _graph() -> NetworkGraph:
    g = NetworkGraph()
    g.build_topology_from_lan(
        [
            Node(id="AA:00:00:00:00:01", node_type=NodeType.ROUTER, ip="192.168.0.1", mac="AA:00:00:00:00:01",
                 state=NodeState.ONLINE, extra={"is_gateway": True}),
            Node(id="AA:00:00:00:00:02", node_type=NodeType.PC, ip="192.168.0.50", mac="AA:00:00:00:00:02",
                 state=NodeState.ONLINE, extra={"is_self": True}),
        ],
        gateway_ip="192.168.0.1",
    )
    g.build_topology_from_paths(
        {"8.8.8.8": [Node(id="8.8.8.8", node_type=NodeType.HOP, ip="8.8.4.4",
                          extra={"hop": 1, "rtt_ms": 5.0, "target": "8.8.8.8"})]},
        gateway_ip="192.168.0.1",
    )
    return g


class TestBus:
    def test_rate_limit_drops_excess(self):
        b = PacketBus()
        received = []
        b.packet.connect(received.append)
        for _ in range(600):
            b.emit_event({"src": "SELF", "dst": "INTERNET", "proto": "tcp", "size": 64, "real": True})
        assert len(received) < 600
        assert b.dropped > 0
        assert len(received) + b.dropped == 600


class TestCaptureDedup:
    def test_probe_events_suppressed_while_capturing(self):
        from netops.core.packet_bus import emit_packet
        b = bus()
        got = []
        b.packet.connect(got.append)
        try:
            b.set_enabled(True)
            b.capture_active = True
            assert emit_packet("SELF", "8.8.8.8", "icmp") is False            # проба: пригнічено
            assert emit_packet("SELF", "8.8.8.8", "icmp", from_capture=True) is True
        finally:
            b.capture_active = False
            b.set_enabled(False)
            b.packet.disconnect(got.append)
        assert len(got) == 1

    def test_events_dropped_when_topology_closed(self):
        from netops.core.packet_bus import emit_packet
        b = bus()
        got = []
        b.packet.connect(got.append)
        try:
            b.set_enabled(False)   # топологію закрито
            assert emit_packet("SELF", "8.8.8.8", "icmp") is False
            assert emit_packet("SELF", "8.8.8.8", "flow", real=False) is False
            emitted_before = b.emitted
        finally:
            b.packet.disconnect(got.append)
        assert got == []
        assert b.emitted == emitted_before   # навіть не доходять до ліміту подій


class TestDescribePacket:
    def test_https_out(self):
        from scapy.all import IP, TCP, Ether
        pkt = Ether() / IP(src="192.168.0.50", dst="8.8.8.8") / TCP(sport=50000, dport=443)
        info = describe_packet(pkt, LOCAL)
        assert info["src"] == "SELF" and info["dst"] == "8.8.8.8" and info["proto"] == "https"

    def test_dns_in(self):
        from scapy.all import IP, UDP, Ether
        pkt = Ether() / IP(src="192.168.0.1", dst="192.168.0.50") / UDP(sport=53, dport=40000)
        info = describe_packet(pkt, LOCAL)
        assert info["src"] == "192.168.0.1" and info["dst"] == "SELF" and info["proto"] == "dns"

    def test_icmp(self):
        from scapy.all import ICMP, IP, Ether
        info = describe_packet(Ether() / IP(src="192.168.0.50", dst="1.1.1.1") / ICMP(), LOCAL)
        assert info["proto"] == "icmp"

    def test_arp(self):
        from scapy.all import ARP, Ether
        info = describe_packet(Ether() / ARP(psrc="192.168.0.1", pdst="192.168.0.50"), LOCAL)
        assert info["proto"] == "arp" and info["dst"] == "SELF"

    def test_multicast_and_broadcast_dst(self):
        from scapy.all import IP, UDP, Ether
        mdns = describe_packet(Ether() / IP(src="192.168.0.50", dst="224.0.0.251") / UDP(dport=5353), LOCAL)
        bcast = describe_packet(Ether() / IP(src="192.168.0.50", dst="192.168.0.255") / UDP(dport=1900), LOCAL)
        assert mdns["dst"] == "BROADCAST" and bcast["dst"] == "BROADCAST"

    def test_non_ip_is_ignored(self):
        from scapy.all import Ether
        assert describe_packet(Ether(), LOCAL) is None

    def test_availability_reports_reason(self):
        ok, message = capture_available()
        assert isinstance(ok, bool) and isinstance(message, str) and message


class TestRouting:
    def test_node_id_for_ip(self):
        g = _graph()
        assert g.node_id_for_ip("192.168.0.50") == "AA:00:00:00:00:02"
        assert g.node_id_for_ip("8.8.4.4") == "hop:8.8.4.4"
        assert g.node_id_for_ip("203.0.113.9") is None

    def test_route_pc_to_internet_goes_through_gateway_and_hop(self):
        g = _graph()
        path = g.route(g.self_node_id(), "internet")
        assert path[0] == "AA:00:00:00:00:02"
        assert path[-1] == "internet"
        assert "AA:00:00:00:00:01" in path and "hop:8.8.4.4" in path

    def test_route_unknown_node_is_empty(self):
        assert _graph().route("nope", "internet") == []


class TestSceneParticles:
    def test_event_becomes_particle_and_finishes(self, qapp):
        tab = TopologyTab(_graph())
        tab.set_packet_percent(100)   # тест не залежить від налаштування прорідження користувача
        tab._refresh_from_graph()
        bus().emit_event({"src": "SELF", "dst": "INTERNET", "proto": "https", "size": 1500, "real": True})
        tab._drain_packets()
        assert len(tab._scene._particles) == 1
        for _ in range(600):
            tab._scene._tick()
        assert tab._scene._particles == []

    def test_estimate_is_hollow_and_unknown_dst_ignored(self, qapp):
        tab = TopologyTab(_graph())
        tab.set_packet_percent(100)
        tab._refresh_from_graph()
        bus().emit_event({"src": "SELF", "dst": "INTERNET", "proto": "flow", "size": 1500, "real": False})
        bus().emit_event({"src": "SELF", "dst": "10.99.99.99", "proto": "tcp", "size": 64, "real": True})
        tab._drain_packets()
        assert len(tab._scene._particles) == 1   # приватна невідома адреса не малюється

    def test_toggle_off_clears_queue(self, qapp):
        tab = TopologyTab(_graph())
        tab._refresh_from_graph()
        tab._chk_packets.setChecked(False)
        bus().emit_event({"src": "SELF", "dst": "INTERNET", "proto": "tcp", "size": 64, "real": True})
        tab._drain_packets()
        assert tab._scene._particles == []
