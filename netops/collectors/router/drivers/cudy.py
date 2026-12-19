"""
Cudy (заводська прошивка на основі OpenWrt LuCI: WR1300, WR3000, X6, P5, LT700 тощо).
ЕКСПЕРИМЕНТАЛЬНО: протокол - за відкритою інтеграцією ha-cudy-router (перевірена автором на P5, P4, LT700);
решта моделей - за тим самим вебінтерфейсом, на живих роутерах не перевірено.

Вхід (форма на сторінці /cgi-bin/luci/ з полями luci_username, luci_password і прихованими _csrf, token, salt):
    а) нові прошивки: POST <сторінка>/admin/login (username) -> JSON {salt, key (PEM RSA у base64), kdfiter, nonce}
       passhash = PBKDF2-SHA256(пароль, salt, kdfiter) або sha256(пароль + salt), якщо kdfiter = 0;
       далі sha256(passhash + nonce); luci_password = base64(RSA-OAEP-SHA256(passhash))
    б) прошивки з salt і token у формі: h1 = sha256(пароль + salt); luci_password = sha256(h1 + token)
    в) старі прошивки: luci_password - сам пароль
    Сесія - cookie sysauth (sysauth_http / sysauth_https).
Клієнти: GET /cgi-bin/luci/admin/network/devices/devlist?detail=1 - HTML-таблиця: у рядку ім'я й тип
підключення (перша комірка з текстом), IP і MAC. Розпізнавання: форма входу LuCI і «Cudy» / «HW: <модель>».
Лише читання.
"""

from __future__ import annotations

import base64
import hashlib
import html
import re
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, PORTS, ClientInfo, DriverAuthError, DriverError, RouterDriver, normalize_mac,
)

_LOGIN_PAGE = "/cgi-bin/luci/"
_DEVLIST = "/cgi-bin/luci/admin/network/devices/devlist?detail=1"
_MODEL_RE = re.compile(r"<span>\s*HW:\s*([A-Za-z0-9 .\-]+?)\s*</span>")
_FORM_RE = re.compile(r"<form\b[^>]*>.*?</form>", re.S | re.I)
_INPUT_RE = re.compile(r"<input\b[^>]*>", re.I)
_ATTR_RE = re.compile(r"""(\w[\w-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_MAC_RE = re.compile(r"(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}")
_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_ROW_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.S | re.I)


def _attrs(tag: str) -> Dict[str, str]:
    return {m.group(1).lower(): html.unescape(m.group(2) if m.group(2) is not None else m.group(3))
            for m in _ATTR_RE.finditer(tag)}


def _lines(cell_html: str) -> List[str]:
    """Текст комірки рядками (<br>, <div>, <p> - межі рядків)."""
    text = re.sub(r"<\s*(br|/div|/p|/span)\b[^>]*>", "\n", cell_html, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return [line.strip() for line in text.splitlines() if line.strip()]


def parse_login_form(page: str) -> Optional[Tuple[str, Dict[str, str]]]:
    """(action, {ім'я поля: значення}) форми входу LuCI або None."""
    for form in _FORM_RE.findall(page):
        fields = {}
        for tag in _INPUT_RE.findall(form):
            a = _attrs(tag)
            if a.get("name"):
                fields[a["name"]] = a.get("value", "")
        if "luci_password" in fields:
            action = _attrs(form[:form.find(">") + 1]).get("action", "")
            return action, fields
    return None


def medium_of(kind: str) -> Tuple[str, str]:
    low = kind.lower()
    if "2.4" in low:
        return "2.4 GHz", "wifi"
    if "5g" in low or "5 g" in low:
        return "5 GHz", "wifi"
    if "6g" in low:
        return "6 GHz", "wifi"
    if any(w in low for w in ("wire", "lan", "ethernet", "cable")):
        return "LAN", "wired"
    if "wi" in low:
        return "Wi-Fi", "wifi"
    return "", "unknown"


def parse_devices(page: str) -> List[ClientInfo]:
    """Рядки таблиці пристроїв Cudy: перший текст без MAC/IP - ім'я, наступний рядок тієї ж комірки - тип."""
    result: Dict[str, ClientInfo] = {}
    for row in _ROW_RE.findall(page):
        mac_m = _MAC_RE.search(re.sub(r"<[^>]+>", " ", row))
        if not mac_m:
            continue
        mac = normalize_mac(mac_m.group(0))
        ip = ""
        name, kind = "", ""
        for cell in _CELL_RE.findall(row):
            lines = _lines(cell)
            if not lines:
                continue
            joined = " ".join(lines)
            if _MAC_RE.search(joined) or _IP_RE.search(joined):
                ip_m = _IP_RE.search(joined)
                ip = ip or (ip_m.group(0) if ip_m else "")
                continue
            if not name and not re.match(r"^[\d\s.:/%-]+$", lines[0]):
                name = lines[0]
                kind = lines[1] if len(lines) > 1 else ""
        port, medium = medium_of(kind)
        if name.lower() in ("unknown", "--", "*"):
            name = ""
        result[mac] = ClientInfo(mac=mac, ip=ip, hostname=name, port_name=port, medium=medium)
    return list(result.values())


class CudyDriver(RouterDriver):
    name = "cudy"
    title = "Cudy"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS})
    experimental = True

    def _login_page(self) -> Tuple[str, str]:
        resp = self._get(_LOGIN_PAGE)
        if resp.status_code != 200:
            raise DriverError(f"HTTP {resp.status_code}")
        return resp.url or self._url(_LOGIN_PAGE), resp.text or ""

    def detect(self) -> bool:
        try:
            _url, page = self._login_page()
        except DriverError:
            return False
        if parse_login_form(page) is None:
            return False
        model = _MODEL_RE.search(page)
        if model:
            self.info = {"model": model.group(1), "firmware": ""}
        return bool(model) or "cudy" in page.lower()

    def _has_session(self) -> bool:
        return any(c.name.startswith("sysauth") for c in self.session.cookies)

    def _nonce_password(self, page_url: str, username: str) -> Optional[str]:
        """Спосіб а: RSA-OAEP. None - прошивка цього не підтримує."""
        try:
            resp = self._post(urljoin(page_url, "admin/login").replace(self.base_url, ""),
                              data={"username": username}, headers={"X-Requested-With": "XMLHttpRequest"})
            meta = resp.json()
        except (DriverError, ValueError):
            return None
        if not isinstance(meta, dict) or not meta.get("key") or "salt" not in meta:
            return None
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        salt = str(meta["salt"])
        iters = int(meta.get("kdfiter") or 0)
        if iters > 0:
            passhash = hashlib.pbkdf2_hmac("sha256", self.password.encode(), bytes.fromhex(salt), iters, 32).hex()
        else:
            passhash = hashlib.sha256((self.password + salt).encode()).hexdigest()
        if meta.get("nonce"):
            passhash = hashlib.sha256((passhash + str(meta["nonce"])).encode()).hexdigest()
        key = serialization.load_pem_public_key(base64.b64decode(meta["key"]))
        encrypted = key.encrypt(passhash.encode(), padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                                               algorithm=hashes.SHA256(), label=None))
        return base64.b64encode(encrypted).decode()

    def login(self) -> None:
        page_url, page = self._login_page()
        parsed = parse_login_form(page)
        username = self.username or "admin"
        if parsed is None:                                   # в) стара прошивка без форми з полями
            action, fields = _LOGIN_PAGE, {}
        else:
            action, fields = parsed
        target = urljoin(page_url, action or _LOGIN_PAGE).replace(self.base_url, "") or _LOGIN_PAGE
        form = {"luci_username": username, "luci_language": fields.get("luci_language") or "en",
                "zonename": "UTC", "timeclock": str(int(time.time()))}
        if "_csrf" in fields:
            form["_csrf"] = fields["_csrf"]
        rsa_password = self._nonce_password(page_url, username) if parsed else None
        if rsa_password is not None:                         # а)
            form["luci_password"] = rsa_password
        elif fields.get("salt"):                             # б)
            h1 = hashlib.sha256((self.password + fields["salt"]).encode()).hexdigest()
            token = fields.get("token", "")
            form.update(token=token, salt=fields["salt"],
                        luci_password=hashlib.sha256((h1 + token).encode()).hexdigest() if token else h1)
        else:                                                # в)
            form["luci_password"] = self.password
        self._post(target, data=form, allow_redirects=False)
        if not self._has_session():
            raise DriverAuthError("Cudy login rejected")
        self._logged_in = True

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        resp = self._get(_DEVLIST)
        if resp.status_code == 403 or parse_login_form(resp.text or "") is not None:
            self._logged_in = False                          # сесія завершилась - один повторний вхід
            self.session.cookies.clear()
            self.ensure_login()
            resp = self._get(_DEVLIST)
        if resp.status_code != 200:
            raise DriverError(f"HTTP {resp.status_code}")
        return parse_devices(resp.text or "")
