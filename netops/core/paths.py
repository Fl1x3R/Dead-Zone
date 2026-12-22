"""
core/paths.py
=============
Єдине місце, де визначається, куди програма пише дані.

    запуск з коду        - корінь проєкту (config/, data/)
    зібрана програма     - %APPDATA%\\DeadZone (config/, data/)
    портативний режим    - тека exe, якщо поруч з exe лежить файл portable.txt

Кеш, який не шкода втратити (oui.csv), - у %LOCALAPPDATA%\\DeadZone\\cache, у портативному режимі - поруч з exe.

До цієї версії зібрана програма тримала config/ і data/ поруч з exe. Під час першого запуску вони
копіюються в нову теку; оригінали не змінюються й не видаляються.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from typing import Iterable, List, Optional

logger = logging.getLogger(__name__)

APP_DIR = "DeadZone"
PORTABLE_MARKER = "portable.txt"
_SETTINGS = Path("config") / "settings.json"
_DEFAULT_DB = Path("data") / "netops.db"
# Ключі, за якими settings.json впізнається як файл Dead Zone, а не чужої програми
_OWN_KEYS = ("setup_completed", "router_method", "db_path", "interval_lan_scan_s")


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _exe_dir() -> Path:
    return Path(sys.executable).resolve().parent


def is_portable() -> bool:
    return _frozen() and (_exe_dir() / PORTABLE_MARKER).is_file()


def _env_dir(name: str, *fallback: str) -> Path:
    return Path(os.environ.get(name) or Path.home().joinpath("AppData", *fallback))


@lru_cache(maxsize=1)
def user_root() -> Path:
    """Тека, у якій лежать config/ і data/. Перший виклик у зібраній програмі переносить старі дані."""
    if not _frozen():
        return Path(__file__).resolve().parent.parent.parent
    if is_portable():
        return _exe_dir()
    root = _env_dir("APPDATA", "Roaming") / APP_DIR
    if (root / _SETTINGS).exists():
        return root
    old = find_legacy_root(_legacy_candidates(), root)
    if old is None:
        return root
    try:
        copy_user_data(old, root)
    except (OSError, sqlite3.Error) as exc:
        # Краще працювати зі старою текою, ніж показати порожню історію; наступний запуск спробує знову
        logger.error("Не вдалося скопіювати дані з %s: %s", old, exc)
        return old
    logger.info("Дані скопійовано з %s у %s", old, root)
    _take_over_autostart()
    return root


def cache_dir() -> Path:
    """Тека кешу (створюється за потреби)."""
    path = _exe_dir() / "cache" if is_portable() else _env_dir("LOCALAPPDATA", "Local") / APP_DIR / "cache"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("Не вдалося створити %s: %s", path, exc)
    return path


def oui_path() -> Path:
    """Файл бази виробників. Старий кеш з %APPDATA%\\NetOpsDashboard копіюється, щоб не качати його знову."""
    path = cache_dir() / "oui.csv"
    try:
        _copy(_env_dir("APPDATA", "Roaming") / "NetOpsDashboard" / "oui.csv", path, shutil.copy2)
    except OSError as exc:
        logger.warning("Не вдалося скопіювати старий oui.csv: %s", exc)
    return path


# ---------------------------------------------------------------------------
# Перенесення даних старих версій
# ---------------------------------------------------------------------------

def _autostart_exe_dir() -> Optional[Path]:
    """Тека exe із запису автозапуску: вона показує, де лежала попередня версія."""
    if sys.platform != "win32":
        return None
    from netops.core import autostart

    value = autostart._registry.get(autostart.VALUE_NAME) or ""
    parts = value.split('"')
    return Path(parts[1]).parent if len(parts) >= 3 and parts[1] else None


def _take_over_autostart() -> None:
    """Автозапуск, увімкнений у старій версії, має запускати цю: інакше стара писала б у стару теку."""
    from netops.core import autostart

    autostart.take_over()


def _legacy_candidates() -> List[Path]:
    """
    Де старі версії могли тримати config/: батьківська тека exe (exe збирається в <проєкт>\\dist, а тепер
    у <проєкт>\\dist\\Dead Zone), тека exe, поточна тека, а також місце exe з автозапуску.
    """
    exe = _exe_dir()
    places = [exe.parent, exe.parent.parent, exe, Path.cwd()]
    old_exe = _autostart_exe_dir()
    if old_exe is not None:
        places += [old_exe.parent, old_exe]
    return places


def find_legacy_root(candidates: Iterable[Path], target: Path) -> Optional[Path]:
    """Перша тека з config/settings.json саме цієї програми."""
    for place in candidates:
        if place == target:
            continue
        stored = _read_settings(place)
        if any(key in stored for key in _OWN_KEYS):
            return place
    return None


def _read_settings(root: Path) -> dict:
    try:
        stored = json.loads((root / _SETTINGS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return stored if isinstance(stored, dict) else {}


def copy_user_data(old: Path, new: Path) -> None:
    """
    Скопіювати базу, розміщення топології, секрети й налаштування. settings.json копіюється останнім:
    його наявність у новій теці означає, що перенесення завершено. Наявні файли не перезаписуються.
    """
    db = Path(str(_read_settings(old).get("db_path") or _DEFAULT_DB))
    # Абсолютний шлях до бази чи шлях за межами теки лишається чинним сам собою
    if not db.is_absolute() and ".." not in db.parts:
        _copy(old / db, new / db, _copy_database)
    _copy(old / "data" / "layouts.json", new / "data" / "layouts.json", shutil.copy2)
    _copy(old / "config" / "secrets.json", new / "config" / "secrets.json", shutil.copy2)
    _copy(old / _SETTINGS, new / _SETTINGS, shutil.copy2)


def _copy(src: Path, dst: Path, copier) -> None:
    if dst.exists() or not src.is_file():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")     # обірване копіювання не лишає пошкодженого файлу
    tmp.unlink(missing_ok=True)
    copier(src, tmp)
    os.replace(tmp, dst)


def _copy_database(src: Path, dst: Path) -> None:
    """Копія через SQLite: враховує незлитий журнал -wal і працює, навіть якщо стара програма запущена."""
    with closing(sqlite3.connect(src, timeout=10)) as source, closing(sqlite3.connect(dst)) as target:
        source.backup(target)
