"""
core/updates.py
===============
Перевірка оновлень через GitHub Releases: чи є новіша версія, завантаження її інсталятора й запуск.

Запит не містить жодних даних користувача. Без інтернету перевірка просто не вдається. Нічого не
завантажується й не запускається без згоди користувача (вікно gui/update_dialog.py). SHA256 файла
порівнюється з тим, що повідомляє GitHub: це захист від пошкодженого чи підміненого по дорозі файла.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional, Tuple

import requests

from netops.core import paths
from netops.core.elevate import LaunchError, _locked, file_sha256
from netops.i18n import _

REPO = "Fl1x3R/Dead-Zone"          # має бути публічним: приватний репозиторій відповідає 404
API_URL = f"https://api.github.com/repos/{REPO}/releases?per_page=20"
RELEASES_URL = f"https://github.com/{REPO}/releases"
CHECK_INTERVAL_S = 24 * 3600
_MAX_SIZE = 1024 ** 3
_HEADERS = {"User-Agent": "DeadZone", "Accept": "application/vnd.github+json"}
_VERSION_RE = re.compile(r"v?(\d+)\.(\d+)(?:\.(\d+))?(?:[-.]?(alpha|beta|rc|a|b)[-.]?(\d*))?", re.IGNORECASE)
_STAGES = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "rc": 2}
_FINAL = 3


class Cancelled(Exception):
    """Користувач скасував завантаження."""


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    page_url: str
    installer_url: str
    sha256: str
    size: int


def parse_version(text: str) -> Optional[Tuple[int, ...]]:
    """«0.6.0b2», «v1.0.0», «1.0.0-beta.1» -> кортеж для порівняння; None, якщо це не версія."""
    match = _VERSION_RE.fullmatch((text or "").strip())
    if not match:
        return None
    major, minor, patch, stage, number = match.groups()
    return (int(major), int(minor), int(patch or 0),
            _STAGES[stage.lower()] if stage else _FINAL, int(number or 0))


def pick_update(releases: Iterable[dict], current: str) -> Optional[Release]:
    """
    Найновіший реліз, новіший за current, з інсталятором і його SHA256. Бета-версії пропонуються лише
    тому, хто вже користується бетою.
    """
    mine = parse_version(current)
    if mine is None:
        return None
    best: Optional[Tuple[Tuple[int, ...], Release]] = None
    for item in releases:
        version = parse_version(str(item.get("tag_name") or ""))
        if version is None or version <= mine or item.get("draft"):
            continue
        if (item.get("prerelease") or version[3] != _FINAL) and mine[3] == _FINAL:
            continue
        release = _to_release(item)
        if release and (best is None or version > best[0]):
            best = (version, release)
    return best[1] if best else None


def _to_release(item: dict) -> Optional[Release]:
    for asset in item.get("assets") or []:
        name, url = str(asset.get("name") or ""), str(asset.get("browser_download_url") or "")
        algorithm, _sep, digest = str(asset.get("digest") or "").partition(":")
        size = int(asset.get("size") or 0)
        if (re.fullmatch(r"DeadZone-Setup-[\w.\-]+\.exe", name)
                and url.lower().startswith(f"{RELEASES_URL}/download/".lower())
                and algorithm == "sha256" and re.fullmatch(r"[0-9a-fA-F]{64}", digest)
                and 0 < size <= _MAX_SIZE):
            page = str(item.get("html_url") or "")
            return Release(version=str(item["tag_name"]).lstrip("vV"), notes=str(item.get("body") or "").strip(),
                           page_url=page if page.startswith("https://github.com/") else RELEASES_URL,
                           installer_url=url, sha256=digest.lower(), size=size)
    return None


def fetch_update(current: str) -> Optional[Release]:
    """Запитати GitHub. Кидає requests.RequestException / ValueError, якщо відповіді немає або вона дивна."""
    response = requests.get(API_URL, headers=_HEADERS, timeout=10)
    response.raise_for_status()
    releases = response.json()
    if not isinstance(releases, list):
        raise ValueError("unexpected GitHub answer")
    return pick_update(releases, current)


def is_due(last_check: float, now: Optional[float] = None) -> bool:
    """Чи минула доба від останньої вдалої перевірки (або годинник перевели назад)."""
    now = time.time() if now is None else now
    return not 0 <= now - float(last_check or 0) < CHECK_INTERVAL_S


def can_self_update() -> bool:
    """Оновитись може лише копія, встановлена інсталятором: поруч з exe лежить деінсталятор."""
    return (bool(getattr(sys, "frozen", False)) and not paths.is_portable()
            and (Path(sys.executable).resolve().parent / "unins000.exe").is_file())


def _download_root() -> Path:
    return paths.cache_dir() / "updates"


def clean_downloads() -> None:
    """Прибрати інсталятори попередніх оновлень (той, що ще працює, Windows видалити не дасть)."""
    shutil.rmtree(_download_root(), ignore_errors=True)


def download(release: Release, progress: Callable[[int], None], cancelled: Callable[[], bool]) -> str:
    """Завантажити інсталятор у нову порожню теку й звірити SHA256. progress - відсотки."""
    clean_downloads()
    _download_root().mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="upd-", dir=_download_root()))
    target = folder / f"DeadZone-Setup-{release.version}.exe"
    digest, done, shown = hashlib.sha256(), 0, -1
    try:
        with requests.get(release.installer_url, headers={"User-Agent": "DeadZone"}, timeout=20,
                          stream=True) as response, target.open("wb") as fh:
            response.raise_for_status()
            for chunk in response.iter_content(256 * 1024):
                if cancelled():
                    raise Cancelled()
                done += len(chunk)
                if done > release.size:
                    break                       # більше, ніж обіцяно: SHA256 однаково не збіжиться
                fh.write(chunk)
                digest.update(chunk)
                percent = done * 100 // release.size
                if percent != shown:
                    shown = percent
                    progress(percent)
        if done != release.size or digest.hexdigest() != release.sha256:
            raise ValueError(_("File is corrupted: hash mismatch"))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return str(target)


def launch_installer(path: str, sha256: str) -> None:
    """
    Запустити перевірений інсталятор: він показує лише перебіг, закриває програму, оновлює її в тій самій
    теці й запускає знову (/UPDATE=1, див. installer/DeadZone.iss). Кидає LaunchError.
    """
    real = os.path.realpath(path)
    try:
        with _locked(real):
            if file_sha256(real) != sha256:
                raise LaunchError(_("File is corrupted: hash mismatch"))
            _start([real, "/SILENT", "/NORESTART", "/UPDATE=1"], os.path.dirname(real))
    except OSError as exc:
        raise LaunchError(str(exc)) from exc


def _start(command: list, cwd: str) -> None:
    # PyInstaller: інсталятор не повинен успадкувати теку DLL цієї програми, а нова версія - її середовище
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    kernel32 = ctypes.windll.kernel32
    bundle = getattr(sys, "_MEIPASS", None)
    kernel32.SetDllDirectoryW(None)
    try:
        subprocess.Popen(command, cwd=cwd, env=env, close_fds=True)
    finally:
        if bundle:
            kernel32.SetDllDirectoryW(ctypes.c_wchar_p(bundle))
