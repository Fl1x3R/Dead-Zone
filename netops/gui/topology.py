"""
gui/topology.py
===============
Вкладка «Топологія» (F-2.x).
Тиждень 1: каркас-заглушка.
Тиждень 5: повна інтерактивна схема на QGraphicsScene.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from netops.analysis.graph import NetworkGraph


class TopologyTab(QWidget):
    """Вкладка інтерактивної топології мережі."""

    def __init__(self, graph: NetworkGraph, parent=None) -> None:
        super().__init__(parent)
        self._graph = graph
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        placeholder = QLabel(
            "Інтерактивна топологія мережі\n\n"
            "Буде доступно у версії 0.5\n\n"
            "Тут відобразиться граф:\n"
            "  • Роутер ↔ ПК / телефони / IoT-пристрої\n"
            "  • Канали з пропускною здатністю та % завантаження\n"
            "  • Колірна індикація: норма / попередження / критично\n"
            "  • Масштабування, переміщення, деталі за кліком"
        )
        placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        placeholder.setStyleSheet(
            "color: #30363d; font-size: 15px; padding: 48px; "
            "border: 1px dashed #30363d; border-radius: 8px; "
            "line-height: 1.8;"
        )
        layout.addWidget(placeholder)
