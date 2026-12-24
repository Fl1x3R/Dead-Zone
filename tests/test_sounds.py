"""Власні звуки сповіщень: файли, обмеження частоти, вибір звуку, сповіщення без звуку Windows."""
import sys
import wave

import pytest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

import netops.core.sounds as sounds
import netops.gui.tray_notify as tray_notify
from netops.core.models import Event, EventLevel, EventType
from netops.core.notify_policy import SOUND_DEADZONE, SOUND_OFF, SOUND_WINDOWS, merged_config
from netops.gui.main_window import MainWindow
from netops.gui.settings_tab import SettingsTab

WARN, CRIT = sounds.SOUND_FILES[EventLevel.WARNING], sounds.SOUND_FILES[EventLevel.CRITICAL]


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def win(qapp):
    window = MainWindow()

    class FakeTray:
        calls = []
        def showMessage(self, *args): self.calls.append(args)
        def hide(self): pass
        def setToolTip(self, text): pass

    window._tray = FakeTray()
    window._tray.calls = []
    yield window
    window._quitting = True
    window.close()


@pytest.fixture
def silent(monkeypatch):
    """Піктограма трея «знайдена»: сповіщення без звуку записуються, а не показуються."""
    shown = []
    monkeypatch.setattr(tray_notify, "_tray_windows", lambda: [1])
    monkeypatch.setattr(tray_notify, "_notify", lambda hwnd, title, text, flags: shown.append((text, flags)) or True)
    return shown


def _event(level):
    kind = EventType.LINK_CRITICAL if level == EventLevel.CRITICAL else EventType.LINK_WARNING
    return Event(level=level, event_type=kind, obj_id="x", description="d")


def test_sound_files_are_short_pcm():
    for path in (WARN, CRIT):
        with wave.open(str(path)) as f:
            assert f.getsampwidth() == 2 and 0.3 < f.getnframes() / f.getframerate() < 1.5


def test_burst_gives_one_sound_but_critical_is_heard(_silent_alerts):
    now = [100.0]
    alert = sounds.AlertSound(clock=lambda: now[0])
    assert alert.play(EventLevel.WARNING) and not alert.play(EventLevel.WARNING)
    assert alert.play(EventLevel.CRITICAL)                    # важливіша подія перебиває
    assert not alert.play(EventLevel.WARNING) and not alert.play(EventLevel.CRITICAL)
    now[0] += sounds.MIN_INTERVAL_S
    assert alert.play(EventLevel.WARNING)
    assert not alert.play(EventLevel.INFO)
    assert _silent_alerts == [WARN, CRIT, WARN]


@pytest.mark.parametrize("state,heard", [(5, True), (7, True), (None, True), (2, False), (3, False), (4, False)])
def test_no_sound_when_windows_hides_notifications(monkeypatch, state, heard):
    monkeypatch.setattr(sounds, "_user_state", lambda: state)
    assert sounds.AlertSound().play(EventLevel.CRITICAL) is heard


def test_missing_audio_device_is_not_fatal(monkeypatch):
    def fail(_path):
        raise RuntimeError("no device")
    monkeypatch.setattr(sounds, "_play_file", fail)
    assert sounds.AlertSound().play(EventLevel.WARNING) is False


def test_config_default_and_garbage():
    assert merged_config(None)["sound"] == SOUND_DEADZONE
    assert merged_config({"sound": "loud"})["sound"] == SOUND_DEADZONE
    assert merged_config({"sound": SOUND_OFF})["sound"] == SOUND_OFF


@pytest.mark.parametrize("mode,native,played", [
    (SOUND_DEADZONE, 1, [CRIT]), (SOUND_OFF, 1, []), (SOUND_WINDOWS, 0, []),
])
def test_window_uses_selected_sound(win, silent, _silent_alerts, mode, native, played):
    win._settings.set("notifications", {"sound": mode})
    win._notify_tray(_event(EventLevel.CRITICAL))
    assert len(silent) == native and len(win._tray.calls) == 1 - native
    assert _silent_alerts == played
    if native:
        assert silent[0][1] == 3 | 0x10                       # піктограма помилки + без звуку Windows


def test_fallback_never_doubles_the_sound(win, _silent_alerts):
    """Не вдалося показати без звуку: звичайне сповіщення зі звуком Windows, без нашого."""
    win._notify_tray(_event(EventLevel.WARNING))
    assert len(win._tray.calls) == 1 and _silent_alerts == []


def test_quiet_hours_silence_sound(win, silent, _silent_alerts):
    win._settings.set("notifications", {"quiet_hours": {"enabled": True, "start": "00:00", "end": "23:59"}})
    from datetime import datetime
    if datetime.now().strftime("%H:%M") == "23:59":
        pytest.skip("the last minute of the day is outside the interval")
    win._notify_tray(_event(EventLevel.CRITICAL))
    assert silent == [] and _silent_alerts == []


def test_info_message_is_silent(win, silent, _silent_alerts):
    win._tray_message("hint", QSystemTrayIcon.MessageIcon.Information, 1000)
    assert len(silent) == 1 and _silent_alerts == []


def test_long_text_fits_the_structure():
    text = tray_notify._fit("\U0001F4E1" * 200, 255)
    assert len(text.encode("utf-16-le")) // 2 <= 255 and text == "\U0001F4E1" * 127


def test_settings_choice_and_preview(qapp, _silent_alerts):
    tab = SettingsTab()
    assert tab._cmb_sound.currentData() == SOUND_DEADZONE and not tab.has_unsaved_changes()
    for button in tab._btn_sounds:
        button.click()
    assert _silent_alerts == [WARN, CRIT] and not tab.has_unsaved_changes()
    tab._cmb_sound.setCurrentIndex(tab._cmb_sound.findData(SOUND_OFF))
    assert tab._changed_values()["notifications"]["sound"] == SOUND_OFF
    tab.retranslate_ui()
    assert tab._cmb_sound.currentData() == SOUND_OFF
