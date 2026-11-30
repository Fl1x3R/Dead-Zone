"""
collectors/wifi.py
==================
Огляд Wi-Fi (версія 0.5.0): сусідні мережі й канали (``netsh wlan show networks mode=bssid``) та
сигнал власного з'єднання ПК (``netsh wlan show interfaces``).

Windows перекладає підписи полів, тому значення впізнаються за назвою (англійська, українська, російська),
а невідомою мовою - за виглядом (відсоток, MAC, номер каналу в порядку полів). Windows 11 24H2 вимагає для
сканування дозволу на місцезнаходження; без нього список порожній, а рекомендація пояснює чому.
"""

from __future__ import annotations

import logging
import re
import subprocess
from typing import Dict, List, Optional

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_MAC_RE = re.compile(r"^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$", re.I)
_PCT_RE = re.compile(r"^(\d{1,3})\s*%$")
_LINE_RE = re.compile(r"^\s*([^:]+?)\s*:\s*(.*?)\s*$")

_SIGNAL = ("signal", "сигнал")
_CHANNEL = ("channel", "канал")
_RADIO = ("radio type", "тип радіо", "тип радио", "тип радиомодуля")
_BAND = ("band", "діапазон", "диапазон")


def _clean(value: str) -> str:
    """Ім'я мережі - недовірені дані: без керівних символів, не довше 32."""
    return "".join(ch for ch in value if ch.isprintable())[:32]


def band_of(channel: Optional[int], band_text: str = "") -> str:
    """'2.4' / '5' / '6' / '' - за текстом діапазону або номером каналу."""
    text = band_text.replace(",", ".").lower()
    for mark in ("6", "5", "2.4"):
        if text.startswith(mark):
            return mark
    if channel is None:
        return ""
    return "2.4" if channel <= 14 else "5"


def parse_networks(text: str) -> List[Dict[str, object]]:
    """[{"ssid", "bssid", "signal_pct", "channel", "band"}] - по одному на точку доступу."""
    result: List[Dict[str, object]] = []
    ssid = ""
    current: Optional[dict] = None
    for line in text.splitlines():
        m = _LINE_RE.match(line)
        if not m:
            continue
        label, value = m.group(1).strip(), m.group(2).strip()
        low = label.lower()
        if re.match(r"^ssid\s+\d+$", low):
            ssid, current = _clean(value), None
        elif low.startswith("bssid") and _MAC_RE.match(value):
            current = {"ssid": ssid, "bssid": value.replace("-", ":").lower(), "signal_pct": None,
                       "channel": None, "band": "", "_band_text": ""}
            result.append(current)
        elif current is not None:
            pct = _PCT_RE.match(value)
            if (low in _SIGNAL or current["signal_pct"] is None) and pct:
                current["signal_pct"] = min(int(pct.group(1)), 100)
            elif low in _CHANNEL and value.isdigit():
                current["channel"] = int(value)
            elif low in _BAND:
                current["_band_text"] = value
    for item in result:
        item["band"] = band_of(item["channel"], item.pop("_band_text"))
    return result


def parse_interface(text: str) -> Optional[Dict[str, object]]:
    """Власне з'єднання ПК: {"ssid", "bssid", "signal_pct", "channel", "band"} або None (не підключено)."""
    data: Dict[str, object] = {"ssid": "", "bssid": "", "signal_pct": None, "channel": None}
    band_text = ""
    for line in text.splitlines():
        m = _LINE_RE.match(line)
        if not m:
            continue
        label, value = m.group(1).strip().lower(), m.group(2).strip()
        pct = _PCT_RE.match(value)
        if label == "ssid":
            data["ssid"] = _clean(value)
        elif label.endswith("bssid") and _MAC_RE.match(value):
            data["bssid"] = value.replace("-", ":").lower()
        elif pct:
            data["signal_pct"] = min(int(pct.group(1)), 100)
        elif label in _CHANNEL and value.isdigit():
            data["channel"] = int(value)
        elif label in _BAND:
            band_text = value
    if data["signal_pct"] is None or not data["ssid"]:
        return None
    data["band"] = band_of(data["channel"], band_text)
    return data


def recommend(networks: List[dict], own: Optional[dict]) -> List[str]:
    """Поради про канал і діапазон власної мережі за списком сусідів."""
    from netops.i18n import _

    if not own or own.get("channel") is None:
        return []
    channel, band = own["channel"], own.get("band") or band_of(own["channel"])
    own_bssid, own_ssid = own.get("bssid", ""), own.get("ssid", "")
    others = [n for n in networks if n.get("bssid") != own_bssid and n.get("channel") is not None]
    tips: List[str] = []
    if band == "2.4":
        def load(ch: int) -> int:     # канали 2.4 ГГц перекриваються: заважають сусіди в межах 4 номерів
            return sum(1 for n in others if n["band"] == "2.4" and abs(n["channel"] - ch) <= 4)

        busy = load(channel)
        best = min((1, 6, 11), key=load)
        if busy >= 3 and busy - load(best) >= 2 and abs(best - channel) > 0:
            tips.append(_("Wi-Fi channel {ch} is crowded: {n} neighbouring networks overlap it. Switch the "
                          "router to channel {best} ({m} networks).").format(
                ch=channel, n=busy, best=best, m=load(best)))
        dual = any(n["ssid"] == own_ssid and n["band"] in ("5", "6") for n in others)
        if dual:
            tips.append(_("Your network is also available on 5 GHz: connect this PC to it for more speed "
                          "and less interference."))
        elif busy >= 5:
            tips.append(_("The 2.4 GHz band around you is very busy ({n} networks). If the router supports it, "
                          "turn on 5 GHz.").format(n=busy))
    else:
        same = sum(1 for n in others if n["band"] == band and n["channel"] == channel)
        if same >= 3:
            tips.append(_("{n} neighbouring networks use the same {band} GHz channel {ch}. Choose another "
                          "channel in the router settings.").format(n=same, band=band, ch=channel))
    signal = own.get("signal_pct")
    if signal is not None and signal < 40:
        tips.append(_("Weak Wi-Fi signal on this PC ({pct}%): move closer to the router, or add a mesh point "
                      "or a cable.").format(pct=signal))
    return tips


def _decode(raw: bytes) -> str:
    for encoding in ("oem", "cp866", "utf-8"):
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("latin-1", errors="ignore")


def run_netsh(args: List[str], timeout: float = 15.0) -> str:
    try:
        proc = subprocess.run(["netsh", "wlan", *args], capture_output=True, timeout=timeout,
                              creationflags=_CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("netsh wlan: %s", exc)
        return ""
    return _decode(proc.stdout or b"")


class WifiCollector(BaseCollector):
    """
    Сигнал ПК - щоразу (interval_s), список сусідів - кожен networks_every цикл (сканування рідше).
    updated(dict): {"own": dict | None, "networks": list}.
    """

    updated: Signal = Signal(object)

    def __init__(self, interval_s: float = 30.0, networks_every: int = 10, runner=run_netsh,
                 parent=None) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.networks_every = max(1, networks_every)
        self._runner = runner
        self._cycle = 0
        self._networks: List[dict] = []

    def poll_once(self) -> dict:
        own = parse_interface(self._runner(["show", "interfaces"]))
        if own is not None and self._cycle % self.networks_every == 0:
            self._networks = parse_networks(self._runner(["show", "networks", "mode=bssid"]))
        elif own is None:
            self._networks = []
        self._cycle += 1
        return {"own": own, "networks": list(self._networks)}

    def collect(self) -> None:
        self.updated.emit(self.poll_once())
