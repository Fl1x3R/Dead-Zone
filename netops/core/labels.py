"""
core/labels.py
==============
Підписи для показу: типи й стани вузлів і каналів, рівні й типи подій, службові значення
(«виробник невідомий», вузол «Інтернет»). У базі й у коді лишаються нейтральні значення,
а текст підставляється мовою інтерфейсу лише під час показу.

Записи, створені версіями до переходу на gettext, містять українські службові значення
(«Невідомий», «Приватна адреса», «Інтернет»): вони розпізнаються як аліаси нижче.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from netops.core.models import (
    INTERNET_NAME, ISP_ROUTER_CGNAT, ISP_ROUTER_DOUBLE_NAT, VENDOR_PRIVATE, VENDOR_UNKNOWN,
)
from netops.i18n import N_, _, pgettext

_EVENT_TYPE = {
    "link_up": N_("Link up"), "link_down": N_("Link down"), "link_warning": N_("Link warning"),
    "link_critical": N_("Link critical"), "link_normal": N_("Link normal"),
    "node_online": N_("Node online"), "node_offline": N_("Node offline"), "node_discovered": N_("New node"),
    "speed_result": N_("Speed test"), "latency": N_("Latency"), "loss": N_("Packet loss"),
    "system": N_("System"), "watch": N_("Watched device"),
}

_NODE_TYPE = {
    "pc": N_("PC"), "router": N_("Router"), "switch": N_("Switch"), "phone": N_("Phone"), "tv": N_("TV"),
    "iot": N_("IoT"), "hop": N_("Hop"), "internet": N_("Internet"), "unknown": N_("Unknown"),
}

_LINK_TYPE = {
    "ethernet": N_("Ethernet"), "wifi": N_("Wi-Fi"), "wan": N_("WAN"), "virtual": N_("Virtual"),
    "unknown": N_("Unknown"),
}

_NODE_STATE = {"online": N_("Online"), "offline": N_("Offline"), "unknown": N_("Unknown")}

_LINK_STATE = {
    "ok": N_("OK"), "warning": N_("Warning"), "critical": N_("Critical"), "down": N_("Down"),
    "unknown": N_("Unknown"),
}

# Службові значення поля «виробник» і назви вузла (включно зі старими українськими записами)
_VENDOR = {
    VENDOR_UNKNOWN: N_("Unknown vendor"),
    "Невідомий": N_("Unknown vendor"),
    "Невідомий виробник": N_("Unknown vendor"),
    VENDOR_PRIVATE: N_("Private address"),
    "Приватна адреса": N_("Private address"),
}
_NODE_NAME = {
    INTERNET_NAME: N_("Internet"),
    "Інтернет": N_("Internet"),
    ISP_ROUTER_CGNAT: N_("ISP router / CGNAT"),
    "Роутер провайдера / CGNAT": N_("ISP router / CGNAT"),
    ISP_ROUTER_DOUBLE_NAT: N_("ISP router (double NAT)"),
    "Роутер провайдера (подвійний NAT)": N_("ISP router (double NAT)"),
}
_HOP_NO_RESPONSE = re.compile(r"^Hop (\d+): (?:no response|немає відповіді)$")


def _label(table: Dict[str, str], value: Any) -> str:
    raw = getattr(value, "value", value)
    msgid = table.get(str(raw))
    return _(msgid) if msgid else str(raw)


def level_label(value: Any) -> str:
    """Рівень події звичайним регістром («Відомості», «Попередження», «Критично»)."""
    raw = str(getattr(value, "value", value))
    labels = {"INFO": pgettext("event level", "Info"), "WARNING": pgettext("event level", "Warning"),
              "CRITICAL": pgettext("event level", "Critical")}
    return labels.get(raw, raw)


def event_type_label(value: Any) -> str:
    return _label(_EVENT_TYPE, value)


def node_type_label(value: Any) -> str:
    return _label(_NODE_TYPE, value)


def link_type_label(value: Any) -> str:
    return _label(_LINK_TYPE, value)


def node_state_label(value: Any) -> str:
    return _label(_NODE_STATE, value)


def link_state_label(value: Any) -> str:
    return _label(_LINK_STATE, value)


def vendor_label(vendor: Optional[str]) -> str:
    """Виробник для показу; службові значення («невідомий», «приватна адреса») перекладаються."""
    return _label(_VENDOR, vendor) if vendor else ""


_LEGAL_WORDS = re.compile(
    r"[\s.,]+(inc|incorporated|ltd|limited|llc|corp|corporation|corporate|co|company|gmbh|ag|bv|sa|srl|"
    r"technologies|technology|electronics)\.?$", re.IGNORECASE)


def is_private_vendor(vendor: Optional[str]) -> bool:
    """Службове значення «приватна адреса» (включно зі старими українськими записами)."""
    return _VENDOR.get(vendor or "") == "Private address"


def short_vendor(vendor: Optional[str]) -> str:
    """Виробник без юридичних хвостів («Apple, Inc.» -> «Apple»); службові значення -> ""."""
    if not vendor or vendor in _VENDOR:
        return ""
    name = vendor.split(",")[0].strip()
    while True:
        cut = _LEGAL_WORDS.sub("", name).strip(" .,")
        if not cut or cut == name:
            return name
        name = cut


def device_caption(vendor: Optional[str], model: Optional[str]) -> str:
    """
    Короткий опис пристрою під вузлом: «виробник модель», лише виробник або "".
    Для приватного MAC без моделі - «Приватна адреса», щоб було видно, чому виробника немає.
    """
    maker = short_vendor(vendor)
    if not model:
        return maker or (vendor_label(vendor) if is_private_vendor(vendor) else "")
    if not maker or model.lower().startswith(maker.split()[0].lower()):
        return model
    return f"{maker} {model}"


def node_name_label(name: Optional[str]) -> str:
    """Ім'я вузла для показу; службові імена («Інтернет», роутер провайдера, хоп без відповіді) перекладаються."""
    if not name:
        return ""
    match = _HOP_NO_RESPONSE.match(name)
    if match:
        return _("Hop {n}: no response").format(n=match.group(1))
    return _label(_NODE_NAME, name)
