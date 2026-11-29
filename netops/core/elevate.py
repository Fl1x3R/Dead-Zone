"""
core/elevate.py
===============
Запуск завантаженого EXE з правами адміністратора (Windows, запит UAC).

Файл лежить у теці, доступній на запис користувачу, тому між перевіркою SHA256 і запуском
його могли б підмінити програмою, яка отримала б права адміністратора. Щоб цього не сталося,
файл відкривається із забороною запису, перейменування й видалення, і лише тоді перевіряється
та запускається.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
from contextlib import contextmanager

from netops.i18n import _

_GENERIC_READ = 0x80000000
_FILE_SHARE_READ = 0x00000001
_OPEN_EXISTING = 3
_SW_SHOWNORMAL = 1
_UAC_DECLINED = 5          # SE_ERR_ACCESSDENIED: користувач відповів «Ні» на запит UAC


class LaunchError(Exception):
    """EXE не запущено; текст - готове повідомлення для користувача."""


@contextmanager
def _locked(path: str):
    """Поки блок виконується, файл можна лише читати й запускати."""
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateFileW(path, _GENERIC_READ, _FILE_SHARE_READ, None, _OPEN_EXISTING, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel32.CloseHandle(handle)


def _shell_runas(path: str) -> int:
    """ShellExecuteW з дієсловом «runas»; значення понад 32 означає успіх."""
    from ctypes import wintypes

    shell = ctypes.windll.shell32.ShellExecuteW
    shell.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                      wintypes.LPCWSTR, ctypes.c_int]
    shell.restype = ctypes.c_void_p
    return int(shell(None, "runas", path, None, os.path.dirname(path), _SW_SHOWNORMAL) or 0)


def file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_as_admin(path: str, sha256: str) -> None:
    """Перевірити SHA256 і запустити EXE від адміністратора. Кидає LaunchError."""
    if os.name != "nt":
        raise LaunchError(_("Dead Zone Optimizer runs only on Windows"))
    # Python із Microsoft Store перенаправляє AppData: системі потрібен справжній шлях
    real = os.path.realpath(path)
    try:
        with _locked(real):
            if not sha256 or file_sha256(real).lower() != sha256.lower():
                raise LaunchError(_("File is corrupted: hash mismatch"))
            code = _shell_runas(real)
    except OSError as exc:
        raise LaunchError(str(exc)) from exc
    if code == _UAC_DECLINED:
        raise LaunchError(_("Administrator rights were not granted, the Optimizer was not started"))
    if code <= 32:
        raise LaunchError(_("Windows could not start the file (code {code})").format(code=code))
