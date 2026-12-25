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


def test_preview_follows_the_selected_sound(qapp, _silent_alerts, monkeypatch, tmp_path):
    """Кнопки «Прослухати» грають те, що вибрано у списку, навіть якщо це ще не збережено."""
    windows_wav = tmp_path / "windows.wav"
    windows_wav.touch()
    monkeypatch.setattr(sounds, "_windows_sound_path", lambda: windows_wav, raising=False)
    tab = SettingsTab()
    tab._cmb_sound.setCurrentIndex(tab._cmb_sound.findData(SOUND_WINDOWS))
    for button in tab._btn_sounds:
        button.click()
    assert _silent_alerts == [windows_wav, windows_wav]
    tab._cmb_sound.setCurrentIndex(tab._cmb_sound.findData(SOUND_OFF))
    for button in tab._btn_sounds:
        assert not button.isEnabled()
        button.click()
    assert len(_silent_alerts) == 2
    tab._cmb_sound.setCurrentIndex(tab._cmb_sound.findData(SOUND_DEADZONE))
    tab._btn_sounds[0].click()
    assert _silent_alerts[2:] == [WARN]


def test_windows_sound_comes_from_the_sound_scheme(monkeypatch, tmp_path, _silent_alerts):
    winreg = pytest.importorskip("winreg")
    wav = tmp_path / "scheme.wav"
    wav.touch()
    monkeypatch.setenv("DZ_TEST_MEDIA", str(tmp_path))
    asked = []

    def query(_root, key):
        asked.append(key)
        return r"%DZ_TEST_MEDIA%\scheme.wav"
    monkeypatch.setattr(winreg, "QueryValue", query)
    assert sounds.preview_windows() and _silent_alerts == [wav]
    assert asked == [r"AppEvents\Schemes\Apps\.Default\Notification.Default\.Current"]
    monkeypatch.setattr(winreg, "QueryValue", lambda *_a: "")          # у схемі звуків вибрано «(Немає)»
    assert not sounds.preview_windows() and _silent_alerts == [wav]


def test_question_sound_is_short_and_quieter_than_a_warning():
    import array

    def loudness(path):
        with wave.open(str(path)) as f:
            assert f.getsampwidth() == 2 and f.getnchannels() == 1
            data, rate = array.array("h", f.readframes(f.getnframes())), f.getframerate()
        step = rate // 20
        return len(data) / rate, max(sum(x * x for x in data[i:i + step]) for i in range(0, len(data) - step, step))

    seconds, loud = loudness(sounds.QUESTION_FILE)
    assert seconds <= 0.5 and loud < loudness(WARN)[1] and loud < loudness(CRIT)[1]


@pytest.mark.parametrize("saved,played,native_icon", [
    (SOUND_DEADZONE, [sounds.SOUNDS_DIR / "question.wav"], False), (SOUND_WINDOWS, [], True), (SOUND_OFF, [], False),
])
def test_unsaved_menu_sound(qapp, _silent_alerts, monkeypatch, saved, played, native_icon):
    """Значок QMessageBox.Warning змушує Qt грати звук Windows, тому він лишається лише для «Стандартний Windows»."""
    from PySide6.QtWidgets import QMessageBox
    from netops.config.settings import Settings
    Settings.instance().set("notifications", {"sound": saved})
    tab = SettingsTab()
    other = SOUND_OFF if saved != SOUND_OFF else SOUND_DEADZONE        # незбережений вибір не діє
    tab._cmb_sound.setCurrentIndex(tab._cmb_sound.findData(other))
    boxes = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: boxes.append(box))
    tab._ask_unsaved()
    assert _silent_alerts == played
    assert (boxes[0].icon() == QMessageBox.Icon.Warning) is native_icon
    assert native_icon or not boxes[0].iconPixmap().isNull()           # трикутник видно в будь-якому разі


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
