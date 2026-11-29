"""Легенда графіків: актуальні значення кольором лінії та вимкнення каналів натисканням."""
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from netops.gui import dashboard as d
from netops.i18n import set_language


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


def _click(item):
    QTest.mouseClick(item, Qt.MouseButton.LeftButton)


def _top(chart):
    return chart._plot.getPlotItem().vb.viewRange()[1][1]


def test_legend_shows_latest_values_in_line_colour(qapp):
    set_language("en")
    chart = d._LatencyChart()
    items = chart._legend.items
    assert items["gateway"].value_text() == "—"                 # вимірів ще не було
    chart.update_target("gateway", 3.2)
    chart.update_target("dns", 41.0)
    assert items["gateway"].value_text() == "3.2 ms" and items["dns"].value_text() == "41.0 ms"
    assert items["gateway"]._color.rgb() == d._as_qcolor(chart.TARGET_COLORS["gateway"]).rgb()
    chart.update_target("gateway", None)                        # ціль не відповіла
    assert items["gateway"].value_text() == "—"


@pytest.mark.parametrize("chart_cls", [d._LatencyChart, d._JitterChart, d._LossChart])
def test_click_hides_and_restores_a_channel(qapp, chart_cls):
    set_language("en")
    chart = chart_cls()
    chart.resize(600, 300)
    chart.show()
    qapp.processEvents()
    item, curve = chart._legend.items["dns"], chart._curves["dns"]
    _click(item)
    assert not curve.isVisible() and not item.isChecked()
    assert chart._curves["gateway"].isVisible()                 # інші канали лишаються
    chart.update_target("dns", 12.0)                            # новий вимір не повертає прихований канал
    assert not curve.isVisible()
    set_language("uk")
    chart.retranslate()                                         # зміна мови зберігає стан і значення
    assert not chart._legend.items["dns"].isChecked()
    _click(item)
    assert curve.isVisible() and item.isChecked()


def test_hidden_channel_no_longer_stretches_the_axis(qapp):
    set_language("en")
    chart = d._LatencyChart()
    chart.update_target("gateway", 10.0)
    chart.update_target("external", 900.0)
    assert _top(chart) > 900
    chart._legend.items["external"].click()
    assert _top(chart) < 100


def test_traffic_channels_hide_and_rescale(qapp):
    set_language("en")
    chart = d._TrafficChart()
    chart.resize(600, 300)
    chart.show()
    for _ in range(3):
        chart.update_data(8e6, 1e5)
    qapp.processEvents()
    assert chart._legend.items["rx"].value_text() == "8.00 Mbps"
    assert chart._legend.items["tx"].value_text() == "100.0 Kbps"
    chart._legend.items["rx"].click()
    qapp.processEvents()
    assert not chart._rx_curve.isVisible() and chart._tx_curve.isVisible()
    assert _top(chart) < 2e5                          # вісь за Tx (100 Кбіт/с)
    chart._legend.items["rx"].click()
    qapp.processEvents()
    assert _top(chart) > 8e6                          # Rx повернувся - вісь знову вміщує 8 Мбіт/с


def test_history_period_shows_last_point(qapp):
    set_language("en")
    chart = d._LossChart()
    chart.set_historical_data("gateway", [100, 160, 220], [0.0, 50.0, 12.5])
    assert chart._legend.items["gateway"].value_text() == "12.5%"
