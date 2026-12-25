"""Коліщатко не змінює жодного поля програми; масштаб і камера топології не тремтять. Окремо: повзунок пакетів на топології, мову й повзунок на екрані першого запуску."""
import sys

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractSlider, QAbstractSpinBox, QApplication, QComboBox, QDialog, QScrollBar, QSpinBox,
)

from netops.analysis.graph import NetworkGraph
from netops.core.models import Node, NodeState, NodeType
from netops.gui.setup_screen import SetupScreen
from netops.gui.topology import TopologyTab


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def wheel(qapp, field, delta):
    """Подія йде через вікно, як від справжньої мишки: лише так Qt передає її батьківським віджетам."""
    window = field.window()
    QTest.wheelEvent(window.windowHandle(), QPointF(field.mapTo(window, field.rect().center())), QPoint(0, delta))
    qapp.processEvents()


@pytest.fixture
def topology(qapp):
    tab = TopologyTab(NetworkGraph())
    tab.resize(1000, 700)
    tab.show()
    qapp.processEvents()
    yield tab
    tab.close()


@pytest.fixture
def only_page_guard(monkeypatch):
    """Вікно з іншого тесту, якщо воно ще живе, захищає поля всього застосунку; тут перевіряється захист самої сторінки."""
    import netops.gui.main_window as main_window_module
    monkeypatch.setattr(main_window_module, "blocks_wheel", lambda *_args: False)


def test_topology_slider_and_zoom(qapp, topology, only_page_guard):
    slider, view = topology._sld_divisor, topology._view
    topology.set_auto(False)
    topology.set_packet_percent(50)
    for delta in (120, -120):
        wheel(qapp, slider, delta)
        wheel(qapp, topology._lbl_pkt, delta)
        assert slider.value() == 50 and view._zoom == view._zoom_target == 1.0
    topology.set_auto(True)                          # вимкнений повзунок теж не пропускає коліщатко до схеми
    wheel(qapp, slider, 120)
    assert view._zoom == view._zoom_target == 1.0     # ціль теж: сам масштаб змінюється не миттєво

    wheel(qapp, view, 120)                           # над самою схемою масштаб працює
    QTest.qWait(400)
    assert view._zoom == view._zoom_target == pytest.approx(1.15)


def test_topology_without_guard_changes(qapp, topology, only_page_guard):
    """Контроль: без захисту те саме коліщатко змінює повзунок."""
    slider = topology._sld_divisor
    topology.set_auto(False)
    topology.set_packet_percent(50)
    slider.removeEventFilter(topology._wheel_guard)
    wheel(qapp, slider, 120)
    assert slider.value() != 50


def test_setup_screen(qapp, only_page_guard):
    screen = SetupScreen()
    chosen = []
    screen.language_chosen.connect(chosen.append)
    screen.resize(1200, 750)
    screen.show()
    screen._btn_auto.setChecked(False)
    screen._slider.setValue(50)
    qapp.processEvents()
    combo, slider = screen._cmb_other, screen._slider
    index = combo.currentIndex()
    for field in (combo, slider):
        for focused in (False, True):
            if focused:
                field.setFocus()
            for delta in (120, -120):
                wheel(qapp, field, delta)
                assert slider.value() == 50 and combo.currentIndex() == index and chosen == []

    for field in (combo, slider):                    # контроль: без захисту значення змінюються
        field.removeEventFilter(screen._wheel_guard)
        wheel(qapp, field, -120)
    assert slider.value() != 50 and combo.currentIndex() != index
    screen.close()


@pytest.fixture
def main_window(qapp):
    from netops.config.settings import Settings
    from netops.gui.main_window import MainWindow

    Settings.instance().set("setup_completed", True)
    window = MainWindow()
    window.resize(1300, 850)
    window.show()
    qapp.processEvents()
    yield window
    window._quitting = window._session_ending = True
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_no_field_of_the_program_changes_by_wheel(qapp, main_window):
    """Усі сторінки: дашборд, пристрої, події, топологія, налаштування - і діалоги, відкриті пізніше."""
    def value(field):
        return field.currentIndex() if isinstance(field, QComboBox) else field.text() if isinstance(
            field, QAbstractSpinBox) else field.value()

    dialog = QDialog(main_window)
    box = QSpinBox(dialog)
    box.setValue(50)
    dialog.show()
    checked = 0
    for page in [dialog] + [main_window._tabs.widget(i) for i in range(main_window._tabs.count())]:
        if page is not dialog:
            main_window._tabs.setCurrentWidget(page)
            qapp.processEvents()
        for kind in (QComboBox, QAbstractSpinBox, QAbstractSlider):
            for field in page.findChildren(kind):
                if isinstance(field, QScrollBar) or not field.isVisible() or not field.isEnabled():
                    continue
                before = value(field)
                for delta in (120, -120):
                    QApplication.sendEvent(field, QWheelEvent(
                        QPointF(5, 5), QPointF(field.mapToGlobal(QPoint(5, 5))), QPoint(), QPoint(0, delta),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
                    assert value(field) == before, (type(page).__name__, field.objectName())
                checked += 1
    assert checked > 10


def _where(view, point):
    return view.viewportTransform().map(point)


def test_fast_zoom_keeps_the_point_under_the_cursor(qapp, topology):
    """Десять швидких клацань: точка під курсором не зсувається ні на піксель, масштаб росте без повернень."""
    view = topology._view
    spot = QPointF(view.rect().center()) + QPointF(130, 70)
    held = view._scene_at(spot)
    shifts, scales = [], []
    view._zoom_anim.valueChanged.connect(lambda _v: (
        shifts.append(_where(view, held) - spot), scales.append(view.transform().m11())))
    for _click in range(10):
        QTest.wheelEvent(topology.windowHandle(), QPointF(view.viewport().mapTo(topology, spot.toPoint())), QPoint(0, 120))
        QTest.qWait(25)
    QTest.qWait(450)
    assert len(scales) > 20 and view._zoom == pytest.approx(1.15 ** 10)
    assert max(abs(s.x()) + abs(s.y()) for s in shifts) < 0.01
    # Допуск - лише на похибку округлення: два однакові кадри різняться в 16-му знаку
    assert all(b >= a * (1 - 1e-9) for a, b in zip(scales, scales[1:]))


def test_repeated_fit_does_not_shake(qapp, topology):
    graph = topology._graph
    graph.set_gateway("192.168.0.1")
    topology.on_devices_found(graph.get_all_nodes() + [Node(
        id=f"AA:00:00:00:00:0{i}", node_type=NodeType.PC, ip=f"192.168.0.{i + 1}", mac=f"AA:00:00:00:00:0{i}",
        state=NodeState.ONLINE) for i in range(1, 5)])
    view = topology._view
    QTest.qWait(700)
    view._place(QPointF(300, 200), view._middle(), 2.5)
    frames = []
    view._camera.valueChanged.connect(lambda _v: frames.append(view.transform().m11()))
    for _press in range(12):
        view.fit_view()
        QTest.qWait(30)
    QTest.qWait(600)
    assert frames and frames == sorted(frames, reverse=True)       # один рух, а не дванадцять початків
    count, place = len(frames), view.viewportTransform()
    for _press in range(5):                                        # уже все в кадрі - нічого не ворушиться
        view.fit_view()
        QTest.qWait(30)
    assert len(frames) == count and view.viewportTransform() == place
