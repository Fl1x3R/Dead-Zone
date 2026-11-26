"""Виробник за MAC і модель пристрою з mDNS / UPnP та їх показ у топології."""
import sys

import pytest
from PySide6.QtWidgets import QApplication

from netops.analysis.graph import NetworkGraph
from netops.collectors import lan_scan
from netops.core.labels import device_caption, short_vendor
from netops.core.models import VENDOR_PRIVATE, VENDOR_UNKNOWN, Node, NodeState, NodeType


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def _node(**changes):
    data = dict(id="AA:00:00:00:00:01", node_type=NodeType.PHONE, ip="192.168.0.5",
                mac="AA:00:00:00:00:01", vendor=VENDOR_PRIVATE, state=NodeState.ONLINE, extra={})
    data.update(changes)
    return Node(**data)


def _build(mac="B8:27:EB:00:00:01", mdns=None, ssdp=None, **rec):
    ip = "192.168.0.5"
    return lan_scan._build_node({"ip": ip, "mac": mac, **rec}, "192.168.0.1", {}, {}, {},
                                {ip: mdns} if mdns else {}, {ip: ssdp} if ssdp else {}, "eth", 0.0)


def test_vendor_comes_from_offline_scapy_base_when_no_csv(tmp_path, monkeypatch):
    monkeypatch.setattr(lan_scan, "_scapy_table", {"001a2b": "Big Maker", "70b3d5001": "Tiny Maker"})
    db = lan_scan.OuiDatabase(path=tmp_path / "missing.csv")
    assert db.lookup("00:1A:2B:00:00:01") == "Big Maker"
    assert db.lookup("70:B3:D5:00:1F:01") == "Tiny Maker"       # /36 усередині спільного блоку
    assert db.lookup("FF:EE:DD:00:00:00") == ""


def test_model_from_upnp_and_maker_replaces_private_address(monkeypatch):
    monkeypatch.setattr(lan_scan._OUI, "lookup", lambda mac: "")
    node = _build(mac="AA:00:00:00:00:01", ssdp={"manufacturer": "Acme", "model": "TV-55"})
    assert node.vendor == "Acme"
    assert node.extra["model"] == "TV-55" and node.extra["model_source"] == "UPnP"


def test_mdns_model_has_priority_and_own_pc_ignores_upnp(monkeypatch):
    monkeypatch.setattr(lan_scan._OUI, "lookup", lambda mac: "Google, Inc.")
    node = _build(mdns={"model": "Chromecast", "services": set()}, ssdp={"model": "Other"})
    assert (node.extra["model"], node.extra["model_source"]) == ("Chromecast", "mDNS")
    own = _build(ssdp={"model": "Media Server", "manufacturer": "Soft"}, is_self=True)
    assert "model" not in own.extra and own.vendor == "Google, Inc."


def test_mdns_model_keys_and_untrusted_text():
    assert lan_scan._mdns_model("_googlecast._tcp.local.", {b"md": b"BRAVIA\x00 4K"})[1] == "BRAVIA 4K"
    assert lan_scan._mdns_model("_http._tcp.local.", {b"md": b"junk"})[1] == ""
    assert len(lan_scan._clean_device_text("x" * 500)) == 60


def test_quick_rescan_keeps_model_and_reported_maker():
    graph = NetworkGraph()
    old = _node(vendor="Acme", extra={"model": "Phone 9", "model_source": "mDNS"})
    merged = graph._merge_lan_node(old, _node(vendor=VENDOR_PRIVATE))
    assert merged.vendor == "Acme" and merged.extra["model"] == "Phone 9"


def test_captions():
    assert short_vendor("Apple, Inc.") == "Apple"
    assert short_vendor("TP-LINK TECHNOLOGIES CO.,LTD.") == "TP-LINK"
    assert short_vendor(VENDOR_UNKNOWN) == "" and short_vendor(VENDOR_PRIVATE) == ""
    assert device_caption("Apple, Inc.", "") == "Apple"
    assert device_caption("Sony Corporation", "BRAVIA") == "Sony BRAVIA"
    assert device_caption("Google, Inc.", "Google Home") == "Google Home"
    assert device_caption(VENDOR_PRIVATE, "") == "Приватна адреса"
    assert device_caption("Приватна адреса", "") == "Приватна адреса"      # старий запис із бази
    assert device_caption(VENDOR_UNKNOWN, "") == ""


def test_topology_node_shows_caption_and_escaped_tooltip(qapp):
    from netops.gui.topology import NodeDetailPanel, NodeItem

    node = _node(vendor="Sony Corporation", hostname="living-room",
                 extra={"model": "<b>X</b>", "model_source": "UPnP"})
    item = NodeItem(node, scene=None)
    assert item._sublabel.toPlainText() == "Sony <b>X</b>"
    assert "&lt;b&gt;X&lt;/b&gt;" in item.toolTip()
    panel = NodeDetailPanel()
    panel.show_node(node)
    text = panel._detail_text.toPlainText()
    assert "<b>X</b> (UPnP)" in text
    assert text.count("<b>X</b>") == 1          # не дублюється серед службових полів
