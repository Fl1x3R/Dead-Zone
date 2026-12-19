"""Зв'язок з розробником (0.6.0 beta): лист у поштовій програмі / Gmail, технічні відомості без адрес."""
import sys
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from PySide6.QtWidgets import QApplication

import netops
from netops.core.feedback import MAX_BODY, SUPPORT_EMAIL, Diagnostics, build_body, build_subject, gmail_url, mailto_url
from netops.gui.feedback_dialog import FeedbackDialog
from netops.gui.settings_tab import SettingsTab


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def diag():
    return Diagnostics(language="uk", connection="Wi-Fi 192.168.1.20", router_method="upnp",
                       driver_status=["Keenetic: works, client AA:BB:CC:DD:EE:FF"], devices=7)


def test_technical_details_have_no_addresses():
    text = "\n".join(diag().lines())
    assert f"Dead Zone {netops.__version__}" in text and "Devices online: 7" in text
    assert "192.168.1.20" not in text and "AA:BB:CC:DD:EE:FF" not in text
    assert "<ip>" in text and "<mac>" in text


def test_subject_body_and_limit():
    assert build_subject("idea").endswith("Suggestion") and netops.__version__ in build_subject("bug")
    body = build_body("Графік не оновлюється", diag(), "Технічні відомості")
    assert body.startswith("Графік не оновлюється") and "--- Технічні відомості ---" in body
    assert "Language: uk" in body
    assert build_body("текст", None) == "текст"
    assert len(build_body("x" * 5000, diag())) == MAX_BODY


def test_mailto_and_gmail_urls_encode_text():
    url = mailto_url("Тема", "Рядок 1\nРядок 2 & ще")
    assert url.startswith(f"mailto:{SUPPORT_EMAIL}?subject=")
    query = url.split("?", 1)[1]
    assert "+" not in query and "%0D%0A" in query                    # пробіли %20, рядки CRLF (RFC 6068)
    assert unquote(query.split("body=")[1]) == "Рядок 1\r\nРядок 2 & ще"
    params = parse_qs(urlparse(gmail_url("Тема", "Текст")).query)
    assert params["to"] == [SUPPORT_EMAIL] and params["su"] == ["Тема"] and params["view"] == ["cm"]


def test_dialog_requires_message_and_opens_mail(qapp):
    opened = []
    dlg = FeedbackDialog(diag(), opener=lambda url: opened.append(url.toString()) or True)
    dlg._btn_mail.click()
    assert opened == [] and dlg._lbl_status.text()                   # порожній текст - нічого не відкривається
    dlg._txt_message.setPlainText("Не працює драйвер роутера")
    dlg._btn_mail.click()
    assert len(opened) == 1 and opened[0].startswith(f"mailto:{SUPPORT_EMAIL}")
    assert "Keenetic" in unquote(opened[0])


def test_dialog_without_details_and_gmail(qapp):
    opened = []
    dlg = FeedbackDialog(diag(), opener=lambda url: opened.append(url.toString()) or True)
    dlg._txt_message.setPlainText("Ідея")
    dlg._chk_details.setChecked(False)
    assert dlg._preview.isHidden() and "Language" not in dlg.body()
    dlg._cmb_kind.setCurrentIndex(1)
    dlg._btn_gmail.click()
    assert opened[0].startswith("https://mail.google.com/") and "Suggestion" in unquote(opened[0])


def test_dialog_reports_when_no_mail_app(qapp):
    dlg = FeedbackDialog(diag(), opener=lambda url: False)
    dlg._txt_message.setPlainText("Питання")
    dlg._btn_mail.click()
    assert SUPPORT_EMAIL in dlg._lbl_status.text() and dlg.result() == 0


def test_settings_has_contact_button_and_diagnostics(qapp):
    tab = SettingsTab("192.168.0.1")
    assert tab._btn_contact.text()
    tab.set_device_count(5)
    d = tab.feedback_diagnostics()
    assert d.devices == 5 and d.language in ("uk", "en")
