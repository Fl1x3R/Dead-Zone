"""
core/netutil.py
===============
Спільні мережеві утиліти (одна копія замість трьох): визначення IP фізичного шлюзу.
"""
from __future__ import annotations

import logging
import re
import subprocess
from typing import Optional

logger = logging.getLogger(__name__)

# Віртуальні адаптери, які ігноруються при пошуку шлюзу (Radmin VPN, Hyper-V, vEthernet тощо)
VIRTUAL_KEYWORDS = (
    "radmin", "hyper-v", "vethernet", "vmware", "virtualbox",
    "docker", "wsl", "loopback", "bluetooth", "teredo", "isatap",
)

_IP_RE = re.compile(r"(\d+\.\d+\.\d+\.\d+)")


def detect_physical_gateway() -> Optional[str]:
    """IP шлюзу фізичного адаптера з виводу `ipconfig /all`; None, якщо не знайдено."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        out = subprocess.check_output(
            ["ipconfig", "/all"], text=True, encoding="cp866", errors="ignore",
            creationflags=flags, timeout=10,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("ipconfig failed: %s", exc)
        return None

    is_virtual = False
    for line in out.splitlines():
        if line and not line[0].isspace() and ":" in line:   # початок блоку адаптера
            is_virtual = any(kw in line.lower() for kw in VIRTUAL_KEYWORDS)
        low = line.strip().lower()
        if ("шлюз" in low or "gateway" in low) and not is_virtual:
            m = _IP_RE.search(line)
            if m and not m.group(1).startswith("26.") and m.group(1) != "0.0.0.0":
                return m.group(1)   # 26.x.x.x - Radmin, 0.0.0.0 - немає шлюзу
    return None
