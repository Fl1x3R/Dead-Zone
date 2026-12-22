"""
gui/update_dialog.py
====================
Вікно «Є нова версія»: яка версія встановлена, яка вийшла, що змінилось, і вибір користувача - оновити,
пізніше або пропустити цю версію. Тут же фонові запити (core/updates.py), щоб інтерфейс не завмирав.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QTextDocument
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QTextBrowser, QVBoxLayout,
)

from netops import __version__
from netops.core import updates
from netops.core.elevate import LaunchError
from netops.gui.theme import Colors
from netops.i18n import _

logger = logging.getLogger(__name__)


class _Background(QObject):
    """Робота у фоновому потоці. Потік - демон: вихід з програми не чекає на відповідь
    сервера. Об'єкт без батька: його тримає сам потік, тож закриття вікна не знищує його посеред роботи."""

    def _run(self, work: Callable[[], None]) -> None:
        def guarded() -> None:
            try:
                work()
            except RuntimeError as exc:         # вікно вже закрито, сигнал нікому приймати
                logger.debug("updates: %s", exc)

        threading.Thread(target=guarded, name="updates", daemon=True).start()


class UpdateChecker(_Background):
    finished = Signal(object)      # Release або None
    failed = Signal()

    def start(self) -> None:
        self._run(self._check)

    def _check(self) -> None:
        try:
            release = updates.fetch_update(__version__)
        except Exception as exc:   # noqa: BLE001 - немає мережі, GitHub недоступний, дивна відповідь
            logger.info("updates: перевірка не вдалася: %s", exc)
            self.failed.emit()
            return
        self.finished.emit(release)


class Downloader(_Background):
    progress = Signal(int)
    finished = Signal(str)
    failed = Signal(str)           # порожній текст - скасовано користувачем

    def __init__(self, release: updates.Release) -> None:
        super().__init__()
        self._release = release
        self._stop = threading.Event()

    def start(self) -> None:
        self._run(self._download)

    def cancel(self) -> None:
        self._stop.set()

    def _download(self) -> None:
        try:
            path = updates.download(self._release, self.progress.emit, self._stop.is_set)
        except updates.Cancelled:
            self.failed.emit("")
        except RuntimeError:
            raise
        except Exception as exc:   # noqa: BLE001
            self.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.finished.emit(path)


class UpdateDialog(QDialog):
    skipped = Signal(str)          # користувач не хоче бачити цю версію
    installer_started = Signal()   # програма має закритись

    def __init__(self, release: updates.Release, parent=None, self_update: Optional[bool] = None) -> None:
        super().__init__(parent)
        self._release = release
        self._self_update = updates.can_self_update() if self_update is None else self_update
        self._downloader: Optional[Downloader] = None
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Dead Zone")
        self.setMinimumWidth(560)
        self.setStyleSheet(f"""
            QDialog {{ background: {Colors.SURFACE_RAISED}; color: {Colors.TEXT_PRIMARY};
                       font-family: 'Montserrat', sans-serif; }}
            QLabel {{ color: {Colors.TEXT_PRIMARY}; background: transparent; }}
            QTextBrowser {{ background: {Colors.PANEL_DARK}; color: {Colors.TEXT_PRIMARY};
                       border: 1px solid #969696; border-radius: 6px; padding: 4px 8px; }}
            QProgressBar {{ background: {Colors.PANEL_DARK}; border: 1px solid #969696; border-radius: 4px;
                       max-height: 8px; }}
            QProgressBar::chunk {{ background: #8A0F0F; border-radius: 3px; }}
            QPushButton {{ background: {Colors.PANEL_DARK}; color: {Colors.TEXT_PRIMARY}; border: 1px solid #969696;
                          border-radius: 6px; padding: 6px 14px; font-weight: 600; }}
            QPushButton:hover {{ border-color: #8A0F0F; }}
            QPushButton#primary {{ background: #8A0F0F; border: none; font-weight: 700; }}
            QPushButton#primary:hover {{ background: #a62121; }}
        """)

        lyt = QVBoxLayout(self)
        lyt.setSpacing(10)
        title = QLabel(_("A new version of Dead Zone is available"))
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        title.setWordWrap(True)
        lyt.addWidget(title)
        lyt.addWidget(QLabel(_("Your version: {current} · New version: {new}").format(
            current=__version__, new=release.version)))
        if release.notes:
            lyt.addWidget(QLabel(_("What's new:")))
            notes = QTextBrowser()
            notes.setOpenExternalLinks(True)
            # Текст релізу прийшов з мережі: лише Markdown, без вбудованого HTML
            notes.document().setMarkdown(release.notes, QTextDocument.MarkdownFeature.MarkdownNoHTML
                                         | QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
            notes.setMinimumHeight(200)
            lyt.addWidget(notes, stretch=1)

        self._lbl_status = QLabel(
            _("Dead Zone will close, update and start again. Your settings and history are kept.")
            if self._self_update else
            _("This copy was not installed by the installer, so it cannot update itself. "
              "Download the new version from its page."))
        self._lbl_status.setWordWrap(True)
        self._lbl_status.setStyleSheet(f"color: {Colors.TEXT_MUTED}; font-size: 11px;")
        lyt.addWidget(self._lbl_status)
        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.hide()
        lyt.addWidget(self._bar)

        buttons = QHBoxLayout()
        self._btn_update = QPushButton(_("Update") if self._self_update else _("Open the download page"))
        self._btn_update.setObjectName("primary")
        self._btn_later = QPushButton(_("Later"))
        self._btn_skip = QPushButton(_("Skip this version"))
        self._btn_cancel = QPushButton(_("Cancel"))
        self._btn_cancel.hide()
        for btn in (self._btn_update, self._btn_later, self._btn_skip, self._btn_cancel):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
        buttons.addWidget(self._btn_update)
        buttons.addWidget(self._btn_later)
        buttons.addStretch()
        buttons.addWidget(self._btn_skip)
        buttons.addWidget(self._btn_cancel)
        lyt.addLayout(buttons)
        self._btn_update.clicked.connect(self._on_update)
        self._btn_later.clicked.connect(self.reject)
        self._btn_skip.clicked.connect(self._on_skip)
        self._btn_cancel.clicked.connect(self._on_cancel)

    def _on_skip(self) -> None:
        self.skipped.emit(self._release.version)
        self.reject()

    def _on_update(self) -> None:
        if not self._self_update:
            QDesktopServices.openUrl(QUrl(self._release.page_url))
            self.accept()
            return
        self._set_busy(True)
        self._on_progress(0)
        self._downloader = Downloader(self._release)
        self._downloader.progress.connect(self._on_progress)
        self._downloader.finished.connect(self._on_downloaded)
        self._downloader.failed.connect(self._on_failed)
        self._downloader.start()

    def _set_busy(self, busy: bool) -> None:
        self._bar.setVisible(busy)
        self._btn_cancel.setVisible(busy)
        for btn in (self._btn_update, self._btn_later, self._btn_skip):
            btn.setVisible(not busy)

    def _on_progress(self, percent: int) -> None:
        self._bar.setValue(percent)
        self._lbl_status.setText(_("Downloading the update… {percent}%").format(percent=percent))

    def _on_downloaded(self, path: str) -> None:
        self._downloader = None
        try:
            updates.launch_installer(path, self._release.sha256)
        except LaunchError as exc:
            self._on_failed(str(exc))
            return
        self.accept()
        self.installer_started.emit()

    def _on_failed(self, message: str) -> None:
        self._downloader = None
        self._set_busy(False)
        self._lbl_status.setText(_("Error: {message}").format(message=message) if message else "")

    def _on_cancel(self) -> None:
        if self._downloader is not None:
            self._downloader.cancel()

    def done(self, result: int) -> None:
        """Закриття вікна (Esc, хрестик) під час завантаження скасовує його."""
        self._on_cancel()
        if self._downloader is not None:
            self._downloader.finished.disconnect(self._on_downloaded)
        super().done(result)
