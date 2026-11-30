"""Вкладка «Рекомендації» не вилазить за ширину вузького вікна, бейджі не обрізаються."""
import sys

from PySide6.QtWidgets import QApplication, QLabel, QScrollArea

from netops.analysis.graph import NetworkGraph
from netops.gui.recommendations import RecommendationsTab


def test_recommendations_fit_narrow_window():
    app = QApplication.instance() or QApplication(sys.argv)
    tab = RecommendationsTab(NetworkGraph(None))
    tab.resize(500, 700)
    tab.show()
    app.processEvents()
    scroll = tab.findChild(QScrollArea)
    content = scroll.widget()
    assert content.width() <= scroll.viewport().width()       # немає прихованого переповнення вшир
    for badge in tab.findChildren(QLabel, "recBadge"):
        assert badge.width() >= badge.sizeHint().width()       # «Wi-Fi», «QUIC» видно повністю
    tab.close()
