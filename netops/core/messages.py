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
    "ev_speed": N_("Measured link capacity: {mbps} Mbps"),
    "ev_link_ok": N_("Link {id}: load back to normal ({util}%)"),
    "ev_link_warn": N_("Link {id}: utilization {util}% > {thr}%"),
    "ev_link_crit": N_("Link {id}: CRITICAL utilization {util}% > {thr}%"),
    "ev_link_down": N_("Link {id}: no connectivity"),
    "ev_node_online": N_("Node {name} appeared on the network"),
    "ev_node_offline": N_("Node {name} is unreachable"),
    "ev_node_unknown": N_("Node {name}: state unknown"),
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
