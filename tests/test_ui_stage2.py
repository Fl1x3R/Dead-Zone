"""
Етап 2 переробки інтерфейсу: «Рекомендації» (порядок блоків, без заголовка, кнопка «Тест», стандартні
розміри тексту) і «Події» (рівні без капсу, пошук без підсвітки, календар без стрілки, переставлені
дати міняються місцями, повідомлення, коли нічого не знайдено).
"""
import sys
import time
from datetime import datetime

import pytest
from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import QApplication, QLabel

from netops.analysis.graph import NetworkGraph
from netops.core.database import Database
from netops.core.labels import level_label
from netops.core.models import Event, EventLevel, EventType
from netops.gui.events import EventsTab
from netops.gui.recommendations import RecommendationsTab
from netops.i18n import set_language


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    d.open()
    yield d
    d.close()


def _event(level, ts=None, text="x"):
    return Event(ts=ts or time.time(), level=level, event_type=EventType.SYSTEM, obj_id="o", description=text)


def _qdt(text):
    return QDateTime.fromSecsSinceEpoch(int(datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()))


# --- Рекомендації ---------------------------------------------------------------------------------
def test_recommendations_layout_and_names(qapp):
    tab = RecommendationsTab(NetworkGraph())
    tab.resize(1200, 800)
    tab.show()
    qapp.processEvents()
    assert not hasattr(tab, "_header")
    assert not [w for w in tab.findChildren(QLabel) if "Рекомендації щодо оптимізації" in w.text()]
    assert tab._btn_what_if.text() == "Тест"
    for btn in (tab._btn_analyze, tab._btn_what_if, tab._btn_export):
        assert btn.height() == 34 and "font-size: 12px" in btn.styleSheet()      # стандартний розмір
    # інструменти Dead Zone - вище загальних рекомендацій
    assert tab._sep_tools.y() < tab._promo.y() < tab._sep_best.y() < tab._cards[0].y()
    assert "font-size: 13px" in tab._cards[0]._title_lbl.styleSheet()
    assert "font-size: 11px" in tab._lbl_analysis_body.styleSheet()
    tab.close()


# --- Події ----------------------------------------------------------------------------------------
def test_level_names_not_capitalised():
    set_language("uk")
    assert [level_label(v) for v in ("INFO", "WARNING", "CRITICAL")] == ["Відомості", "Попередження", "Критично"]
    set_language("en")
    assert level_label(EventLevel.WARNING) == "Warning"
    set_language("uk")


def test_search_without_accent_and_calendar_without_arrow(qapp, db):
    tab = EventsTab(db)
    assert "QLineEdit:focus" in tab._search.styleSheet()
    for edit in (tab._dt_from, tab._dt_to):
        assert "menu-indicator { image: none" in edit.calendarWidget().styleSheet()


def test_reversed_range_is_swapped(qapp, db):
    db.insert_event(_event(EventLevel.INFO, datetime(2026, 11, 15, 12, 0).timestamp(), "middle"))
    tab = EventsTab(db)
    tab._events = db.get_events(0)
    tab._cmb_period.setCurrentIndex(tab._cmb_period.findData("custom"))
    tab._dt_from.setDateTime(_qdt("2026-12-30 00:00"))
    tab._dt_to.setDateTime(_qdt("2026-11-01 00:00"))
    assert [e.description for e in tab.visible_events()] == ["middle"]        # ще до перестановки
    tab._check_range()
    assert tab._dt_from.dateTime() == _qdt("2026-11-01 00:00") and tab._dt_to.dateTime() == _qdt("2026-12-30 00:00")


def test_empty_range_notifies_once(qapp, db):
    db.insert_event(_event(EventLevel.INFO, datetime(2026, 11, 15, 12, 0).timestamp()))
    tab = EventsTab(db)
    tab._events = db.get_events(0)
    shown = []
    tab.notify_empty = lambda: shown.append(1)
    tab.show()
    tab._cmb_period.setCurrentIndex(tab._cmb_period.findData("custom"))
    tab._dt_from.setDateTime(_qdt("2020-01-01 00:00"))
    tab._dt_to.setDateTime(_qdt("2020-01-02 00:00"))
    assert tab._range_timer.isActive()                                         # перевірка - після паузи
    tab._check_range()
    tab._check_range()
    assert shown == [1]
    tab._dt_to.setDateTime(_qdt("2020-01-03 00:00"))                           # інший діапазон - знову
    tab._check_range()
    assert shown == [1, 1]
    tab._dt_to.setDateTime(_qdt("2026-12-31 00:00"))
    tab._check_range()
    assert shown == [1, 1] and tab.visible_events()
    tab.close()


def test_no_notification_outside_custom_range_or_hidden(qapp, db):
    tab = EventsTab(db)
    shown = []
    tab.notify_empty = lambda: shown.append(1)
    tab._check_range()                                                          # не «Діапазон дат»
    tab._cmb_period.setCurrentIndex(tab._cmb_period.findData("custom"))
    tab._check_range()                                                          # вкладка не видима
    assert shown == []
