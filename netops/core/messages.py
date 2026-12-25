"""
core/messages.py
================
Повідомлення подій як «код + параметри», а не готовий текст.

База зберігає закодований рядок (``msg:{...}``), а мова обирається в момент показу: журнал, звіт і системні
сповіщення завжди відображаються поточною мовою інтерфейсу. Коди стабільні (їх не можна перейменовувати
без міграції бази), тексти - англійські msgid з каталогу перекладів.

Записи, створені версіями до переходу на gettext, збережені готовим українським текстом; вони
розпізнаються за шаблонами нижче й також перекладаються.
"""
from __future__ import annotations

import json
import re

from netops.core.labels import vendor_label
from netops.i18n import N_, _

_PREFIX = "msg:"

# Код повідомлення -> англійський шаблон ({параметри} підставляються під час показу)
CODES = {
    "ev_device_back": N_("Device is back online: {name}"),
    "ev_device_new": N_("New device detected: {name} ({vendor})"),
    "ev_device_new_hint": N_("New device detected: {name} ({vendor}) - possibly the same as {match}"),
    "ev_device_lost": N_("Device not responding: {name}"),
    # Стеження за пристроєм і багато нових пристроїв одразу (версія 0.7.0)
    "ev_watch_lost": N_("Watched device is not responding: {name}"),
    "ev_watch_back": N_("Watched device is responding again: {name}"),
    "ev_devices_new_many": N_("New devices on the network: {n}. Check them on the Devices page, «Unknown»."),
    "ev_speed": N_("Measured link capacity: {mbps} Mbps"),
    "ev_speed_iperf": N_("Measured link capacity (iperf3): download {down} Mbps, upload {up} Mbps"),
    "ev_link_ok": N_("Link {id}: load back to normal ({util}%)"),
    "ev_link_warn": N_("Link {id}: utilization {util}% > {thr}%"),
    "ev_link_crit": N_("Link {id}: CRITICAL utilization {util}% > {thr}%"),
    "ev_link_down": N_("Link {id}: no connectivity"),
    "ev_node_online": N_("Node {name} appeared on the network"),
    "ev_node_offline": N_("Node {name} is unreachable"),
    "ev_node_unknown": N_("Node {name}: state unknown"),
    # Затримка й втрати пакетів (версія 0.4.4); {target} - ціль ping (gateway / dns / external)
    "ev_rtt_warn": N_("High latency to {target}: {rtt} ms > {thr} ms"),
    "ev_rtt_crit": N_("CRITICAL latency to {target}: {rtt} ms > {thr} ms"),
    "ev_rtt_ok": N_("Latency to {target} back to normal ({rtt} ms)"),
    "ev_loss_warn": N_("Packet loss to {target}: {loss}% > {thr}%"),
    "ev_loss_crit": N_("CRITICAL packet loss to {target}: {loss}% > {thr}%"),
    "ev_loss_ok": N_("Packet loss to {target} back to normal ({loss}%)"),
    # Мобільні мережі (версія 0.4.4); {used}/{limit} - уже відформатовані обсяги («1.27 GB»)
    "ev_metered_on": N_("Metered connection: the speed test is paused and the route is traced less often"),
    "ev_metered_off": N_("Unmetered connection: the speed test and route tracing are back to normal"),
    "ev_ipv6_only": N_("IPv4 is unavailable: latency and the route are measured over IPv6"),
    "ev_ipv4_back": N_("IPv4 is available again"),
    "ev_data_warn": N_("Mobile data this month: {used} of {limit} ({pct}%)"),
    "ev_data_over": N_("Mobile data limit reached: {used} of {limit} this month"),
    # Відмова й відновлення каналів (версія 0.4.5)
    "ev_gw_down": N_("No connection to the gateway {ip}: this PC is cut off from the local network"),
    "ev_gw_up": N_("Connection to the gateway {ip} restored"),
    "ev_wan_down": N_("No internet connection: the gateway responds, but DNS and external hosts do not"),
    "ev_wan_up": N_("Internet connection restored"),
    # Незвичні значення для цієї години (версія 0.5.0)
    "ev_anom_rtt": N_("Unusual latency to {target}: {value} ms (usually about {usual} ms at this hour)"),
    "ev_anom_loss": N_("Unusual packet loss to {target}: {value}% (usually about {usual}% at this hour)"),
    "ev_anom_bps": N_("Unusual traffic: {value} Mbps (usually about {usual} Mbps at this hour)"),
    "ev_device_new_night": N_("New device detected at night: {name} ({vendor})"),
    "ev_device_new_night_hint": N_("New device detected at night: {name} ({vendor}) - possibly the same as {match}"),
}

# Підписи цілей ping у повідомленнях
_PING_TARGETS = {
    "gateway": N_("the gateway"),
    "dns": N_("DNS"),
    "external": N_("the internet"),
}

# Старі записи (готовий український текст) -> код повідомлення
_LEGACY = (
    (re.compile(r"^Пристрій знову в мережі: (?P<name>.+)$"), "ev_device_back"),
    (re.compile(r"^Виявлено новий пристрій: (?P<name>.+) \((?P<vendor>.*)\)$"), "ev_device_new"),
    (re.compile(r"^Пристрій не відповідає: (?P<name>.+)$"), "ev_device_lost"),
    (re.compile(r"^Виміряна ємність каналу: (?P<mbps>[\d.,]+) Мбіт/с$"), "ev_speed"),
    (re.compile(r"^Канал (?P<id>.+): навантаження нормалізувалось \((?P<util>[\d.,]+)%\)$"), "ev_link_ok"),
    (re.compile(r"^Канал (?P<id>.+): КРИТИЧНО завантаження (?P<util>[\d.,]+)% > (?P<thr>[\d.,]+)%$"), "ev_link_crit"),
    (re.compile(r"^Канал (?P<id>.+): завантаження (?P<util>[\d.,]+)% > (?P<thr>[\d.,]+)%$"), "ev_link_warn"),
    (re.compile(r"^Канал (?P<id>.+): відсутній зв'язок$"), "ev_link_down"),
    (re.compile(r"^Вузол (?P<name>.+) з'явився в мережі$"), "ev_node_online"),
    (re.compile(r"^Вузол (?P<name>.+) недоступний$"), "ev_node_offline"),
    (re.compile(r"^Вузол (?P<name>.+): стан невідомий$"), "ev_node_unknown"),
)


def encode_msg(code: str, **params) -> str:
    """Закодувати повідомлення (код + параметри) для збереження в Event.description."""
    if code not in CODES:
        raise KeyError(f"невідомий код повідомлення: {code}")
    return _PREFIX + json.dumps({"k": code, "p": params}, ensure_ascii=False)


def _format(code: str, params: dict) -> str:
    params = dict(params)
    if "vendor" in params:
        params["vendor"] = vendor_label(params["vendor"])
    if params.get("target") in _PING_TARGETS:
        params["target"] = _(_PING_TARGETS[params["target"]])
    try:
        return _(CODES[code]).format(**params)
    except (KeyError, IndexError, ValueError):
        return CODES[code]


def render_msg(text: str) -> str:
    """Показати повідомлення активною мовою інтерфейсу."""
    if not text:
        return text
    if text.startswith(_PREFIX):
        try:
            data = json.loads(text[len(_PREFIX):])
            return _format(data["k"], data.get("p", {}))
        except (ValueError, KeyError, TypeError):
            return text
    for pattern, code in _LEGACY:
        match = pattern.match(text)
        if match:
            return _format(code, match.groupdict())
    return text
