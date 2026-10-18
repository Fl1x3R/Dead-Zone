"""
gui/recommendations.py
======================
Вкладка «Рекомендації» (F-5.8).
Тиждень 1: каркас. Тиждень 6: повний алгоритм.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from netops.analysis.graph import NetworkGraph
from netops.analysis.recommendations import RecommendationEngine


class RecommendationsTab(QWidget):
    """Вкладка рекомендацій щодо оптимізації мережі."""

    def __init__(self, graph: NetworkGraph, parent=None) -> None:
        super().__init__(parent)
        self._graph  = graph
        self._engine = RecommendationEngine(graph)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        header = QLabel(" Рекомендації щодо оптимізації мережі")
        header.setStyleSheet("font-size: 15px; font-weight: 600; color: #c9d1d9;")
        layout.addWidget(header)

        btn_analyze = QPushButton(" Аналізувати")
        btn_analyze.clicked.connect(self._run_analysis)
        layout.addWidget(btn_analyze)

        self._output = QTextEdit()
        self._output.setReadOnly(True)
        self._output.setStyleSheet(
            "background: #161b22; border: 1px solid #30363d; "
            "border-radius: 8px; color: #c9d1d9; font-family: monospace; padding: 8px;"
        )
        self._output.setPlaceholderText(
            "Натисніть «Аналізувати», щоб отримати рекомендації.\n\n"
            "Алгоритм аналізу (точки відмови, вузькі місця, альтернативні маршрути) "
            "буде доступно у версії 0.6."
        )
        layout.addWidget(self._output, stretch=1)

    def _run_analysis(self) -> None:
        recs = self._engine.get_recommendations()
        if recs:
            self._output.setPlainText("\n\n".join(f"• {r}" for r in recs))
        else:
            self._output.setPlainText(
                "Проблем не виявлено.\n\n"
                "Повноцінний аналіз (articulation points, max-flow/min-cut, "
                "what-if) буде доступно у версії 0.6."
            )
