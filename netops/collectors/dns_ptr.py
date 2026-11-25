"""
collectors/dns_ptr.py
=====================
Зворотний DNS (PTR) напряму до DNS-сервера роутера (UDP/53).

Роутер (dnsmasq, Keenetic, OpenWrt тощо) знає імена пристроїв з DHCP-оренд,
тому його відповідь часто точніша, ніж системний резолв (який для LAN-IP
часто нічого не повертає). Пакет будується вручну, без сторонніх бібліотек.
"""
from __future__ import annotations

import os
import socket
import struct
from typing import Optional, Tuple


def _encode_name(name: str) -> bytes:
    out = b""
    for label in name.split("."):
        if not label:
            continue
        raw = label.encode("ascii", errors="ignore")[:63]
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def _read_name(data: bytes, offset: int) -> Tuple[str, int]:
    """Прочитати DNS-ім'я (з підтримкою стиснення). Повертає (ім'я, наступний offset)."""
    labels = []
    end: Optional[int] = None
    for _ in range(64):  # захист від циклічних вказівників
        if offset >= len(data):
            break
        length = data[offset]
        if length & 0xC0 == 0xC0:
            if end is None:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | data[offset + 1]
            continue
        if length == 0:
            if end is None:
                end = offset + 1
            break
        labels.append(data[offset + 1: offset + 1 + length].decode("utf-8", errors="ignore"))
        offset += 1 + length
    return ".".join(labels), (end if end is not None else offset)


def ptr_lookup(ip: str, server: str, timeout: float = 1.0) -> Optional[str]:
    """
    Коротке ім'я (до першої крапки) для IPv4 через PTR-запит до server.
    Повертає None, якщо сервер не відповів, відповів помилкою або імені немає.
    """
    if not ip or not server:
        return None
    try:
        reverse = ".".join(reversed(ip.split("."))) + ".in-addr.arpa"
    except ValueError:
        return None

    tid = os.urandom(2)
    query = (
        tid
        + b"\x01\x00"                 # стандартний запит, recursion desired
        + b"\x00\x01"                 # 1 питання
        + b"\x00\x00\x00\x00\x00\x00"  # відповідей/авторитетних/додаткових: 0
        + _encode_name(reverse)
        + b"\x00\x0c"                 # тип PTR
        + b"\x00\x01"                 # клас IN
    )
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(query, (server, 53))
            data, _addr = sock.recvfrom(2048)
    except OSError:
        return None

    if len(data) < 12 or data[:2] != tid or (data[3] & 0x0F) != 0:
        return None  # помилка DNS (NXDOMAIN тощо) або чужа відповідь

    qdcount, ancount = struct.unpack(">HH", data[4:8])
    offset = 12
    for _ in range(qdcount):
        _name, offset = _read_name(data, offset)
        offset += 4  # тип + клас

    for _ in range(ancount):
        _name, offset = _read_name(data, offset)
        if offset + 10 > len(data):
            return None
        rtype, _rclass, _ttl, rdlen = struct.unpack(">HHIH", data[offset:offset + 10])
        offset += 10
        if rtype == 12:  # PTR
            target, _ = _read_name(data, offset)
            short = target.split(".")[0].strip()
            return short or None
        offset += rdlen
    return None
