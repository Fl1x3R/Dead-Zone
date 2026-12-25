"""
collectors/capture.py
=====================
Етап 2 анімації: справжнє захоплення пакетів ЦЬОГО ПК (Npcap + scapy).

Модуль необов'язковий. Працює, лише якщо встановлено scapy і драйвер Npcap
(https://npcap.com), інакше застосунок лишається в режимі власних проб і оцінки потоку.

Що робить: читає лише заголовки пакетів (адреси, протокол, розмір) і публікує їх на шині
``core.packet_bus`` для анімації. Вміст пакетів не читається і не зберігається.
Що бачить: трафік цього ПК та широкомовні пакети. Чужий unicast-трафік у Wi-Fi/комутованій
мережі недоступний, і за ТЗ перехоплення чужого трафіку не застосовується.
"""
from __future__ import annotations

import logging
import os
import socket
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

from PySide6.QtCore import QThread, Signal

from netops.core.packet_bus import BROADCAST, SELF, bus, emit_packet
from netops.core.protocol_stats import OTHER, classify, protocol_stats
from netops.i18n import _


def _capture_needed() -> bool:
    """Захоплювати, поки видно анімацію топології або вікно «Трафік за протоколами» (0.4.6)."""
    return bus().enabled or protocol_stats().wanted

logger = logging.getLogger(__name__)


def capture_available() -> Tuple[bool, str]:
    """Чи можна захоплювати пакети: (так/ні, пояснення активною мовою)."""
    try:
        import scapy  # noqa: F401
    except ImportError:
        return False, _("Packet capture unavailable: scapy is not installed (pip install scapy)")
    if sys.platform == "win32":
        root = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        if not ((root / "Npcap" / "wpcap.dll").exists() or (root / "wpcap.dll").exists()):
            return False, _("Packet capture unavailable: Npcap is not installed (https://npcap.com)")
    return True, _("Packet capture available")


def local_ips() -> Set[str]:
    """IPv4-адреси цього ПК (щоб визначати напрямок пакета)."""
    import psutil

    ips: Set[str] = set()
    for addrs in psutil.net_if_addrs().values():
        for a in addrs:
            if a.family == socket.AF_INET and a.address:
                ips.add(a.address)
    return ips


def load_sniff():
    """
    scapy.sniff лише з потрібними протоколами. "from scapy.all" вантажить усі протоколи scapy: удвічі більше
    пам'яті, і кожен пакет розбирається довше. Шари імпортуються до захоплення, інакше scapy їх не розпізнає.
    """
    import scapy.arch  # noqa: F401  (вибирає спосіб читання пакетів: Npcap)
    import scapy.layers.dhcp  # noqa: F401
    import scapy.layers.inet  # noqa: F401
    import scapy.layers.l2  # noqa: F401
    from scapy.data import MANUFDB
    from scapy.sendrecv import sniff
    MANUFDB.d.clear()        # база виробників (12 МБ) потрібна scapy лише для друку пакетів
    return sniff


def _is_broadcast(ip: str) -> bool:
    if ip == "255.255.255.255" or ip.endswith(".255"):
        return True
    try:
        first = int(ip.split(".")[0])
    except (ValueError, IndexError):
        return False
    return 224 <= first <= 239  # multicast (mDNS, SSDP, ...)


def describe_packet(pkt: Any, local: Set[str]) -> Optional[Dict[str, Any]]:
    """
    Стислий опис пакета для шини: {"src","dst","proto","size"} або None (не наш тип).
    Адреса цього ПК замінюється на SELF, широкомовні - на BROADCAST.
    """
    from scapy.layers.inet import ICMP, IP, TCP, UDP
    from scapy.layers.l2 import ARP

    category = OTHER
    if pkt.haslayer(ARP):
        arp = pkt[ARP]
        src, dst, proto = arp.psrc, arp.pdst, "arp"
    elif pkt.haslayer(IP):
        ip = pkt[IP]
        src, dst = ip.src, ip.dst
        if pkt.haslayer(ICMP):
            proto = "icmp"
        elif pkt.haslayer(TCP):
            sport, dport = int(pkt[TCP].sport), int(pkt[TCP].dport)
            ports = {sport, dport}
            proto = "https" if 443 in ports else "http" if 80 in ports else "tcp"
            category = classify("tcp", sport, dport)
        elif pkt.haslayer(UDP):
            sport, dport = int(pkt[UDP].sport), int(pkt[UDP].dport)
            ports = {sport, dport}
            proto = "dns" if ports & {53, 5353} else "udp"
            category = classify("udp", sport, dport)
        else:
            proto = "udp"
    else:
        return None

    src = SELF if src in local else src
    dst = SELF if dst in local else (BROADCAST if _is_broadcast(dst) else dst)
    return {"src": src, "dst": dst, "proto": proto, "size": len(pkt), "category": category}


class PacketCaptureCollector(QThread):
    """Фоновий потік захоплення. Подія на кожен пакет з обмеженням частоти (вибірка)."""

    status_changed = Signal(str)

    def __init__(self, max_per_s: int = 150, parent=None) -> None:
        super().__init__(parent)
        self._max_per_s = max_per_s
        self._running = False
        self._local: Set[str] = set()
        self._sec = 0
        self._count = 0

    def start_capture(self) -> None:
        self._running = True
        self.start()

    def stop_capture(self) -> None:
        self._running = False
        self.wait(3000)

    def run(self) -> None:
        ok, message = capture_available()
        if not ok:
            self.status_changed.emit(message)
            return
        sniff = load_sniff()

        self._local = local_ips()
        refreshed = time.monotonic()
        bus().capture_active = True
        self.status_changed.emit(_("Packet capture active"))
        try:
            while self._running:
                if not _capture_needed():      # ні топології, ні вікна протоколів: не декодуємо (економія CPU)
                    time.sleep(0.5)
                    continue
                sniff(prn=self._handle, store=False, timeout=1, filter="ip or arp",
                      stop_filter=self._paused)
                if time.monotonic() - refreshed > 30:
                    self._local = local_ips()
                    refreshed = time.monotonic()
        except Exception as exc:  # noqa: BLE001  (немає прав / драйвер Npcap обмежений адміністраторами)
            logger.warning("Capture: %s", exc)
            self.status_changed.emit(_(
                "Packet capture stopped: administrator rights or Npcap without restriction are required "
                "({error})"
            ).format(error=exc.__class__.__name__))
        finally:
            bus().capture_active = False

    def _paused(self, _pkt: Any) -> bool:
        """Зупинити поточний sniff, щойно захоплення стало непотрібним або збирання завершено."""
        return not _capture_needed() or not self._running

    def _handle(self, pkt: Any) -> None:
        info = describe_packet(pkt, self._local)
        if info is None:
            return
        protocol_stats().add(info["category"], info["size"])     # статистика - кожен пакет, без вибірки
        if not bus().enabled:
            return
        now = int(time.monotonic())
        if now != self._sec:
            self._sec, self._count = now, 0
        if self._count >= self._max_per_s:
            return  # вибірка для анімації: лишаємо перші max_per_s пакетів за секунду
        self._count += 1
        emit_packet(info["src"], info["dst"], info["proto"], info["size"], real=True, from_capture=True)
