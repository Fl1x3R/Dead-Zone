"""
analysis/device_stats.py
========================
Показники одного пристрою за проміжок (сторінка пристрою, версія 0.7.0): затримка, втрати, доступність,
трафік і події. Лише читання БД - без інтерфейсу.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from netops.analysis.graph import NetworkGraph
from netops.core.database import Database
from netops.core.models import Event


@dataclass
class DeviceStats:
    since: float
    until: float
    points: List[Tuple[float, Optional[float], Optional[float]]] = field(default_factory=list)  # (час, RTT, втрати)
    rtt_avg: Optional[float] = None
    rtt_max: Optional[float] = None
    loss_avg: Optional[float] = None
    monitored: List[Tuple[float, float]] = field(default_factory=list)   # коли програма працювала
    online: List[Tuple[float, float]] = field(default_factory=list)      # коли пристрій був у мережі
    traffic: List[Tuple[float, int, int]] = field(default_factory=list)  # (година, rx, tx) байтів
    events: List[Event] = field(default_factory=list)

    @property
    def online_s(self) -> float:
        return sum(end - start for start, end in self.online)

    @property
    def monitored_s(self) -> float:
        return sum(end - start for start, end in self.monitored)

    @property
    def availability(self) -> Optional[float]:
        """Частка часу в мережі, % від часу, коли програма стежила за мережею. None - не стежила."""
        total = self.monitored_s
        return min(100.0, 100.0 * self.online_s / total) if total > 0 else None


def metric_id(graph: NetworkGraph, node_id: str) -> str:
    """Під яким id зберігаються виміри ping пристрою: шлюз завжди вимірюється як ціль "gateway"."""
    if node_id == graph.gateway_id and not graph.is_watched(node_id):
        return "ping:gateway"
    return f"ping:{node_id}"


def device_stats(db: Database, graph: NetworkGraph, node_id: str, since: float, until: Optional[float] = None,
                 bucket_s: float = 60.0) -> DeviceStats:
    until = time.time() if until is None else until
    stats = DeviceStats(since=since, until=until)
    key = metric_id(graph, node_id)

    rows = db.get_aggregated_metrics(key, since, bucket_s, until)
    stats.points = [(max(since, r["bucket"]), r["avg_rtt"], r["avg_loss"]) for r in rows]
    summary = db.metric_summary(key, since, until)
    if summary["count"]:
        stats.rtt_avg, stats.loss_avg = summary["rtt"], summary["loss"]
        stats.rtt_max = max((r["max_rtt"] for r in rows if r["max_rtt"] is not None), default=None)

    stats.monitored = db.monitored_intervals(since, until)
    for start, end in db.presence_intervals(node_id, since):
        start, end = max(start, since), min(until if end is None else end, until)
        if end > start:
            stats.online.append((start, end))

    stats.traffic = db.client_traffic_hours(node_id, since, until)
    stats.events = db.get_events(since_ts=since, obj_id=node_id, limit=500, until_ts=until)
    return stats
