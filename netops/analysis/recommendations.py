"""
analysis/recommendations.py
============================
Генератор рекомендацій (F-5.6 — F-5.8). Заглушка. Тиждень 6.
"""
from __future__ import annotations

from typing import List
from netops.analysis.graph import NetworkGraph


class RecommendationEngine:
    """Формує рекомендації на основі аналізу графа мережі."""

    def __init__(self, graph: NetworkGraph) -> None:
        self.graph = graph

    def get_recommendations(self) -> List[str]:
        """
        Повернути список рекомендацій (рядків) для поточного стану мережі.
        TODO: тиждень 6.
        """
        # Placeholder: перевантажені канали
        recs = []
        for u, v, util in self.graph.overloaded_links(70.0):
            recs.append(
                f"Канал {u}→{v}: завантаження {util:.1f}%. "
                f"Розгляньте додавання резервного каналу або балансування навантаження."
            )
        return recs
