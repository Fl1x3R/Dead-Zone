"""
collectors/traceroute.py
========================
Побудова шляху до інтернету (F-1.5). Реалізовано на тижні 3.

Алгоритм:
    1. Запустити системний tracert (Windows) з обмеженням хопів та таймаутом.
    2. Розпарсити вивід: витягти номер хопу, IP та RTT.
    3. Для кожного IP виконати зворотній DNS-резолв.
    4. Побудувати список Node(type=HOP) з IP, hostname, RTT у extra.
    5. Перший хоп — шлюз (NodeType.ROUTER), останній — інтернет-вузол.
    6. Емітувати сигнал hops_ready(list[Node]).
"""
from __future__ import annotations

import logging
import re
import socket
import subprocess
import time
from typing import List, Optional

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.core.models import Node, NodeState, NodeType

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

# Патерн рядка tracert:  "  3    12 ms    11 ms    12 ms  8.8.8.8"
#                або:    "  2     *        *        *     Request timed out."
_HOP_PATTERN = re.compile(
    r"^\s*(\d+)"             # № хопу
    r"(?:\s+(?:(\d+)\s*ms|\*)){3}"  # 3 RTT (ms або *)
    r"\s+(.+)$"              # IP або "Request timed out."
)

# Спрощений варіант: витягти IP і RTT з рядка
_IP_PATTERN  = re.compile(r"(\d+\.\d+\.\d+\.\d+)")
_RTT_PATTERN = re.compile(r"(\d+)\s*ms")


def _parse_tracert_line(line: str) -> Optional[dict]:
    """
    Розпарсити один рядок tracert.

    Повертає dict з ключами: hop, ip, rtt_ms (середнє або None).
    """
    stripped = line.strip()
    if not stripped:
        return None

    # Витягти номер хопу
    hop_m = re.match(r"^(\d+)", stripped)
    if not hop_m:
        return None
    hop = int(hop_m.group(1))

    # Витягти IP
    ip_m = _IP_PATTERN.search(stripped)
    ip = ip_m.group(1) if ip_m else None

    # Витягти RTT (середнє з наявних вимірів)
    rtts = [int(m) for m in _RTT_PATTERN.findall(stripped)]
    rtt_ms = sum(rtts) / len(rtts) if rtts else None

    if ip is None:
        return None  # "Request timed out." без IP — пропускаємо

    return {"hop": hop, "ip": ip, "rtt_ms": rtt_ms}


def _resolve_hostname(ip: str, timeout: float = 1.0) -> Optional[str]:
    """Зворотній DNS-резолв з таймаутом."""
    import threading
    result: List[Optional[str]] = [None]

    def _resolve():
        try:
            name = socket.getfqdn(ip)
            if name and name != ip:
                result[0] = name
        except Exception:
            pass

    t = threading.Thread(target=_resolve, daemon=True)
    t.start()
    t.join(timeout=timeout)
    return result[0]


def run_traceroute(target: str, max_hops: int = 20, timeout_ms: int = 3000) -> List[Node]:
    """
    Запустити tracert та повернути список вузлів-хопів.

    Args:
        target:     IP або hostname призначення (наприклад, '8.8.8.8').
        max_hops:   Максимальна кількість хопів (ключ -h).
        timeout_ms: Таймаут очікування відповіді у мс (ключ -w).

    Returns:
        Список Node(node_type=HOP або ROUTER для першого хопу).
    """
    try:
        out = subprocess.check_output(
            ["tracert", "-d", "-h", str(max_hops), "-w", str(timeout_ms), target],
            text=True,
            encoding="cp866",
            errors="ignore",
            creationflags=_CREATE_NO_WINDOW,
            timeout=max_hops * (timeout_ms / 1000 * 3 + 2),
        )
    except subprocess.TimeoutExpired:
        logger.warning("TracerouteCollector: tracert timeout для %s", target)
        return []
    except FileNotFoundError:
        # tracert може бути недоступний
        logger.error("TracerouteCollector: tracert не знайдено")
        return []
    except Exception as exc:
        logger.error("TracerouteCollector: помилка запуску tracert: %s", exc)
        return []

    nodes: List[Node] = []
    for line in out.splitlines():
        parsed = _parse_tracert_line(line)
        if parsed is None:
            # Keep timeout hops in sequence. Dropping them makes the GUI draw
            # a misleading direct connection across an unknown part of path.
            hop_match = re.match(r"^\s*(\d+)\s+", line)
            if hop_match and "*" in line:
                hop_n = int(hop_match.group(1))
                nodes.append(Node(
                    id=f"timeout:{hop_n}",
                    node_type=NodeType.ROUTER if hop_n == 1 else NodeType.HOP,
                    hostname=f"Хоп {hop_n}: тайм-аут",
                    state=NodeState.UNKNOWN,
                    last_seen=time.time(),
                    extra={"hop": hop_n, "rtt_ms": None, "target": target, "timed_out": True},
                ))
            continue

        hop_n = parsed["hop"]
        ip    = parsed["ip"]
        rtt   = parsed["rtt_ms"]

        # DNS-резолв
        hostname = _resolve_hostname(ip, timeout=1.0)

        # Перший хоп — зазвичай шлюз/роутер
        node_type = NodeType.ROUTER if hop_n == 1 else NodeType.HOP

        node = Node(
            id=ip,
            node_type=node_type,
            ip=ip,
            hostname=hostname,
            state=NodeState.ONLINE,
            last_seen=time.time(),
            extra={
                "hop": hop_n,
                "rtt_ms": rtt,
                "target": target,
            },
        )
        nodes.append(node)

    return nodes


class TracerouteCollector(BaseCollector):
    """
    Трасування маршруту до цільового хоста.

    Хопи стають вузлами Node типу HOP (або ROUTER для першого).
    Сигнали:
        hops_ready(list[Node]) — список вузлів-хопів
    """

    hops_ready: Signal = Signal(object)  # list[Node]

    def __init__(
        self,
        target: str = "8.8.8.8",
        max_hops: int = 20,
        interval_s: float = 300.0,
        parent=None,
    ) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.target   = target
        self.max_hops = max_hops

    def collect(self) -> None:
        """Запустити tracert та емітувати результати."""
        logger.info("TracerouteCollector: трасування до %s", self.target)
        nodes = run_traceroute(self.target, max_hops=self.max_hops)
        if nodes:
            self.hops_ready.emit(nodes)
            logger.info("TracerouteCollector: знайдено %d хопів", len(nodes))
        else:
            logger.warning("TracerouteCollector: хопи не знайдено")
