"""
Тести traceroute (collectors/traceroute.py): парсинг рядків tracert, публічні IP.
Сам tracert не запускається.
"""
from netops.collectors.traceroute import _is_public, _parse_tracert_line


class TestParseTracertLine:
    def test_normal_hop(self):
        parsed = _parse_tracert_line("  3    12 ms    11 ms    12 ms  8.8.8.8")
        assert parsed["hop"] == 3
        assert parsed["ip"] == "8.8.8.8"
        assert round(parsed["rtt_ms"], 2) == 11.67
        assert parsed["loss_pct"] == 0.0

    def test_timeout_hop_has_no_ip(self):
        parsed = _parse_tracert_line("  2     *        *        *     Request timed out.")
        assert parsed["hop"] == 2
        assert parsed["ip"] is None
        assert parsed["loss_pct"] == 100.0

    def test_partial_loss(self):
        parsed = _parse_tracert_line("  4    <1 ms     *       <1 ms  10.0.0.1")
        assert parsed["ip"] == "10.0.0.1"
        assert parsed["loss_pct"] > 0

    def test_non_hop_line(self):
        assert _parse_tracert_line("Trace complete.") is None
        assert _parse_tracert_line("") is None


class TestIsPublic:
    def test_public(self):
        assert _is_public("8.8.8.8") is True

    def test_private(self):
        assert _is_public("192.168.1.1") is False

    def test_cgnat_not_public(self):
        assert _is_public("100.64.1.1") is False

    def test_garbage(self):
        assert _is_public("not-an-ip") is False
