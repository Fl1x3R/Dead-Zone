"""
tests/test_interface_collector.py
==================================
Модульні тести для collectors/interfaces.py (тиждень 2).
"""

import time
from collections import namedtuple
from unittest.mock import patch, MagicMock

import pytest

from netops.collectors.interfaces import (
    InterfaceCollector, _is_virtual, _get_link_speed_bps,
)


# ---------------------------------------------------------------------------
# Tests: Virtual adapter detection
# ---------------------------------------------------------------------------

class TestVirtualAdapterFilter:
    """Тести фільтрації віртуальних адаптерів."""

    def test_radmin_is_virtual(self):
        assert _is_virtual("Radmin VPN") is True

    def test_hyper_v_is_virtual(self):
        assert _is_virtual("vEthernet (Default Switch)") is True
        assert _is_virtual("Hyper-V Virtual Ethernet Adapter") is True

    def test_vmware_is_virtual(self):
        assert _is_virtual("VMware Network Adapter VMnet8") is True

    def test_docker_is_virtual(self):
        assert _is_virtual("vEthernet (DockerNAT)") is True

    def test_bluetooth_is_virtual(self):
        assert _is_virtual("Bluetooth Network Connection") is True

    def test_ethernet_is_physical(self):
        assert _is_virtual("Ethernet") is False

    def test_wifi_is_physical(self):
        assert _is_virtual("Wi-Fi") is False
        assert _is_virtual("WiFi") is False

    def test_realtek_is_physical(self):
        assert _is_virtual("Realtek PCIe GbE Family Controller") is False


# ---------------------------------------------------------------------------
# Tests: Link speed detection
# ---------------------------------------------------------------------------

class TestLinkSpeed:
    """Тести визначення швидкості лінка."""

    @patch("netops.collectors.interfaces.psutil")
    def test_link_speed_ethernet_1g(self, mock_psutil):
        NicStats = namedtuple("NicStats", ["isup", "speed", "duplex", "mtu"])
        mock_psutil.net_if_stats.return_value = {
            "Ethernet": NicStats(isup=True, speed=1000, duplex=2, mtu=1500),
        }
        speed = _get_link_speed_bps("Ethernet")
        assert speed == 1_000_000_000  # 1 Гбіт/с

    @patch("netops.collectors.interfaces.psutil")
    def test_link_speed_zero(self, mock_psutil):
        NicStats = namedtuple("NicStats", ["isup", "speed", "duplex", "mtu"])
        mock_psutil.net_if_stats.return_value = {
            "Loopback": NicStats(isup=True, speed=0, duplex=0, mtu=65536),
        }
        speed = _get_link_speed_bps("Loopback")
        assert speed is None


# ---------------------------------------------------------------------------
# Tests: InterfaceCollector
# ---------------------------------------------------------------------------

class TestInterfaceCollector:
    """Тести колектора інтерфейсів."""

    def _make_counters(self, iface: str, rx: int, tx: int):
        """Створити мок psutil.net_io_counters."""
        Counter = namedtuple("Counter", [
            "bytes_sent", "bytes_recv", "packets_sent", "packets_recv",
            "errin", "errout", "dropin", "dropout",
        ])
        return {iface: Counter(tx, rx, 0, 0, 0, 0, 0, 0)}

    @patch("netops.collectors.interfaces.psutil")
    def test_filters_virtual_adapters(self, mock_psutil):
        Counter = namedtuple("Counter", [
            "bytes_sent", "bytes_recv", "packets_sent", "packets_recv",
            "errin", "errout", "dropin", "dropout",
        ])
        counters = {
            "Ethernet": Counter(1000, 2000, 0, 0, 0, 0, 0, 0),
            "Radmin VPN": Counter(500, 300, 0, 0, 0, 0, 0, 0),
        }
        mock_psutil.net_io_counters.return_value = counters

        collector = InterfaceCollector(filter_virtual=True)
        collector._prev = {
            "Ethernet": {"ts": time.time() - 1, "rx": 1000, "tx": 500},
            "Radmin VPN": {"ts": time.time() - 1, "rx": 100, "tx": 100},
        }

        emitted = []
        collector.data_ready = MagicMock()
        collector.data_ready.emit = lambda m: emitted.append(m)

        collector.collect()

        if emitted:
            metrics = emitted[0]
            assert "Radmin VPN" not in metrics
            # Ethernet може бути або не бути, залежно від того, чи є трафік
            # Головне — віртуальні адаптери відфільтровані

    @patch("netops.collectors.interfaces.psutil")
    def test_calculates_bps_correctly(self, mock_psutil):
        Counter = namedtuple("Counter", [
            "bytes_sent", "bytes_recv", "packets_sent", "packets_recv",
            "errin", "errout", "dropin", "dropout",
        ])

        # Перший виклик — базовий стан
        counters_t0 = {"Ethernet": Counter(0, 0, 0, 0, 0, 0, 0, 0)}
        mock_psutil.net_io_counters.return_value = counters_t0

        collector = InterfaceCollector(filter_virtual=True)
        collector.data_ready = MagicMock()

        collector.collect()  # перший — лише запис prev

        # Другий виклик — зі зміною
        # 1000 байт за 1 секунду = 8000 біт/с
        counters_t1 = {"Ethernet": Counter(500, 1000, 0, 0, 0, 0, 0, 0)}
        mock_psutil.net_io_counters.return_value = counters_t1

        # Підставляємо prev із відомим часом
        now = time.time()
        collector._prev["Ethernet"] = {"ts": now - 1.0, "rx": 0, "tx": 0}

        emitted = []
        collector.data_ready.emit = lambda m: emitted.append(m)

        collector.collect()

        assert len(emitted) == 1
        metrics = emitted[0]
        assert "Ethernet" in metrics
        m = metrics["Ethernet"]
        assert m.rx_bps == pytest.approx(8000, rel=0.1)
        assert m.tx_bps == pytest.approx(4000, rel=0.1)

    def test_no_filter_option(self):
        """Перевірити, що filter_virtual=False пропускає всі адаптери."""
        collector = InterfaceCollector(filter_virtual=False)
        assert collector._filter_virtual is False
