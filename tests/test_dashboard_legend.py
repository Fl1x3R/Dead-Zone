"""Легенди графіків дашборда: під графіком (не всередині), перекладаються; вісь часу без SI-префікса."""
import sys

import pytest
from PySide6.QtWidgets import QApplication

from netops.gui import dashboard as d
from netops.i18n import set_language


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


def _labels(legend):
    widgets = (legend._lyt.itemAt(i).widget() for i in range(legend._lyt.count()))
    return [widget.text() for widget in widgets if widget is not None]


@pytest.mark.parametrize("chart_cls, expected", [
    (d._TrafficChart, ["Download (Rx)", "Upload (Tx)"]),
    (d._LatencyChart, ["Gateway", "DNS", "Internet"]),
    (d._JitterChart, ["Gateway", "DNS", "Internet"]),
    (d._LossChart, ["Gateway", "DNS", "Internet"]),
])
def test_legend_sits_below_plot_and_lists_series(qapp, chart_cls, expected):
    set_language("en")
    chart = chart_cls()
    layout = chart.layout()
    plot_index = next(i for i in range(layout.count()) if layout.itemAt(i).widget() is chart._plot)
    legend_index = next(i for i in range(layout.count()) if layout.itemAt(i).widget() is chart._legend)
    assert legend_index == plot_index + 1                       # легенда - наступний рядок після графіка
    assert chart._plot.getPlotItem().legend is None             # вбудованої легенди pyqtgraph немає
    assert _labels(chart._legend) == expected


def test_legend_follows_language_change(qapp):
    chart = d._LatencyChart()
    set_language("uk")
    chart.retranslate()
    assert _labels(chart._legend) == ["Шлюз", "DNS", "Інтернет"]
    set_language("en")
    chart.retranslate()
    assert _labels(chart._legend) == ["Gateway", "DNS", "Internet"]


def test_time_axis_has_no_si_prefix(qapp):
    """Раніше pyqtgraph писав «2.6 ks» замість 2600 с."""
    chart = d._TrafficChart()
    assert chart._plot.getAxis("bottom").autoSIPrefix is False
