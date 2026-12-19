"""
gui/feedback_dialog.py
======================
Вікно «Зв'язатися з розробником» (0.6.0 beta): тип звернення, текст, технічні відомості за згодою.
Лист відкривається в поштовій програмі користувача (mailto:) або в Gmail у браузері - програма нічого
не надсилає сама (core/feedback.py).
"""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QTextEdit, QVBoxLayout,
)

from netops.core.feedback import SUPPORT_EMAIL, Diagnostics, build_body, build_subject, gmail_url, mailto_url
from netops.gui.theme import Colors
from netops.i18n import N_, _

_KINDS = (("bug", N_("Problem or error")), ("idea", N_("Suggestion")), ("question", N_("Question")))


class FeedbackDialog(QDialog):
    def __init__(self, diagnostics: Diagnostics, parent=None,
                 opener: Optional[Callable[[QUrl], bool]] = None) -> None:
        super().__init__(parent)
        self._diagnostics = diagnostics
        self._open = opener or QDesktopServices.openUrl      # тести підмінюють
        self.setWindowTitle(_("Contact the developer"))
        self.setMinimumWidth(560)
        self.setStyleSheet(f"""
            QDialog {{ background: {Colors.SURFACE_RAISED}; color: {Colors.TEXT_PRIMARY};
                       font-family: 'Montserrat', sans-serif; }}
            QLabel, QCheckBox {{ color: {Colors.TEXT_PRIMARY}; background: transparent; }}
            QComboBox, QTextEdit, QPlainTextEdit {{ background: {Colors.PANEL_DARK}; color: {Colors.TEXT_PRIMARY};
                       border: 1px solid #969696; border-radius: 6px; padding: 4px 8px; }}
            QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-color: #8A0F0F; }}
            QPushButton {{ background: {Colors.PANEL_DARK}; color: {Colors.TEXT_PRIMARY}; border: 1px solid #969696;
                          border-radius: 6px; padding: 6px 14px; font-weight: 600; }}
            QPushButton:hover {{ border-color: #8A0F0F; }}
            QPushButton#primary {{ background: #8A0F0F; border: none; font-weight: 700; }}
            QPushButton#primary:hover {{ background: #a62121; }}
        """)

        lyt = QVBoxLayout(self)
        lyt.setSpacing(10)
        intro = QLabel(_("Describe a problem, a suggestion or a question. The letter opens in your mail app "
                         "or in Gmail - you will see the whole text before sending it."))
        intro.setWordWrap(True)
        lyt.addWidget(intro)
        self._lbl_address = QLabel(_("Address: {email}").format(email=SUPPORT_EMAIL))
        self._lbl_address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._lbl_address.setStyleSheet(f"color: {Colors.TEXT_MUTED}; font-size: 11px;")
        lyt.addWidget(self._lbl_address)

        row = QHBoxLayout()
        row.addWidget(QLabel(_("Type:")))
        self._cmb_kind = QComboBox()
        for code, title in _KINDS:
            self._cmb_kind.addItem(_(title), code)
        row.addWidget(self._cmb_kind, stretch=1)
        lyt.addLayout(row)

        self._txt_message = QTextEdit()
        self._txt_message.setAcceptRichText(False)
        self._txt_message.setPlaceholderText(_("What happened? What did you do before it? What did you expect?"))
        self._txt_message.setMinimumHeight(130)
        lyt.addWidget(self._txt_message)

        self._chk_details = QCheckBox(_("Add technical details"))
        self._chk_details.setChecked(True)
        self._chk_details.toggled.connect(self._refresh_preview)
        lyt.addWidget(self._chk_details)
        hint = QLabel(_("Versions, connection type and router driver state. No IP or MAC addresses "
                        "and no device names."))
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {Colors.TEXT_MUTED}; font-size: 11px;")
        lyt.addWidget(hint)
        self._preview = QPlainTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setMaximumHeight(120)
        self._preview.setStyleSheet(f"color: {Colors.TEXT_MUTED}; font-size: 11px;")
        lyt.addWidget(self._preview)

        self._lbl_status = QLabel("")
        self._lbl_status.setWordWrap(True)
        self._lbl_status.setStyleSheet(f"color: {Colors.WARNING}; font-size: 11px;")
        lyt.addWidget(self._lbl_status)

        buttons = QHBoxLayout()
        self._btn_mail = QPushButton(_("Open in mail app"))
        self._btn_mail.setObjectName("primary")
        self._btn_gmail = QPushButton(_("Open in Gmail"))
        self._btn_copy = QPushButton(_("Copy text"))
        self._btn_cancel = QPushButton(_("Cancel"))
        for btn in (self._btn_mail, self._btn_gmail, self._btn_copy, self._btn_cancel):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
        buttons.addWidget(self._btn_mail)
        buttons.addWidget(self._btn_gmail)
        buttons.addWidget(self._btn_copy)
        buttons.addStretch()
        buttons.addWidget(self._btn_cancel)
        lyt.addLayout(buttons)
        self._btn_mail.clicked.connect(lambda: self._send(gmail=False))
        self._btn_gmail.clicked.connect(lambda: self._send(gmail=True))
        self._btn_copy.clicked.connect(self._copy)
        self._btn_cancel.clicked.connect(self.reject)
        self._refresh_preview()

    # --- лист -------------------------------------------------------------------------------------
    def subject(self) -> str:
        return build_subject(self._cmb_kind.currentData())

    def body(self) -> str:
        details = self._diagnostics if self._chk_details.isChecked() else None
        return build_body(self._txt_message.toPlainText(), details, _("Technical details"))

    def _refresh_preview(self) -> None:
        self._preview.setVisible(self._chk_details.isChecked())
        self._preview.setPlainText("\n".join(self._diagnostics.lines()))

    def _has_message(self) -> bool:
        if self._txt_message.toPlainText().strip():
            return True
        self._lbl_status.setText(_("Please describe the problem, suggestion or question first."))
        self._txt_message.setFocus()
        return False

    def _send(self, gmail: bool) -> None:
        if not self._has_message():
            return
        url = gmail_url(self.subject(), self.body()) if gmail else mailto_url(self.subject(), self.body())
        if self._open(QUrl(url)):
            self.accept()
            return
        self._lbl_status.setText(_("Could not open a mail app. Use Gmail, or copy the text and send it to {email}.")
                                 .format(email=SUPPORT_EMAIL))

    def _copy(self) -> None:
        if not self._has_message():
            return
        QGuiApplication.clipboard().setText(f"{SUPPORT_EMAIL}\n{self.subject()}\n\n{self.body()}")
        self._lbl_status.setText(_("Copied: paste it into a new letter to {email}.").format(email=SUPPORT_EMAIL))
