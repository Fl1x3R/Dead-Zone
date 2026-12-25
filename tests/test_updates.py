"""Оновлення: вибір релізу, доба між перевірками, завантаження з SHA256, вікно вибору, налаштування."""
import hashlib
import sys
import time

import pytest
from PySide6.QtWidgets import QApplication

import netops
import netops.gui.main_window as main_window_module
from netops.core import paths, updates
from netops.core.elevate import LaunchError
from netops.gui.main_window import MainWindow
from netops.gui.update_dialog import UpdateDialog

DATA = b"installer" * 1000
SHA = hashlib.sha256(DATA).hexdigest()


def item(tag, prerelease=False, **asset):
    values = {"name": f"DeadZone-Setup-{tag}.exe", "size": len(DATA), "digest": f"sha256:{SHA}",
              "browser_download_url": f"{updates.RELEASES_URL}/download/{tag}/DeadZone-Setup-{tag}.exe", **asset}
    return {"tag_name": tag, "prerelease": prerelease, "body": "notes", "assets": [values],
            "html_url": f"{updates.RELEASES_URL}/tag/{tag}"}


def release(version="99.0.0"):
    return updates.pick_update([item(version)], "1.0.0")


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def win(qapp):
    window = MainWindow()
    window._settings.set("setup_completed", True)
    yield window
    window._quitting = True
    window.close()


@pytest.fixture
def server(monkeypatch, tmp_path):
    """Підміна requests: жодних звернень до мережі."""
    class Response:
        content = DATA

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def raise_for_status(self):
            pass

        def iter_content(self, _size):
            yield self.content[:4000]
            yield self.content[4000:]

    monkeypatch.setattr(updates.requests, "get", lambda *a, **k: Response())
    monkeypatch.setattr(paths, "cache_dir", lambda: tmp_path / "cache")
    return Response


def _wait(qapp, condition, seconds=5.0):
    end = time.time() + seconds
    while not condition() and time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert condition()


# --- вибір релізу -----------------------------------------------------------------------------------

def test_version_order():
    order = ["0.5.0", "0.6.0b1", "v0.6.0-beta.2", "0.6.0rc1", "0.6.0", "0.6.1", "0.10.0", "1.0"]
    parsed = [updates.parse_version(v) for v in order]
    assert None not in parsed and parsed == sorted(parsed) and len(set(parsed)) == len(parsed)
    assert updates.parse_version("Versions") is None and updates.parse_version(netops.__version__)


def test_newest_release_with_installer_is_chosen():
    items = [item("0.7.0"), item("0.9.0", name="source.zip"), item("0.8.0"), item("Versions"), item("0.6.0")]
    assert updates.pick_update(items, "0.7.0").version == "0.8.0"
    assert updates.pick_update(items, "0.8.0") is None


def test_beta_is_offered_only_to_beta_users():
    items = [item("1.1.0b1", prerelease=True), item("1.0.0")]
    assert updates.pick_update(items, "1.0.0") is None
    assert updates.pick_update(items, "1.0.0b1").version == "1.1.0b1"


@pytest.mark.parametrize("bad", [
    {"digest": None}, {"digest": "sha256:123"}, {"digest": f"md5:{SHA}"}, {"size": 0},
    {"browser_download_url": "https://evil.example/DeadZone-Setup-2.0.0.exe"},
    {"browser_download_url": "http://github.com/Fl1x3R/Dead-Zone/releases/download/2.0.0/x.exe"},
    {"name": "..\\DeadZone-Setup-2.0.0.exe"},
])
def test_untrusted_asset_is_ignored(bad):
    assert updates.pick_update([item("2.0.0", **bad)], "1.0.0") is None


def test_once_a_day():
    now = 1_000_000.0
    assert updates.is_due(0, now) and updates.is_due(now - 86_401, now)
    assert not updates.is_due(now - 3600, now)
    assert updates.is_due(now + 3600, now)          # годинник перевели назад


# --- завантаження -----------------------------------------------------------------------------------

def test_download_is_verified_and_replaces_old_one(server, tmp_path):
    seen = []
    first = updates.download(release(), seen.append, lambda: False)
    assert open(first, "rb").read() == DATA and seen[-1] == 100
    updates.download(release(), seen.append, lambda: False)
    assert len(list((tmp_path / "cache" / "updates").rglob("*.exe"))) == 1


@pytest.mark.parametrize("content", [DATA[:-1] + b"X", DATA[:-5], DATA + b"more"])
def test_changed_file_is_deleted(server, tmp_path, content):
    server.content = content
    with pytest.raises(ValueError):
        updates.download(release(), lambda _p: None, lambda: False)
    assert not list((tmp_path / "cache").rglob("*.exe"))


def test_cancel_leaves_nothing(server, tmp_path):
    with pytest.raises(updates.Cancelled):
        updates.download(release(), lambda _p: None, lambda: True)
    assert not list((tmp_path / "cache").rglob("*.exe"))


def test_installer_is_checked_again_before_start(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(updates, "_start", lambda command, cwd: started.append(command))
    path = tmp_path / "setup.exe"
    path.write_bytes(DATA)
    updates.launch_installer(str(path), SHA)
    assert started[0][1:] == ["/SILENT", "/NORESTART", "/UPDATE=1"]
    path.write_bytes(b"other")
    with pytest.raises(LaunchError):
        updates.launch_installer(str(path), SHA)
    assert len(started) == 1


# --- вікно ------------------------------------------------------------------------------------------

def test_dialog_downloads_and_starts_installer(qapp, server, monkeypatch):
    launched, closed = [], []
    monkeypatch.setattr(updates, "launch_installer", lambda path, sha: launched.append(sha))
    dlg = UpdateDialog(release(), self_update=True)
    dlg.installer_started.connect(lambda: closed.append(True))
    dlg.open()
    assert launched == []                            # без натискання нічого не відбувається
    dlg._btn_update.click()
    _wait(qapp, lambda: closed)
    assert launched == [SHA]


def test_dialog_shows_error_and_allows_retry(qapp, server):
    server.content = b"bad"
    dlg = UpdateDialog(release(), self_update=True)
    dlg.open()
    dlg._btn_update.click()
    _wait(qapp, lambda: not dlg._btn_update.isHidden())
    assert "hash" in dlg._lbl_status.text() or "пошкоджен" in dlg._lbl_status.text()
    dlg.reject()


def test_not_installed_copy_opens_page(qapp, monkeypatch):
    opened = []
    monkeypatch.setattr("netops.gui.update_dialog.QDesktopServices.openUrl", lambda url: opened.append(url.toString()))
    assert updates.can_self_update() is False        # запуск з коду
    dlg = UpdateDialog(release())
    dlg.open()
    dlg._btn_update.click()
    assert opened == [f"{updates.RELEASES_URL}/tag/99.0.0"]


# --- головне вікно ----------------------------------------------------------------------------------

def test_automatic_check_rules(win, monkeypatch):
    started = []
    monkeypatch.setattr(main_window_module.UpdateChecker, "start", lambda self: started.append(True))
    s = win._settings
    s.set("update_check_enabled", False)
    win._check_updates_if_due()
    s.set("update_check_enabled", True)
    s.set("setup_completed", False)                  # ще триває перший запуск
    win._check_updates_if_due()
    assert started == []
    s.set("setup_completed", True)
    s.set("update_last_check", time.time() - 3600)   # минулий запуск був годину тому: перевіряємо все одно
    win._check_updates_if_due()
    win._check_updates_if_due()                      # друга перевірка одночасно не стартує
    assert started == [True]
    win._on_update_checked(None)
    assert not updates.is_due(s.get("update_last_check"))
    win._check_updates_if_due()                      # далі, поки програма працює, - раз на добу
    assert started == [True]
    s.set("update_last_check", time.time() - 86_401)
    win._check_updates_if_due()
    assert started == [True, True]


def test_failed_startup_check_is_silent_and_retried(win, monkeypatch):
    started = []
    monkeypatch.setattr(main_window_module.UpdateChecker, "start", lambda self: started.append(True))
    win._settings.set("update_last_check", time.time() - 3600)
    win._check_updates_if_due()
    win._on_update_check_failed()                    # немає мережі
    assert win._tab_settings._lbl_updates.text() == "" and win._pending_update is None
    win._check_updates_if_due()                      # за годину таймер пробує ще раз
    assert started == [True, True]


def test_first_check_timer(win, monkeypatch):
    checks = []
    monkeypatch.setattr(win, "_check_updates_if_due", lambda: checks.append(True))
    timer = win._first_update_check
    assert timer.isActive() and timer.interval() == 60_000      # запуск у трей: startup_ready не настане
    win._on_first_update_check()
    assert checks == [True]
    win._startup_ready_emitted = False
    win.show()
    win._on_first_update_check()                     # вікно видно, але воно ще завантажується
    assert checks == [True] and timer.isActive()
    win._startup_ready_emitted = True
    win.startup_ready.emit()
    assert timer.interval() == 5000
    win._on_first_update_check()
    assert checks == [True, True]


def test_skipped_version_is_silent_but_manual_check_shows_it(win, monkeypatch):
    shown = []
    monkeypatch.setattr(win, "_show_update_dialog", lambda r: shown.append(r.version))
    win.show()
    win._on_update_skipped("99.0.0")
    win._on_update_checked(release())
    assert shown == []
    win._on_update_checked(release("99.1.0"))        # новіша за пропущену
    win.check_updates_now()
    win._on_update_checked(release())
    assert shown == ["99.1.0", "99.0.0"]
    assert "99.0.0" in win._tab_settings._lbl_updates.text() and win._tab_settings._btn_updates.isEnabled()


def test_hidden_window_waits_until_opened(win, monkeypatch):
    shown = []
    monkeypatch.setattr(win, "_show_update_dialog", lambda r: shown.append(r.version))
    win._on_update_checked(release())
    assert shown == [] and win._pending_update is not None
    win.show_from_tray()
    assert shown == ["99.0.0"]


def test_failed_manual_check_reports_and_retries_later(win):
    win.check_updates_now()
    assert not win._tab_settings._btn_updates.isEnabled()
    win._on_update_check_failed()
    assert win._tab_settings._btn_updates.isEnabled() and win._tab_settings._lbl_updates.text()
    assert updates.is_due(win._settings.get("update_last_check"))
