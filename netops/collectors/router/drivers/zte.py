"""
ZTE MF (LTE-роутери й модеми MF79U, MF920, MF286, MC801 тощо) - goform JSON вебінтерфейсу.
ЕКСПЕРИМЕНТАЛЬНО: API неофіційне; формат - за JavaScript вебінтерфейсу ZTE і відкритими клієнтами.

    GET  /goform/goform_get_cmd_process?isTest=false&multi_data=1&cmd=a,b,c   (потрібен Referer)
         -> {"a": "...", "b": "..."}; без входу частина значень порожня
    GET  ...?cmd=LD                -> {"LD": "<сіль>"}: нові прошивки, пароль SHA256(SHA256(p) + LD)
    POST /goform/goform_set_cmd_process  isTest=false&goformId=LOGIN&password=...
         -> {"result": "0"} (3 - невірний пароль); старі прошивки - пароль у base64
    ...?cmd=station_list / lan_station_list -> клієнти Wi-Fi / LAN

Лише читання: інші goformId не надсилаються.
"""

from __future__ import annotations

import base64
import hashlib
import random
from typing import Dict, List, Optional

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, MOBILE_SIGNAL, PORTS, ClientInfo, DriverAuthError, DriverError, MobileSignal,
    RouterDriver, normalize_mac, parse_number,
)

_GET = "/goform/goform_get_cmd_process"
_SET = "/goform/goform_set_cmd_process"
_SIGNAL_CMDS = ("network_type", "network_provider", "signalbar", "rssi", "lte_rsrp", "lte_rsrq", "lte_snr",
                "lte_rssi", "lte_band", "lte_ca_pcell_band", "Z5g_rsrp", "Z5g_rsrq", "Z5g_SINR", "nr5g_action_band",
                "ppp_status", "simcard_roam", "realtime_tx_bytes", "realtime_rx_bytes", "monthly_tx_bytes",
                "monthly_rx_bytes")
_NET_NAMES = {"ENDC": "5G NSA", "SA": "5G SA", "NO_SERVICE": "", "LIMITED_SERVICE": "", "LTE-A": "LTE+",
              "LTE_A": "LTE+"}


def zte_password(password: str, ld: str) -> str:
    """Хеш пароля нових прошивок: SHA256(SHA256(пароль) + LD), обидва - шістнадцятковими ВЕЛИКИМИ."""
    inner = hashlib.sha256(password.encode()).hexdigest().upper()
    return hashlib.sha256((inner + ld).encode()).hexdigest().upper()


class ZteDriver(RouterDriver):
    name = "zte"
    title = "ZTE MF (LTE)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, PORTS, MOBILE_SIGNAL})
    experimental = True
    requires_login = False

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self.session.headers["Referer"] = f"{self.base_url}/index.html"

    def _cmd(self, *cmds: str) -> Dict[str, object]:
        params = {"isTest": "false", "cmd": ",".join(cmds), "_": str(random.randint(10 ** 12, 10 ** 13))}
        if len(cmds) > 1:
            params["multi_data"] = "1"
        data = self._json(self._get(_GET, params=params))
        if not isinstance(data, dict):
            raise DriverError("unexpected goform answer")
        return data

    def detect(self) -> bool:
        try:
            data = self._cmd("Language", "cr_version", "wa_inner_version")
        except DriverError:
            return False
        if not any(k in data for k in ("cr_version", "wa_inner_version", "Language")):
            return False
        self.info = {"model": "", "firmware": str(data.get("wa_inner_version") or data.get("cr_version") or "")}
        return True

    def login(self) -> None:
        if not self.password:
            self._logged_in = True
            return
        try:
            ld = str(self._cmd("LD").get("LD") or "")
        except DriverError:
            ld = ""
        password = zte_password(self.password, ld) if ld else base64.b64encode(self.password.encode()).decode()
        resp = self._post(_SET, data={"isTest": "false", "goformId": "LOGIN", "password": password})
        data = self._json(resp)
        result = str(data.get("result", "")) if isinstance(data, dict) else ""
        if result in ("3", "1"):
            raise DriverAuthError(f"ZTE result {result}")
        if result not in ("0", "4"):          # 4 - уже увійшли з цього браузера
            raise DriverError(f"ZTE login result {result or '?'}")
        self._logged_in = True

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        result: List[ClientInfo] = []
        for cmd, medium in (("station_list", "wifi"), ("lan_station_list", "wired")):
            try:
                rows = self._cmd(cmd).get(cmd)
            except DriverError:
                continue
            if not isinstance(rows, list):
                continue
            for row in rows:
                mac = normalize_mac(str(row.get("mac_addr", "")))
                if not mac:
                    continue
                result.append(ClientInfo(mac=mac, ip=str(row.get("ip_addr", "")),
                                         hostname=str(row.get("hostname", "")),
                                         port_name="Wi-Fi" if medium == "wifi" else "LAN", medium=medium))
        return result

    def mobile_signal(self) -> Optional[MobileSignal]:
        self.ensure_login()
        d = {k: str(v) for k, v in self._cmd(*_SIGNAL_CMDS).items()}
        raw_net = d.get("network_type", "")
        net = _NET_NAMES.get(raw_net.upper(), raw_net)
        five_g = net.startswith("5G")
        sinr = parse_number(d.get("Z5g_SINR")) if five_g and d.get("Z5g_SINR") else parse_number(d.get("lte_snr"))
        rsrp = parse_number(d.get("lte_rsrp")) if d.get("lte_rsrp") else parse_number(d.get("Z5g_rsrp"))
        band = d.get("lte_band") or d.get("lte_ca_pcell_band", "")
        nr_band = d.get("nr5g_action_band", "")
        bands = [f"B{band}" if band.isdigit() else band] if band else []
        if nr_band:
            bands.append(nr_band if nr_band.lower().startswith("n") else f"n{nr_band}")
        bar = parse_number(d.get("signalbar"))
        ppp = d.get("ppp_status", "")
        roam = d.get("simcard_roam", "").lower()
        result = MobileSignal(
            operator=d.get("network_provider", ""), network_type=net,
            rsrp=rsrp, rsrq=parse_number(d.get("lte_rsrq")) if d.get("lte_rsrq") else parse_number(d.get("Z5g_rsrq")),
            sinr=sinr, rssi=parse_number(d.get("lte_rssi")) if d.get("lte_rssi") else parse_number(d.get("rssi")),
            band="+".join(bands), signal_pct=int(bar * 20) if bar is not None else None,
            roaming=bool(roam) and roam != "home",
            connected=ppp.endswith("connected") and "dis" not in ppp if ppp else None,
            data_session=_sum(d, "realtime_tx_bytes", "realtime_rx_bytes"),
            data_month=_sum(d, "monthly_tx_bytes", "monthly_rx_bytes"),
            source=self.name,
        )
        return None if result.empty else result


def _sum(values: Dict[str, str], *keys: str) -> Optional[int]:
    nums = [parse_number(values.get(k)) if values.get(k) else None for k in keys]
    if all(n is None for n in nums):
        return None
    return int(sum(n for n in nums if n is not None))
