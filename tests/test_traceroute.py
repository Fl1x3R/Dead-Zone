"""
tests/test_traceroute.py
========================
Модульні тести для TracerouteCollector (F-1.5). Тиждень 3.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from netops.collectors.traceroute import (
    TracerouteCollector,
    _parse_tracert_line,
    _resolve_hostname,
    run_traceroute,
)
from netops.core.models import Node, NodeState, NodeType


# ---------------------------------------------------------------------------
# _parse_tracert_line
# ---------------------------------------------------------------------------

class TestParseTracertLine:
    def test_normal_hop(self):
        # Рядок Windows tracert
        line = "  3    12 ms    11 ms    12 ms  8.8.8.8"
        result = _parse_tracert_line(line)
        assert result is not None
        assert result["hop"] == 3
        assert result["ip"] == "8.8.8.8"
        assert result["rtt_ms"] == pytest.approx(11.67, rel=0.1)

    def test_hop_with_asterisks(self):
        # Деякі RTT відсутні
        line = "  5    *        *       10 ms  1.2.3.4"
        result = _parse_tracert_line(line)
        assert result is not None
        assert result["hop"] == 5
        assert result["ip"] == "1.2.3.4"
        assert result["rtt_ms"] == pytest.approx(10.0)

    def test_all_asterisks_no_ip(self):
        # "Request timed out." — немає IP
        line = "  4     *        *        *     Request timed out."
        result = _parse_tracert_line(line)
        assert result is None

    def test_empty_line(self):
        assert _parse_tracert_line("") is None
        assert _parse_tracert_line("   ") is None

    def test_header_line(self):
        # Перший рядок tracert — не хоп
        line = "Tracing route to 8.8.8.8 over a maximum of 30 hops:"
        result = _parse_tracert_line(line)
        assert result is None

    def test_single_rtt(self):
        line = "  1    1 ms     *        *     192.168.1.1"
        result = _parse_tracert_line(line)
        assert result is not None
        assert result["ip"] == "192.168.1.1"
        assert result["rtt_ms"] == pytest.approx(1.0)

    def test_hop_number_preserved(self):
        line = "  12    5 ms     5 ms     5 ms  10.10.10.1"
        result = _parse_tracert_line(line)
        assert result["hop"] == 12


# ---------------------------------------------------------------------------
# _resolve_hostname
# ---------------------------------------------------------------------------

class TestResolveHostnameTraceroute:
    def test_resolves_name(self):
        with patch("socket.getfqdn", return_value="gw.isp.net"):
            result = _resolve_hostname("1.2.3.4", timeout=1.0)
        assert result == "gw.isp.net"

    def test_unresolved(self):
        with patch("socket.getfqdn", return_value="1.2.3.4"):
            result = _resolve_hostname("1.2.3.4", timeout=1.0)
        assert result is None

    def test_exception_safe(self):
        with patch("socket.getfqdn", side_effect=Exception("fail")):
            result = _resolve_hostname("1.2.3.4", timeout=1.0)
        assert result is None


# ---------------------------------------------------------------------------
# run_traceroute
# ---------------------------------------------------------------------------

class TestRunTraceroute:
    _SAMPLE_OUTPUT = (
        "\n"
        "Tracing route to 8.8.8.8 over a maximum of 20 hops:\n"
        "\n"
        "  1     1 ms     1 ms     1 ms  192.168.1.1\n"
        "  2    10 ms    10 ms    10 ms  10.10.10.1\n"
        "  3    20 ms    21 ms    20 ms  8.8.8.8\n"
        "\n"
        "Trace complete.\n"
    )

    def test_returns_nodes(self):
        with (
            patch("subprocess.check_output", return_value=self._SAMPLE_OUTPUT),
            patch("netops.collectors.traceroute._resolve_hostname", return_value=None),
        ):
            nodes = run_traceroute("8.8.8.8")

        assert len(nodes) == 3
        assert all(isinstance(n, Node) for n in nodes)

    def test_first_hop_is_router(self):
        with (
            patch("subprocess.check_output", return_value=self._SAMPLE_OUTPUT),
            patch("netops.collectors.traceroute._resolve_hostname", return_value=None),
        ):
            nodes = run_traceroute("8.8.8.8")

        assert nodes[0].node_type == NodeType.ROUTER
        assert nodes[0].ip == "192.168.1.1"

    def test_subsequent_hops_are_hop_type(self):
        with (
            patch("subprocess.check_output", return_value=self._SAMPLE_OUTPUT),
            patch("netops.collectors.traceroute._resolve_hostname", return_value=None),
        ):
            nodes = run_traceroute("8.8.8.8")

        assert nodes[1].node_type == NodeType.HOP
        assert nodes[2].node_type == NodeType.HOP

    def test_nodes_have_ips(self):
        with (
            patch("subprocess.check_output", return_value=self._SAMPLE_OUTPUT),
            patch("netops.collectors.traceroute._resolve_hostname", return_value=None),
        ):
            nodes = run_traceroute("8.8.8.8")

        ips = [n.ip for n in nodes]
        assert "192.168.1.1" in ips
        assert "10.10.10.1" in ips
        assert "8.8.8.8" in ips

    def test_rtt_in_extra(self):
        with (
            patch("subprocess.check_output", return_value=self._SAMPLE_OUTPUT),
            patch("netops.collectors.traceroute._resolve_hostname", return_value=None),
        ):
            nodes = run_traceroute("8.8.8.8")

        assert nodes[0].extra.get("rtt_ms") is not None
        assert nodes[0].extra.get("hop") == 1

    def test_hop_ordering(self):
        with (
            patch("subprocess.check_output", return_value=self._SAMPLE_OUTPUT),
            patch("netops.collectors.traceroute._resolve_hostname", return_value=None),
        ):
            nodes = run_traceroute("8.8.8.8")

        hops = [n.extra["hop"] for n in nodes]
        assert hops == [1, 2, 3]

    def test_timeout_returns_empty(self):
        import subprocess
        with patch(
            "subprocess.check_output",
            side_effect=subprocess.TimeoutExpired(cmd="tracert", timeout=10),
        ):
            nodes = run_traceroute("8.8.8.8")
        assert nodes == []

    def test_file_not_found_returns_empty(self):
        with patch("subprocess.check_output", side_effect=FileNotFoundError):
            nodes = run_traceroute("8.8.8.8")
        assert nodes == []

    def test_only_timeouts_returns_empty(self):
        output = (
            "  1     *        *        *     Request timed out.\n"
            "  2     *        *        *     Request timed out.\n"
        )
        with (
            patch("subprocess.check_output", return_value=output),
            patch("netops.collectors.traceroute._resolve_hostname", return_value=None),
        ):
            nodes = run_traceroute("8.8.8.8")
        assert nodes == []

    def test_with_dns_hostname(self):
        with (
            patch("subprocess.check_output", return_value=self._SAMPLE_OUTPUT),
            patch(
                "netops.collectors.traceroute._resolve_hostname",
                side_effect=lambda ip, **kw: f"host-{ip}.example.com" if ip != "8.8.8.8" else None,
            ),
        ):
            nodes = run_traceroute("8.8.8.8")

        # Перший вузол повинен мати hostname
        assert nodes[0].hostname == f"host-{nodes[0].ip}.example.com"

    def test_nodes_state_online(self):
        with (
            patch("subprocess.check_output", return_value=self._SAMPLE_OUTPUT),
            patch("netops.collectors.traceroute._resolve_hostname", return_value=None),
        ):
            nodes = run_traceroute("8.8.8.8")
        assert all(n.state == NodeState.ONLINE for n in nodes)


# ---------------------------------------------------------------------------
# TracerouteCollector
# ---------------------------------------------------------------------------

class TestTracerouteCollector:
    def test_collect_emits_hops(self):
        """collect() повинен емітувати hops_ready зі списком Node."""
        collector = TracerouteCollector(target="8.8.8.8", interval_s=300)
        received = []
        collector.hops_ready.connect(lambda hops: received.extend(hops))

        mock_nodes = [
            Node(id="192.168.1.1", node_type=NodeType.ROUTER, ip="192.168.1.1",
                 state=NodeState.ONLINE, extra={"hop": 1, "rtt_ms": 1.0}),
            Node(id="8.8.8.8", node_type=NodeType.HOP, ip="8.8.8.8",
                 state=NodeState.ONLINE, extra={"hop": 2, "rtt_ms": 20.0}),
        ]
        with patch("netops.collectors.traceroute.run_traceroute", return_value=mock_nodes):
            collector.collect()

        assert len(received) == 2
        assert received[0].node_type == NodeType.ROUTER

    def test_collect_no_hops_no_emit(self):
        """Якщо хопи порожні — сигнал не емітується."""
        collector = TracerouteCollector(target="8.8.8.8", interval_s=300)
        received = []
        collector.hops_ready.connect(lambda hops: received.extend(hops))

        with patch("netops.collectors.traceroute.run_traceroute", return_value=[]):
            collector.collect()

        assert received == []
