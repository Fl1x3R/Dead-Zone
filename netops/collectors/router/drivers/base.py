"""
collectors/router/drivers/base.py
=================================
Спільний інтерфейс драйверів роутера.

Драйвер - це «як дістати дані з роутера конкретного типу»: список клієнтів з іменами, порти,
лічильники WAN, сигнал мобільної мережі. Кожен драйвер оголошує свої можливості
(``capabilities``), а реєстр (``registry.py``) обирає драйвер і знижує його до «недоступно»
з поясненням, якщо він ламається, - програма від цього не падає.

Правила:
- вхід у роутер лише з даними, які ввів користувач, без підбору паролів;
- жодних запитів, що щось змінюють на роутері (лише читання);
- неофіційні вебінтерфейси позначаються ``experimental = True`` і вимикаються після першої помилки.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, ClassVar, Dict, FrozenSet, List, Optional, Tuple

import requests

from netops.i18n import N_

# --- можливості ------------------------------------------------------------
WAN_COUNTERS = "wan_counters"     # байти WAN (rx, tx)
CLIENTS = "clients"               # список клієнтів (MAC, IP)
CLIENT_NAMES = "client_names"     # імена клієнтів (DHCP / вручну на роутері)
PORTS = "ports"                   # порт / Wi-Fi-інтерфейс, на якому видно клієнта
MOBILE_SIGNAL = "mobile_signal"   # оператор, RSRP/RSRQ/SINR (LTE-роутери, етап 3)
CLIENT_TRAFFIC = "client_traffic" # лічильники байтів кожного клієнта (версія 0.4.6)

CAPABILITY_LABELS = {
    WAN_COUNTERS: N_("WAN traffic"),
    CLIENTS: N_("clients"),
    CLIENT_NAMES: N_("client names"),
    PORTS: N_("ports"),
    CLIENT_TRAFFIC: N_("client traffic"),
    MOBILE_SIGNAL: N_("mobile signal"),
}


class DriverError(Exception):
    """Помилка драйвера (мережа, неочікувана відповідь)."""


class DriverAuthError(DriverError):
    """Роутер відхилив логін/пароль або вони не задані."""


@dataclass
class ClientInfo:
    """Один клієнт роутера. Порожні поля - «драйвер цього не знає»."""
    mac: str
    ip: str = ""
    hostname: str = ""
    port_name: str = ""       # «ether3», «wlan0», «LAN 2», «5 GHz»
    medium: str = "unknown"   # wifi | wired | unknown
    active: bool = True
    signal_dbm: Optional[int] = None
    # Наростаючі лічильники байтів з погляду КЛІЄНТА (0.4.6): rx - завантажено клієнтом (роутер -> клієнт),
    # tx - вивантажено. None - роутер цього не дає. Лічильник може скидатися (перепідключення клієнта).
    rx_bytes: Optional[int] = None
    tx_bytes: Optional[int] = None
    # Швидкість клієнта зараз, біт/с - для роутерів, які дають її замість лічильників (Tenda)
    rx_bps: Optional[float] = None
    tx_bps: Optional[float] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        """Формат, який розуміє NetworkGraph.apply_router_clients."""
        return {"mac": normalize_mac(self.mac), "ip": self.ip, "hostname": self.hostname,
                "port_name": self.port_name, "medium": self.medium, "active": self.active,
                "signal_dbm": self.signal_dbm, "rx_bytes": self.rx_bytes, "tx_bytes": self.tx_bytes,
                "rx_bps": self.rx_bps, "tx_bps": self.tx_bps}


def to_bytes(value: Any) -> Optional[int]:
    """'123456' / 123456 / 1.2e6 -> 123456; порожньо, від'ємне чи не число -> None."""
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


@dataclass
class MobileSignal:
    """
    Стан мобільної мережі LTE/5G-роутера або модему. None - «пристрій цього не дає».
    rsrp/rssi - дБм, rsrq/sinr - дБ; data_* - байти (сесія і місяць за лічильником самого роутера).
    """
    operator: str = ""
    network_type: str = ""        # «LTE», «5G NSA», «WCDMA»
    rsrp: Optional[float] = None
    rsrq: Optional[float] = None
    sinr: Optional[float] = None
    rssi: Optional[float] = None
    band: str = ""                # «B3», «B20+B7»
    signal_pct: Optional[int] = None
    roaming: bool = False
    connected: Optional[bool] = None
    data_session: Optional[int] = None
    data_month: Optional[int] = None
    source: str = ""              # ім'я драйвера або «wwan»

    def as_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @property
    def empty(self) -> bool:
        return not (self.operator or self.network_type or self.band) and all(
            v is None for v in (self.rsrp, self.rsrq, self.sinr, self.rssi, self.signal_pct))


def parse_number(value: Any) -> Optional[float]:
    """'-95dBm' / '>=-44dBm' / ' 8.5 dB' / -95 -> -95.0 / -44.0 / 8.5 / -95.0; None - не число."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(value))
    return float(m.group(0).replace(",", ".")) if m else None


def signal_quality(sig: Dict[str, Any]) -> str:
    """
    Оцінка LTE-сигналу за RSRP (дБм) і SINR (дБ) - поширені пороги операторів:
    'excellent' | 'good' | 'fair' | 'poor' | '' (немає даних).
    """
    rsrp, sinr = sig.get("rsrp"), sig.get("sinr")
    if rsrp is None and sinr is None:
        pct = sig.get("signal_pct")
        if pct is None:
            return ""
        return "excellent" if pct >= 80 else "good" if pct >= 60 else "fair" if pct >= 35 else "poor"
    scores = []
    if rsrp is not None:
        scores.append(3 if rsrp >= -80 else 2 if rsrp >= -90 else 1 if rsrp >= -100 else 0)
    if sinr is not None:
        scores.append(3 if sinr >= 20 else 2 if sinr >= 13 else 1 if sinr >= 0 else 0)
    return ("poor", "fair", "good", "excellent")[min(scores)]


def normalize_mac(mac: str) -> str:
    """'aa-bb-cc-dd-ee-ff' / 'aabb.ccdd.eeff' / 'aa:bb:...' -> 'AA:BB:CC:DD:EE:FF' ('' якщо не MAC)."""
    hexdigits = "".join(ch for ch in str(mac or "") if ch.isalnum()).upper()
    if len(hexdigits) != 12 or any(ch not in "0123456789ABCDEF" for ch in hexdigits):
        return ""
    return ":".join(hexdigits[i:i + 2] for i in range(0, 12, 2))


def medium_from_name(name: str) -> str:
    """Вгадати тип з'єднання за назвою інтерфейсу роутера."""
    low = (name or "").lower()
    if not low:
        return "unknown"
    if any(h in low for h in ("wlan", "wifi", "wi-fi", "wireless", "ssid", "ghz", "ath", "ra0", "wl0", "wl1",
                              "phy", "radio", "802.11")):
        return "wifi"
    return "wired"


class RouterDriver:
    """Базовий клас драйвера. Підкласи перевизначають detect/login/clients/wan_counters."""

    name: ClassVar[str] = ""                 # стабільний ключ (зберігається в налаштуваннях)
    title: ClassVar[str] = ""                # назва для інтерфейсу (власна назва, не перекладається)
    capabilities: ClassVar[FrozenSet[str]] = frozenset()
    experimental: ClassVar[bool] = False     # неофіційний вебінтерфейс
    requires_login: ClassVar[bool] = True
    default_scheme: ClassVar[str] = "http"
    default_port: ClassVar[Optional[int]] = None

    def __init__(self, host: str, username: str = "", password: str = "", *, timeout: float = 4.0,
                 base_url: Optional[str] = None, community: str = "public") -> None:
        self.host = host
        self.username = username
        self.password = password
        self.timeout = timeout
        self.community = community
        if base_url:
            self.base_url = base_url.rstrip("/")
        else:
            port = f":{self.default_port}" if self.default_port else ""
            self.base_url = f"{self.default_scheme}://{host}{port}"
        self.session = requests.Session()
        self.session.verify = False      # локальні роутери мають самопідписані сертифікати
        self.session.headers["User-Agent"] = "DeadZone"
        self.info: Dict[str, Any] = {}   # модель / прошивка, якщо драйвер їх дізнався
        self._logged_in = False

    # --- інтерфейс ----------------------------------------------------------
    def detect(self) -> bool:
        """Чи схожий пристрій на цей тип роутера. Без логіну, якщо можливо; не змінює нічого."""
        raise NotImplementedError

    def login(self) -> None:
        """Увійти (якщо потрібно). DriverAuthError - логін/пароль не підходять або не задані."""
        self._logged_in = True

    def clients(self) -> List[ClientInfo]:
        raise DriverError("clients are not supported")

    def wan_counters(self) -> Optional[Tuple[int, int]]:
        """(rx_bytes, tx_bytes) або None."""
        return None

    def mobile_signal(self) -> Optional[MobileSignal]:
        """Сигнал мобільної мережі (лише драйвери з MOBILE_SIGNAL); None - немає даних."""
        return None

    def close(self) -> None:
        self.session.close()

    # --- допоміжне ----------------------------------------------------------
    def ensure_login(self) -> None:
        if not self._logged_in:
            if self.requires_login and not self.password:
                raise DriverAuthError("no credentials")
            self.login()
            self._logged_in = True

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    def _get(self, path: str, **kw) -> requests.Response:
        try:
            return self.session.get(self._url(path), timeout=self.timeout, **kw)
        except requests.RequestException as exc:
            raise DriverError(f"{exc.__class__.__name__}") from exc

    def _post(self, path: str, **kw) -> requests.Response:
        try:
            return self.session.post(self._url(path), timeout=self.timeout, **kw)
        except requests.RequestException as exc:
            raise DriverError(f"{exc.__class__.__name__}") from exc

    def _json(self, resp: requests.Response) -> Any:
        if resp.status_code in (401, 403):
            self._logged_in = False
            raise DriverAuthError(f"HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise DriverError(f"HTTP {resp.status_code}")
        try:
            return resp.json()
        except ValueError as exc:
            raise DriverError("not JSON") from exc
