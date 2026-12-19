"""
core/feedback.py
================
Зв'язок з розробником (0.6.0 beta): звіт про проблему, пропозицію чи питання.

Програма нічого не надсилає сама. Вона складає лист (тема й текст) і відкриває його в поштовій програмі
користувача (mailto:) або в Gmail у браузері; користувач бачить увесь текст і сам натискає «Надіслати».
Технічні відомості додаються лише за згодою (прапорець у вікні) і не містять IP- чи MAC-адрес, імен
пристроїв, назв мереж і паролів: лише версії, тип підключення, стан драйвера роутера й кількість пристроїв.
"""

from __future__ import annotations

import platform
import re
import sys
from dataclasses import dataclass, field
from typing import List
from urllib.parse import quote, urlencode

import netops

SUPPORT_EMAIL = "deadzone.appeal@gmail.com"

# Типи звернень: код -> англійський підпис для теми (тема листа однакова для всіх мов - зручно сортувати)
KIND_SUBJECT = {"bug": "Bug report", "idea": "Suggestion", "question": "Question"}

# Деякі поштові програми обрізають надто довгі посилання mailto - текст листа обмежено
MAX_BODY = 1800

_MAC_RE = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def scrub(text: str) -> str:
    """Прибрати з технічних рядків MAC- та IPv4-адреси (вони можуть потрапити з повідомлень драйверів)."""
    return _IPV4_RE.sub("<ip>", _MAC_RE.sub("<mac>", text or ""))


@dataclass
class Diagnostics:
    """Технічні відомості для звіту - лише те, що не ідентифікує мережу користувача."""
    language: str = ""
    connection: str = ""              # «Ethernet», «Wi-Fi, лімітне» тощо
    router_method: str = ""           # upnp / snmp / http_api / ""
    driver_status: List[str] = field(default_factory=list)
    devices: int = -1                 # -1 - невідомо

    def lines(self) -> List[str]:
        result = [
            f"Dead Zone {getattr(netops, '__version__', '?')}",
            f"Windows: {platform.release()} ({platform.version()})" if sys.platform == "win32"
            else f"OS: {platform.platform()}",
            f"Python: {platform.python_version()}",
            f"Language: {self.language or '-'}",
            f"Connection: {scrub(self.connection) or '-'}",
            f"Router method: {self.router_method or '-'}",
        ]
        if self.devices >= 0:
            result.append(f"Devices online: {self.devices}")
        for line in self.driver_status[:6]:
            result.append(f"Driver: {scrub(line)}")
        return result


def build_subject(kind: str) -> str:
    return f"[Dead Zone {getattr(netops, '__version__', '?')}] {KIND_SUBJECT.get(kind, KIND_SUBJECT['bug'])}"


def build_body(message: str, diagnostics: Diagnostics = None, technical_title: str = "Technical details") -> str:
    """Текст листа: повідомлення користувача і (за згодою) технічні відомості, не довше MAX_BODY."""
    body = (message or "").strip()
    if diagnostics is not None:
        body += f"\n\n--- {technical_title} ---\n" + "\n".join(diagnostics.lines())
    if len(body) > MAX_BODY:
        body = body[:MAX_BODY - 1] + "…"
    return body


def mailto_url(subject: str, body: str, to: str = SUPPORT_EMAIL) -> str:
    """mailto: з темою й текстом (кодування за RFC 6068: пробіл - %20, рядки - %0D%0A)."""
    text = body.replace("\r\n", "\n").replace("\n", "\r\n")
    return f"mailto:{to}?subject={quote(subject, safe='')}&body={quote(text, safe='')}"


def gmail_url(subject: str, body: str, to: str = SUPPORT_EMAIL) -> str:
    """Вікно нового листа Gmail у браузері (для тих, у кого немає поштової програми)."""
    return "https://mail.google.com/mail/?" + urlencode({"view": "cm", "fs": "1", "to": to, "su": subject,
                                                         "body": body})
