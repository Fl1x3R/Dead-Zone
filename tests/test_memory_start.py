"""Запуск не вантажить зайвого: scapy лише з потрібними протоколами, рушій тексту FreeType. Без мережі."""
import os
import subprocess
import sys

import pytest


def _run(code: str, **env) -> str:
    base = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                          env={**base, **env})
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_sniff_loads_only_needed_protocols_and_still_parses_dhcp():
    pytest.importorskip("scapy")
    out = _run(
        "import sys\n"
        "from netops.collectors.capture import load_sniff\n"
        "sniff = load_sniff()\n"
        "assert callable(sniff) and 'scapy.all' not in sys.modules\n"
        "from scapy.layers.dhcp import BOOTP, DHCP\n"
        "from scapy.layers.inet import IP, UDP\n"
        "from scapy.layers.l2 import Ether\n"
        "raw = bytes(Ether(src='02:00:00:00:00:01')/IP(src='0.0.0.0', dst='255.255.255.255')/UDP(sport=68, dport=67)"
        "/BOOTP(chaddr=bytes.fromhex('020000000001'))/DHCP(options=[('message-type', 'request'), ('hostname', b'pc'), 'end']))\n"
        "from netops.collectors.dhcp_sniff import parse_dhcp\n"
        "print(parse_dhcp(Ether(raw))['hostname'])\n")
    assert out == "pc"


@pytest.mark.skipif(sys.platform != "win32", reason="лише Windows")
def test_text_engine_is_freetype_unless_platform_is_set():
    code = "import os, netops.__main__; print(os.environ['QT_QPA_PLATFORM'])"
    assert _run(code) == "windows:fontengine=freetype"
    assert _run(code, QT_QPA_PLATFORM="offscreen") == "offscreen"


def test_offline_vendor_base_works_and_source_text_is_released():
    pytest.importorskip("scapy")
    out = _run("import sys\nfrom netops.collectors import lan_scan\n"
               "table = lan_scan._scapy_oui()\n"
               "print(len(table) > 1000, 'scapy.libs.manuf' in sys.modules)")
    assert out == "True False"
