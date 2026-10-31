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

        self._header = QLabel(" Рекомендації щодо оптимізації мережі")
        self._header.setStyleSheet("font-size: 15px; font-weight: 800; color: #c9d1d9; font-family: 'Montserrat', sans-serif;")
        layout.addWidget(self._header)

        self._btn_analyze = QPushButton(" Аналізувати")
        self._btn_analyze.setStyleSheet("font-family: 'Montserrat', sans-serif; font-weight: 700;")
        self._btn_analyze.clicked.connect(self._run_analysis)
        layout.addWidget(self._btn_analyze)

        self._output = QTextEdit()
        self._output.setReadOnly(True)
        self._output.setStyleSheet(
            "background: #161b22; border: 1px solid #30363d; "
            "border-radius: 8px; color: #c9d1d9; font-family: 'Montserrat', 'Consolas', monospace; font-size: 12px; padding: 10px;"
        )
        self._output.setPlaceholderText(
            "Натисніть «Аналізувати», щоб отримати рекомендації.\n\n"
            "Алгоритм аналізу (точки відмови, вузькі місця, альтернативні маршрути) "
            "буде доступно у версії 0.6."
        )
        layout.addWidget(self._output, stretch=1)

    def retranslate_ui(self, lang: str = "uk") -> None:
        """Перекласти текстові елементи вкладки рекомендацій."""
        self._header.setText(" Рекомендації щодо оптимізації мережі" if lang == "uk" else " Network Optimization Recommendations")
        self._btn_analyze.setText(" Аналізувати мережу" if lang == "uk" else " Analyze Network")
        if lang == "uk":
            self._output.setPlaceholderText(
                "Натисніть «Аналізувати», щоб отримати рекомендації.\n\n"
                "Алгоритм аналізу (точки відмови, вузькі місця, альтернативні маршрути) "
                "буде доступно у версії 0.6."
            )
        else:
            self._output.setPlaceholderText(
                "Click «Analyze Network» to generate recommendations.\n\n"
                "In-depth bottleneck analysis and what-if routing simulation "
                "will be available in version 0.6."
            )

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
