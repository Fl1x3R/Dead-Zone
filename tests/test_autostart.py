"""Автозапуск: запис і видалення значення в (підміненому) HKCU\\...\\Run, лише для exe."""
import sys

import netops.core.autostart as autostart


def test_not_supported_from_venv(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert autostart.is_supported() is False
    assert autostart.set_enabled(True) is False
    assert autostart._registry.values == {}


def test_enable_and_disable_for_frozen_exe(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", r"C:\Apps\Dead Zone\Dead Zone.exe")

    assert autostart.set_enabled(True) is True
    assert autostart._registry.values["DeadZone"] == r'"C:\Apps\Dead Zone\Dead Zone.exe" --minimized'
    assert autostart.is_enabled() is True

    assert autostart.set_enabled(False) is True
    assert "DeadZone" not in autostart._registry.values
    assert autostart.is_enabled() is False


def test_entry_for_another_path_is_not_ours(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\New\Dead Zone.exe")
    autostart._registry.values["DeadZone"] = r'"C:\Old\Dead Zone.exe" --minimized'
    assert autostart.is_enabled() is False   # exe переміщено: прапорець показує, що автозапуск не діє


def test_disabled_in_windows_is_shown_and_respected(monkeypatch):
    monkeypatch.setattr(autostart.sys, "frozen", True, raising=False)
    autostart.set_enabled(True)
    autostart._registry.blocked.add("DeadZone")      # вимкнено в «Диспетчері завдань»
    assert autostart.is_enabled() is False
    autostart.take_over()                            # перехід на нову версію цього не змінює
    assert autostart.is_enabled() is False
    autostart.set_enabled(True)                      # користувач сам увімкнув у налаштуваннях
    assert autostart.is_enabled() is True
