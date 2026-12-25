"""
collectors/watch.py
===================
Стеження за вибраними пристроями (версія 0.7.0): частий ping лише до них.

Окремо від PingCollector: пристрої перевіряються паралельно й коротше (3 пакети, відповідь чекаємо 1 с),
тож один вимкнений принтер не затримує вимірювання шлюзу й інтернету. Цілі - {MAC: IP}; сам колектор
нічого не шукає.

Пристрій є в мережі, якщо відповів на ping або на ARP з тим самим MAC. ARP потрібен для пристроїв, які
мовчать на ping (брандмауер Windows, частина телефонів). Втрати для пристрою, який ще жодного разу не
відповів на ping, не рахуються: це не втрати, а заборонений ping.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, Optional, Set

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.collectors.lan_scan import _send_arp
from netops.collectors.ping import PingCollector
from netops.core.models import Metric
from netops.core.packet_bus import SELF, emit_packet

_COUNT = 3
_TIMEOUT_MS = 1000


@dataclass
class WatchResult:
    """Одна перевірка пристрою."""
    mac: str
    reachable: bool
    metric: Optional[Metric] = None     # None - пристрій не відповідає на ping взагалі, вимірів немає
    isolated: bool = False              # не знайдено й роутера: від мережі відрізано цей ПК, а не пристрій


class WatchCollector(PingCollector):
    """Паралельний ping пристроїв, за якими стежать. result_ready(WatchResult) - по одному на пристрій."""

    result_ready: Signal = Signal(object)

    def __init__(self, interval_s: float = 10.0, parent=None) -> None:
        super().__init__(targets={}, count=_COUNT, interval_s=interval_s, parent=parent)
        self.timeout_ms = _TIMEOUT_MS
        self._period_s = interval_s
        self._replied: Set[str] = set()       # хто хоч раз відповів на ping
        self.gateway: Callable[[], str] = lambda: ""      # адреса роутера, щоб відрізнити обрив у самого ПК

    def start_collecting(self) -> None:
        BaseCollector.start_collecting(self)  # без автоматичного вибору цілей

    def set_watch(self, targets: Dict[str, str], replied: Iterable[str] = ()) -> None:
        """Нові цілі {MAC: IP}; replied - пристрої, які вже відповідали на ping у попередніх сеансах."""
        self._replied.update(replied)
        added = set(targets) - set(self._targets)
        self.set_targets(targets)
        if added and self.collecting:
            self.trigger_now()                # перший вимір - одразу, а не через інтервал

    def collect(self) -> None:
        started = time.monotonic()
        targets = dict(self._targets)
        self.interval_s = self._period_s
        if not targets:
            return
        isolated: Optional[bool] = None
        with ThreadPoolExecutor(max_workers=len(targets), thread_name_prefix="watch") as pool:
            for future in as_completed([pool.submit(self._check, mac, ip) for mac, ip in targets.items()]):
                result = future.result()
                if not result.reachable:
                    if isolated is None:
                        isolated = self._is_isolated()
                    result.isolated = isolated
                if self._running and result.mac in self._targets:
                    self.result_ready.emit(result)
        # Період рахується від початку до початку: один мовчазний пристрій не сповільнює решту
        self.interval_s = max(1.0, self._period_s - (time.monotonic() - started))

    def _is_isolated(self) -> bool:
        """Роутера не чути ні через ARP, ні через ping (самого ping замало: частина роутерів його не дозволяє)."""
        gateway = self.gateway()
        return bool(gateway) and not _send_arp(gateway) and not self._ping(gateway)[2]

    def _check(self, mac: str, ip: str) -> WatchResult:
        if not ip:
            return WatchResult(mac, False)    # його адресу вже має інший пристрій
        rtt_ms, loss_pct, rtts = self._ping(ip)
        for _i in range(self.count):
            emit_packet(SELF, ip, "icmp", 74)
        for _i in rtts:
            emit_packet(ip, SELF, "icmp", 74)
        if rtts:
            self._replied.add(mac)
        reachable = bool(rtts) or (self._running and _send_arp(ip) == mac)
        metric = None
        if mac in self._replied:
            metric = Metric(id=f"ping:{mac}", ts=time.time(), rtt_ms=rtt_ms, loss_pct=loss_pct,
                            jitter_ms=self._update_jitter(mac, rtt_ms, rtts))
        return WatchResult(mac, reachable, metric)
