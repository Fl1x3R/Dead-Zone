"""
collectors/connection.py
========================
Яке зараз підключення до інтернету (версія 0.4.4, мобільні мережі):

* тип - Ethernet, Wi-Fi, мобільний модем (WWAN); телефон як точка доступу (Android ``192.168.43.x``,
  iPhone ``172.20.10.x``) - там немає UPnP, SNMP і веб-API роутера, і це не помилка;
* лімітне з'єднання - WinRT ``NetworkInformation.GetInternetConnectionProfile().GetConnectionCost()``
  (пакет ``winrt-Windows.Networking.Connectivity``; без нього - «невідомо»);
* IPv4 / IPv6: IPv6-only мережа і 464XLAT (NAT64 за RFC 7050 - ``ipv4only.arpa`` має AAAA-запис;
  CLAT дає ПК адресу з ``192.0.0.0/29``);
* модем у ПК - сигнал і оператор з ``netsh mbn show interfaces``.

Чисті функції (розбір, класифікація) тестуються без мережі; ``ConnectionMonitor`` періодично збирає
все разом і повідомляє лише про зміни.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
import subprocess
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

# Типи підключення
KIND_ETHERNET = "ethernet"
KIND_WIFI = "wifi"
KIND_WWAN = "wwan"
KIND_UNKNOWN = "unknown"

HOTSPOT_ANDROID = "android"
HOTSPOT_IPHONE = "iphone"

# Підмережі, які телефони роздають у режимі точки доступу (шлюз - сам телефон)
_HOTSPOT_NETS = (
    (ipaddress.ip_network("192.168.43.0/24"), HOTSPOT_ANDROID),
    (ipaddress.ip_network("172.20.10.0/28"), HOTSPOT_IPHONE),
)
_CLAT_NET = ipaddress.ip_network("192.0.0.0/29")    # RFC 7335: адреса CLAT при 464XLAT

# Публічні адреси для перевірки маршруту (пакети не надсилаються: лише connect() UDP-сокета)
PROBE_V4 = "8.8.8.8"
PROBE_V6 = "2001:4860:4860::8888"
# Цілі ping / traceroute для IPv6-only мережі
IPV6_TARGETS = {"dns": "2606:4700:4700::1111", "external": "2001:4860:4860::8888"}

# NetworkCostType з WinRT
_COST_NAMES = {0: "unknown", 1: "unrestricted", 2: "fixed", 3: "variable"}
# IANA ifType адаптера: 6 - Ethernet, 71 - Wi-Fi, 243/244 - мобільний широкосмуговий
_IANA_KIND = {6: KIND_ETHERNET, 71: KIND_WIFI, 243: KIND_WWAN, 244: KIND_WWAN}


@dataclass
class ConnectionInfo:
    kind: str = KIND_UNKNOWN
    hotspot: str = ""                  # "" | android | iphone
    profile_name: str = ""             # ім'я мережі (SSID / профіль) з WinRT
    cost_type: str = ""                # unrestricted | fixed | variable | unknown | "" (WinRT недоступний)
    metered: Optional[bool] = None     # None - невідомо
    roaming: bool = False
    over_data_limit: bool = False
    approaching_data_limit: bool = False
    ipv4: bool = True
    ipv6: bool = False
    nat64: bool = False                # мережа має NAT64 (RFC 7050)
    clat: bool = False                 # 464XLAT на цьому ПК: IPv4 працює через IPv6
    wwan: List[Dict[str, object]] = field(default_factory=list)   # модеми в ПК (netsh mbn)

    @property
    def ipv6_only(self) -> bool:
        return self.ipv6 and not self.ipv4

    @property
    def mobile(self) -> bool:
        """Мобільний інтернет: модем у ПК або телефон як точка доступу."""
        return self.kind == KIND_WWAN or bool(self.hotspot)

    def is_metered(self, mode: str = "auto") -> bool:
        """
        Чи економити трафік. mode: "auto" - як каже Windows, а якщо Windows не знає - мобільний
        інтернет вважається лімітним; "on" - завжди; "off" - ніколи.
        """
        if mode == "on":
            return True
        if mode == "off":
            return False
        if self.metered is not None and not (self.metered is False and self.hotspot):
            return bool(self.metered or self.roaming or self.over_data_limit)
        return self.mobile

    def as_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# Телефон як точка доступу
# ---------------------------------------------------------------------------

def detect_hotspot(gateway_ip: Optional[str], local_ip: Optional[str] = None) -> str:
    """'android' / 'iphone' за підмережею шлюзу (або власної адреси), інакше ''."""
    for value in (gateway_ip, local_ip):
        if not value:
            continue
        try:
            addr = ipaddress.ip_address(value)
        except ValueError:
            continue
        for net, kind in _HOTSPOT_NETS:
            if addr in net:
                return kind
    return ""


# ---------------------------------------------------------------------------
# IPv4 / IPv6 / 464XLAT
# ---------------------------------------------------------------------------

def _route_source(family: int, target: str) -> Optional[str]:
    """Локальна адреса, з якої ОС пішла б до target; None - маршруту немає. Пакети не надсилаються."""
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.connect((target, 53))
            return sock.getsockname()[0]
    except OSError:
        return None


def ip_families(route_source: Callable[[int, str], Optional[str]] = _route_source) -> dict:
    """{"ipv4": bool, "ipv6": bool, "clat": bool, "v4_source": str} за наявністю маршрутів."""
    v4 = route_source(socket.AF_INET, PROBE_V4)
    v6 = route_source(socket.AF_INET6, PROBE_V6)
    ipv6 = False
    if v6:
        try:
            addr = ipaddress.ip_address(v6.split("%")[0])
            ipv6 = addr.is_global or (addr in ipaddress.ip_network("2000::/3"))
        except ValueError:
            ipv6 = False
    clat = False
    if v4:
        try:
            clat = ipaddress.ip_address(v4) in _CLAT_NET
        except ValueError:
            pass
    return {"ipv4": bool(v4) and v4 != "0.0.0.0", "ipv6": ipv6, "clat": clat, "v4_source": v4 or ""}


def detect_nat64(resolve: Optional[Callable[[str], List[str]]] = None) -> bool:
    """NAT64 у мережі (RFC 7050): ipv4only.arpa має лише A-записи, тож AAAA дає лише DNS64."""
    if resolve is None:
        def resolve(name: str) -> List[str]:
            try:
                return [info[4][0] for info in socket.getaddrinfo(name, None, socket.AF_INET6)]
            except OSError:
                return []
    for addr in resolve("ipv4only.arpa"):
        try:
            ip = ipaddress.ip_address(addr.split("%")[0])
        except ValueError:
            continue
        if ip.version == 6 and ip.packed[-4:] in (bytes([192, 0, 0, 170]), bytes([192, 0, 0, 171])):
            return True
    return False


# ---------------------------------------------------------------------------
# WinRT: профіль і вартість з'єднання
# ---------------------------------------------------------------------------

def connection_profile() -> Optional[dict]:
    """
    {"kind", "profile_name", "cost_type", "metered", "roaming", "over_data_limit",
    "approaching_data_limit"} або None, якщо WinRT недоступний чи інтернет-профілю немає.
    """
    try:
        from winrt.windows.networking.connectivity import NetworkInformation
    except Exception:   # noqa: BLE001  (пакета немає або це не Windows 10+)
        return None
    try:
        profile = NetworkInformation.get_internet_connection_profile()
        if profile is None:
            return None
        cost = profile.get_connection_cost()
        cost_type = _COST_NAMES.get(int(cost.network_cost_type), "unknown")
        kind = KIND_UNKNOWN
        if profile.is_wwan_connection_profile:
            kind = KIND_WWAN
        elif profile.is_wlan_connection_profile:
            kind = KIND_WIFI
        else:
            try:
                kind = _IANA_KIND.get(int(profile.network_adapter.iana_interface_type), KIND_UNKNOWN)
            except Exception:   # noqa: BLE001
                pass
        return {
            "kind": kind,
            "profile_name": str(profile.profile_name or ""),
            "cost_type": cost_type,
            "metered": None if cost_type == "unknown" else cost_type in ("fixed", "variable"),
            "roaming": bool(cost.roaming),
            "over_data_limit": bool(cost.over_data_limit),
            "approaching_data_limit": bool(cost.approaching_data_limit),
        }
    except Exception as exc:   # noqa: BLE001
        logger.debug("WinRT connection profile: %s", exc)
        return None


# ---------------------------------------------------------------------------
# netsh mbn show interfaces
# ---------------------------------------------------------------------------

# Підписи полів (англійська, українська, російська Windows) -> ключ
_MBN_KEYS = {
    "name": ("name", "ім'я", "ім’я", "имя"),
    "description": ("description", "опис", "описание"),
    "state": ("state", "стан", "состояние"),
    "device_type": ("device type", "тип пристрою", "тип устройства"),
    "cellular_class": ("cellular class", "клас стільникового зв'язку", "клас мобільного зв'язку",
                       "класс сотовой связи"),
    "manufacturer": ("manufacturer", "виробник", "изготовитель", "производитель"),
    "model": ("model", "модель"),
    "firmware": ("firmware version", "версія мікропрограми", "версия микропрограммы"),
    "provider": ("provider name", "ім'я постачальника", "ім’я постачальника", "назва оператора",
                 "имя поставщика", "имя оператора"),
    "roaming": ("roaming", "роумінг", "роуминг"),
    "signal": ("signal", "сигнал"),
    "rssi": ("rssi / rscp", "rssi/rscp", "rssi"),
}
_MBN_ALIAS = {alias: key for key, aliases in _MBN_KEYS.items() for alias in aliases}
_LINE_RE = re.compile(r"^\s+([^:]+?)\s*:\s*(.*?)\s*$")


def parse_netsh_mbn(text: str) -> List[Dict[str, object]]:
    """
    Розібрати ``netsh mbn show interfaces``. Повертає список модемів:
    {"name", "state", "connected", "provider", "signal_pct", "rssi_dbm", "roaming", "cellular_class",
    "model", "manufacturer", ...}. Немає модемів / служба wwansvc не працює - [].
    """
    result: List[Dict[str, object]] = []
    current: Dict[str, object] = {}
    for line in text.splitlines():
        m = _LINE_RE.match(line)
        if not m:
            continue
        label, value = m.group(1).strip().lower(), m.group(2).strip()
        key = _MBN_ALIAS.get(label)
        if key is None:                        # невідома мова: впізнати значення за виглядом
            if re.fullmatch(r"\d{1,3}\s*%", value):
                key = "signal"
            elif re.search(r"-?\d+\s*dBm", value, re.I):
                key = "rssi"
            else:
                continue
        if key == "name" and current.get("name"):
            result.append(_finish_mbn(current))
            current = {}
        current[key] = value
    if current.get("name") or current.get("signal") or current.get("provider"):
        result.append(_finish_mbn(current))
    return result


def _finish_mbn(raw: Dict[str, object]) -> Dict[str, object]:
    out: Dict[str, object] = {k: v for k, v in raw.items() if k not in ("signal", "rssi", "roaming")}
    state = str(raw.get("state", "")).lower()
    out["connected"] = state.startswith(("connected", "підключ", "подключ")) and "disconn" not in state
    sig = re.search(r"(\d{1,3})\s*%", str(raw.get("signal", "")))
    out["signal_pct"] = min(int(sig.group(1)), 100) if sig else None
    dbm = re.search(r"(-\d+)\s*dBm", str(raw.get("rssi", "")), re.I)
    out["rssi_dbm"] = int(dbm.group(1)) if dbm else None
    roaming = str(raw.get("roaming", "")).lower()
    out["roaming"] = bool(roaming) and not re.search(r"\b(not|no|не|нет)\b|немає|home|домаш", roaming)
    return out


def wwan_interfaces(timeout: float = 5.0) -> List[Dict[str, object]]:
    """Модеми WWAN у ПК (``netsh mbn show interfaces``); [] - немає, служба не працює або збій."""
    try:
        proc = subprocess.run(["netsh", "mbn", "show", "interfaces"], capture_output=True, timeout=timeout,
                              creationflags=_CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("netsh mbn: %s", exc)
        return []
    raw = proc.stdout or b""
    for encoding in ("oem", "cp866", "utf-8"):
        try:
            text = raw.decode(encoding)
            break
        except (LookupError, UnicodeDecodeError):
            continue
    else:
        text = raw.decode("latin-1", errors="ignore")
    return parse_netsh_mbn(text)


# ---------------------------------------------------------------------------
# Збирання разом
# ---------------------------------------------------------------------------

def build_info(gateway_ip: Optional[str], profile: Optional[dict], families: dict, nat64: bool,
               wwan: List[Dict[str, object]]) -> ConnectionInfo:
    info = ConnectionInfo(
        ipv4=bool(families.get("ipv4", True)), ipv6=bool(families.get("ipv6", False)),
        clat=bool(families.get("clat", False)), nat64=nat64,
        hotspot=detect_hotspot(gateway_ip, families.get("v4_source") or None),
        wwan=[w for w in wwan if w.get("connected")] or list(wwan),
    )
    if profile:
        for key in ("kind", "profile_name", "cost_type", "metered", "roaming", "over_data_limit",
                    "approaching_data_limit"):
            setattr(info, key, profile[key])
    elif any(w.get("connected") for w in wwan):
        info.kind = KIND_WWAN
    if info.kind == KIND_WWAN:
        info.hotspot = ""                  # шлюз модему в ПК - не телефон
    return info


class ConnectionMonitor(BaseCollector):
    """
    Раз на ``interval_s`` визначає підключення. ``changed(ConnectionInfo)`` - коли змінився тип,
    лімітність, IPv4/IPv6 чи сигнал модему; перший цикл повідомляє завжди.
    ``gateway`` - функція, що повертає поточний шлюз (головне вікно знає його краще).
    """

    changed: Signal = Signal(object)

    def __init__(self, gateway: Callable[[], Optional[str]], interval_s: float = 30.0,
                 profile_fn: Callable[[], Optional[dict]] = connection_profile,
                 families_fn: Callable[[], dict] = ip_families,
                 nat64_fn: Callable[[], bool] = detect_nat64,
                 wwan_fn: Callable[[], List[Dict[str, object]]] = wwan_interfaces,
                 parent=None) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self._gateway = gateway
        self._profile_fn, self._families_fn = profile_fn, families_fn
        self._nat64_fn, self._wwan_fn = nat64_fn, wwan_fn
        self._last: Optional[dict] = None
        self._cycle = 0
        self._wwan_seen = False
        self.info = ConnectionInfo()

    def start_collecting(self) -> None:
        self._last = None                  # після паузи перший цикл знову повідомляє стан
        super().start_collecting()

    def poll_once(self) -> Optional[ConnectionInfo]:
        """Один цикл без потоку: нова ConnectionInfo, якщо щось змінилось, інакше None."""
        profile = self._profile_fn()
        families = self._families_fn()
        # NAT64 має сенс лише без власного IPv4 (або з CLAT)
        nat64 = self._nat64_fn() if families.get("ipv6") and (not families.get("ipv4") or families.get("clat")) \
            else False
        # netsh - лише коли Windows каже про мобільне з'єднання або WinRT недоступний (рідше)
        wwan: List[Dict[str, object]] = []
        want_wwan = (profile or {}).get("kind") == KIND_WWAN or self._wwan_seen or \
            (profile is None and self._cycle % 10 == 0)
        if want_wwan:
            wwan = self._wwan_fn()
            self._wwan_seen = bool(wwan)
        self._cycle += 1
        info = build_info(self._gateway(), profile, families, nat64, wwan)
        snapshot = info.as_dict()
        if snapshot == self._last:
            return None
        self._last = snapshot
        self.info = info
        return info

    def collect(self) -> None:
        info = self.poll_once()
        if info is not None:
            self.changed.emit(info)
