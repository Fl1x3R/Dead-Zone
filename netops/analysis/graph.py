"""
analysis/graph.py
=================
Побудова та аналіз графа мережі на базі networkx (F-5.1 — F-5.8).
Заглушка з базовою структурою. Реалізується на тижні 6.
"""

from __future__ import annotations

import logging
from typing import List, Optional

import networkx as nx

from netops.core.models import Link, Node

logger = logging.getLogger(__name__)


class NetworkGraph:
    """
    Граф мережі на базі networkx.DiGraph.

    Вузли: Node.id → attrs (node_type, ip, mac, state …)
    Ребра: Link.id → attrs (capacity_bps, current_rx_bps, current_tx_bps, state …)
    """

    def __init__(self) -> None:
        self._g: nx.DiGraph = nx.DiGraph()

    # ------------------------------------------------------------------
    # Побудова
    # ------------------------------------------------------------------

    def update_node(self, node: Node) -> None:
        """Додати або оновити вузол."""
        self._g.add_node(node.id, **{
            "node_type":  node.node_type.value,
            "ip":         node.ip,
            "mac":        node.mac,
            "hostname":   node.hostname,
            "state":      node.state.value,
            "is_virtual": node.is_virtual,
        })

    def update_link(self, link: Link) -> None:
        """Додати або оновити канал (ребро)."""
        self._g.add_edge(link.src_id, link.dst_id, **{
            "link_id":      link.id,
            "link_type":    link.link_type.value,
            "capacity_bps": link.capacity_bps or 0,
            "rx_bps":       link.current_rx_bps,
            "tx_bps":       link.current_tx_bps,
            "state":        link.state.value,
            "is_virtual":   link.is_virtual,
        })

    def remove_node(self, node_id: str) -> None:
        if node_id in self._g:
            self._g.remove_node(node_id)

    def remove_link(self, src_id: str, dst_id: str) -> None:
        if self._g.has_edge(src_id, dst_id):
            self._g.remove_edge(src_id, dst_id)

    @property
    def graph(self) -> nx.DiGraph:
        return self._g

    # ------------------------------------------------------------------
    # Аналіз (тиждень 6)
    # ------------------------------------------------------------------

    def overloaded_links(self, threshold_pct: float = 70.0) -> List[tuple]:
        """Повернути перевантажені канали (F-5.2)."""
        result = []
        for u, v, attrs in self._g.edges(data=True):
            cap = attrs.get("capacity_bps", 0)
            if not cap:
                continue
            util = max(attrs.get("rx_bps", 0), attrs.get("tx_bps", 0)) / cap * 100
            if util >= threshold_pct:
                result.append((u, v, util))
        return result

    def articulation_points(self) -> List[str]:
        """Точки відмови (F-5.3)."""
        # TODO: тиждень 6
        return []

    def bridges(self) -> List[tuple]:
        """Критичні канали (F-5.3)."""
        # TODO: тиждень 6
        return []

    def bottlenecks(self) -> List[str]:
        """Вузькі місця за betweenness centrality (F-5.4)."""
        # TODO: тиждень 6
        return []

    def alternative_paths(self, src: str, dst: str) -> List[List[str]]:
        """Альтернативні маршрути між вузлами (F-5.5)."""
        # TODO: тиждень 6
        try:
            return list(nx.all_simple_paths(self._g.to_undirected(), src, dst, cutoff=5))
        except Exception:
            return []
