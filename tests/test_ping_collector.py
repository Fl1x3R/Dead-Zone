"""
tests/test_ping_collector.py
=============================
Модульні тести для collectors/ping.py (тиждень 2).
"""

import time
from unittest.mock import patch, MagicMock

import pytest

from netops.collectors.ping import PingCollector, _TargetState


# ---------------------------------------------------------------------------
# Тестові дані: виводи системного ping
# ---------------------------------------------------------------------------

_PING_OUTPUT_EN = """\
Pinging 8.8.8.8 with 32 bytes of data:
Reply from 8.8.8.8: bytes=32 time=14ms TTL=118
Reply from 8.8.8.8: bytes=32 time=12ms TTL=118
Reply from 8.8.8.8: bytes=32 time=15ms TTL=118
Reply from 8.8.8.8: bytes=32 time=11ms TTL=118

Ping statistics for 8.8.8.8:
    Packets: Sent = 4, Received = 4, Lost = 0 (0% loss),
Approximate round trip times in milli-seconds:
    Minimum = 11ms, Maximum = 15ms, Average = 13ms
"""

_PING_OUTPUT_UA = """\
Обмін пакетами з 8.8.8.8 по 32 байт:
Відповідь від 8.8.8.8: число байт=32 час=14мс TTL=118
Відповідь від 8.8.8.8: число байт=32 час=12мс TTL=118
Відповідь від 8.8.8.8: число байт=32 час=15мс TTL=118
Відповідь від 8.8.8.8: число байт=32 час=11мс TTL=118

Статистика Ping для 8.8.8.8:
    Пакетів: відправлено = 4, отримано = 4, втрачено = 0 (0% втрат),
Приблизний час прийому-передачі (мс):
    Мінімальний = 11мс, Максимальний = 15мс, Середнє = 13мс
"""

_PING_OUTPUT_LOSS = """\
Pinging 10.0.0.1 with 32 bytes of data:
Request timed out.
Reply from 10.0.0.1: bytes=32 time=25ms TTL=64
Request timed out.
Reply from 10.0.0.1: bytes=32 time=30ms TTL=64

Ping statistics for 10.0.0.1:
    Packets: Sent = 4, Received = 2, Lost = 2 (50% loss),
Approximate round trip times in milli-seconds:
    Minimum = 25ms, Maximum = 30ms, Average = 27ms
"""

_PING_OUTPUT_TOTAL_LOSS = """\
Pinging 10.0.0.1 with 32 bytes of data:
Request timed out.
Request timed out.
Request timed out.
Request timed out.

Ping statistics for 10.0.0.1:
    Packets: Sent = 4, Received = 0, Lost = 4 (100% loss),
"""


# ---------------------------------------------------------------------------
# Tests: _ping() parsing
# ---------------------------------------------------------------------------

class TestPingParsing:
    """Тести парсингу виводу системного ping."""

    def _mock_subprocess(self, stdout: str):
        """Створити мок subprocess.run."""
        mock_result = MagicMock()
        mock_result.stdout = stdout
        mock_result.stderr = ""
        return mock_result

    @patch("netops.collectors.ping.subprocess.run")
    def test_parse_english_output(self, mock_run):
        mock_run.return_value = self._mock_subprocess(_PING_OUTPUT_EN)
        pc = PingCollector(count=4)
        rtt, loss, individual = pc._ping("8.8.8.8")
        assert rtt == pytest.approx(13.0)
        assert loss == pytest.approx(0.0)
        assert len(individual) == 4
        assert 11.0 in individual
        assert 15.0 in individual

    @patch("netops.collectors.ping.subprocess.run")
    def test_parse_ukrainian_output(self, mock_run):
        mock_run.return_value = self._mock_subprocess(_PING_OUTPUT_UA)
        pc = PingCollector(count=4)
        rtt, loss, individual = pc._ping("8.8.8.8")
        assert rtt == pytest.approx(13.0)
        assert loss == pytest.approx(0.0)
        assert len(individual) == 4

    @patch("netops.collectors.ping.subprocess.run")
    def test_parse_partial_loss(self, mock_run):
        mock_run.return_value = self._mock_subprocess(_PING_OUTPUT_LOSS)
        pc = PingCollector(count=4)
        rtt, loss, individual = pc._ping("10.0.0.1")
        assert rtt == pytest.approx(27.0)
        assert loss == pytest.approx(50.0)
        assert len(individual) == 2

    @patch("netops.collectors.ping.subprocess.run")
    def test_parse_total_loss(self, mock_run):
        mock_run.return_value = self._mock_subprocess(_PING_OUTPUT_TOTAL_LOSS)
        pc = PingCollector(count=4)
        rtt, loss, individual = pc._ping("10.0.0.1")
        assert rtt is None
        assert loss == pytest.approx(100.0)
        assert len(individual) == 0

    @patch("netops.collectors.ping.subprocess.run")
    def test_timeout_returns_100_loss(self, mock_run):
        import subprocess as sp
        mock_run.side_effect = sp.TimeoutExpired(cmd="ping", timeout=15)
        pc = PingCollector(count=4)
        rtt, loss, individual = pc._ping("10.0.0.1")
        assert rtt is None
        assert loss == 100.0
        assert individual == []


# ---------------------------------------------------------------------------
# Tests: Jitter calculation (RFC 3550)
# ---------------------------------------------------------------------------

class TestJitterCalculation:
    """Тести розрахунку джитеру за RFC 3550."""

    def test_jitter_first_call(self):
        pc = PingCollector()
        pc._states["test"] = _TargetState()
        # Перший виклик: 2 RTT → одна різниця
        jitter = pc._update_jitter("test", 10.0, [10.0, 14.0])
        assert jitter is not None
        assert jitter > 0  # (|14 - 10| - 0) / 16 = 0.25

    def test_jitter_is_zero_for_constant_rtt(self):
        pc = PingCollector()
        pc._states["test"] = _TargetState()
        # Однакові RTT → джитер прямує до 0
        for _ in range(100):
            jitter = pc._update_jitter("test", 10.0, [10.0, 10.0, 10.0, 10.0])
        assert jitter is not None
        assert jitter < 0.01

    def test_jitter_increases_with_variance(self):
        pc = PingCollector()
        pc._states["test"] = _TargetState()
        # Різні RTT → джитер зростає
        jitter1 = pc._update_jitter("test", 10.0, [10.0, 10.0])
        jitter2 = pc._update_jitter("test", 50.0, [50.0, 10.0, 50.0])
        assert jitter2 > jitter1

    def test_jitter_none_for_empty_rtts(self):
        pc = PingCollector()
        pc._states["test"] = _TargetState()
        jitter = pc._update_jitter("test", None, [])
        assert jitter is None

    def test_jitter_uses_prev_rtt_across_calls(self):
        """Перевірити, що джитер враховує останній RTT з попереднього циклу."""
        pc = PingCollector()
        pc._states["test"] = _TargetState()
        pc._update_jitter("test", 10.0, [10.0])
        assert pc._states["test"].prev_rtt == 10.0
        # Наступний виклик: різниця з попереднім RTT (10) і новим (50) → великий джитер
        jitter = pc._update_jitter("test", 50.0, [50.0])
        assert jitter is not None
        assert jitter > 1.0  # |50 - 10| = 40, (40 - prev_j) / 16 > 1


# ---------------------------------------------------------------------------
# Tests: Multi-target
# ---------------------------------------------------------------------------

class TestMultiTarget:
    """Тести мульти-цільового моніторингу."""

    def test_auto_detect_includes_dns_and_external(self):
        targets = PingCollector._auto_detect_targets()
        assert "dns" in targets
        assert "external" in targets
        assert targets["dns"] == "1.1.1.1"
        assert targets["external"] == "8.8.8.8"

    def test_custom_targets(self):
        pc = PingCollector(targets={
            "gateway": "192.168.0.1",
            "custom":  "10.0.0.1",
        })
        assert "gateway" in pc._targets
        assert "custom" in pc._targets

    @patch("netops.collectors.ping.subprocess.run")
    def test_collect_emits_metric_per_target(self, mock_run):
        mock_result = MagicMock()
        mock_result.stdout = _PING_OUTPUT_EN
        mock_result.stderr = ""
        mock_run.return_value = mock_result

        emitted = []
        pc = PingCollector(
            targets={"gateway": "192.168.0.1", "dns": "1.1.1.1"},
            count=4,
        )
        pc._states = {k: _TargetState() for k in pc._targets}
        pc.data_ready = MagicMock()
        pc.data_ready.emit = lambda m: emitted.append(m)

        pc.collect()

        assert len(emitted) == 2
        ids = {m.id for m in emitted}
        assert "ping:gateway" in ids
        assert "ping:dns" in ids


# ---------------------------------------------------------------------------
# Tests: Gateway detection filter
# ---------------------------------------------------------------------------

class TestGatewayDetection:
    """Тести фільтрації віртуальних адаптерів при визначенні шлюзу."""

    _IPCONFIG_OUTPUT = """\
Ethernet adapter Radmin VPN:

   Connection-specific DNS Suffix  . :
   IPv4 Address. . . . . . . . . . . : 26.55.123.45
   Default Gateway . . . . . . . . . : 26.0.0.1

Ethernet adapter Ethernet:

   Connection-specific DNS Suffix  . :
   IPv4 Address. . . . . . . . . . . : 192.168.0.100
   Default Gateway . . . . . . . . . : 192.168.0.1
"""

    @patch("netops.collectors.ping.subprocess.check_output")
    def test_filters_radmin_gateway(self, mock_output):
        mock_output.return_value = self._IPCONFIG_OUTPUT
        gw = PingCollector._detect_physical_gateway()
        assert gw == "192.168.0.1"
        assert gw != "26.0.0.1"

    _IPCONFIG_ONLY_VIRTUAL = """\
Ethernet adapter Radmin VPN:

   Default Gateway . . . . . . . . . : 26.0.0.1

Ethernet adapter vEthernet (Default Switch):

   Default Gateway . . . . . . . . . :
"""

    @patch("netops.collectors.ping.subprocess.check_output")
    def test_returns_none_if_only_virtual(self, mock_output):
        mock_output.return_value = self._IPCONFIG_ONLY_VIRTUAL
        gw = PingCollector._detect_physical_gateway()
        assert gw is None
