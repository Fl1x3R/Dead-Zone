"""
NETGEAR Nighthawk M (мобільні роутери MR1100, MR2100, AC797/AC810) - JSON вебінтерфейсу.
ЕКСПЕРИМЕНТАЛЬНО: API неофіційне; формат - за JavaScript вебінтерфейсу і відкритими клієнтами (eternalegypt).

    GET  /api/model.json?internalapi=1   -> {"general": {...}, "wwan": {...}, "wwanadv": {...},
                                             "router": {"clientList": {"list": [...]}}, "session": {"secToken"}}
         без входу - роль «guest»: сигнал і оператор видно, список клієнтів - ні
    POST /Forms/config  session.password=...&token=<secToken>   -> вхід (cookie сесії)

Лише читання.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from netops.collectors.router.drivers.base import (
    CLIENT_NAMES, CLIENTS, MOBILE_SIGNAL, ClientInfo, DriverAuthError, DriverError, MobileSignal, RouterDriver,
    normalize_mac, parse_number,
)

_SERVICE = {"LteService": "LTE", "NrService": "5G", "EndcService": "5G NSA", "UmtsService": "WCDMA",
            "HspaService": "HSPA", "HspaPlusService": "HSPA+", "GsmService": "GSM", "NoService": ""}


class NetgearLteDriver(RouterDriver):
    name = "netgear_lte"
    title = "NETGEAR Nighthawk M (LTE)"
    capabilities = frozenset({CLIENTS, CLIENT_NAMES, MOBILE_SIGNAL})
    experimental = True
    requires_login = False

    def _model(self) -> Dict[str, object]:
        data = self._json(self._get("/api/model.json", params={"internalapi": "1"}))
        if not isinstance(data, dict) or "wwan" not in data:
            raise DriverError("unexpected model.json")
        return data

    def detect(self) -> bool:
        try:
            data = self._model()
        except DriverError:
            return False
        general = data.get("general") or {}
        self.info = {"model": str(general.get("model", "")), "firmware": str(general.get("FWversion", ""))}
        return True

    def login(self) -> None:
        if not self.password:
            self._logged_in = True
            return
        token = str((self._model().get("session") or {}).get("secToken", ""))
        resp = self._post("/Forms/config", data={"session.password": self.password, "token": token,
                                                 "ok_redirect": "/index.html", "err_redirect": "/index.html?loginfailed"},
                          allow_redirects=False)
        if "loginfailed" in resp.headers.get("Location", "") or resp.status_code >= 400:
            raise DriverAuthError("NETGEAR login rejected")
        role = str((self._model().get("session") or {}).get("userRole", ""))
        if role and role.lower() == "guest":
            raise DriverAuthError("NETGEAR login rejected")
        self._logged_in = True

    def clients(self) -> List[ClientInfo]:
        self.ensure_login()
        rows = ((self._model().get("router") or {}).get("clientList") or {}).get("list") or []
        result = []
        for row in rows:
            mac = normalize_mac(str(row.get("MAC", "")))
            if not mac:
                continue
            media = str(row.get("media", "")).lower()
            medium = "wired" if media in ("usb", "ethernet", "lan") else ("wifi" if media else "unknown")
            result.append(ClientInfo(mac=mac, ip=str(row.get("IP", "")), hostname=str(row.get("name", "")),
                                     medium=medium))
        return result

    def mobile_signal(self) -> Optional[MobileSignal]:
        self.ensure_login()
        data = self._model()
        wwan = data.get("wwan") or {}
        adv = data.get("wwanadv") or {}
        sig = wwan.get("signalStrength") or {}
        usage = (wwan.get("dataUsage") or {}).get("generic") or {}
        bars = parse_number(sig.get("bars"))
        conn = str(wwan.get("connection", ""))
        result = MobileSignal(
            operator=str(wwan.get("registerNetworkDisplay", "")),
            network_type=_SERVICE.get(str(wwan.get("currentNWserviceType", "")), ""),
            rsrp=_dbm(sig.get("rsrp")), rsrq=_dbm(sig.get("rsrq")), sinr=_dbm(sig.get("sinr")),
            rssi=_dbm(sig.get("rssi")),
            band=str(adv.get("curBand", "")).replace("LTE ", "").strip(),
            signal_pct=int(bars * 20) if bars is not None else None,
            roaming=bool(wwan.get("roaming")),
            connected=conn.lower() == "connected" if conn else None,
            data_month=int(parse_number(usage.get("dataTransferred")) or 0) or None,
            source=self.name,
        )
        return None if result.empty else result


def _dbm(value) -> Optional[float]:
    """NETGEAR повертає 0 замість «немає значення»."""
    num = parse_number(value)
    return None if num in (None, 0.0) else num
