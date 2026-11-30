"""
collectors/dns_check.py
=======================
Час відповіді DNS (версія 0.5.0): DNS роутера проти 1.1.1.1 і 8.8.8.8. Власний UDP-запит через
``socket`` (без додаткових пакетів): один A-запит, перевіряється ідентифікатор і прапорець відповіді.
"""

from __future__ import annotations

import logging
import random
import socket
import struct
import time
from statistics import median
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector

logger = logging.getLogger(__name__)

PUBLIC_SERVERS = ("1.1.1.1", "8.8.8.8")
_NAMES = ("www.google.com", "www.microsoft.com", "www.cloudflare.com")
SLOW_FACTOR = 2.0
SLOW_EXTRA_MS = 20.0


def build_query(name: str, txid: int) -> bytes:
    header = struct.pack(">HHHHHH", txid, 0x0100, 1, 0, 0, 0)          # RD=1, один запит
    question = b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.split(".")) + b"\x00"
    return header + question + struct.pack(">HH", 1, 1)               # A, IN


def query_ms(server: str, name: str, timeout: float = 1.5, port: int = 53) -> Optional[float]:
    """Мілісекунди до коректної відповіді сервера або None (тайм-аут, збій, чужа відповідь)."""
    txid = random.randint(1, 0xFFFF)
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            started = time.perf_counter()
            sock.connect((server, port))                     # приймаються лише відповіді цього сервера
            sock.send(build_query(name, txid))
            deadline = started + timeout
            while True:
                data = sock.recv(512)
                if len(data) >= 12:
                    got, flags = struct.unpack(">HH", data[:4])
                    if got == txid and flags & 0x8000:
                        return (time.perf_counter() - started) * 1000.0
                if time.perf_counter() > deadline:
                    return None
    except OSError as exc:
        logger.debug("DNS %s: %s", server, exc)
        return None


def measure(router: Optional[str], servers=PUBLIC_SERVERS,
            query: Callable[[str, str], Optional[float]] = query_ms) -> Dict[str, Optional[float]]:
    """{адреса: медіана мс або None} для DNS роутера й публічних серверів."""
    result: Dict[str, Optional[float]] = {}
    for server in ([router] if router else []) + list(servers):
        times: List[float] = []
        for name in _NAMES:
            ms = query(server, name)
            if ms is not None:
                times.append(ms)
        result[server] = median(times) if times else None
    return result


def recommend(router: Optional[str], results: Dict[str, Optional[float]]) -> List[str]:
    from netops.i18n import _

    if not router or router not in results:
        return []
    public = {s: ms for s, ms in results.items() if s != router and ms is not None}
    if not public:
        return []
    best_server, best = min(public.items(), key=lambda kv: kv[1])
    own = results[router]
    if own is None:
        return [_("The router DNS ({router}) does not answer, but {server} does in {ms} ms. Set {server} as "
                  "the DNS server in the router or Windows settings.").format(
            router=router, server=best_server, ms=f"{best:.0f}")]
    if own > best * SLOW_FACTOR and own - best > SLOW_EXTRA_MS:
        return [_("The router DNS answers in {own} ms, while {server} answers in {ms} ms. Switching DNS to "
                  "{server} would speed up opening websites.").format(
            own=f"{own:.0f}", server=best_server, ms=f"{best:.0f}")]
    return []


class DnsCollector(BaseCollector):
    """Раз на interval_s вимірює DNS. updated(dict): {"router": адреса, "results": {...}}."""

    updated: Signal = Signal(object)

    def __init__(self, router: Callable[[], Optional[str]], interval_s: float = 3600.0,
                 query=query_ms, parent=None) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self._router = router
        self._query = query

    def poll_once(self) -> dict:
        router = self._router()
        return {"router": router, "results": measure(router, query=self._query)}

    def collect(self) -> None:
        self.updated.emit(self.poll_once())
