"""
collectors/lan_scan.py
======================
Виявлення пристроїв LAN (F-1.4).
Реалізовано на тижні 3.

Алгоритм:
    1. Отримати мережевий префікс локального адаптера (psutil).
    2. Виконати ping-sweep по всьому /24 (або конкретній підмережі) у пулі потоків.
    3. Для тих хостів, що відповіли, отримати MAC із таблиці ARP (arp -a).
    4. За перших 3 октети MAC знайти виробника (вбудована OUI-таблиця / fallback).
    5. Спробувати зворотній DNS-резолв (socket.getfqdn).
    6. Визначити тип вузла за виробником / hostname.
    7. Сформувати список Node і емітувати сигнал devices_found.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.core.models import Node, NodeState, NodeType

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# OUI vendor lookup (вбудована мінімальна таблиця + зовнішній fallback)
# ---------------------------------------------------------------------------

# Перші 3 октети MAC (нижній регістр, без роздільника) → виробник
_OUI_TABLE: Dict[str, str] = {
    # Apple
    "001122": "Apple",
    "a4c361": "Apple",
    "f0b429": "Apple",
    "b8e856": "Apple",
    "dc2b2a": "Apple",
    "3c2ef8": "Apple",
    "78d75f": "Apple",
    "a8be27": "Apple",
    "001b63": "Apple",
    # Samsung
    "001799": "Samsung",
    "0024e9": "Samsung",
    "f4428f": "Samsung",
    "0c8910": "Samsung",
    "3c6200": "Samsung",
    # Huawei
    "000e5e": "Huawei",
    "001e10": "Huawei",
    "286ed4": "Huawei",
    "48a472": "Huawei",
    # Xiaomi
    "f48b32": "Xiaomi",
    "286c07": "Xiaomi",
    "64b473": "Xiaomi",
    "0c1daf": "Xiaomi",
    # TP-Link
    "f4f26d": "TP-Link",
    "ec086b": "TP-Link",
    "50c7bf": "TP-Link",
    "b0487a": "TP-Link",
    # ASUS
    "049226": "ASUS",
    "107b44": "ASUS",
    "04921f": "ASUS",
    "1062e5": "ASUS",
    # Intel (мережеві карти)
    "001b21": "Intel",
    "8086f2": "Intel",
    "7cdd90": "Intel",
    "a0369f": "Intel",
    # Realtek
    "00e04c": "Realtek",
    # Raspberry Pi
    "b827eb": "Raspberry Pi",
    "dca632": "Raspberry Pi",
    # Google (Chromecast, Nest, etc.)
    "54607e": "Google",
    "f4f5d8": "Google",
    "00176f": "Google",
    # Amazon (Echo, Fire TV)
    "74c246": "Amazon",
    "44650d": "Amazon",
    "fc65de": "Amazon",
    # D-Link
    "1cbdb9": "D-Link",
    "28107b": "D-Link",
    "b0c54b": "D-Link",
    # Netgear
    "00146c": "Netgear",
    "20e52a": "Netgear",
    "a040a0": "Netgear",
    # Broadcom (часто в Android)
    "00904c": "Broadcom",
}


def _lookup_vendor(mac: str) -> str:
    """Визначити виробника за OUI (перші 3 октети MAC)."""
    if not mac:
        return "Невідомий"
    # Нормалізувати: прибрати роздільники, нижній регістр
    clean = mac.lower().replace(":", "").replace("-", "").replace(".", "")
    oui = clean[:6]
    return _OUI_TABLE.get(oui, "Невідомий")


def _guess_node_type(vendor: str, hostname: str) -> NodeType:
    """Припустити тип вузла на основі виробника та hostname."""
    v = vendor.lower()
    h = hostname.lower()

    # Vendor alone is not enough to call every Huawei device a router; the
    # same OUI family is used by phones and other client devices.
    if any(kw in v for kw in ("tp-link", "asus", "d-link", "netgear", "mikrotik")):
        return NodeType.ROUTER
    if any(kw in h for kw in ("router", "gateway", "ap.", "wrt", "openwrt")):
        return NodeType.ROUTER
    if "apple" in v and any(kw in h for kw in ("iphone", "ipad")):
        return NodeType.PHONE
    if any(kw in v for kw in ("samsung", "xiaomi", "huawei")):
        return NodeType.PHONE
    if any(kw in h for kw in ("phone", "android", "iphone", "ipad", "tablet")):
        return NodeType.PHONE
    if any(kw in h for kw in ("tv", "smart", "chromecast", "firetv", "appletv")):
        return NodeType.TV
    if any(kw in v for kw in ("raspberry", "arduino", "esp", "amazon", "google")):
        return NodeType.IOT
    if any(kw in h for kw in ("pc", "desktop", "laptop", "workstation", "win", "ubuntu", "linux")):
        return NodeType.PC
    return NodeType.UNKNOWN


# ---------------------------------------------------------------------------
# Ping helper
# ---------------------------------------------------------------------------

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _ping_host(ip: str, timeout_ms: int = 500) -> bool:
    """Один ping (Windows). Повертає True якщо відповідь отримано."""
    try:
        result = subprocess.run(
            ["ping", "-n", "1", "-w", str(timeout_ms), ip],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW,
            timeout=3,
        )
        return result.returncode == 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# ARP table parser
# ---------------------------------------------------------------------------

def _get_arp_table() -> Dict[str, str]:
    """Зчитати ARP-таблицю ОС. Повертає {ip: mac}."""
    try:
        out = subprocess.check_output(
            ["arp", "-a"],
            text=True,
            encoding="cp866",
            errors="ignore",
            creationflags=_CREATE_NO_WINDOW,
            timeout=10,
        )
    except Exception:
        return {}

    table: Dict[str, str] = {}
    # Рядки вигляду:  192.168.1.1           aa-bb-cc-dd-ee-ff     dynamic
    pattern = re.compile(r"(\d+\.\d+\.\d+\.\d+)\s+([\da-fA-F]{2}[-:][\da-fA-F]{2}[-:][\da-fA-F]{2}[-:][\da-fA-F]{2}[-:][\da-fA-F]{2}[-:][\da-fA-F]{2})")
    for line in out.splitlines():
        m = pattern.search(line)
        if m:
            ip  = m.group(1)
            mac = m.group(2).replace("-", ":").upper()
            table[ip] = mac
    return table


# ---------------------------------------------------------------------------
# Network prefix detection
# ---------------------------------------------------------------------------

def _get_local_network() -> str:
    """
    Повернути мережевий префікс локального адаптера у вигляді CIDR,
    наприклад '192.168.1.0/24'. Ігнорує loopback і 169.254.x.x.
    """
    import psutil
    addrs = psutil.net_if_addrs()
    stats = psutil.net_if_stats()

    # UDP connect asks the OS which source address it would use for the
    # default route; it does not send a packet. This avoids choosing a stale
    # Ethernet, VPN, or virtual adapter just because it appears first.
    routed_ip = ""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("8.8.8.8", 53))
        routed_ip = probe.getsockname()[0]
    except OSError:
        pass
    finally:
        probe.close()

    candidates = []
    for iface, addr_list in addrs.items():
        low = iface.lower()
        if any(kw in low for kw in ("loopback", "radmin", "hyper-v", "vethernet",
                                     "vmware", "docker", "wsl", "bluetooth")):
            continue
        iface_stats = stats.get(iface)
        if iface_stats is not None and not iface_stats.isup:
            continue
        for addr in addr_list:
            if addr.family != socket.AF_INET:
                continue
            ip = addr.address
            mask = addr.netmask
            if not ip or not mask:
                continue
            if ip.startswith("127.") or ip.startswith("169.254."):
                continue
            try:
                network = ipaddress.IPv4Network(f"{ip}/{mask}", strict=False)
                # Скануємо весь /24 навколо активної адреси, а не перші 254
                # адреси великої підмережі (які можуть бути в іншому сегменті).
                if network.prefixlen < 24:
                    network = ipaddress.IPv4Network(f"{ip}/24", strict=False)
                candidates.append((ip, network, iface))
            except Exception:
                continue
    if not candidates:
        return ""
    for ip, network, _iface in candidates:
        if ip == routed_ip:
            return str(network)
    # Fallback for offline environments where the OS cannot resolve a route.
    # Prefer common physical adapter names, keeping interface enumeration as
    # the final fallback for localized/custom driver names.
    candidates.sort(key=lambda item: not any(
        name in item[2].lower() for name in ("wi-fi", "wifi", "wireless", "ethernet")
    ))
    return str(candidates[0][1])


# ---------------------------------------------------------------------------
# LanScanCollector
# ---------------------------------------------------------------------------

class LanScanCollector(BaseCollector):
    """
    ARP-скан + ping-sweep + визначення виробника за MAC/OUI.

    Сигнали:
        devices_found(list[Node]) — список виявлених вузлів
    """

    devices_found: Signal = Signal(object)  # list[Node]

    def __init__(
        self,
        network: str = "",
        interval_s: float = 60.0,
        max_workers: int = 64,
        ping_timeout_ms: int = 500,
        parent=None,
    ) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.network = network          # CIDR або "" (автовизначення)
        self._max_workers = max_workers
        self._ping_timeout_ms = ping_timeout_ms

    # ------------------------------------------------------------------
    # Collect
    # ------------------------------------------------------------------

    def collect(self) -> None:
        """Виконати повний цикл виявлення пристроїв LAN."""
        # 1. Визначити підмережу
        network_str = self.network or _get_local_network()
        if not network_str:
            logger.warning("LanScanCollector: не вдалось визначити мережу")
            return

        try:
            network = ipaddress.IPv4Network(network_str, strict=False)
        except ValueError as exc:
            logger.error("LanScanCollector: невалідна мережа %s: %s", network_str, exc)
            return

        hosts = list(network.hosts())
        # Для великих мереж обмежуємо /24
        if len(hosts) > 254:
            logger.warning("LanScanCollector: мережа %s завелика, обмежуємо скан першими 254 адресами", network)
            hosts = hosts[:254]

        logger.info("LanScanCollector: скануємо %s (%d хостів)", network_str, len(hosts))

        # 2. Ping sweep у пулі потоків
        alive_ips: List[str] = []
        with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
            futures = {
                pool.submit(_ping_host, str(ip), self._ping_timeout_ms): str(ip)
                for ip in hosts
            }
            for future in as_completed(futures):
                ip = futures[future]
                try:
                    if future.result():
                        alive_ips.append(ip)
                except Exception:
                    pass

        logger.info("LanScanCollector: знайдено %d живих хостів", len(alive_ips))

        # 3. Отримати ARP-таблицю (після ping-sweep вона заповнена)
        arp_table = _get_arp_table()

        # 4. Побудувати список Node
        nodes: List[Node] = []
        for ip in alive_ips:
            mac = arp_table.get(ip, "")
            vendor = _lookup_vendor(mac) if mac else "Невідомий"

            # DNS-резолв (з таймаутом)
            hostname = _resolve_hostname(ip)

            node_type = _guess_node_type(vendor, hostname or "")

            node = Node(
                id=ip,
                node_type=node_type,
                ip=ip,
                mac=mac or None,
                vendor=vendor,
                hostname=hostname or None,
                state=NodeState.ONLINE,
                last_seen=time.time(),
            )
            nodes.append(node)

        # Emit even an empty, successful scan so the graph can mark devices
        # that disappeared as offline. Network detection/command failures
        # return earlier and therefore do not masquerade as an empty LAN.
        self.devices_found.emit(nodes)
        logger.info("LanScanCollector: emitted %d nodes", len(nodes))


def _resolve_hostname(ip: str, timeout: float = 0.5) -> Optional[str]:
    """Спроба зворотного DNS-резолву з обмеженням часу."""
    import threading
    result: List[Optional[str]] = [None]

    def _resolve():
        try:
            name = socket.getfqdn(ip)
            if name and name != ip:
                result[0] = name
        except Exception:
            pass

    t = threading.Thread(target=_resolve, daemon=True)
    t.start()
    t.join(timeout=timeout)
    return result[0]
