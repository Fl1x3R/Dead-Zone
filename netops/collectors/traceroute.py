"""
netops/collectors/traceroute.py
========================
Побудова шляху до інтернету (F-1.5), версія 2 (етапи 1 і 3).

Алгоритм:
    1. Для кожної цілі (8.8.8.8, 1.1.1.1) паралельно: tracert -d -h 12 -w 800,
       subprocess.run(timeout=25, CREATE_NO_WINDOW). Вивід читається як байти
       (latin-1), IP/RTT парсяться без прив'язки до локалі Windows.
    2. Хопи без відповіді між реальними хопами зберігаються як вузли-заглушки
       "Hop N: немає відповіді" - ланцюг не обривається.
    3. Зворотний DNS для хопів та ASN/країна для публічних IP (ip-api.com,
       кеш у SQLite netops.db, не частіше 40 запитів/хв).
    4. Сигнали: paths_ready(dict[target -> list[Node]]) і hops_ready(list[Node])
       (лише шлях до першої цілі, для сумісності).
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import sqlite3
import subprocess
import threading
import time
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed, wait
from contextlib import closing
from pathlib import Path
from typing import Deque, Dict, List, Optional, Sequence

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.collectors.lan_scan import resolve_hostnames
from netops.core.models import HOP_NO_RESPONSE, Node, NodeState, NodeType
from netops.core.packet_bus import SELF, emit_packet
from netops.core.paths import cache_dir

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

_HOP_RE = re.compile(r"^\s*(\d{1,3})\s+(.*)$")


# ---------------------------------------------------------------------------
# Парсинг виводу tracert (не залежить від мови Windows)
# ---------------------------------------------------------------------------

def _parse_tracert_line(line: str) -> Optional[dict]:
    """
    Розібрати рядок tracert -d.

    Повертає {"hop": int, "ip": str|None, "rtt_ms": float|None, "loss_pct": float}
    або None, якщо це не рядок хопу. Рядок без IP, але із "*" - хоп без відповіді.
    """
    m = _HOP_RE.match(line)
    if not m:
        return None
    hop = int(m.group(1))
    rest = m.group(2)
    found = _find_ip(rest)

    if found is None:
        stars = rest.count("*")
        if stars == 0:
            return None  # обрізаний/службовий рядок
        return {"hop": hop, "ip": None, "rtt_ms": None, "loss_pct": 100.0}

    ip, start = found
    probes = rest[:start]                      # "12 ms  <1 ms  *" - до IP
    rtts = [int(x) for x in re.findall(r"\d+", probes)]
    stars = min(probes.count("*"), 3)
    sent = max(len(rtts) + stars, 1)
    return {
        "hop": hop,
        "ip": ip,
        "rtt_ms": sum(rtts) / len(rtts) if rtts else None,
        "loss_pct": stars / sent * 100.0,
    }


def _find_ip(rest: str) -> Optional[tuple]:
    """Перша IPv4- або IPv6-адреса в рядку хопу: (ip, позиція) або None. Зона «%12» відкидається."""
    for tok in re.finditer(r"\S+", rest):
        text = tok.group(0).strip("[]()")
        if "." not in text and ":" not in text:
            continue
        try:
            addr = ipaddress.ip_address(text.split("%")[0])
        except ValueError:
            continue
        return str(addr), tok.start()
    return None


def _is_public(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# ASN / країна (ip-api.com) з кешем у SQLite
# ---------------------------------------------------------------------------

class GeoAsnResolver:
    """
    ASN і країна для публічних IP. Кеш - таблиця geo_cache у netops.db (TTL 30 діб).
    Ліміт - max_per_minute запитів/хв; понад ліміт lookup() повертає None без
    очікування (значення підтягнеться наступним циклом traceroute).
    """

    URL = "http://ip-api.com/json/{ip}?fields=status,country,countryCode,as,asname"

    def __init__(self, db_path: Optional[Path] = None, max_per_minute: int = 40,
                 ttl_days: int = 30) -> None:
        self._db_path = Path(db_path) if db_path else cache_dir() / "netops.db"
        self._max = max_per_minute
        self._ttl = ttl_days * 86400
        self._stamps: Deque[float] = deque()
        self._lock = threading.Lock()
        try:
            with closing(sqlite3.connect(str(self._db_path), timeout=5)) as db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS geo_cache ("
                    "ip TEXT PRIMARY KEY, asn TEXT, as_name TEXT, "
                    "country TEXT, country_code TEXT, fetched REAL)"
                )
                db.commit()
        except sqlite3.Error as exc:
            logger.warning("GeoAsnResolver: БД недоступна: %s", exc)

    def _cached(self, ip: str) -> Optional[Dict[str, str]]:
        try:
            with closing(sqlite3.connect(str(self._db_path), timeout=5)) as db:
                row = db.execute(
                    "SELECT asn, as_name, country, country_code, fetched FROM geo_cache WHERE ip=?",
                    (ip,),
                ).fetchone()
        except sqlite3.Error:
            return None
        if not row or time.time() - (row[4] or 0) > self._ttl:
            return None
        return {"asn": row[0] or "", "as_name": row[1] or "",
                "country": row[2] or "", "country_code": row[3] or ""}

    def _store(self, ip: str, data: Dict[str, str]) -> None:
        try:
            with closing(sqlite3.connect(str(self._db_path), timeout=5)) as db:
                db.execute(
                    "INSERT OR REPLACE INTO geo_cache VALUES (?,?,?,?,?,?)",
                    (ip, data["asn"], data["as_name"], data["country"],
                     data["country_code"], time.time()),
                )
                db.commit()
        except sqlite3.Error as exc:
            logger.warning("GeoAsnResolver: запис у кеш не вдався: %s", exc)

    def _acquire_slot(self) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._stamps and now - self._stamps[0] > 60.0:
                self._stamps.popleft()
            if len(self._stamps) >= self._max:
                return False
            self._stamps.append(now)
            return True

    def lookup(self, ip: str) -> Optional[Dict[str, str]]:
        """{"asn","as_name","country","country_code"} або None (не публічний/ліміт/збій)."""
        if not _is_public(ip):
            return None
        cached = self._cached(ip)
        if cached is not None:
            return cached
        if not self._acquire_slot():
            logger.debug("GeoAsnResolver: ліміт запитів, %s пізніше", ip)
            return None
        try:
            req = urllib.request.Request(self.URL.format(ip=ip), headers={"User-Agent": "NetOpsDashboard/1.0"})
            with urllib.request.urlopen(req, timeout=3) as resp:
                payload = json.loads(resp.read(8192).decode("utf-8", errors="ignore"))
        except Exception as exc:  # мережа/JSON: не кешуємо, спробуємо пізніше
            logger.debug("GeoAsnResolver: %s: %s", ip, exc)
            return None
        if payload.get("status") != "success":
            data = {"asn": "", "as_name": "", "country": "", "country_code": ""}
        else:
            as_field = str(payload.get("as", ""))
            data = {
                "asn": as_field.split(" ")[0] if as_field else "",
                "as_name": str(payload.get("asname", "")),
                "country": str(payload.get("country", "")),
                "country_code": str(payload.get("countryCode", "")),
            }
        self._store(ip, data)
        return data


# ---------------------------------------------------------------------------
# Запуск tracert
# ---------------------------------------------------------------------------

def _enrich(ips: List[str], geo: Optional[GeoAsnResolver]) -> tuple:
    """Імена (DNS) і ASN/країни для хопів. Повертає (names, geos)."""
    names = resolve_hostnames(ips, workers=8, budget_s=1.5)
    geos: Dict[str, Dict[str, str]] = {}
    if geo is not None:
        public = [ip for ip in ips if _is_public(ip)]
        if public:
            pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="geo")
            try:
                futs = {pool.submit(geo.lookup, ip): ip for ip in public}
                done, _pending = wait(futs, timeout=2.0)
                for fut in done:
                    try:
                        data = fut.result()
                    except Exception:
                        data = None
                    if data:
                        geos[futs[fut]] = data
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
    return names, geos


def run_traceroute(
    target: str,
    max_hops: int = 12,
    timeout_ms: int = 800,
    run_timeout_s: float = 25.0,
    geo: Optional[GeoAsnResolver] = None,
) -> List[Node]:
    """
    Запустити tracert і повернути вузли-хопи (з заглушками для хопів без відповіді).

    Хопи без відповіді після останнього реального хопа відкидаються (шлях
    невідомий). Якщо жодного реального хопа немає - повертається [].
    """
    cmd = ["tracert", "-d", "-h", str(max_hops), "-w", str(timeout_ms), target]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=run_timeout_s,
                              creationflags=_CREATE_NO_WINDOW)
        raw = proc.stdout or b""
    except subprocess.TimeoutExpired as exc:
        logger.warning("TracerouteCollector: tracert до %s перервано за %.0f с, беремо частковий вивід",
                       target, run_timeout_s)
        raw = exc.stdout if isinstance(exc.stdout, (bytes, bytearray)) else b""
    except FileNotFoundError:
        logger.error("TracerouteCollector: tracert не знайдено")
        return []
    except (OSError, subprocess.SubprocessError) as exc:
        logger.error("TracerouteCollector: помилка запуску tracert: %s", exc)
        return []

    text = bytes(raw).decode("latin-1", errors="ignore")
    by_hop: Dict[int, dict] = {}
    for line in text.splitlines():
        parsed = _parse_tracert_line(line)
        if parsed is not None:
            by_hop[parsed["hop"]] = parsed

    last_real = max((h for h, p in by_hop.items() if p["ip"]), default=0)
    if last_real == 0:
        logger.warning("TracerouteCollector: немає жодної відповіді на шляху до %s", target)
        return []

    real_ips = [by_hop[h]["ip"] for h in range(1, last_real + 1) if by_hop.get(h, {}).get("ip")]
    names, geos = _enrich(real_ips, geo)

    now = time.time()
    nodes: List[Node] = []
    for n in range(1, last_real + 1):
        p = by_hop.get(n)
        node_type = NodeType.ROUTER if n == 1 else NodeType.HOP
        if p is None or not p["ip"]:
            nodes.append(Node(
                id=f"timeout:{n}",
                node_type=node_type,
                hostname=HOP_NO_RESPONSE.format(n=n),
                state=NodeState.UNKNOWN,
                last_seen=now,
                extra={"hop": n, "rtt_ms": None, "loss_pct": 100.0,
                       "target": target, "timed_out": True},
            ))
            continue
        ip = p["ip"]
        g = geos.get(ip, {})
        nodes.append(Node(
            id=ip,
            node_type=node_type,
            ip=ip,
            hostname=names.get(ip),
            state=NodeState.ONLINE,
            last_seen=now,
            extra={
                "hop": n, "rtt_ms": p["rtt_ms"], "loss_pct": p["loss_pct"], "target": target,
                "asn": g.get("asn", ""), "as_name": g.get("as_name", ""),
                "country": g.get("country", ""), "country_code": g.get("country_code", ""),
            },
        ))
    return nodes


class TracerouteCollector(BaseCollector):
    """
    Трасування до кількох цілей паралельно.

    Сигнали:
        paths_ready(dict[str, list[Node]]) - {ціль: хопи}; граф об'єднує спільні хопи в дерево
        hops_ready(list[Node])             - шлях до першої цілі (сумісність зі старим кодом;
                                             підключайте лише один із двох сигналів)
    """

    hops_ready: Signal = Signal(object)   # list[Node]
    paths_ready: Signal = Signal(object)  # dict[str, list[Node]]

    def __init__(
        self,
        target: str = "8.8.8.8",
        max_hops: int = 12,
        interval_s: float = 300.0,
        targets: Optional[Sequence[str]] = None,
        timeout_ms: int = 800,
        run_timeout_s: float = 25.0,
        db_path: Optional[Path] = None,
        parent=None,
    ) -> None:
        super().__init__(interval_s=interval_s, parent=parent)
        self.targets: List[str] = list(dict.fromkeys(targets or [target, "1.1.1.1"]))
        self.target = self.targets[0]
        self.max_hops = max_hops
        self.timeout_ms = timeout_ms
        self.run_timeout_s = run_timeout_s
        self._geo = GeoAsnResolver(db_path)

    def set_targets(self, targets: Sequence[str]) -> None:
        """Нові цілі з наступного циклу (IPv6-only мережа - адреси IPv6)."""
        new = list(dict.fromkeys(targets))
        if new:
            self.targets, self.target = new, new[0]

    def collect(self) -> None:
        """Запустити tracert до всіх цілей паралельно та емітувати результати."""
        started = time.monotonic()
        logger.info("TracerouteCollector: трасування до %s", ", ".join(self.targets))
        paths: Dict[str, List[Node]] = {}
        with ThreadPoolExecutor(max_workers=len(self.targets), thread_name_prefix="tracert") as pool:
            futs = {
                pool.submit(run_traceroute, t, self.max_hops, self.timeout_ms,
                            self.run_timeout_s, self._geo): t
                for t in self.targets
            }
            for fut in as_completed(futs):
                target = futs[fut]
                try:
                    nodes = fut.result()
                except Exception:
                    logger.exception("TracerouteCollector: збій для %s", target)
                    nodes = []
                if nodes:
                    paths[target] = nodes

        if not paths:
            logger.warning("TracerouteCollector: хопи не знайдено")
            return
        for nodes in paths.values():          # проба до кожного хопа: запит і відповідь (ICMP/TTL)
            for hop in nodes:
                if hop.ip:
                    emit_packet(SELF, hop.ip, "tracert", 74)
                    emit_packet(hop.ip, SELF, "tracert", 74)
        ordered = {t: paths[t] for t in self.targets if t in paths}
        self.paths_ready.emit(ordered)
        self.hops_ready.emit(next(iter(ordered.values())))
        logger.info("TracerouteCollector: %d шляхів за %.1f с", len(ordered), time.monotonic() - started)
