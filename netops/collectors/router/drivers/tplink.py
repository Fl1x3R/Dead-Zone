"""
TP-Link Archer (нові прошивки з вебінтерфейсом LuCI: Archer C6/C7/C80/A7, AX10/AX23/AX55 тощо).
ЕКСПЕРИМЕНТАЛЬНО: API неофіційне; протокол - за відкритим клієнтом tplinkrouterc6u. Потрібен пакет
``cryptography`` (RSA + AES), без нього драйвер не пропонується.

Вхід (усі запити - POST, тіло form-urlencoded):
    /cgi-bin/luci/;stok=/login?form=keys   operation=read -> {"data": {"password": [n, e]}}   RSA для пароля
    /cgi-bin/luci/;stok=/login?form=auth   operation=read -> {"data": {"key": [n, e], "seq": N}} RSA для підпису
    /cgi-bin/luci/;stok=/login?form=login  sign=...&data=...                                    -> stok + cookie sysauth
        data  - AES-128-CBC/PKCS7 (base64) рядка «operation=login&password=<RSA(пароль)>&confirm=true»,
                ключ і IV - випадкові 16 цифр;
        sign  - RSA PKCS#1 v1.5 частинами по 53 байти рядка «k=<ключ>&i=<IV>&h=<md5(логін+пароль)>&s=<seq+len(data)>»
                (далі - «h=...&s=...»);
        відповідь - {"data": AES(base64(JSON))}.
Дані: /cgi-bin/luci/;stok=<stok>/admin/status?form=all з data = AES(«operation=read»):
    access_devices_wired / access_devices_wireless_host / access_devices_wireless_guest - клієнти
    (macaddr, ipaddr, hostname, wire_type «2.4G» / «5G» / «6G»).
Лише читання. Deco (мобільний застосунок) і Archer MR (LTE, протокол cgi_gdpr) - інші протоколи, не цей драйвер.
Той самий протокол мають Wi-Fi-роутери Mercusys (MR60X, MR70X, MR80X) - для них є окремий драйвер mercusys.py.
"""

from __future__ import annotations

import base64
import hashlib
import json
import random
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, PORTS, ClientInfo, DriverAuthError, DriverError, RouterDriver, normalize_mac,
)

_LOGIN = "/cgi-bin/luci/;stok=/login"
_CHUNK = 53                                  # 512-бітний ключ TP-Link: PKCS#1 v1.5 вміщує 53 байти


def crypto_available() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


# --- криптографія (спільна з тестовим імітатором роутера) -----------------------------------------
def rsa_encrypt_hex(text: str, n_hex: str, e_hex: str) -> str:
    """RSA PKCS#1 v1.5 частинами по 53 байти, кожна частина - hex завдовжки з ключ."""
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    key = rsa.RSAPublicNumbers(int(e_hex, 16), int(n_hex, 16)).public_key()
    width = (key.key_size + 7) // 8 * 2
    data = text.encode()
    return "".join(key.encrypt(data[i:i + _CHUNK], padding.PKCS1v15()).hex().zfill(width)
                   for i in range(0, len(data), _CHUNK))


def aes_encrypt_b64(text: str, key: str, iv: str) -> str:
    from cryptography.hazmat.primitives import padding as sym_padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    padder = sym_padding.PKCS7(128).padder()
    raw = padder.update(text.encode()) + padder.finalize()
    enc = Cipher(algorithms.AES(key.encode()), modes.CBC(iv.encode())).encryptor()
    return base64.b64encode(enc.update(raw) + enc.finalize()).decode()


def aes_decrypt_b64(b64: str, key: str, iv: str) -> str:
    from cryptography.hazmat.primitives import padding as sym_padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    try:
        dec = Cipher(algorithms.AES(key.encode()), modes.CBC(iv.encode())).decryptor()
        raw = dec.update(base64.b64decode(b64)) + dec.finalize()
        unpadder = sym_padding.PKCS7(128).unpadder()
        return (unpadder.update(raw) + unpadder.finalize()).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise DriverError("TP-Link: cannot decrypt answer") from exc


def _random_digits() -> str:
    return (str(round(time.time() * 1000)) + str(random.randint(100000000, 999999999)))[:16]


class TplinkDriver(RouterDriver):
    name = "tplink"
    title = "TP-Link Archer"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS})
    experimental = True

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        # Як у вебінтерфейсі: без Referer/Origin частина прошивок (зокрема Mercusys) відповідає 403
        self.session.headers.update({"Referer": f"{self.base_url}/webpages/index.html", "Origin": self.base_url})
        self._key, self._iv = _random_digits(), _random_digits()
        self._pwd_key: Optional[Tuple[str, str]] = None
        self._sign_key: Optional[Tuple[str, str]] = None
        self._seq = 0
        self._hash = ""
        self._stok = ""

    # --- службове -------------------------------------------------------------------------------
    def _plain(self, form: str) -> dict:
        resp = self._post(f"{_LOGIN}?form={form}", data={"operation": "read"})
        data = self._json(resp)
        if not isinstance(data, dict) or not data.get("success", True):
            raise DriverError("TP-Link: unexpected answer")
        return data.get("data") or {}

    def _signed_body(self, text: str, login: bool) -> str:
        data = aes_encrypt_b64(text, self._key, self._iv)
        seq = self._seq + len(data)
        sign_text = f"k={self._key}&i={self._iv}&h={self._hash}&s={seq}" if login else f"h={self._hash}&s={seq}"
        n_hex, e_hex = self._sign_key
        sign = rsa_encrypt_hex(sign_text, n_hex, e_hex)
        return f"sign={sign}&data={quote(data, safe='')}"

    def _encrypted(self, path: str, text: str, login: bool = False) -> dict:
        resp = self._post(path, data=self._signed_body(text, login),
                          headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
        if resp.status_code in (401, 403):
            self._logged_in = False
            raise DriverAuthError(f"HTTP {resp.status_code}")
        outer = self._json(resp)
        if not isinstance(outer, dict) or not isinstance(outer.get("data"), str):
            raise DriverError("TP-Link: unexpected encrypted answer")
        try:
            return json.loads(aes_decrypt_b64(outer["data"], self._key, self._iv))
        except ValueError as exc:
            raise DriverError("TP-Link: not JSON") from exc

    # --- розпізнавання й вхід -------------------------------------------------------------------
    def detect(self) -> bool:
        if not crypto_available():
            return False
        try:
            auth = self._plain("auth")
        except DriverError:
            return False
        key = auth.get("key")
        if not (isinstance(key, list) and len(key) == 2 and "seq" in auth):
            return False
        self._sign_key, self._seq = (str(key[0]), str(key[1])), int(auth["seq"])
        return True

    def login(self) -> None:
        if not crypto_available():
            raise DriverError("cryptography is not installed")
        username = self.username or "admin"
        keys = self._plain("keys").get("password")
        if not (isinstance(keys, list) and len(keys) == 2):
            raise DriverError("TP-Link: no password key")
        self._pwd_key = (str(keys[0]), str(keys[1]))
        auth = self._plain("auth")
        self._sign_key, self._seq = (str(auth["key"][0]), str(auth["key"][1])), int(auth["seq"])
        self._hash = hashlib.md5((username + self.password).encode()).hexdigest()
        pwd = rsa_encrypt_hex(self.password, *self._pwd_key)
        answer = self._encrypted(f"{_LOGIN}?form=login", f"operation=login&password={pwd}&confirm=true", login=True)
        if not answer.get("success"):
            code = str(answer.get("errorcode", ""))
            raise DriverAuthError(f"TP-Link login: {code or 'rejected'}")
        self._stok = str((answer.get("data") or {}).get("stok", ""))
        if not self._stok:
            raise DriverError("TP-Link: no stok")
        model = (answer.get("data") or {}).get("model", "")
        if model:
            self.info = {"model": str(model), "firmware": ""}
        self._logged_in = True

    # --- клієнти --------------------------------------------------------------------------------
    def _status(self) -> dict:
        answer = self._encrypted(f"/cgi-bin/luci/;stok={self._stok}/admin/status?form=all", "operation=read")
        if not answer.get("success", True):
            if str(answer.get("errorcode", "")) in ("timeout", "user conflict"):
                self._logged_in = False
                raise DriverAuthError("TP-Link session expired")
            raise DriverError("TP-Link: status rejected")
        data = answer.get("data")
        if not isinstance(data, dict):
            raise DriverError("TP-Link: no status")
        return data

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        try:
            data = self._status()
        except DriverAuthError:
            self._logged_in = False                # сесія завершилась - один повторний вхід
            self.ensure_login()
            data = self._status()
        result: Dict[str, ClientInfo] = {}
        for key, guest in (("access_devices_wired", False), ("access_devices_wireless_host", False),
                           ("access_devices_wireless_guest", True)):
            for row in data.get(key) or []:
                mac = normalize_mac(str(row.get("macaddr", "")))
                if not mac:
                    continue
                band = str(row.get("wire_type", "")).upper()
                if key == "access_devices_wired":
                    port, medium = "LAN", "wired"
                else:
                    port = (band.replace("G", " GHz") if band and band[0].isdigit() else "Wi-Fi")
                    port += " guest" if guest else ""
                    medium = "wifi"
                hostname = str(row.get("hostname") or "")
                if hostname.upper() in ("UNKNOWN", "--") or normalize_mac(hostname) == mac:
                    hostname = ""
                result[mac] = ClientInfo(mac=mac, ip=str(row.get("ipaddr") or ""), hostname=hostname,
                                         port_name=port, medium=medium)
        return list(result.values())
