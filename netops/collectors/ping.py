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
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.core.models import Metric

logger = logging.getLogger(__name__)

# Кількість пакетів для кожного пінгу
_DEFAULT_COUNT = 4


@dataclass
class _TargetState:
    """Внутрішній стан для розрахунку джитеру за RFC 3550."""
    prev_rtt: Optional[float] = None
    jitter: float = 0.0
    rtt_history: List[float] = field(default_factory=list)


class PingCollector(BaseCollector):
    """
    Вимірює RTT, jitter та втрати пакетів до заданих хостів.

    Сигнали:
        data_ready(Metric) — метрика з rtt_ms / jitter_ms / loss_pct
    """

    data_ready: Signal = Signal(object)   # Metric

    # Відомі віртуальні адаптери, які слід ігнорувати при пошуку шлюзу
    _VIRTUAL_KEYWORDS = (
        "radmin", "hyper-v", "vethernet", "vmware", "virtualbox",
        "docker", "wsl", "loopback", "bluetooth", "teredo", "isatap",
    )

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

    def collect(self) -> None:
        """Один цикл збору: пінг кожної цілі по черзі."""
        for label, ip in self._targets.items():
            rtt_ms, loss_pct, individual_rtts = self._ping(ip)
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
                ["ping", "-n", str(self.count), "-w", "2000", target],
                capture_output=True, text=True, timeout=15,
                encoding="cp866", errors="ignore",
                creationflags=flags,
            )
            output = result.stdout + result.stderr

            # --- Парсинг індивідуальних RTT ---
            # Windows localizes ping output (English, Ukrainian, Russian).
            individual_rtts: List[float] = []
            for m in re.finditer(
                r"(?:time|час|время)\s*[<=]\s*(\d+)\s*(?:ms|мс)",
                output,
                re.IGNORECASE,
            ):
                individual_rtts.append(float(m.group(1)))

            # --- Парсинг середнього RTT ---
            rtt_match = re.search(
                r"(?:Середнє|Среднее)\s*=\s*(\d+)\s*мс|Average\s*=\s*(\d+)\s*ms",
                output,
                re.IGNORECASE,
            )
            rtt_ms: Optional[float] = None
            if rtt_match:
                for grp in rtt_match.groups():
                    if grp is not None:
                        rtt_ms = float(grp)
                        break

            # Якщо не знайдено Average, обчислимо з індивідуальних
            if rtt_ms is None and individual_rtts:
                rtt_ms = sum(individual_rtts) / len(individual_rtts)

            # --- Парсинг Loss ---
            loss_match = re.search(
                r"(\d+(?:[.,]\d+)?)%\s*(?:втрат\w*|потер\w*|loss)",
                output,
                re.IGNORECASE,
            )
            loss_pct = float(loss_match.group(1).replace(",", ".")) if loss_match else (
                0.0 if rtt_ms is not None else 100.0
            )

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

    @classmethod
    def _detect_physical_gateway(cls) -> Optional[str]:
        """
        Визначити IP фізичного шлюзу, ігноруючи віртуальні адаптери
        (Radmin VPN, Hyper-V, vEthernet тощо).
        """
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            out = subprocess.check_output(
                ["ipconfig", "/all"],
                text=True, encoding="cp866", errors="ignore",
                creationflags=flags,
                timeout=10,
            )
        except Exception as exc:
            logger.warning("ipconfig failed: %s", exc)
            return None

        # Парсимо блоки адаптерів
        current_adapter = ""
        is_virtual = False
        for line in out.splitlines():
            stripped = line.strip()

            # Початок нового блоку адаптера
            if line and not line[0].isspace() and ":" in line:
                current_adapter = line
                lower = current_adapter.lower()
                is_virtual = any(kw in lower for kw in cls._VIRTUAL_KEYWORDS)

            # Шлюз
            if ("шлюз" in stripped.lower() or "gateway" in stripped.lower()):
                if is_virtual:
                    continue
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)", stripped)
                if m:
                    gw = m.group(1)
                    # Ігноруємо адреси типу 26.x.x.x (Radmin) або 0.0.0.0
                    if not gw.startswith("26.") and gw != "0.0.0.0":
                        return gw

        return None
