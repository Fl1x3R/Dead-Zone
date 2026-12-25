"""
core/backup.py
==============
Резервна копія (версія 0.7.0): один файл .dzbackup (ZIP) з історією й назвами пристроїв (база), налаштуваннями
та розміщенням топології.

Логін і пароль роутера та SNMP community до копії НЕ потрапляють: вони зберігаються окремо (Windows
Credential Manager або secrets.json), а з налаштувань про всяк випадок прибираються всі схожі ключі.

Відновлення в два кроки, бо базу не можна замінити, поки програма працює:
    stage_restore()  - перевірити копію й розпакувати в data/restore_pending
    apply_pending()  - під час наступного запуску, до відкриття налаштувань і бази
Замінені файли не видаляються, а переносяться в data/before_restore/<час>.
"""
from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
import zlib
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from netops.core.paths import _copy_database
from netops.i18n import N_

logger = logging.getLogger(__name__)

SUFFIX = ".dzbackup"
_APP = "Dead Zone"
_FORMAT = 1
_MANIFEST, _DB, _SETTINGS, _LAYOUTS = "manifest.json", "netops.db", "settings.json", "layouts.json"
_MAX_UNPACKED = 8 * 1024 ** 3
_SECRET_WORDS = ("password", "secret", "community", "username", "token")
# Належать цьому комп'ютеру, а не користувачу: де лежить база і яку програму запускати (чужа копія
# не повинна мати змоги вказати власний exe)
_LOCAL_KEYS = ("db_path", "iperf3_path")
# Параметри, яких немає серед типових (з'являються після вибору або вписуються у файл) - зразки значень
_EXTRA_KEYS = {"packet_display_percent": 100, "packet_auto_fps": False, "packet_display_divisor": 1,
               "extra_subnets": [], "dns_server": "", "snmp_enabled": True, "arp_retries": 3,
               "traceroute_target": "", "interval_traceroute_s": 300.0}
# Усе, чим zipfile і json відповідають на пошкоджений файл
_READ_ERRORS = (OSError, ValueError, KeyError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error)

_NOT_BACKUP = N_("This file is not a Dead Zone backup, or it is damaged.")
_TOO_NEW = N_("This backup was made by a newer version of Dead Zone. Update the program first.")


class BackupError(Exception):
    """Копію не створено / не прийнято; текст - msgid для показу користувачу."""


def _portable_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in settings.items()
            if key not in _LOCAL_KEYS and not any(word in key.lower() for word in _SECRET_WORDS)}


def _valid_setting(key: str, value: Any, defaults: Dict[str, Any]) -> bool:
    """Відомий ключ зі значенням того самого виду: зіпсоване значення не дало б програмі запуститись."""
    if key.startswith("dashboard_"):
        return isinstance(value, (str, list))
    if key not in defaults:
        return False
    default = defaults[key]
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float))
    return isinstance(value, type(default))


def create_backup(target: Path, db_path: Path, settings: Dict[str, Any], layouts: Path, version: str) -> None:
    """Записати копію. База копіюється засобами SQLite, тож моніторинг може тривати."""
    target = Path(target)
    part = target.with_name(target.name + ".part")
    try:
        with tempfile.TemporaryDirectory(prefix="deadzone_backup_", ignore_cleanup_errors=True) as tmp:
            db_copy = Path(tmp) / _DB
            _copy_database(Path(db_path), db_copy)
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(_MANIFEST, json.dumps(
                    {"app": _APP, "format": _FORMAT, "version": version, "created": time.time()}))
                archive.write(db_copy, _DB)
                archive.writestr(_SETTINGS, json.dumps(_portable_settings(settings), ensure_ascii=False, indent=2))
                if Path(layouts).is_file():
                    archive.write(layouts, _LAYOUTS)
        os.replace(part, target)
    except (OSError, sqlite3.Error, zipfile.BadZipFile) as exc:
        logger.error("Backup failed: %s", exc)
        part.unlink(missing_ok=True)
        raise BackupError(N_("Could not create the backup. Check the free space and access to the folder.")) from exc


def _read_json(archive: zipfile.ZipFile, name: str) -> Dict[str, Any]:
    data = json.loads(archive.read(name).decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(name)
    return data


def read_manifest(source: Path) -> Dict[str, Any]:
    """Відомості про копію (version, created). BackupError - це не копія Dead Zone."""
    try:
        with zipfile.ZipFile(source) as archive:
            manifest = _read_json(archive, _MANIFEST)
            names = set(archive.namelist())
    except _READ_ERRORS as exc:
        raise BackupError(_NOT_BACKUP) from exc
    if manifest.get("app") != _APP or not {_DB, _SETTINGS} <= names:
        raise BackupError(_NOT_BACKUP)
    if not isinstance(manifest.get("format"), int) or manifest["format"] > _FORMAT:
        raise BackupError(_TOO_NEW)
    return manifest


def _check_database(path: Path) -> None:
    from netops.core.database import _SCHEMA_VERSION

    try:
        with closing(sqlite3.connect(path)) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            healthy = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except sqlite3.Error as exc:
        raise BackupError(_NOT_BACKUP) from exc
    if not healthy or not {"nodes", "events", "metrics"} <= tables:
        raise BackupError(_NOT_BACKUP)
    if version > _SCHEMA_VERSION:
        raise BackupError(_TOO_NEW)


def _move(src: Path, dst: Path) -> None:
    """Перенести файл; копіювання - лише на інший диск, а не тоді, коли файл зайнятий іншим екземпляром."""
    try:
        os.rename(src, dst)
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:      # ERROR_NOT_SAME_DEVICE
            raise
        shutil.move(src, dst)


def pending_dir(root: Path) -> Path:
    return Path(root) / "data" / "restore_pending"


def stage_restore(source: Path, root: Path) -> None:
    """Перевірити копію й підготувати її до наступного запуску. Поточні дані ще не змінюються."""
    from netops.config.settings import _DEFAULTS

    read_manifest(source)
    pending = pending_dir(root)
    unpack = pending.with_name("restore_unpack")
    try:
        shutil.rmtree(unpack, ignore_errors=True)
        unpack.mkdir(parents=True)
        with zipfile.ZipFile(source) as archive:
            names = [n for n in (_DB, _SETTINGS, _LAYOUTS) if n in archive.namelist()]
            if sum(archive.getinfo(n).file_size for n in names) > _MAX_UNPACKED:
                raise BackupError(_NOT_BACKUP)
            settings = _read_json(archive, _SETTINGS)
            if _LAYOUTS in names:
                (unpack / _LAYOUTS).write_text(json.dumps(_read_json(archive, _LAYOUTS)), encoding="utf-8")
            with archive.open(_DB) as src, (unpack / _DB).open("wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        _check_database(unpack / _DB)
        known = {k: v for k, v in _portable_settings(settings).items()
                 if _valid_setting(k, v, {**_EXTRA_KEYS, **_DEFAULTS})}
        (unpack / _SETTINGS).write_text(json.dumps(known, ensure_ascii=False, indent=2), encoding="utf-8")
        shutil.rmtree(pending, ignore_errors=True)
        os.replace(unpack, pending)           # тека з'являється вже повною
    except BackupError:
        shutil.rmtree(unpack, ignore_errors=True)
        raise
    except _READ_ERRORS as exc:
        logger.error("Backup rejected: %s", exc)
        shutil.rmtree(unpack, ignore_errors=True)
        raise BackupError(_NOT_BACKUP) from exc


def apply_pending(root: Path, settings_file: Path) -> Optional[bool]:
    """
    Замінити дані підготовленою копією (до відкриття налаштувань і бази). None - нічого відновлювати,
    True - відновлено, False - не вдалося: усі файли лишились або повернулись на місце, копія чекає
    наступного запуску (найчастіша причина - ще працює інший екземпляр програми).
    """
    root, settings_file = Path(root), Path(settings_file)
    pending = pending_dir(root)
    if not (pending / _DB).is_file() or not (pending / _SETTINGS).is_file():
        return None
    try:
        current = json.loads(settings_file.read_text(encoding="utf-8"))
        current = current if isinstance(current, dict) else {}
    except (OSError, ValueError):
        current = {}
    db = root / str(current.get("db_path") or Path("data") / _DB)      # абсолютний шлях лишається собою
    layouts = root / "data" / _LAYOUTS
    kept = root / "data" / "before_restore" / time.strftime("%Y%m%d-%H%M%S")
    moved: List[Tuple[Path, Path]] = []       # (звідки, куди) - для повернення
    copied: List[Path] = []                   # файли з копії - прибрати, якщо відновлення зірвалось
    try:
        restored = json.loads((pending / _SETTINGS).read_text(encoding="utf-8"))
        restored.update({key: current[key] for key in _LOCAL_KEYS if key in current})
        (pending / _SETTINGS).write_text(json.dumps(restored, ensure_ascii=False, indent=2), encoding="utf-8")
        kept.mkdir(parents=True, exist_ok=True)
        plan = [(db, kept / _DB), (db.with_name(db.name + "-wal"), kept / (_DB + "-wal")),
                (db.with_name(db.name + "-shm"), kept / (_DB + "-shm")),
                (layouts, kept / _LAYOUTS), (settings_file, kept / _SETTINGS)]
        for src, dst in plan:
            if src.exists():
                _move(src, dst)
                moved.append((src, dst))
        for name, dst in ((_DB, db), (_LAYOUTS, layouts), (_SETTINGS, settings_file)):
            if (pending / name).exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                copied.append(dst)
                shutil.copy2(pending / name, dst)
    except (OSError, ValueError) as exc:
        logger.error("Restore failed, the previous data is kept: %s", exc)
        for dst in copied:
            try:
                dst.unlink(missing_ok=True)
            except OSError:
                logger.exception("Could not remove %s", dst)
        for src, dst in reversed(moved):
            try:
                shutil.move(dst, src)         # не os.replace: база може лежати на іншому диску
            except OSError:
                logger.exception("Could not return %s", src)
        try:
            kept.rmdir()                      # порожня тека не потрібна; з файлами - лишиться
        except OSError:
            pass
        return False
    shutil.rmtree(pending, ignore_errors=True)
    logger.info("Backup restored; the previous data is in %s", kept)
    return True
