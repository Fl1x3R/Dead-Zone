"""
gui/tray_notify.py
==================
Системне сповіщення без стандартного звуку Windows.

QSystemTrayIcon.showMessage не вміє вимикати звук, тому сповіщення показує Shell_NotifyIcon з прапорцем
NIIF_NOSOUND від імені тієї самої піктограми трея (вікно Qt, uID = 0). Натискання на сповіщення Qt отримує
як звичайно. Якщо вікна не знайдено (інша версія Qt, не Windows) - False, і викликач бере showMessage.
"""
from __future__ import annotations

import ctypes
import os
import sys
from typing import List

from PySide6.QtWidgets import QSystemTrayIcon

_NIM_MODIFY = 1
_NIF_INFO = 0x10
_NIIF_NOSOUND = 0x10
_WINDOW_CLASS = "TrayIconMessageWindow"
_ICON_FLAGS = {
    QSystemTrayIcon.MessageIcon.Information: 1,
    QSystemTrayIcon.MessageIcon.Warning:     2,
    QSystemTrayIcon.MessageIcon.Critical:    3,
}


def _fit(text: str, units: int) -> str:
    """Обрізати до стількох 16-бітних одиниць (розмір поля структури без кінцевого нуля)."""
    return text.encode("utf-16-le")[:units * 2].decode("utf-16-le", errors="ignore")


if sys.platform == "win32":
    from ctypes import wintypes

    class _NotifyIconData(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_ubyte * 16), ("hBalloonIcon", wintypes.HICON),
        ]

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32 = ctypes.WinDLL("user32")
    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _shell32 = ctypes.WinDLL("shell32")
    _shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NotifyIconData)]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL

    def _tray_windows() -> List[int]:
        """Вікна піктограм трея цього процесу."""
        found: List[int] = []

        @_WNDENUMPROC
        def visit(hwnd, _param):
            pid = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid():
                name = ctypes.create_unicode_buffer(256)
                _user32.GetClassNameW(hwnd, name, 256)
                if _WINDOW_CLASS in name.value:
                    found.append(hwnd)
            return True

        _user32.EnumWindows(visit, 0)
        return found

    def _notify(hwnd: int, title: str, text: str, flags: int) -> bool:
        data = _NotifyIconData(cbSize=ctypes.sizeof(_NotifyIconData), hWnd=hwnd, uID=0, uFlags=_NIF_INFO,
                               szInfo=_fit(text, 255), szInfoTitle=_fit(title, 63), dwInfoFlags=flags)
        return bool(_shell32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(data)))
else:
    def _tray_windows() -> List[int]:
        return []

    def _notify(hwnd: int, title: str, text: str, flags: int) -> bool:
        return False


def show_silent(title: str, text: str, icon: QSystemTrayIcon.MessageIcon) -> bool:
    """Показати сповіщення без звуку Windows. False - не вдалося, потрібен звичайний showMessage."""
    flags = _ICON_FLAGS.get(icon, 0) | _NIIF_NOSOUND
    return any([_notify(hwnd, title, text, flags) for hwnd in _tray_windows()])
