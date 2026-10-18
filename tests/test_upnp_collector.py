"""
tests/test_upnp_collector.py
==============================
Модульні тести для collectors/router/upnp.py (тиждень 2).
"""

import time
from unittest.mock import patch, MagicMock, PropertyMock

import pytest

from netops.collectors.router.upnp import UpnpCollector


# ---------------------------------------------------------------------------
# SOAP XML fixtures
# ---------------------------------------------------------------------------

_SOAP_BYTES_RECEIVED = """\
<?xml version="1.0"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"
            s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
<s:Body>
  <u:GetTotalBytesReceivedResponse
     xmlns:u="urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1">
    <NewTotalBytesReceived>1234567890</NewTotalBytesReceived>
  </u:GetTotalBytesReceivedResponse>
</s:Body>
</s:Envelope>
"""

_SOAP_BYTES_SENT = """\
<?xml version="1.0"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"
            s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
<s:Body>
  <u:GetTotalBytesSentResponse
     xmlns:u="urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1">
    <NewTotalBytesSent>987654321</NewTotalBytesSent>
  </u:GetTotalBytesSentResponse>
</s:Body>
</s:Envelope>
"""


# ---------------------------------------------------------------------------
# Tests: SOAP XML parsing
# ---------------------------------------------------------------------------

class TestSoapParsing:
    """Тести парсингу SOAP-відповідей UPnP."""

    def test_parse_bytes_received(self):
        result = UpnpCollector._parse_soap_int(_SOAP_BYTES_RECEIVED)
        assert result == 1234567890

    def test_parse_bytes_sent(self):
        result = UpnpCollector._parse_soap_int(_SOAP_BYTES_SENT)
        assert result == 987654321

    def test_parse_invalid_xml(self):
        result = UpnpCollector._parse_soap_int("not xml at all")
        assert result is None

    def test_parse_empty_response(self):
        result = UpnpCollector._parse_soap_int(
            '<?xml version="1.0"?><root></root>'
        )
        assert result is None


# ---------------------------------------------------------------------------
# Tests: Collector logic
# ---------------------------------------------------------------------------

class TestUpnpCollector:
    """Тести колектора UPnP."""

    def test_first_collect_stores_baseline(self):
        """Перший збір лише зберігає базову лінію, не емітує метрику."""
        collector = UpnpCollector(
            control_url="http://192.168.0.1:5500/ctl/WANCommonIFC1",
            host="192.168.0.1",
        )
        emitted = []
        collector.data_ready = MagicMock()
        collector.data_ready.emit = lambda m: emitted.append(m)

        with patch.object(collector, "_soap_get_bytes", side_effect=[100000, 50000]):
            collector.collect()

        assert len(emitted) == 0
        assert collector._prev_rx == 100000
        assert collector._prev_tx == 50000

    def test_second_collect_emits_metric(self):
        """Другий збір обчислює різницю та емітує метрику."""
        collector = UpnpCollector(
            control_url="http://192.168.0.1:5500/ctl/WANCommonIFC1",
            host="192.168.0.1",
        )
        # Встановити baseline
        collector._prev_rx = 100000
        collector._prev_tx = 50000
        collector._prev_ts = time.time() - 5.0  # 5 секунд тому

        emitted = []
        collector.data_ready = MagicMock()
        collector.data_ready.emit = lambda m: emitted.append(m)

        with patch.object(
            collector, "_soap_get_bytes",
            side_effect=[200000, 100000],  # +100K rx, +50K tx
        ):
            collector.collect()

        assert len(emitted) == 1
        metric = emitted[0]
        assert metric.id == "router:192.168.0.1:wan"
        # 100000 bytes / 5s * 8 = 160000 bps
        assert metric.rx_bps == pytest.approx(160000, rel=0.2)
        # 50000 bytes / 5s * 8 = 80000 bps
        assert metric.tx_bps == pytest.approx(80000, rel=0.2)

    def test_soap_error_skips_emit(self):
        """Помилка SOAP — не емітувати метрику."""
        collector = UpnpCollector(
            control_url="http://192.168.0.1:5500/ctl/WANCommonIFC1",
            host="192.168.0.1",
        )
        emitted = []
        collector.data_ready = MagicMock()
        collector.data_ready.emit = lambda m: emitted.append(m)

        with patch.object(collector, "_soap_get_bytes", return_value=None):
            collector.collect()

        assert len(emitted) == 0

    @patch("netops.collectors.router.upnp.requests.post")
    def test_soap_request_format(self, mock_post):
        """Перевірити формат SOAP-запиту."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = _SOAP_BYTES_RECEIVED
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        collector = UpnpCollector(
            control_url="http://192.168.0.1:5500/ctl/WANCommonIFC1",
            host="192.168.0.1",
        )
        result = collector._soap_get_bytes("GetTotalBytesReceived")

        assert result == 1234567890
        mock_post.assert_called_once()

        # Перевірити SOAPAction header
        call_kwargs = mock_post.call_args
        headers = call_kwargs.kwargs.get("headers") or call_kwargs[1].get("headers")
        assert "GetTotalBytesReceived" in headers["SOAPAction"]
