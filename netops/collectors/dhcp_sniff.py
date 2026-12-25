"""
collectors/dhcp_sniff.py
========================
Пасивний DHCP: імена й підказки про ОС для пристроїв за БУДЬ-ЯКОГО роутера.

Пристрій, що підключається до мережі, шле широкомовний DHCPDISCOVER / DHCPREQUEST - його бачить кожен
ПК у тому ж сегменті, зокрема через Wi-Fi. З пакета беремо лише службові поля:
    chaddr           MAC клієнта
    опція 12         ім'я хоста
    опція 60         клас вендора («MSFT 5.0», «android-dhcp-14», «dhcpcd-9.4.1:Linux...»)
    опція 55         список запитаних параметрів - «відбиток» ОС
    опція 50 / yiaddr  IP, який клієнт просить або отримує
Нічого не надсилаємо. Потрібні scapy і Npcap (як для захоплення пакетів).
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

from PySide6.QtCore import QThread, Signal

from netops.i18n import _

logger = logging.getLogger(__name__)

BPF_FILTER = "udp and (port 67 or port 68)"
_MSG_TYPES = {1: "discover", 3: "request", 5: "ack", 8: "inform"}

# Відбитки (опція 55), за якими ОС впізнається надійніше, ніж за класом вендора
_FINGERPRINTS = {
    "1,121,3,6,15,119,252": "Apple",          # macOS / iOS (з 95, 44, 46 - теж Apple)
    "1,121,3,6,15,108,114,119,252,95,44,46": "Apple",
    "1,3,6,15,31,33,43,44,46,47,119,121,249,252": "Windows",
    "1,3,6,15,31,33,43,44,46,47,121,249,252": "Windows",
}


def os_hint(vendor_class: str, fingerprint: str, hostname: str = "") -> str:
    """Підказка про ОС (власні назви, не перекладаються) або ''."""
    vc = (vendor_class or "").lower()
    if vc.startswith("msft"):
        return "Windows"
    if vc.startswith("android-dhcp"):
        return "Android"
    if "dhcpcd" in vc and "android" in vc:
        return "Android"
    if vc.startswith("udhcp"):
        return "Linux"                            # вбудовані пристрої: камери, ТВ-приставки
    if "dhcpcd" in vc or "linux" in vc:
        return "Linux"
    for prefix, name in _FINGERPRINTS.items():
        if fingerprint == prefix or fingerprint.startswith(prefix + ","):
            return name
    low = (hostname or "").lower()
    if low.startswith(("iphone", "ipad", "macbook", "imac")):
        return "Apple"
    if low.startswith(("android", "galaxy", "redmi", "pixel")):
        return "Android"
    if low.startswith("desktop-") or low.startswith("laptop-"):
        return "Windows"
    return ""


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").strip("\x00 ").strip()
    return str(value or "").strip()


def parse_dhcp(pkt: Any) -> Optional[Dict[str, Any]]:
    """Пакет scapy -> {"mac","ip","hostname","vendor_class","fingerprint","os","msg"} або None."""
    try:
        from scapy.layers.dhcp import BOOTP, DHCP
    except ImportError:
        return None
    if not pkt.haslayer(BOOTP) or not pkt.haslayer(DHCP):
        return None
    bootp = pkt[BOOTP]
    raw_mac = bytes(bootp.chaddr or b"")[:6]
    if len(raw_mac) != 6 or not any(raw_mac):
        return None
    mac = ":".join(f"{b:02X}" for b in raw_mac)
    opts: Dict[str, Any] = {}
    for opt in pkt[DHCP].options:
        if isinstance(opt, tuple) and len(opt) >= 2:
            opts[opt[0]] = opt[1] if len(opt) == 2 else list(opt[1:])
    msg_type = opts.get("message-type")       # число з мережі; рядок, якщо пакет зібрано в scapy
    msg = msg_type if msg_type in _MSG_TYPES.values() else _MSG_TYPES.get(msg_type)
    if msg is None:                       # offer/nak/release - без корисних даних про клієнта
        return None
    params = opts.get("param_req_list") or []
    if isinstance(params, (bytes, bytearray)):
        params = list(params)
    elif not isinstance(params, list):
        params = [params]
    fingerprint = ",".join(str(int(p)) for p in params)
    hostname = _text(opts.get("hostname"))
    vendor = _text(opts.get("vendor_class_id"))
    if msg == "ack":
        ip = bootp.yiaddr
    else:
        ip = _text(opts.get("requested_addr")) or bootp.ciaddr
    ip = "" if ip in (None, "", "0.0.0.0") else str(ip)
    if msg == "ack":
        hostname, vendor, fingerprint = "", "", ""   # ACK шле сервер: опції про клієнта не його
    return {"mac": mac, "ip": ip, "hostname": hostname, "vendor_class": vendor,
            "fingerprint": fingerprint, "os": os_hint(vendor, fingerprint, hostname), "msg": msg}


class DhcpSnifferCollector(QThread):
    """Фоновий потік: слухає DHCP і повідомляє про кожного клієнта (не частіше разу на хвилину на MAC)."""

    lease_seen = Signal(object)        # dict з parse_dhcp
    status_changed = Signal(str)

    def __init__(self, repeat_after_s: float = 60.0, parent=None) -> None:
        super().__init__(parent)
        self._running = False
        self._repeat_after_s = repeat_after_s
        self._last: Dict[str, float] = {}

    def start_sniffing(self) -> None:
        self._running = True
        self.start()

    def stop_sniffing(self) -> None:
        self._running = False
        self.wait(3000)

    def handle(self, pkt: Any) -> Optional[Dict[str, Any]]:
        """Обробити пакет (окремо від потоку - для тестів). Повертає те, що було надіслано, або None."""
        info = parse_dhcp(pkt)
        if info is None or not (info["hostname"] or info["vendor_class"] or info["ip"]):
            return None
        now = time.monotonic()
        key = f"{info['mac']}|{info['hostname']}|{info['ip']}"
        if now - self._last.get(key, -1e9) < self._repeat_after_s:
            return None
        self._last[key] = now
        self.lease_seen.emit(info)
        return info

    def run(self) -> None:
        from netops.collectors.capture import capture_available, load_sniff

        ok, message = capture_available()
        if not ok:
            self.status_changed.emit(message)
            return
        sniff = load_sniff()

        self.status_changed.emit(_("Passive DHCP listening is active"))
        try:
            while self._running:
                sniff(filter=BPF_FILTER, prn=self.handle, store=False, timeout=1,
                      stop_filter=lambda _pkt: not self._running)
        except Exception as exc:  # noqa: BLE001  (немає прав / Npcap обмежений адміністраторами)
            logger.warning("DHCP sniff: %s", exc)
            self.status_changed.emit(_("Passive DHCP listening stopped ({error})").format(
                error=exc.__class__.__name__))
