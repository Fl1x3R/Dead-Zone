"""Вікно зі значенням осі Y біля мишки на графіках дашборда."""
import sys

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from netops.gui import dashboard as d
from netops.i18n import set_language


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


def _shown_chart(qapp, chart_cls):
    set_language("en")
    chart = chart_cls()
    chart.resize(600, 300)
    chart.show()
    qapp.processEvents()
    return chart


def _viewport_point(chart, y_value):
    """Точка viewport посередині графіка на висоті значення y_value."""
    view = chart._plot.getPlotItem().vb
    x_mid = sum(view.viewRange()[0]) / 2
    return chart._plot.mapFromScene(view.mapViewToScene(QPointF(x_mid, y_value)))


def _hover(chart, point: QPoint):
    viewport = chart._plot.viewport()
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(viewport.mapToGlobal(point)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)


@pytest.mark.parametrize("chart_cls, unit", [
    (d._TrafficChart, "bps"), (d._UtilizationChart, "%"), (d._LatencyChart, "ms"),
    (d._JitterChart, "ms"), (d._LossChart, "%"),
])
def test_every_chart_shows_value_on_hover_and_hides_on_leave(qapp, chart_cls, unit):
    chart = _shown_chart(qapp, chart_cls)
    bubble = chart._value_bubble
    assert bubble.isHidden()
    low, high = chart._plot.getPlotItem().vb.viewRange()[1]
    _hover(chart, _viewport_point(chart, low + (high - low) * 0.75))
    assert bubble.isVisible() and bubble.text().endswith(unit)
    QApplication.sendEvent(chart._plot.viewport(), QEvent(QEvent.Type.Leave))
    assert bubble.isHidden()


def test_value_matches_cursor_height_and_follows_axis_changes(qapp):
    chart = _shown_chart(qapp, d._LatencyChart)
    chart._plot.setYRange(0, 100, padding=0)
    qapp.processEvents()
    _hover(chart, _viewport_point(chart, 40.0))
    assert float(chart._value_bubble.text().split()[0]) == pytest.approx(40.0, abs=1.0)
    chart._plot.setYRange(0, 200, padding=0)                  # мишка нерухома, а вісь змінилась
    qapp.processEvents()
    assert float(chart._value_bubble.text().split()[0]) == pytest.approx(80.0, abs=2.0)


def test_bubble_stays_inside_graph_and_hides_over_the_axis(qapp):
    chart = _shown_chart(qapp, d._UtilizationChart)
    bubble, viewport = chart._value_bubble, chart._plot.viewport()
    view = chart._plot.getPlotItem().vb
    area = chart._plot.mapFromScene(view.sceneBoundingRect()).boundingRect()
    for corner in (area.topRight() + QPoint(-2, 2), area.topLeft() + QPoint(2, 2),
                   area.bottomRight() + QPoint(-2, -2)):
        _hover(chart, corner)
        assert viewport.rect().contains(bubble.geometry())
    _hover(chart, QPoint(3, viewport.height() // 2))           # над лівою віссю
    assert bubble.isHidden()
