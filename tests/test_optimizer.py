"""Dead Zone Optimizer: кнопка, завантаження з перевіркою SHA256, запуск від адміністратора.

Справжніх мережевих запитів, запиту UAC і запуску EXE тести не роблять.
"""
import hashlib
import io
import os
import sys

import pytest
from PySide6.QtWidgets import QApplication

from netops.core import elevate
from netops.gui import instal
from netops.i18n import _

PAYLOAD = b"MZ fake optimizer"
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()
URL = "https://example.invalid/DeadZoneOptimizer.exe"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def published(monkeypatch, tmp_path):
    monkeypatch.setattr(instal, "DOWNLOAD_URL", URL)
    monkeypatch.setattr(instal, "SHA256", DIGEST)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))


class _Response(io.BytesIO):
    headers = {"Content-Length": str(len(PAYLOAD))}


def _download(monkeypatch, dest, url=URL, sha256=DIGEST):
    monkeypatch.setattr(instal.urllib.request, "urlopen", lambda *a, **k: _Response(PAYLOAD))
    thread = instal.DownloadThread(url, str(dest), sha256)
    done, failed = [], []
    thread.finished_ok.connect(done.append)
    thread.failed.connect(failed.append)
    thread.run()                       # без запуску потоку: сигнали приходять синхронно
    return done, failed


def test_download_keeps_only_a_file_with_matching_hash(qapp, monkeypatch, tmp_path):
    done, failed = _download(monkeypatch, tmp_path / "ok" / "a.exe")
    assert done and not failed and (tmp_path / "ok" / "a.exe").read_bytes() == PAYLOAD
    done, failed = _download(monkeypatch, tmp_path / "bad" / "a.exe", sha256="0" * 64)
    assert failed and not done and list((tmp_path / "bad").iterdir()) == []


def test_download_refuses_plain_http(qapp, monkeypatch, tmp_path):
    done, failed = _download(monkeypatch, tmp_path / "a.exe", url="http://example.invalid/a.exe")
    assert not done and failed == [_("Download refused: the address is not HTTPS")]


def test_each_download_goes_into_an_empty_folder(published, tmp_path):
    first, second = instal.install_path(), instal.install_path()
    assert os.path.dirname(first) != os.path.dirname(second)
    assert first.startswith(str(tmp_path)) and os.listdir(os.path.dirname(second)) == []


windows_only = pytest.mark.skipif(os.name != "nt", reason="UAC є лише у Windows")


@windows_only
def test_verified_file_is_locked_while_being_started(monkeypatch, tmp_path):
    exe = tmp_path / "a.exe"
    exe.write_bytes(PAYLOAD)
    seen = []

    def fake_shell(path):
        with pytest.raises(PermissionError):
            open(path, "wb")                       # підмінити файл під час запуску не можна
        with pytest.raises(PermissionError):
            os.remove(path)
        seen.append(path)
        return 42

    monkeypatch.setattr(elevate, "_shell_runas", fake_shell)
    elevate.run_as_admin(str(exe), DIGEST)
    assert seen == [os.path.realpath(exe)]
    exe.write_bytes(b"after")                      # після запуску файл звільнено


@windows_only
def test_changed_file_is_never_started(monkeypatch, tmp_path):
    exe = tmp_path / "a.exe"
    exe.write_bytes(PAYLOAD + b"tampered")
    monkeypatch.setattr(elevate, "_shell_runas", lambda path: pytest.fail("запуск не мав відбутися"))
    with pytest.raises(elevate.LaunchError):
        elevate.run_as_admin(str(exe), DIGEST)


@windows_only
def test_declined_uac_is_reported(monkeypatch, tmp_path):
    exe = tmp_path / "a.exe"
    exe.write_bytes(PAYLOAD)
    monkeypatch.setattr(elevate, "_shell_runas", lambda path: 5)
    with pytest.raises(elevate.LaunchError) as err:
        elevate.run_as_admin(str(exe), DIGEST)
    assert str(err.value) == _("Administrator rights were not granted, the Optimizer was not started")


def test_button_is_back_and_unpublished_optimizer_downloads_nothing(qapp, monkeypatch):
    from netops.gui.recommendations import _OptimizerPromoCard

    monkeypatch.setattr(instal, "DOWNLOAD_URL", "")
    monkeypatch.setattr(instal, "SHA256", "")
    monkeypatch.setattr(instal.urllib.request, "urlopen", lambda *a, **k: pytest.fail("без мережі"))
    card = _OptimizerPromoCard()
    assert not card._btn_download.isHidden()
    window = instal.Installer()
    window.start()
    assert window.dl is None
    assert window.card.status.text().endswith(_("The Optimizer is not published yet"))
    assert not window.card.close_button.isHidden() and window.card.retry.isHidden()


def test_finished_download_starts_optimizer_and_retry_does_not_download_again(qapp, published, monkeypatch,
                                                                              tmp_path):
    exe = tmp_path / "a.exe"
    exe.write_bytes(PAYLOAD)
    calls = []

    def fake_run(path, sha256):
        calls.append((path, sha256))
        if len(calls) == 1:
            raise instal.LaunchError("declined")

    monkeypatch.setattr(instal, "run_as_admin", fake_run)
    monkeypatch.setattr(instal.QTimer, "singleShot", lambda ms, fn: fn())
    monkeypatch.setattr(instal.urllib.request, "urlopen", lambda *a, **k: pytest.fail("повторне завантаження"))
    window = instal.Installer()
    window.show()
    window._on_ok(str(exe))                       # завантаження щойно закінчилось
    assert calls == [(str(exe), DIGEST)] and not window.card.retry.isHidden()
    window.card.retry.click()
    assert len(calls) == 2 and window.dl is None
    window.close()
