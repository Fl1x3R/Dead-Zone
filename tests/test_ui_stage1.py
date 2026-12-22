"""
Етап 1 переробки інтерфейсу: смуги прокрутки, бейдж типу підключення, підказки лише з лівим Ctrl,
бічне меню (лінія праворуч, довше закривання), без підказок на картках прийому / передачі / RTT.
Лівий Ctrl і положення курсора підмінено.
"""
import sys

import pytest
from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QApplication, QLabel, QTableWidget, QTableWidgetItem

from netops.gui import hints, scrollbars
from netops.gui.main_window import MainWindow
from netops.gui.theme import ICONS_DIR


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def win(qapp):
    window = MainWindow()
    window.show()
    qapp.processEvents()
    yield window
    window._quitting = True
    window.close()


def test_scrollbar_style_and_arrows(win, qapp):
    css = scrollbars.stylesheet()
    for name in ("up", "down", "left", "right"):
        assert (ICONS_DIR / f"scroll_{name}.png").exists() and f"scroll_{name}.png" in css
    assert "QScrollBar::handle:vertical" in win.styleSheet() and "QScrollBar::handle:vertical" in qapp.styleSheet()
    win.setStyleSheet(win.styleSheet())                          # стиль розбирається без помилок


def test_badge_is_as_tall_as_settings_button(win):
    assert win._lbl_conn_topbar.height() == win._btn_settings_topbar.height() == 34


def test_native_tooltips_are_swallowed(win, qapp):
    controller = hints.install(qapp)
    label = QLabel("x")
    label.setToolTip("пояснення")
    event = QHelpEvent(QEvent.Type.ToolTip, QPoint(1, 1), QPoint(1, 1))
    assert controller.eventFilter(label, event) is True
    assert controller.eventFilter(label, QEvent(QEvent.Type.Paint)) is False


def test_hint_shown_only_with_left_ctrl(win, qapp, monkeypatch):
    controller = hints.install(qapp)
    button = win._btn_settings_topbar
    monkeypatch.setattr(hints.QApplication, "widgetAt", staticmethod(lambda *a: button))
    monkeypatch.setattr(hints, "left_ctrl_down", lambda: False)
    controller.tick()
    assert not controller.popup.isVisible()
    monkeypatch.setattr(hints, "left_ctrl_down", lambda: True)
    controller.tick()
    assert controller.popup.isVisible() and controller.popup.lines() == [button.toolTip()]
    monkeypatch.setattr(hints, "left_ctrl_down", lambda: False)
    controller.tick()
    assert not controller.popup.isVisible()


def test_hint_sources(qapp):
    card = QLabel()
    hints.attach(card, "Utilization\nHow full the link is compared with its capacity. Above 70% - warning, above 90% - critical.")
    assert hints.lines_at(card, QPoint())[0] == "Утилізація"
    html_tip = QLabel()
    html_tip.setToolTip("<qt>Ім&#x27;я<br>192.168.0.1</qt>")
    assert hints.lines_at(html_tip, QPoint()) == ["Ім'я", "192.168.0.1"]
    table = QTableWidget(1, 1)
    item = QTableWidgetItem("x")
    item.setToolTip("комірка")
    table.setItem(0, 0, item)
    table.resize(200, 100)
    table.show()
    qapp.processEvents()
    pos = table.viewport().mapToGlobal(table.visualItemRect(item).center())
    assert hints.lines_at(table.viewport(), pos) == ["комірка"]
    table.close()
    assert hints.lines_at(None, QPoint()) == []


def test_side_menu_items_have_hints_and_close_slower(win):
    menu = win._side_menu
    assert all(item.toolTip() for item in menu._items)
    assert menu.CLOSE_MS == 620
    menu.open_menu()
    menu.close_menu()
    assert menu._anim.duration() == 620
    menu.grab()                                                   # малювання з лінією не падає
    win.set_language("en")
    assert menu._items[0].toolTip().startswith("Live charts")
    win.set_language("uk")


def test_every_requested_place_has_an_explanation(win, qapp):
    dash, topo, devices, events, recs = (win._tab_dashboard, win._tab_topology, win._tab_devices,
                                         win._tab_events, win._tab_recommendations)
    widgets = [dash._kpi_rx, dash._kpi_tx, dash._kpi_rtt, dash._kpi_jitter, dash._kpi_loss, dash._kpi_dev,
               dash._kpi_util, dash._source_combo, dash._period_combo, dash._lbl_source, dash._lbl_period,
               topo._btn_fit, topo._btn_layout, topo._btn_refresh, topo._btn_save_layout,
               devices._txt_search, devices._cmb_type, devices._cmb_state, devices._cmb_trust, devices._chk_private, devices._btn_trust_all,
               events._search, events._cmb_level, events._cmb_category, events._cmb_period, events._btn_reset,
               events._btn_clear, recs._btn_analyze, recs._btn_what_if, recs._btn_export, recs._analysis_frame,
               recs._cards[0], recs._promo]
    for widget in widgets:
        lines = hints.lines_at(widget, QPoint())
        assert len(lines) >= 2, widget
    assert "RTT" in hints.lines_at(dash._kpi_rtt, QPoint())[0]
    from PySide6.QtCore import Qt

    from netops.gui.devices_tab import _COLUMNS

    for col in range(len(_COLUMNS)):
        assert devices._model.headerData(col, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole)
    for col in range(5):
        assert events._table.horizontalHeaderItem(col).toolTip()


def test_header_hint_under_cursor(win, qapp):
    events = win._tab_events
    win._tabs.setCurrentWidget(events)
    qapp.processEvents()
    header = events._table.horizontalHeader()
    pos = header.viewport().mapToGlobal(QPoint(header.sectionViewportPosition(1) + 5, 5))
    assert hints.lines_at(header.viewport(), pos)[0] == "Рівень"


def test_side_menu_line_visible_when_open(win, qapp):
    menu = win._side_menu
    menu.open_menu()
    menu._anim.stop()
    menu._reveal.stop()
    menu._apply(1.0)
    qapp.processEvents()
    img = menu.parentWidget().grab().toImage()
    assert any(img.pixelColor(x, 200).name() == "#969696" for x in range(menu.PANEL_W - 4, menu.PANEL_W + 1))
    menu.close_menu()


def test_sidebar_logo_uses_sharp_icon_size():
    """QPixmap бере з .ico перший розмір (16x16): логотип не повинен бути розтягнутим."""
    from netops.gui.main_window import MainWindow

    assert MainWindow._get_logo_pixmap(76).width() == 76
