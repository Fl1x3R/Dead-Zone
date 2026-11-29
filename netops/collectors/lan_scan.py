"""
netops/collectors/lan_scan.py
======================
Виявлення пристроїв LAN (F-1.4), версія 2 (етапи 1-2).

Алгоритм:
    1. Активний інтерфейс, маска та шлюз: таблиця маршрутів (route print) + psutil.
    2. ARP-sweep через SendARP (iphlpapi, ctypes) у пулі з 128 потоків.
    3. Паралельно зі sweep: mDNS (zeroconf) та SSDP/UPnP, кожен у своєму потоці.
    4. Для живих хостів: зворотний DNS, NetBIOS, швидка перевірка портів
       (спільний бюджет 4 с).
    5. Ключ вузла - MAC (Node.id == MAC). Рандомізований MAC -> "Приватна адреса".
    6. Сигнали: devices_partial (швидко, без імен) -> devices_found (повний).

Вимоги: Windows, без прав адміністратора. Залежності: PySide6, psutil, zeroconf.
"""
from __future__ import annotations

import csv
import ctypes
import html
import ipaddress
import logging
import os
import re
import socket
import struct
import subprocess
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed, wait
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set
from urllib.parse import urljoin, urlparse

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.collectors.dns_ptr import ptr_lookup
from netops.core.packet_bus import BROADCAST, SELF, emit_packet
from netops.core.model_names import friendly_model_name
from netops.core.models import VENDOR_PRIVATE, VENDOR_UNKNOWN, Node, NodeState, NodeType
from netops.i18n import N_

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

# Найбільша підмережа, яку скануємо (/22 = 1022 хости). Більші обрізаються.
MIN_PREFIXLEN = 22


def data_dir() -> Path:
    """Каталог даних застосунку (%APPDATA%/NetOpsDashboard)."""
    base = os.environ.get("APPDATA") or str(Path.home())
    path = Path(base) / "NetOpsDashboard"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("Не вдалося створити %s: %s", path, exc)
    return path


# ---------------------------------------------------------------------------
# MAC-утиліти
# ---------------------------------------------------------------------------

def normalize_mac(mac: str) -> str:
    """Привести MAC до вигляду AA:BB:CC:DD:EE:FF; "" якщо невалідний."""
    clean = re.sub(r"[^0-9a-fA-F]", "", mac or "")
    if len(clean) != 12:
        return ""
    return ":".join(clean[i:i + 2] for i in range(0, 12, 2)).upper()


def is_randomized_mac(mac: str) -> bool:
    """True, якщо MAC локально адмініструється (рандомізований)."""
    try:
        return bool(int(mac.split(":")[0], 16) & 0b10)
    except (ValueError, IndexError):
        return False


def _is_unicast_mac(mac: str) -> bool:
    """Відкинути нульовий, broadcast і multicast MAC."""
    if not mac or mac in ("00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF"):
        return False
    return not (int(mac.split(":")[0], 16) & 1)


# ---------------------------------------------------------------------------
# OUI: повна база IEEE (oui.csv) з локальним кешем + мінімальний fallback
# ---------------------------------------------------------------------------

_FALLBACK_VENDORS: Dict[str, tuple] = {
    "Apple": ("001122", "a4c361", "f0b429", "b8e856", "dc2b2a", "3c2ef8", "78d75f", "a8be27", "001b63"),
    "Samsung": ("001799", "0024e9", "f4428f", "0c8910", "3c6200"),
    "Huawei": ("000e5e", "001e10", "286ed4", "48a472"),
    "Xiaomi": ("f48b32", "286c07", "64b473", "0c1daf"),
    "TP-Link": ("f4f26d", "ec086b", "50c7bf", "b0487a"),
    "ASUS": ("049226", "107b44", "04921f", "1062e5"),
    "Intel": ("001b21", "8086f2", "7cdd90", "a0369f"),
    "Realtek": ("00e04c",),
    "Raspberry Pi": ("b827eb", "dca632"),
    "Google": ("54607e", "f4f5d8", "00176f"),
    "Amazon": ("74c246", "44650d", "fc65de"),
    "D-Link": ("1cbdb9", "28107b", "b0c54b"),
    "Netgear": ("00146c", "20e52a", "a040a0"),
    "Broadcom": ("00904c",),
}
_FALLBACK_OUI: Dict[str, str] = {
    oui: vendor for vendor, ouis in _FALLBACK_VENDORS.items() for oui in ouis
}


_scapy_table: Optional[Dict[str, str]] = None


def _scapy_oui() -> Dict[str, str]:
    """
    Офлайн-база виробників, вшита в scapy (формат Wireshark manuf). Ключ - hex-префікс:
    6 знаків (/24), 7 (/28) або 9 (/36). Порожня, якщо у версії scapy її немає.
    """
    global _scapy_table
    if _scapy_table is None:
        table: Dict[str, str] = {}
        try:
            from scapy.libs.manuf import DATA
        except ImportError:
            DATA = ""
        for line in DATA.splitlines():
            cols = [c.strip() for c in line.split("\t")]
            if len(cols) < 3 or not cols[2]:
                continue
            prefix, _sep, bits = cols[0].partition("/")
            size = int(bits) // 4 if bits.isdigit() else 6
            table[prefix.replace(":", "").lower()[:size]] = cols[2]
        _scapy_table = table
    return _scapy_table


class OuiDatabase:
    """
    База виробників за OUI.

    Читає %APPDATA%/NetOpsDashboard/oui.csv (формат IEEE MA-L). Якщо файла
    немає або він старший за max_age_days - у фоні завантажує свіжий. Файл
    можна покласти вручну (offline). Чого немає в ній (або поки її немає, тоді
    працює fallback-таблиця) - шукається в офлайн-базі scapy.
    """

    URL = "https://standards-oui.ieee.org/oui/oui.csv"

    def __init__(self, path: Optional[Path] = None, max_age_days: int = 90) -> None:
        self._path = Path(path) if path else data_dir() / "oui.csv"
        self._max_age = max_age_days * 86400
        self._table: Dict[str, str] = dict(_FALLBACK_OUI)
        self._loaded = False
        self._lock = threading.Lock()

    def ensure_loaded(self) -> None:
        """Одноразово завантажити кеш і за потреби запустити фонове оновлення."""
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
        self._load_file()
        try:
            stale = (not self._path.exists()
                     or time.time() - self._path.stat().st_mtime > self._max_age)
        except OSError:
            stale = True
        if stale:
            threading.Thread(target=self._download, name="oui-download", daemon=True).start()

    def lookup(self, mac: str) -> str:
        """Назва виробника або "" якщо невідомо."""
        digits = mac.replace(":", "").lower()
        vendor = self._table.get(digits[:6], "")
        if vendor and vendor != "IEEE Registration Authority":   # блок поділено між дрібними виробниками
            return vendor
        extra = _scapy_oui()
        for size in (9, 7, 6):
            if digits[:size] in extra:
                return extra[digits[:size]]
        return vendor

    def _load_file(self) -> None:
        table: Dict[str, str] = {}
        try:
            with self._path.open("r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.reader(fh)
                next(reader, None)  # заголовок
                for row in reader:
                    if len(row) >= 3 and len(row[1]) == 6:
                        table[row[1].lower()] = row[2].strip()
        except FileNotFoundError:
            return
        except (OSError, csv.Error) as exc:
            logger.warning("OUI: не вдалося прочитати %s: %s", self._path, exc)
            return
        if table:
            self._table = table  # атомарна заміна посилання
            logger.info("OUI: завантажено %d записів", len(table))

    def _download(self) -> None:
        try:
            req = urllib.request.Request(self.URL, headers={"User-Agent": "NetOpsDashboard/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read(20_000_000)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, self._path)
            self._load_file()
        except Exception as exc:  # мережа/диск - не критично
            logger.warning("OUI: завантаження не вдалося: %s", exc)


_OUI = OuiDatabase()


# ---------------------------------------------------------------------------
# Активний інтерфейс, підмережа, шлюз
# ---------------------------------------------------------------------------

_VIRTUAL_IFACE_KEYWORDS = (
    "loopback", "radmin", "hyper-v", "vethernet", "vmware", "virtualbox", "docker",
    "wsl", "bluetooth", "vpn", "wireguard", "wintun", "tailscale", "zerotier",
    "tap-windows", "openvpn", "tunnel", "pseudo",
)
_ROUTE_RE = re.compile(
    r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+)\s*$",
    re.M,
)


@dataclass(frozen=True)
class ActiveInterface:
    """Активний мережевий інтерфейс, через який іде трафік у LAN."""
    name: str
    ip: str
    network: ipaddress.IPv4Network
    mac: str
    gateway: Optional[str]


def _is_virtual_iface(name: str) -> bool:
    low = name.lower()
    return any(k in low for k in _VIRTUAL_IFACE_KEYWORDS)


def _default_routes() -> List[tuple]:
    """Маршрути за замовчуванням: [(gateway, iface_ip, metric)]. Не залежить від локалі."""
    try:
        proc = subprocess.run(
            ["route", "print", "-4", "0.0.0.0"],
            capture_output=True, timeout=5, creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("route print не вдалося: %s", exc)
        return []
    text = proc.stdout.decode("latin-1", errors="ignore")
    return [(m.group(1), m.group(2), int(m.group(3))) for m in _ROUTE_RE.finditer(text)]


def _build_interface(name: str, ip: str, mask: str, gateway: Optional[str],
                     addrs: Dict[str, list]) -> Optional[ActiveInterface]:
    import psutil
    try:
        network = ipaddress.IPv4Network(f"{ip}/{mask}", strict=False)
    except ValueError:
        return None
    if network.prefixlen < MIN_PREFIXLEN:
        logger.warning("Підмережа %s завелика, скануємо /%d навколо %s", network, MIN_PREFIXLEN, ip)
        network = ipaddress.IPv4Network(f"{ip}/{MIN_PREFIXLEN}", strict=False)
    mac = ""
    for addr in addrs.get(name, []):
        if addr.family == psutil.AF_LINK:
            mac = normalize_mac(addr.address)
            break
    return ActiveInterface(name=name, ip=ip, network=network, mac=mac, gateway=gateway)


def detect_active_interface() -> Optional[ActiveInterface]:
    """
    Знайти активний фізичний інтерфейс: маршрут 0.0.0.0 з найменшою метрикою,
    віддаючи перевагу не-віртуальним адаптерам (VPN, Hyper-V, WSL відкидаються).
    """
    import psutil
    addrs = psutil.net_if_addrs()
    stats = psutil.net_if_stats()

    ip_to_iface: Dict[str, tuple] = {}
    for name, lst in addrs.items():
        for a in lst:
            if a.family == socket.AF_INET and a.address and a.netmask:
                ip_to_iface[a.address] = (name, a.netmask)

    candidates = []
    for gateway, iface_ip, metric in _default_routes():
        info = ip_to_iface.get(iface_ip)
        if not info:
            continue
        name, mask = info
        st = stats.get(name)
        if st is not None and not st.isup:
            continue
        candidates.append((_is_virtual_iface(name), metric, gateway, iface_ip, name, mask))

    if candidates:
        candidates.sort(key=lambda c: (c[0], c[1]))
        _virt, _metric, gateway, iface_ip, name, mask = candidates[0]
        return _build_interface(name, iface_ip, mask, gateway, addrs)

    # Немає маршруту за замовчуванням (ізольована LAN): перший фізичний активний адаптер.
    for ip, (name, mask) in ip_to_iface.items():
        st = stats.get(name)
        if _is_virtual_iface(name) or ip.startswith(("127.", "169.254.")):
            continue
        if st is not None and not st.isup:
            continue
        return _build_interface(name, ip, mask, None, addrs)
    return None


# ---------------------------------------------------------------------------
# SendARP (iphlpapi)
# ---------------------------------------------------------------------------

def _load_send_arp():
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    fn = windll.iphlpapi.SendARP
    fn.argtypes = [wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG)]
    fn.restype = wintypes.DWORD
    return fn


try:
    _SEND_ARP = _load_send_arp()
except (AttributeError, OSError):  # не Windows
    _SEND_ARP = None


def _send_arp(ip: str, src_ip: str = "0.0.0.0") -> Optional[str]:
    """ARP-запит до ip. Повертає MAC (AA:BB:...) або None, якщо хост не відповів."""
    if _SEND_ARP is None:
        return None
    dest = struct.unpack("<L", socket.inet_aton(ip))[0]
    src = struct.unpack("<L", socket.inet_aton(src_ip))[0]
    buf = ctypes.create_string_buffer(8)
    length = wintypes.ULONG(6)
    if _SEND_ARP(dest, src, buf, ctypes.byref(length)) != 0 or length.value != 6:
        return None
    mac = ":".join(f"{b:02X}" for b in buf.raw[:6])
    return mac if _is_unicast_mac(mac) else None


# ---------------------------------------------------------------------------
# Імена: зворотний DNS, NetBIOS
# ---------------------------------------------------------------------------

def _reverse_dns(ip: str) -> Optional[str]:
    try:
        name = socket.gethostbyaddr(ip)[0]
    except OSError:  # herror/gaierror - підкласи OSError
        return None
    short = name.split(".")[0]
    return short if short and short != ip else None


def resolve_hostnames(ips: Iterable[str], workers: int = 32, budget_s: float = 4.0) -> Dict[str, str]:
    """Зворотний DNS для списку IP: пул потоків із загальним таймаутом budget_s."""
    unique = list(dict.fromkeys(ips))
    out: Dict[str, str] = {}
    if not unique:
        return out
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rdns")
    try:
        futs = {pool.submit(_reverse_dns, ip): ip for ip in unique}
        done, _pending = wait(futs, timeout=budget_s)
        for fut in done:
            try:
                name = fut.result()
            except Exception:
                name = None
            if name:
                out[futs[fut]] = name
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return out


_NBSTAT_QUERY = (
    b"\x13\x37\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    + b"\x20" + b"CK" + b"A" * 30 + b"\x00"
    + b"\x00\x21\x00\x01"
)


def _netbios_name(ip: str, timeout: float = 0.5) -> Optional[str]:
    """NetBIOS node-status запит (UDP/137): ім'я комп'ютера або None."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(_NBSTAT_QUERY, (ip, 137))
        data, _addr = sock.recvfrom(1024)
    except OSError:
        return None
    finally:
        sock.close()
    if len(data) < 57:
        return None
    offset = 57
    for _ in range(data[56]):
        entry = data[offset:offset + 18]
        offset += 18
        if len(entry) < 18:
            break
        name = entry[:15].decode("ascii", errors="ignore").strip()
        flags = struct.unpack(">H", entry[16:18])[0]
        if entry[15] == 0x00 and not (flags & 0x8000) and name:  # унікальне ім'я станції
            return name
    return None


def _netbios_names(ips: Iterable[str], workers: int = 32, budget_s: float = 4.0) -> Dict[str, str]:
    unique = list(dict.fromkeys(ips))
    out: Dict[str, str] = {}
    if not unique:
        return out
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="nbns")
    try:
        futs = {pool.submit(_netbios_name, ip): ip for ip in unique}
        done, _pending = wait(futs, timeout=budget_s)
        for fut in done:
            try:
                name = fut.result()
            except Exception:
                name = None
            if name:
                out[futs[fut]] = name
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return out


# ---------------------------------------------------------------------------
# Порти
# ---------------------------------------------------------------------------

_PROBE_PORTS = (80, 443, 22, 445, 8008, 62078)


def _probe_port(ip: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def _scan_ports(ips: Iterable[str], timeout: float = 0.3, workers: int = 32,
                budget_s: float = 4.0) -> Dict[str, Set[int]]:
    """Швидка перевірка портів _PROBE_PORTS у спільному пулі з бюджетом budget_s."""
    unique = list(dict.fromkeys(ips))
    out: Dict[str, Set[int]] = {}
    if not unique:
        return out
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ports")
    try:
        futs = {pool.submit(_probe_port, ip, port, timeout): (ip, port)
                for ip in unique for port in _PROBE_PORTS}
        done, _pending = wait(futs, timeout=budget_s)
        for fut in done:
            try:
                ok = fut.result()
            except Exception:
                ok = False
            if ok:
                ip, port = futs[fut]
                out.setdefault(ip, set()).add(port)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return out


# ---------------------------------------------------------------------------
# mDNS (zeroconf)
# ---------------------------------------------------------------------------

_MDNS_SERVICES = [
    "_googlecast._tcp.local.", "_airplay._tcp.local.", "_hap._tcp.local.",
    "_ipp._tcp.local.", "_printer._tcp.local.", "_companion-link._tcp.local.",
    "_workstation._tcp.local.", "_smb._tcp.local.", "_http._tcp.local.",
    "_device-info._tcp.local.", "_spotify-connect._tcp.local.",
]


# Які TXT-поля mDNS-сервісу містять модель пристрою; порядок - пріоритет сервісів
_MDNS_MODEL_KEYS = (
    ("_device-info._tcp.local.", b"model"),
    ("_googlecast._tcp.local.", b"md"),
    ("_ipp._tcp.local.", b"ty"),
    ("_printer._tcp.local.", b"ty"),
    ("_airplay._tcp.local.", b"model"),
    ("_hap._tcp.local.", b"md"),
    ("_companion-link._tcp.local.", b"rpMd"),
)


def _clean_device_text(value: Any) -> str:
    """Рядок від пристрою мережі (недовірені дані): без керівних символів і не довший за 60."""
    if isinstance(value, bytes):
        value = value.decode("utf-8", "ignore")
    text = "".join(ch if ch.isprintable() else " " for ch in str(value or ""))
    return " ".join(text.split())[:60]


def _mdns_model(service: str, props: Dict) -> tuple:
    """(пріоритет, модель) з TXT-записів сервісу; ("" - модель не повідомлена)."""
    for rank, (type_, key) in enumerate(_MDNS_MODEL_KEYS):
        if type_ == service:
            return rank, _clean_device_text(props.get(key))
    return len(_MDNS_MODEL_KEYS), ""


def _mdns_scan(local_ip: str, listen_s: float = 2.5, resolve_s: float = 2.0) -> Dict[str, Dict[str, Any]]:
    """mDNS-пошук сервісів. Повертає {ip: {"name", "services", "model", "maker"}}."""
    try:
        from zeroconf import ServiceBrowser, Zeroconf
    except ImportError:
        logger.warning("zeroconf не встановлено - mDNS пропущено")
        return {}

    found: List[tuple] = []

    class _Listener:
        def add_service(self, zc, type_, name):  # noqa: D401
            found.append((type_, name))

        def update_service(self, zc, type_, name):
            pass

        def remove_service(self, zc, type_, name):
            pass

    result: Dict[str, Dict[str, Any]] = {}
    zc = Zeroconf(interfaces=[local_ip])
    pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="mdns")
    try:
        browser = ServiceBrowser(zc, _MDNS_SERVICES, _Listener())
        time.sleep(listen_s)
        futs = {pool.submit(zc.get_service_info, t, n, 400): (t, n) for t, n in list(found)[:80]}
        done, _pending = wait(futs, timeout=resolve_s)
        for fut in done:
            try:
                info = fut.result()
            except Exception:
                continue
            if info is None:
                continue
            type_, name = futs[fut]
            props = info.properties or {}
            friendly = props.get(b"fn")
            label = friendly.decode("utf-8", "ignore") if friendly else name.split("._")[0]
            label = re.sub(r"\s*\[[0-9a-fA-F:]+\]$", "", label).strip()
            rank, model = _mdns_model(type_, props)
            maker = _clean_device_text(props.get(b"usb_MFG"))
            for addr in info.parsed_addresses():
                if "." not in addr or ":" in addr:
                    continue  # лише IPv4
                entry = result.setdefault(addr, {"name": "", "services": set()})
                entry["services"].add(type_)
                if label and not entry["name"]:
                    entry["name"] = label
                if model and rank < entry.get("model_rank", len(_MDNS_MODEL_KEYS)):
                    entry["model"], entry["model_rank"] = model, rank
                if maker:
                    entry["maker"] = maker
        browser.cancel()
    except Exception as exc:
        logger.warning("mDNS помилка: %s", exc)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        try:
            zc.close()
        except Exception:
            pass
    return result


# ---------------------------------------------------------------------------
# SSDP / UPnP
# ---------------------------------------------------------------------------

_SSDP_REQUEST = (
    "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
    'MAN: "ssdp:discover"\r\nMX: 1\r\nST: ssdp:all\r\n\r\n'
).encode("ascii")


def _fetch_ssdp_description(ip: str, location: str) -> Dict[str, str]:
    """Прочитати назву, тип, виробника й модель з UPnP-опису (лише з хоста, що відповів)."""
    parsed = urlparse(location)
    if parsed.scheme != "http" or parsed.hostname != ip:
        return {}
    try:
        with urllib.request.urlopen(location, timeout=1.0) as resp:
            body = resp.read(65536).decode("utf-8", errors="ignore")
    except Exception:
        return {}
    out: Dict[str, str] = {}
    for key, tag in (("friendly", "friendlyName"), ("type", "deviceType"),
                     ("manufacturer", "manufacturer"), ("model", "modelName")):
        m = re.search(rf"<{tag}>(.*?)</{tag}>", body, re.S | re.I)
        if m:
            out[key] = _clean_device_text(html.unescape(m.group(1)))
    return out


def _ssdp_scan(local_ip: str, timeout: float = 2.0) -> Dict[str, Dict[str, str]]:
    """SSDP M-SEARCH. Повертає {ip: {"server","location","friendly","type","manufacturer","model"}}."""
    found: Dict[str, Dict[str, str]] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
        sock.bind((local_ip, 0))
        sock.settimeout(0.3)
        for _ in range(2):
            sock.sendto(_SSDP_REQUEST, ("239.255.255.250", 1900))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, (ip, _port) = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            headers: Dict[str, str] = {}
            for line in data.decode("utf-8", errors="ignore").split("\r\n")[1:]:
                key, sep, value = line.partition(":")
                if sep:
                    headers[key.strip().lower()] = value.strip()
            entry = found.setdefault(ip, {})
            entry.setdefault("server", headers.get("server", ""))
            entry.setdefault("location", headers.get("location", ""))
    except OSError as exc:
        logger.warning("SSDP помилка: %s", exc)
    finally:
        sock.close()

    pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="ssdp")
    try:
        futs = {pool.submit(_fetch_ssdp_description, ip, e["location"]): ip
                for ip, e in found.items() if e.get("location")}
        done, _pending = wait(futs, timeout=1.5)
        for fut in done:
            try:
                found[futs[fut]].update(fut.result())
            except Exception:
                pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return found


# ---------------------------------------------------------------------------
# Класифікація
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Додаткові перевірки: ping з TTL, імена через DNS роутера, HTTP/SSH
# ---------------------------------------------------------------------------

_TTL_RE = re.compile(rb"TTL=(\d+)", re.IGNORECASE)


def _ping_ttl(ip: str, timeout_ms: int = 500) -> Optional[int]:
    """Один ICMP-ping; повертає TTL відповіді або None, якщо немає відповіді."""
    try:
        proc = subprocess.run(
            ["ping", "-n", "1", "-w", str(timeout_ms), ip],
            capture_output=True, timeout=3, creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    m = _TTL_RE.search(proc.stdout or b"")
    return int(m.group(1)) if m else None


def _ping_sweep(ips: Iterable[str], workers: int = 32, budget_s: float = 4.0) -> Dict[str, int]:
    """Ping списку IP у пулі потоків з бюджетом. Повертає {ip: ttl} лише для живих хостів."""
    unique = list(dict.fromkeys(ips))
    out: Dict[str, int] = {}
    if not unique:
        return out
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ping")
    try:
        futs = {pool.submit(_ping_ttl, ip): ip for ip in unique}
        done, _pending = wait(futs, timeout=budget_s)
        for fut in done:
            try:
                ttl = fut.result()
            except Exception:
                ttl = None
            if ttl is not None:
                out[futs[fut]] = ttl
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return out


def _os_from_ttl(ttl: Optional[int]) -> str:
    """Груба оцінка ОС за TTL (початкові значення TTL: 64 Linux/Android/Apple, 128 Windows, 255 мережеве)."""
    if ttl is None:
        return ""
    if ttl > 128:
        return N_("Network equipment (TTL>128)")
    if ttl > 64:
        return N_("Windows (TTL>64)")
    return N_("Linux / Android / Apple (TTL≤64)")


def _names_via_dns(ips: Iterable[str], dns_server: str, workers: int = 32,
                   budget_s: float = 4.0) -> Dict[str, str]:
    """Імена: спершу PTR до DNS роутера (знає DHCP-оренди), для решти - системний зворотний DNS."""
    unique = list(dict.fromkeys(ips))
    out: Dict[str, str] = {}
    if not unique:
        return out
    if dns_server:
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ptr")
        try:
            futs = {pool.submit(ptr_lookup, ip, dns_server, 1.0): ip for ip in unique}
            done, _pending = wait(futs, timeout=budget_s)
            for fut in done:
                try:
                    name = fut.result()
                except Exception:
                    name = None
                if name:
                    out[futs[fut]] = name
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    rest = [ip for ip in unique if ip not in out]
    out.update(resolve_hostnames(rest, workers=workers, budget_s=max(1.0, budget_s / 2)))
    return out


def _http_probe(ip: str, timeout: float = 1.5) -> Optional[Dict[str, str]]:
    """Заголовок сторінки (<title>) і Server з веб-інтерфейсу на 80/443 (принтери, камери, NAS)."""
    import requests
    import urllib3

    urllib3.disable_warnings()  # самопідписані сертифікати побутових пристроїв - норма
    for scheme in ("http", "https"):
        url = f"{scheme}://{ip}/"
        try:
            resp = requests.get(url, timeout=timeout, verify=False,
                                allow_redirects=False, stream=True)
            # Роутери часто редіректять на сторінку входу - ідемо за ним лише на той самий хост
            for _ in range(2):
                loc = resp.headers.get("Location", "")
                if resp.status_code not in (301, 302, 303, 307, 308) or not loc:
                    break
                nxt = urljoin(url, loc)
                if urlparse(nxt).hostname != ip:
                    break
                resp.close()
                url = nxt
                resp = requests.get(url, timeout=timeout, verify=False,
                                    allow_redirects=False, stream=True)
            body = resp.raw.read(16384, decode_content=True) if resp.raw else b""
            server = resp.headers.get("Server", "")[:60]
            resp.close()
        except Exception:
            continue
        text = body.decode("utf-8", errors="ignore")
        m = re.search(r"<title[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
        title = re.sub(r"\s+", " ", m.group(1)).strip()[:80] if m else ""
        if title or server:
            return {"title": title, "server": server}
    return None


def _http_probes(ips: Iterable[str], workers: int = 32, budget_s: float = 4.0) -> Dict[str, Dict[str, str]]:
    unique = list(dict.fromkeys(ips))
    out: Dict[str, Dict[str, str]] = {}
    if not unique:
        return out
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="http")
    try:
        futs = {pool.submit(_http_probe, ip): ip for ip in unique}
        done, _pending = wait(futs, timeout=budget_s)
        for fut in done:
            try:
                data = fut.result()
            except Exception:
                data = None
            if data:
                out[futs[fut]] = data
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return out


def _ssh_banner(ip: str, timeout: float = 1.0) -> Optional[str]:
    """Перший рядок SSH-банера (напр. 'SSH-2.0-OpenSSH_8.9') або None."""
    try:
        with socket.create_connection((ip, 22), timeout=timeout) as sock:
            sock.settimeout(timeout)
            data = sock.recv(128)
    except OSError:
        return None
    line = data.decode("ascii", errors="ignore").split("\n")[0].strip()
    return line[:80] if line.startswith("SSH-") else None


def _ssh_banners(ips: Iterable[str], workers: int = 32, budget_s: float = 3.0) -> Dict[str, str]:
    unique = list(dict.fromkeys(ips))
    out: Dict[str, str] = {}
    if not unique:
        return out
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ssh")
    try:
        futs = {pool.submit(_ssh_banner, ip): ip for ip in unique}
        done, _pending = wait(futs, timeout=budget_s)
        for fut in done:
            try:
                banner = fut.result()
            except Exception:
                banner = None
            if banner:
                out[futs[fut]] = banner
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return out


def _extra_network_hosts(networks: Sequence[str], exclude: str, skip: Set[str],
                         cap: int = 1022) -> List[str]:
    """Хости додаткових підмереж (CIDR), без власного IP і вже відомих адрес."""
    from itertools import islice

    out: List[str] = []
    for cidr in networks:
        try:
            net = ipaddress.IPv4Network(str(cidr).strip(), strict=False)
        except ValueError:
            logger.warning("LanScanCollector: невалідна додаткова підмережа %r", cidr)
            continue
        for host in islice(net.hosts(), cap):
            ip = str(host)
            if ip != exclude and ip not in skip:
                out.append(ip)
    return out


def _attach_probe_data(node: Node, ttl: Optional[int], http: Optional[Dict[str, str]],
                       ssh: Optional[str]) -> None:
    """Додати до вузла результати перевірок (TTL/ОС, заголовок сайту, SSH-банер)."""
    ex = node.extra
    if ttl is not None:
        ex["ttl"] = ttl
        ex["os_guess"] = _os_from_ttl(ttl)
    if http:
        ex["http_title"] = http.get("title", "")
        ex["http_server"] = http.get("server", "")
    if ssh:
        ex["ssh_banner"] = ssh


_ROUTER_VENDORS = ("tp-link", "asus", "d-link", "netgear", "mikrotik", "ubiquiti",
                   "zyxel", "tenda", "keenetic", "huawei", "zte")
_PHONE_VENDORS = ("samsung", "xiaomi", "huawei", "oneplus", "oppo", "vivo",
                  "realme", "honor", "motorola")
_IOT_VENDORS = ("raspberry", "espressif", "tuya", "amazon", "sonos", "shelly",
                "nest", "arduino", "google")
_PC_VENDORS = ("intel", "realtek", "micro-star", "gigabyte", "asrock", "dell",
               "hewlett", "lenovo", "liteon", "azurewave", "hon hai", "foxconn", "asustek")
_TV_SERVICES = {"_googlecast._tcp.local.", "_airplay._tcp.local."}
_IOT_SERVICES = {"_hap._tcp.local.", "_ipp._tcp.local.", "_printer._tcp.local."}


def classify_node(*, vendor: str, hostname: str, ports: Set[int], services: Set[str],
                  ssdp_type: str, is_gateway: bool) -> NodeType:
    """
    Тип вузла за сукупністю ознак: шлюз, UPnP/mDNS, порти, токени hostname, виробник.
    Токени hostname порівнюються цілими словами/префіксами, а не підрядками.
    """
    if is_gateway:
        return NodeType.ROUTER
    v = vendor.lower()
    ssdp = ssdp_type.lower()
    tokens = {t for t in re.split(r"[^a-z0-9]+", hostname.lower()) if t}

    def prefix(*names: str) -> bool:
        return any(t.startswith(n) for t in tokens for n in names)

    if "internetgatewaydevice" in ssdp or "wanconnectiondevice" in ssdp:
        return NodeType.ROUTER
    if 62078 in ports or prefix("iphone", "ipad", "android", "galaxy", "redmi", "pixel"):
        return NodeType.PHONE
    if (8008 in ports or "mediarenderer" in ssdp or services & _TV_SERVICES
            or prefix("chromecast", "firetv", "appletv", "bravia", "roku", "webos") or "tv" in tokens):
        return NodeType.TV
    if services & _IOT_SERVICES:
        return NodeType.IOT
    if prefix("desktop", "laptop", "workstation", "macbook", "imac") or "pc" in tokens or 445 in ports:
        return NodeType.PC
    if any(k in v for k in _IOT_VENDORS):
        return NodeType.IOT
    if any(k in v for k in _ROUTER_VENDORS) and ports & {80, 443}:
        return NodeType.ROUTER
    if any(k in v for k in _PHONE_VENDORS):
        return NodeType.PHONE
    if any(k in v for k in _PC_VENDORS):
        return NodeType.PC
    return NodeType.UNKNOWN


def _build_node(rec: Dict[str, Any], gateway_ip: Optional[str], names: Dict[str, str],
                netbios: Dict[str, str], ports: Dict[str, Set[int]],
                mdns: Dict[str, Dict[str, Any]], ssdp: Dict[str, Dict[str, str]],
                iface_name: str, now: float) -> Node:
    """Зібрати Node з сирих даних про один хост (ключ вузла - MAC)."""
    ip: str = rec["ip"]
    mac: str = rec["mac"]
    is_self = bool(rec.get("is_self"))
    randomized = bool(mac) and is_randomized_mac(mac)
    if randomized:
        vendor = VENDOR_PRIVATE
    else:
        vendor = _OUI.lookup(mac) if mac else ""
        vendor = vendor or VENDOR_UNKNOWN

    m = mdns.get(ip, {})
    s = ssdp.get(ip, {})
    hostname = (
        m.get("name") or s.get("friendly") or names.get(ip) or netbios.get(ip)
        or (socket.gethostname() if is_self else "")
    )
    # Модель пристрій повідомляє сам (за MAC її не визначити). UPnP власного ПК описує
    # програму (напр. медіасервер), а не комп'ютер, тому для нього не береться.
    model, model_source = m.get("model", ""), "mDNS"
    if not model and not is_self:
        model, model_source = s.get("model", ""), "UPnP"
    if model:
        model = friendly_model_name(model)   # код моделі (напр. Apple) -> торгова назва, якщо відома
    maker = m.get("maker") or ("" if is_self else s.get("manufacturer", ""))
    if maker and vendor in (VENDOR_UNKNOWN, VENDOR_PRIVATE):
        vendor = maker
    services: Set[str] = set(m.get("services", ()))
    open_ports = ports.get(ip, set())
    is_gateway = bool(gateway_ip) and ip == gateway_ip

    node_type = NodeType.PC if is_self else classify_node(
        vendor=vendor, hostname=hostname or "", ports=open_ports, services=services,
        ssdp_type=s.get("type", ""), is_gateway=is_gateway,
    )
    node = Node(
        id=mac or f"ip:{ip}",
        node_type=node_type,
        ip=ip,
        mac=mac or None,
        vendor=vendor,
        hostname=hostname or None,
        state=NodeState.ONLINE,
        last_seen=now,
        extra={
            "is_gateway": is_gateway,
            "is_self": is_self,
            "randomized_mac": randomized,
            "open_ports": sorted(open_ports),
            "services": sorted(services),
            "ssdp_type": s.get("type", ""),
            "alt_ips": rec.get("alt_ips", []),
            "iface": iface_name if is_self else None,
        },
    )
    if model:
        node.extra.update(model=model, model_source=model_source)
    return node


# ---------------------------------------------------------------------------
# LanScanCollector
# ---------------------------------------------------------------------------

class LanScanCollector(BaseCollector):
    """
    ARP-sweep (SendARP) + mDNS/SSDP/NetBIOS/порти + визначення виробника за OUI.

    Сигнали:
        devices_partial(list[Node]) - швидкий результат (MAC, виробник), без імен/типів
        devices_found(list[Node])   - повний результат скану (один раз за цикл)
    Вузли мають id == MAC; шлюз і власний ПК позначені в extra (is_gateway, is_self).
    """

    devices_partial: Signal = Signal(object)  # list[Node]
    devices_found: Signal = Signal(object)    # list[Node]

    def __init__(
        self,
        network: str = "",
        interval_s: float = 60.0,
        max_workers: int = 128,
        name_workers: int = 32,
        enrich_budget_s: float = 6.0,
        extra_networks: Sequence[str] = (),
        dns_server: str = "",
        arp_retries: int = 3,
        parent=None,
    ) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.network = network          # CIDR або "" (автовизначення)
        self._max_workers = max_workers
        self._name_workers = name_workers
        self._enrich_budget_s = enrich_budget_s
        self._extra_networks = list(extra_networks)  # додаткові CIDR (ping, без MAC)
        self._dns_server = dns_server                # DNS роутера для PTR-імен
        self._arp_retries = max(0, int(arp_retries))
        self._scan_no = 0
        self._last_seen_scan: Dict[str, int] = {}  # ip -> номер скану, коли відповів

    # ------------------------------------------------------------------

    def _arp_sweep(self, ips: List[str], src_ip: str) -> Dict[str, str]:
        """SendARP по списку IP у пулі потоків. Повертає {ip: mac}."""
        found: Dict[str, str] = {}
        if not ips:
            return found
        with ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="arp") as pool:
            futs = {pool.submit(_send_arp, ip, src_ip): ip for ip in ips}
            for fut in as_completed(futs):
                try:
                    mac = fut.result()
                except Exception:
                    mac = None
                if mac:
                    found[futs[fut]] = mac
        return found

    @staticmethod
    def _group_by_mac(arp: Dict[str, str], gateway: Optional[str]) -> Dict[str, Dict[str, Any]]:
        """
        Один MAC -> один запис. Якщо MAC відповів з кількох IP (proxy-ARP, кілька
        адрес), основним стає шлюз або найменший IP, решта - у alt_ips.
        """
        by_mac: Dict[str, List[str]] = {}
        for ip, mac in arp.items():
            by_mac.setdefault(mac, []).append(ip)
        records: Dict[str, Dict[str, Any]] = {}
        for mac, ips in by_mac.items():
            ips.sort(key=lambda s: ipaddress.IPv4Address(s))
            main = gateway if gateway in ips else ips[0]
            records[mac] = {"ip": main, "mac": mac, "alt_ips": [i for i in ips if i != main]}
        return records

    def collect(self) -> None:
        """Виконати повний цикл виявлення пристроїв LAN."""
        started = time.monotonic()
        _OUI.ensure_loaded()

        iface = detect_active_interface()
        if iface is None:
            logger.warning("LanScanCollector: не вдалося визначити активний інтерфейс")
            return
        network = iface.network
        if self.network:
            try:
                network = ipaddress.IPv4Network(self.network, strict=False)
            except ValueError as exc:
                logger.error("LanScanCollector: невалідна мережа %s: %s", self.network, exc)
                return
        if _SEND_ARP is None:
            logger.error("LanScanCollector: SendARP недоступний (потрібен Windows)")
            return

        hosts = [str(h) for h in network.hosts() if str(h) != iface.ip]
        host_set = set(hosts)
        extra_hosts = _extra_network_hosts(self._extra_networks, iface.ip, host_set)
        self._scan_no += 1
        logger.info("LanScanCollector: %s через %s (%d хостів, шлюз %s)",
                    network, iface.name, len(hosts), iface.gateway)

        # mDNS і SSDP стартують разом зі sweep: не збільшують загальний час.
        side: Dict[str, Dict] = {"mdns": {}, "ssdp": {}}

        def _run(key: str, fn) -> None:
            try:
                side[key] = fn(iface.ip)
            except Exception:
                logger.exception("LanScanCollector: збій %s", key)

        side_threads = [
            threading.Thread(target=_run, args=("mdns", _mdns_scan), name="mdns-scan", daemon=True),
            threading.Thread(target=_run, args=("ssdp", _ssdp_scan), name="ssdp-scan", daemon=True),
        ]
        for t in side_threads:
            t.start()

        # 1. ARP-sweep + повторні спроби для недавно бачених, але мовчазних хостів
        arp = self._arp_sweep(hosts, iface.ip)
        for _attempt in range(self._arp_retries):
            retry = [ip for ip, last in self._last_seen_scan.items()
                     if ip in host_set and ip not in arp and self._scan_no - last <= 3]
            if not retry:
                break
            arp.update(self._arp_sweep(retry, iface.ip))
        for ip in arp:
            self._last_seen_scan[ip] = self._scan_no
            emit_packet(SELF, ip, "arp", 42)    # ARP-запит і відповідь (справжні пакети проби)
            emit_packet(ip, SELF, "arp", 42)
        emit_packet(SELF, BROADCAST, "udp", 90)  # mDNS / SSDP: широкомовні запити

        records = self._group_by_mac(arp, iface.gateway)
        # Власний ПК додаємо вручну: на себе ARP не відповідає.
        own_key = iface.mac or f"ip:{iface.ip}"
        records[own_key] = {"ip": iface.ip, "mac": iface.mac, "is_self": True, "alt_ips": []}

        now = time.time()
        gw = iface.gateway
        empty: Dict[str, Any] = {}
        quick = [_build_node(r, gw, empty, empty, empty, empty, empty, iface.name, now)
                 for r in records.values()]
        self.devices_partial.emit(quick)
        logger.info("LanScanCollector: ARP завершено за %.1f с, %d пристроїв",
                    time.monotonic() - started, len(quick))

        budget = self._enrich_budget_s

        # 2a. Додаткові підмережі: ping (ARP там недоступний), лише живі хости
        if extra_hosts:
            for ip in _ping_sweep(extra_hosts, self._name_workers, budget):
                records[f"ip:{ip}"] = {"ip": ip, "mac": "", "alt_ips": []}

        # 2b. Імена (DNS роутера), NetBIOS, порти, TTL - паралельно, спільний бюджет
        remote_ips = [r["ip"] for r in records.values() if not r.get("is_self")]
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="enrich") as ex:
            f_names = ex.submit(_names_via_dns, remote_ips, self._dns_server, self._name_workers, budget)
            f_nbns = ex.submit(_netbios_names, remote_ips, self._name_workers, budget)
            f_ports = ex.submit(_scan_ports, remote_ips, 0.3, self._name_workers, budget)
            f_ttl = ex.submit(_ping_sweep, remote_ips, self._name_workers, budget)
            names, netbios = f_names.result(), f_nbns.result()
            ports, ttl = f_ports.result(), f_ttl.result()
        for ip in ttl:                          # ICMP-пінг для TTL: запит і відповідь
            emit_packet(SELF, ip, "icmp", 74)
            emit_packet(ip, SELF, "icmp", 74)

        # 2c. Вміст веб-інтерфейсу та SSH-банер для відкритих портів
        web_ips = [ip for ip, p in ports.items() if p & {80, 443, 8008}]
        ssh_ips = [ip for ip, p in ports.items() if 22 in p]
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="probe") as ex:
            f_http = ex.submit(_http_probes, web_ips, self._name_workers, budget)
            f_ssh = ex.submit(_ssh_banners, ssh_ips, self._name_workers, budget)
            http, ssh = f_http.result(), f_ssh.result()

        for t in side_threads:
            t.join(timeout=1.0)

        nodes: List[Node] = []
        for r in records.values():
            node = _build_node(r, gw, names, netbios, ports, side["mdns"], side["ssdp"], iface.name, now)
            ip = node.ip or ""
            _attach_probe_data(node, ttl.get(ip), http.get(ip), ssh.get(ip))
            nodes.append(node)
        # Скан завершився успішно (є хоча б власний ПК): граф рахує пропуски пристроїв.
        # Збої визначення інтерфейсу/SendARP повертаються раніше й не емітують нічого.
        self.devices_found.emit(nodes)
        logger.info("LanScanCollector: скан завершено за %.1f с, %d вузлів",
                    time.monotonic() - started, len(nodes))
