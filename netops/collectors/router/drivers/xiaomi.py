"""
Xiaomi Mi Router / Redmi (заводська прошивка MiWiFi: Mi Router 4A, 4C, 3G, AX1800, AX3000T, Redmi AX6 тощо).
ЕКСПЕРИМЕНТАЛЬНО: API неофіційне; протокол - за відкритими клієнтами python-xiaomi-miwifi і hass-miwifi,
на живому роутері не перевірено.

Вхід:
    GET  /cgi-bin/luci/web                - сторінка входу; з неї беруться key: '<ключ>' і deviceId: '<id>'
    POST /cgi-bin/luci/api/xqsystem/login - username=admin, logtype=2, nonce, password
        nonce    = «0_<deviceId>_<unix-секунди>_<випадкове>»
        password = sha1(nonce + sha1(пароль + key))  (hex; нові прошивки - sha256 тією ж схемою)
        відповідь {"code": 0, "token": "<stok>"}
    Якщо ключа на сторінці немає - загальновідомий ключ MiWiFi. Спершу SHA-1, якщо роутер відмовив - SHA-256
    (ті самі логін і пароль, другий і останній варіант; підбору паролів немає).
Дані (GET /cgi-bin/luci/;stok=<stok>/api/...):
    misystem/devicelist     - list[]: mac, name / oname, ip[0].ip, type (0 дріт, 1 - 2,4 ГГц, 2 - 5 ГГц,
                              3 - гостьова, 6 - 5 ГГц «ігрова»), isap (вузол mesh / точка доступу)
    misystem/status         - dev[]: mac, download, upload - лічильники клієнтів (байти; одиниці за клієнтами
                              з відкритим кодом, на живому роутері не перевірено)
    xqnetwork/wan_statistics - statistics.download / upload - лічильники WAN
    xqsystem/init_info      - модель (hardware / model) і версія прошивки (romversion)
Лише читання.
"""

from __future__ import annotations

import hashlib
import random
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENT_TRAFFIC, CLIENTS, PORTS, WAN_COUNTERS, ClientInfo, DriverAuthError, DriverError,
    RouterDriver, normalize_mac, to_bytes,
)

PUBLIC_KEY = "a2ffa5c9be07488bbb04a3a47d3c5f6a"     # загальновідомий ключ сторінки входу MiWiFi
_KEY_RE = re.compile(r"""key\s*:\s*['"]([0-9a-fA-F]{16,64})['"]""")
_DEVICE_RE = re.compile(r"""deviceId\s*[=:]\s*['"]([^'"]+)['"]""")
_NEW_MODE_RE = re.compile(r"""newEncryptMode\s*[=:]\s*['"]?1""")
_MARKERS = ("miwifi", "xiaomi", "xqsystem", "mi router", "redmi")

# type з misystem/devicelist -> (порт, середовище)
_TYPES = {0: ("LAN", "wired"), 1: ("2.4 GHz", "wifi"), 2: ("5 GHz", "wifi"), 3: ("Wi-Fi guest", "wifi"),
          6: ("5 GHz game", "wifi")}


def password_hash(password: str, key: str, nonce: str, algo: str = "sha1") -> str:
    """hash(nonce + hash(пароль + key)) - схема входу MiWiFi (algo: sha1 | sha256)."""
    h = getattr(hashlib, algo)
    return h((nonce + h((password + key).encode()).hexdigest()).encode()).hexdigest()


def _client_mac() -> str:
    node = uuid.getnode()
    return ":".join(f"{(node >> s) & 0xFF:02x}" for s in range(40, -1, -8))


class XiaomiDriver(RouterDriver):
    name = "xiaomi"
    title = "Xiaomi Mi Router / Redmi"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS, CLIENT_TRAFFIC, WAN_COUNTERS})
    experimental = True

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self._token = ""
        self._key = ""
        self._device_id = ""
        self._algos: Tuple[str, ...] = ("sha1", "sha256")

    # --- розпізнавання й вхід -------------------------------------------------------------------
    def _read_login_page(self) -> str:
        resp = self._get("/cgi-bin/luci/web")
        if resp.status_code != 200:
            raise DriverError(f"HTTP {resp.status_code}")
        page = resp.text or ""
        key = _KEY_RE.search(page)
        device = _DEVICE_RE.search(page)
        self._key = key.group(1) if key else PUBLIC_KEY
        self._device_id = device.group(1) if device else _client_mac()
        self._algos = ("sha256", "sha1") if _NEW_MODE_RE.search(page) else ("sha1", "sha256")
        return page

    def detect(self) -> bool:
        try:
            page = self._read_login_page().lower()
        except DriverError:
            return False
        return bool(_KEY_RE.search(page)) and any(m in page for m in _MARKERS)

    def _try_login(self, algo: str) -> Optional[str]:
        nonce = f"0_{self._device_id}_{int(time.time())}_{random.randint(0, 9999)}"
        form = {"username": self.username or "admin", "logtype": "2", "nonce": nonce,
                "password": password_hash(self.password, self._key, nonce, algo)}
        resp = self._post("/cgi-bin/luci/api/xqsystem/login", data=form)
        if resp.status_code in (401, 403):
            return None
        try:
            data = resp.json()
        except ValueError as exc:
            raise DriverError("Xiaomi: login answer is not JSON") from exc
        token = data.get("token") if isinstance(data, dict) else None
        return str(token) if token else None

    def login(self) -> None:
        if not self._key:
            self._read_login_page()
        for algo in self._algos:
            token = self._try_login(algo)
            if token:
                self._token = token
                self._algos = (algo,) + tuple(a for a in self._algos if a != algo)   # наступного разу - цей
                self._logged_in = True
                self._read_info()
                return
        raise DriverAuthError("Xiaomi login rejected")

    def _read_info(self) -> None:
        try:
            info = self._api("xqsystem/init_info", retry=False)
        except DriverError:
            return
        model = str(info.get("model") or info.get("hardware") or "")
        if model:
            self.info = {"model": model, "firmware": str(info.get("romversion") or "")}

    # --- запити з токеном -------------------------------------------------------------------------
    def _api(self, path: str, retry: bool = True) -> Dict[str, Any]:
        resp = self._get(f"/cgi-bin/luci/;stok={self._token}/api/{path}")
        expired = resp.status_code in (401, 403)
        data: Any = None
        if not expired:
            data = self._json(resp)
            expired = isinstance(data, dict) and data.get("code") == 401
        if expired:
            self._logged_in = False
            if not retry:
                raise DriverAuthError("Xiaomi session expired")
            self.ensure_login()                         # сесія завершилась - один повторний вхід
            return self._api(path, retry=False)
        if not isinstance(data, dict) or int(data.get("code", 0) or 0) != 0:
            raise DriverError(f"Xiaomi: {path} rejected")
        return data

    # --- дані -------------------------------------------------------------------------------------
    def _traffic(self) -> Dict[str, Tuple[Optional[int], Optional[int]]]:
        """mac -> (завантажено клієнтом, вивантажено) з misystem/status; {} - роутер не дає."""
        try:
            status = self._api("misystem/status")
        except DriverAuthError:
            raise
        except DriverError:
            return {}
        result = {}
        for row in status.get("dev") or []:
            mac = normalize_mac(str(row.get("mac", "")))
            if mac:
                result[mac] = (to_bytes(row.get("download")), to_bytes(row.get("upload")))
        return result

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        data = self._api("misystem/devicelist")
        traffic = self._traffic()
        result: Dict[str, ClientInfo] = {}
        for row in data.get("list") or []:
            mac = normalize_mac(str(row.get("mac", "")))
            if not mac:
                continue
            ips = row.get("ip") or []
            ip = str(ips[0].get("ip", "")) if ips and isinstance(ips[0], dict) else ""
            try:
                kind = int(row.get("type", -1))
            except (TypeError, ValueError):
                kind = -1
            port, medium = _TYPES.get(kind, ("", "unknown"))
            name = str(row.get("name") or row.get("oname") or "")
            if normalize_mac(name) == mac:
                name = ""
            rx, tx = traffic.get(mac, (None, None))
            info = ClientInfo(mac=mac, ip=ip, hostname=name, port_name=port, medium=medium,
                              rx_bytes=rx, tx_bytes=tx)
            if str(row.get("isap", "0")) not in ("0", ""):
                info.extra["access_point"] = True       # вузол mesh / підключена точка доступу
            result[mac] = info
        return list(result.values())

    def wan_counters(self) -> Optional[Tuple[int, int]]:
        self.ensure_login()
        try:
            stats = self._api("xqnetwork/wan_statistics").get("statistics") or {}
        except DriverAuthError:
            raise
        except DriverError:
            return None
        rx, tx = to_bytes(stats.get("download")), to_bytes(stats.get("upload"))
        return (rx, tx) if rx is not None and tx is not None else None
