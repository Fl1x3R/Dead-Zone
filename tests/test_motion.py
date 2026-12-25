"""Рух: пружини без стрибків, переходи сторінок, перемикач мов, меню, перемикачі."""
import sys
import time

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from netops.gui.animations import (
    SPAN_MS, LiquidToggle, SqueezeLabel, SqueezeOverlay, SqueezeSpan, SqueezeStack, glide_scroll,
    press_squeeze, squeeze_change, squeeze_out,
)
from netops.gui.cards import SlidingNav, ToggleSwitch
from netops.gui.side_menu import SideMenu

OPTIONS = (("uk", "Українська (UK)"), ("en", "English (GB)"))


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def _wait(ready, seconds=3.0):
    end = time.time() + seconds
    while not ready() and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    return ready()


def _shown(widget, w=600, h=400):
    widget.resize(w, h)
    widget.show()
    QApplication.processEvents()
    return widget


def _overlays(host):
    return [o for o in host.findChildren(SqueezeOverlay) if o.isVisible()]


# --- пружини -----------------------------------------------------------------


@pytest.mark.parametrize("a, b", [(0.0, 1.0), (1.0, 0.0)])
def test_span_stretches_then_squeezes_then_settles(a, b):
    span = SqueezeSpan(a, a + 1)
    span.go(b, b + 1)
    widths = [(lambda e: e[1] - e[0])(span.at(i / 1000)) for i in range(0, SPAN_MS + 1, 4)]
    assert max(widths) > 1.3 and min(widths[widths.index(max(widths)):]) < 0.97
    assert span.at(SPAN_MS / 1000) == (b, b + 1)


def test_span_has_no_jump_between_frames_even_at_the_end():
    span = SqueezeSpan(0.0, 1.0)
    span.go(1.0, 2.0)
    frames = [span.at(i / 1000) for i in range(0, SPAN_MS + 40, 8)]
    assert max(abs(q[i] - p[i]) for p, q in zip(frames, frames[1:]) for i in (0, 1)) < 0.12
    last = SPAN_MS / 1000
    assert span.at(last - 1e-4) == pytest.approx(span.at(last), abs=0.005)


def test_span_can_change_its_mind_without_a_jump():
    span = SqueezeSpan(0.0, 1.0)
    span.go(1.0, 2.0)
    for moment in (0.05, 0.15, 0.3):
        here, soon = span.at(moment), span.at(moment + 0.001)
        speed = [(y - x) / 0.001 for x, y in zip(here, soon)]
        other = SqueezeSpan(0.0, 1.0)
        other.go(1.0, 2.0)
        other.go(0.0, 1.0, moment)
        assert other.at(0.0) == pytest.approx(here)
        after = [(y - x) / 0.001 for x, y in zip(other.at(0.0), other.at(0.001))]
        assert after == pytest.approx(speed, abs=0.8)          # напрямок руху теж не ламається


# --- перемикач мов --------------------------------------------------------------


def _mouse(widget, kind, x, button=Qt.MouseButton.LeftButton):
    pos = QPointF(x, widget.height() / 2)
    QApplication.sendEvent(widget, QMouseEvent(kind, pos, widget.mapToGlobal(pos), button, button,
                                               Qt.KeyboardModifier.NoModifier))


def test_toggle_thumb_stays_inside_the_track(qapp):
    toggle = LiquidToggle(OPTIONS, "uk")
    toggle.resize(560, 60)
    for code in ("en", "uk"):
        toggle.select(code)
        for i in range(0, 101):
            toggle._t = i / 100
            thumb, track = toggle.thumb(), toggle._track()
            assert track.left() <= thumb.left() < thumb.right() <= track.right()
            assert track.top() <= thumb.top() < thumb.bottom() <= track.bottom()
        toggle._t = 1.0


def test_toggle_selects_on_release_and_squeezes_while_pressed(qapp):
    toggle = _shown(LiquidToggle(OPTIONS, "uk"), 560, 60)
    chosen = []
    toggle.selected.connect(chosen.append)
    rest = toggle.thumb()
    _mouse(toggle, QEvent.Type.MouseButtonPress, 500)
    assert _wait(lambda: toggle._press == 1.0) and chosen == []
    assert toggle.thumb().width() < rest.width() and toggle.thumb().height() < rest.height()
    _mouse(toggle, QEvent.Type.MouseButtonRelease, 500)
    assert chosen == ["en"] and toggle._t < 1.0
    assert _wait(lambda: toggle._t == 1.0 and toggle._press == 0.0)
    assert toggle.thumb().left() == pytest.approx(toggle._slots()[1].left())
    _mouse(toggle, QEvent.Type.MouseButtonPress, 50)
    _mouse(toggle, QEvent.Type.MouseButtonRelease, -40)              # відпущено поза перемикачем
    assert chosen == ["en"]
    toggle.close()


def test_toggle_motion_starts_after_the_slow_handler(qapp):
    """Переклад вікна блокує його; рух не повинен «з'їсти» цей час і стартувати з середини."""
    toggle = _shown(LiquidToggle(OPTIONS, "uk"), 560, 60)
    toggle.selected.connect(lambda _code: time.sleep(0.25))
    seen = []
    toggle._anim.valueChanged.connect(lambda v: seen.append(float(v)))
    toggle._choose("en")
    _wait(lambda: len(seen) >= 3)
    assert seen[0] < 0.1
    toggle.close()


def test_toggle_hides_its_thumb_when_another_language_is_active(qapp):
    toggle = _shown(LiquidToggle(OPTIONS, "uk"), 560, 60)
    toggle.select("de")
    assert toggle.code() == "" and toggle._visibility() == pytest.approx(1.0, abs=0.2)   # не зникає миттєво
    assert _wait(lambda: toggle._visibility() == 0.0)
    toggle.select("en", animate=False)
    assert toggle._visibility() == 1.0 and toggle.thumb().left() == pytest.approx(toggle._slots()[1].left())
    toggle.close()


# --- переходи ---------------------------------------------------------------------


def _stack():
    stack = SqueezeStack()
    for color in ("#ff0000", "#00ff00", "#0000ff"):
        page = QLabel()
        page.setStyleSheet(f"background: {color};")
        stack.addWidget(page)
    return stack


def test_stack_changes_page_at_once_but_shows_a_transition(qapp):
    stack = _shown(_stack())
    stack.setCurrentIndex(1)
    assert stack.currentIndex() == 1 and len(_overlays(stack)) == 1
    first = stack.grab().toImage().pixelColor(300, 200)
    assert first.red() > 200 and first.green() < 60                    # перший кадр - ще стара сторінка
    assert _wait(lambda: not _overlays(stack))
    assert stack.grab().toImage().pixelColor(300, 200).green() == 255
    stack.close()


def test_interrupted_transition_continues_from_what_is_on_screen(qapp):
    stack = _shown(_stack())
    stack.setCurrentIndex(1)
    _overlays(stack)[0]._set_t(0.3)
    seen = stack.grab().toImage().pixelColor(300, 200)
    stack.setCurrentIndex(2)
    assert len(_overlays(stack)) == 1
    now = stack.grab().toImage().pixelColor(300, 200)
    assert all(abs(x - y) <= 3 for x, y in zip(now.getRgb(), seen.getRgb()))
    stack.close()


def test_last_frame_equals_the_real_page(qapp):
    host = QWidget()
    lyt = QVBoxLayout(host)
    label = QLabel("до")
    lyt.addWidget(label)
    _shown(host)
    squeeze_change(host, lambda: (label.setText("після"), lyt.addWidget(QPushButton("нова"))))
    overlay = _overlays(host)[0]
    overlay._set_t(1.0)
    covered = host.grab().toImage()
    overlay.finish()
    real = host.grab().toImage()
    spots = [(x, y) for x in range(0, 600, 7) for y in range(0, 400, 7)]
    assert all(abs(a - b) <= 2 for x, y in spots
               for a, b in zip(covered.pixelColor(x, y).getRgb(), real.pixelColor(x, y).getRgb()))
    assert _overlays(host) == []
    host.close()


def test_hidden_widget_changes_without_animation(qapp):
    stack, done = _stack(), []
    stack.setCurrentIndex(2)
    assert stack.currentIndex() == 2 and stack.findChildren(SqueezeOverlay) == []
    squeeze_change(stack, lambda: done.append(1), on_finished=lambda: done.append(2))
    assert done == [1, 2]


def test_resize_during_transition_shows_the_real_page(qapp):
    stack = _shown(_stack())
    stack.setCurrentIndex(1)
    stack.resize(700, 500)
    QApplication.processEvents()
    assert _overlays(stack) == []
    stack.close()


def test_squeeze_out_hides_the_widget_and_reports_the_end_once(qapp):
    host = _shown(QWidget())
    top, done = QLabel("поверх", host), []
    top.show()
    squeeze_out(top, 80, lambda: done.append(1))
    assert top.isHidden() and done == []
    assert _wait(lambda: done == [1])
    _wait(lambda: False, 0.1)
    assert done == [1]
    host.close()


# --- дрібниці ------------------------------------------------------------------------


def test_glide_scroll_is_gradual_and_yields_to_the_user(qapp):
    area = QScrollArea()
    page = QWidget()
    page.setFixedSize(200, 5000)
    area.setWidget(page)
    _shown(area, 300, 300)
    bar, ends = area.verticalScrollBar(), []
    glide_scroll(bar, 2000, on_finished=lambda: ends.append(1))
    assert bar.value() < 100
    assert _wait(lambda: ends == [1]) and bar.value() == 2000
    glide_scroll(bar, 0, on_finished=lambda: ends.append(2))
    _wait(lambda: bar.value() < 1900)
    bar.setValue(3000)                                    # користувач прокрутив сам
    assert _wait(lambda: ends == [1, 2]) and bar.value() == 3000
    area.close()


def test_switch_slides_even_when_changed_with_blocked_signals(qapp):
    switch = _shown(ToggleSwitch(), 38, 20)
    switch.grab()
    switch.blockSignals(True)
    switch.setChecked(True)
    switch.blockSignals(False)
    switch.grab()
    assert switch._t < 1.0 and _wait(lambda: switch._t == 1.0)
    assert switch._span.at(SPAN_MS / 1000) == (1.0, 1.0)
    switch.close()


def test_menu_marker_travels_between_items(qapp):
    nav = SlidingNav()
    lyt = QVBoxLayout(nav)
    buttons = [QPushButton(str(i)) for i in range(4)]
    for button in buttons:
        button.setCheckable(True)
        nav.follow(button)
        lyt.addWidget(button)
    buttons[0].setChecked(True)
    _shown(nav, 200, 300)
    start = nav._edges()
    buttons[3].setChecked(True)
    assert nav._edges() == pytest.approx(start, abs=2)
    assert _wait(lambda: nav._t == 1.0)
    assert nav._edges()[0] == buttons[3].geometry().top()
    nav.close()


def test_pressed_button_squeezes_and_returns_to_normal(qapp):
    button, clicks = _shown(QPushButton("Дія"), 160, 40), []
    button.clicked.connect(lambda: clicks.append(1))
    press_squeeze(button)
    QTest.mousePress(button, Qt.MouseButton.LeftButton)
    assert _wait(lambda: button.graphicsEffect().scale < 0.95)
    QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
    assert clicks == [1] and _wait(lambda: button.graphicsEffect() is None)
    button.close()


def test_label_has_the_new_text_at_once(qapp):
    label = _shown(SqueezeLabel("DASHBOARD"), 300, 30)
    label.setText("SETTINGS")
    assert label.text() == "SETTINGS" and label._t < 1.0
    label.grab()
    assert _wait(lambda: label._t == 1.0)
    label.close()


def test_side_menu_can_be_reopened_midway_without_a_jump(qapp):
    host = _shown(QWidget(), 800, 600)
    menu = SideMenu(host, ["A", "B", "C"])
    menu.open_menu()
    assert _wait(lambda: menu._t == 1.0)
    menu.close_menu()
    _wait(lambda: menu._t < 0.6)
    x = menu.x()
    menu.open_menu()
    assert abs(menu.x() - x) <= 2
    assert all(item._reveal > 0 for item in menu._items)            # пункти не блимають
    host.close()


def test_change_without_depth_does_not_move_or_dim_what_stays(qapp):
    """Панель графіків: вікно, якого зміна не стосується, лишається тими самими пікселями на кожному кадрі."""
    host = QWidget()
    host.setStyleSheet("background: #252627;")
    still, other = QLabel("RTT", host), QLabel("Jitter", host)
    still.setStyleSheet("background: #8A0F0F; color: white;")
    other.setStyleSheet("background: #00cd0e;")
    still.setGeometry(20, 20, 200, 120)
    other.setGeometry(300, 20, 200, 120)
    _shown(host)
    kind = QImage.Format.Format_RGB32
    before = still.grab().toImage().convertToFormat(kind)
    squeeze_change(host, other.hide, ms=200, depth=0.0)
    overlay = _overlays(host)[0]
    overlay._anim.stop()
    for step in range(11):
        overlay._set_t(step / 10)
        assert overlay.grab(still.geometry()).toImage().convertToFormat(kind) == before, step
    overlay.finish()
    host.close()
