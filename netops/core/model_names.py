"""
core/model_names.py
====================
Торгові назви моделей з офлайн-таблиць (версія 0.4.3). Деякі пристрої (Apple, зокрема) повідомляють
через mDNS внутрішній код моделі (напр. "MacBookPro18,1"), а не торгову назву ("MacBook Pro 16", 2021).
Таблиця зібрана з публічних списків Apple, вшита в exe (див. DeadZone.spec) - мережевих запитів немає.
Код, якого немає в таблиці, повертається без змін.
"""
from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Dict

logger = logging.getLogger(__name__)

_DATA_FILE = Path(__file__).resolve().parent.parent / "assets" / "data" / "apple_models.json"


@lru_cache(maxsize=1)
def _apple_table() -> Dict[str, str]:
    try:
        with _DATA_FILE.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        logger.warning("model_names: не вдалося прочитати %s: %s", _DATA_FILE, exc)
        return {}


def friendly_model_name(model: str) -> str:
    """Торгова назва за кодом моделі; код як є, якщо він невідомий таблиці або не схожий на код Apple."""
    if not model:
        return model
    return _apple_table().get(model, model)
