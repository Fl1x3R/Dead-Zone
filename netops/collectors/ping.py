"""
collectors/ping.py
==================
Колектор RTT / jitter / packet loss (F-1.3).
Тиждень 2: повна реалізація з мульти-моніторингом та розрахунком джитеру.

Підтримує одночасний моніторинг кількох цілей:
  - Шлюз (gateway)
  - DNS (1.1.1.1)
  - Зовнішній вузол (8.8.8.8)

Jitter розраховується за RFC 3550 (середнє відхилення послідовних RTT).
"""
from __future__ import annotations

import logging
import subprocess
import re
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.core.models import Metric
from netops.core.netutil import detect_physical_gateway
from netops.core.packet_bus import SELF, emit_packet

logger = logging.getLogger(__name__)

# Кількість пакетів для кожного пінгу
_DEFAULT_COUNT = 4


# Рядок справжньої відповіді IPv4 будь-якою мовою Windows: «time=14ms TTL=118», «Zeit<1ms TTL=64».
# «Destination host unreachable» теж починається з «Reply from», і ping рахує його отриманим, але TTL там немає.
_REPLY_V4 = re.compile(r"[=<]\s*(\d+)\s*[^\s=<\d]{0,6}\s+TTL=", re.IGNORECASE)
# У відповідях IPv6 TTL не друкується - лише час (англійська, українська, російська Windows)
_REPLY_V6 = re.compile(r"(?:time|час|время)\s*[<=]\s*(\d+)\s*(?:ms|мс)", re.IGNORECASE)


@dataclass
class _TargetState:
    """Внутрішній стан для розрахунку джитеру за RFC 3550."""
    prev_rtt: Optional[float] = None
    jitter: float = 0.0


class PingCollector(BaseCollector):
    """
    Вимірює RTT, jitter та втрати пакетів до заданих хостів.

    Сигнали:
        data_ready(Metric) — метрика з rtt_ms / jitter_ms / loss_pct
    """

    data_ready: Signal = Signal(object)   # Metric

    def __init__(
        self,
        targets:    Optional[Dict[str, str]] = None,
        count:      int   = _DEFAULT_COUNT,
        interval_s: float = 5.0,
        parent=None,
    ) -> None:
        """
        Args:
            targets:    Словник {label: ip}, наприклад:
                        {"gateway": "192.168.0.1", "dns": "1.1.1.1", "external": "8.8.8.8"}
                        Якщо None — буде автоматично визначено.
            count:      Кількість пакетів ICMP за одне вимірювання.
            interval_s: Інтервал між циклами збору (секунди).
        """
        super().__init__(interval_s=interval_s, parent=parent)
        self.count = count
        self.timeout_ms = 2000                    # очікування відповіді на один пакет
        self._targets: Dict[str, str] = targets or {}
        self._states: Dict[str, _TargetState] = {}

    def start_collecting(self) -> None:
        """Перед стартом — автоматичне визначення цілей, якщо не задані."""
        if not self._targets:
            self._targets = self._auto_detect_targets()
        for label in self._targets:
            self._states.setdefault(label, _TargetState())
        logger.info(
            "PingCollector targets: %s",
            {k: v for k, v in self._targets.items()},
        )
        super().start_collecting()

    def set_targets(self, targets: Dict[str, str]) -> None:
        """
        Замінити цілі з наступного циклу (IPv6-only мережа: dns/external - адреси IPv6). Мітки лишаються
        ті самі, тож графіки й сповіщення не розриваються; джитер цілі, що змінила адресу, рахується заново.
        """
        for label, ip in targets.items():
            if self._targets.get(label) != ip:
                self._states[label] = _TargetState()
        self._targets = dict(targets)

    @property
    def targets(self) -> Dict[str, str]:
        return dict(self._targets)

    def collect(self) -> None:
        """Один цикл збору: пінг кожної цілі по черзі."""
        for label, ip in list(self._targets.items()):
            rtt_ms, loss_pct, individual_rtts = self._ping(ip)
            if self._targets.get(label) != ip:
                continue                          # поки тривав ping, ціль змінили: вимір стосується старої адреси
            # Справжні ICMP-пакети цього циклу: усі запити та стільки відповідей, скільки отримано
            for _ in range(self.count):
                emit_packet(SELF, ip, "icmp", 74)
            for _ in individual_rtts:
                emit_packet(ip, SELF, "icmp", 74)
            jitter_ms = self._update_jitter(label, rtt_ms, individual_rtts)

            metric = Metric(
                id=f"ping:{label}",
                ts=time.time(),
                rtt_ms=rtt_ms,
                jitter_ms=jitter_ms,
                loss_pct=loss_pct,
            )
            self.data_ready.emit(metric)

    # ------------------------------------------------------------------
    # Jitter calculation (RFC 3550)
    # ------------------------------------------------------------------

    def _update_jitter(
        self,
        label: str,
        avg_rtt: Optional[float],
        individual_rtts: List[float],
    ) -> Optional[float]:
        """
        Розрахунок джитеру за RFC 3550:
        J(i) = J(i-1) + (|D(i-1,i)| - J(i-1)) / 16

        Де D(i-1,i) = різниця між послідовними RTT.
        Якщо є кілька RTT з поточного пінгу, оновлюємо послідовно.
        Також враховуємо перехід між циклами (prev_rtt з минулого collect).
        """
        state = self._states.get(label)
        if state is None:
            state = _TargetState()
            self._states[label] = state

        if not individual_rtts:
            return state.jitter if state.jitter > 0 else None

        all_rtts = []
        if state.prev_rtt is not None:
            all_rtts.append(state.prev_rtt)
        all_rtts.extend(individual_rtts)

        j = state.jitter
        for i in range(1, len(all_rtts)):
            diff = abs(all_rtts[i] - all_rtts[i - 1])
            j = j + (diff - j) / 16.0

        state.jitter = j
        state.prev_rtt = individual_rtts[-1]
        return round(j, 3)

    # ------------------------------------------------------------------
    # System ping
    # ------------------------------------------------------------------

    def _ping(self, target: str) -> tuple[Optional[float], float, List[float]]:
        """
        Виконати ping через системну утиліту.

        Returns:
            (avg_rtt_ms, loss_pct, individual_rtts_ms)
        """
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            result = subprocess.run(
                ["ping", "-n", str(self.count), "-w", str(self.timeout_ms), target],
                capture_output=True, text=True, timeout=15,
                encoding="cp866", errors="ignore",
                creationflags=flags,
            )
            output = result.stdout + result.stderr

            # --- Індивідуальні RTT: лише справжні відповіді цілі ---
            found = _REPLY_V4.findall(output) or (_REPLY_V6.findall(output) if ":" in target else [])
            individual_rtts: List[float] = [float(value) for value in found][:self.count]

            # --- Парсинг середнього RTT ---
            rtt_match = re.search(
                r"(?:Середнє|Среднее)\s*=\s*(\d+)\s*мс|Average\s*=\s*(\d+)\s*ms",
                output,
                re.IGNORECASE,
            )
            rtt_ms: Optional[float] = None
            if rtt_match and individual_rtts:
                for grp in rtt_match.groups():
                    if grp is not None:
                        rtt_ms = float(grp)
                        break

            # Якщо не знайдено Average, обчислимо з індивідуальних
            if rtt_ms is None and individual_rtts:
                rtt_ms = sum(individual_rtts) / len(individual_rtts)

            # Втрати - за справжніми відповідями, а не за підсумком ping: у ньому «вузол недосяжний» - отримано
            loss_pct = round(100.0 * (1 - len(individual_rtts) / max(1, self.count)), 1)

            return rtt_ms, loss_pct, individual_rtts

        except subprocess.TimeoutExpired:
            logger.warning("PingCollector: timeout for %s", target)
            return None, 100.0, []
        except Exception as exc:
            logger.warning("PingCollector error for %s: %s", target, exc)
            return None, 100.0, []

    # ------------------------------------------------------------------
    # Auto-detect targets
    # ------------------------------------------------------------------

    @classmethod
    def _auto_detect_targets(cls) -> Dict[str, str]:
        """Автоматично визначити цілі для пінгу."""
        targets: Dict[str, str] = {}

        # 1. Шлюз (фільтруючи віртуальні адаптери)
        gw = cls._detect_physical_gateway()
        if gw:
            targets["gateway"] = gw

        # 2. DNS
        targets["dns"] = "1.1.1.1"

        # 3. Зовнішній вузол
        targets["external"] = "8.8.8.8"

        return targets

    @staticmethod
    def _detect_physical_gateway() -> Optional[str]:
        """IP фізичного шлюзу (спільна реалізація в core.netutil)."""
        return detect_physical_gateway()
