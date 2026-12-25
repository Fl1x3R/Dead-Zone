"""
analysis/recommendations.py
===========================
Рекомендації на основі аналізу графа (F-5.2 - F-5.8): перевантажені канали, вузьке місце
до інтернету (min-cut), точки відмови, транзитні вузли та оцінка ефекту від додаткового каналу.

Тексти беруться з каталогу перекладів (netops/i18n.py): рекомендації формуються мовою інтерфейсу.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List, Optional

import networkx as nx

from netops.analysis.graph import NetworkGraph, _INTERNET_NODE_ID
from netops.i18n import _, ngettext

logger = logging.getLogger(__name__)


def _mbps(bps: Optional[float]) -> str:
    if bps is None:
        return _("unknown")
    return "{:.0f} {}".format(bps / 1e6, _("Mbps"))


def _pct(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:.0f}%"


@dataclass(frozen=True)
class Advice:
    """Одна порада: kind - про що вона (заголовок картки), level - info / warning / critical, text - готовий текст."""
    kind: str
    level: str
    text: str


class RecommendationEngine:
    """Формує рекомендації з поясненням причини та очікуваним ефектом."""

    def __init__(self, graph: NetworkGraph, warn_pct: float = 70.0, crit_pct: float = 90.0) -> None:
        self.graph = graph
        self.warn_pct = warn_pct
        self.crit_pct = crit_pct
        # Додаткові поради (Wi-Fi, DNS, прогноз; 0.5.0): функції без аргументів -> список рядків
        self.insight_providers: list = []

    def _label(self, node_id: str) -> str:
        node = self.graph.get_node(node_id)
        if node is None:
            return node_id
        return node.display_name()

    def get_recommendations(self) -> List[str]:
        """Список рекомендацій (рядків) для поточного стану мережі активною мовою."""
        return [advice.text for advice in self.get_advice()]

    def get_advice(self) -> List[Advice]:
        """Ті самі рекомендації в тому самому порядку, але з темою й важливістю - для карток сторінки."""
        recs: List[Advice] = []

        def add(kind: str, level: str, text: str) -> None:
            recs.append(Advice(kind, level, text))

        # 1. Перевантажені канали + оцінка ефекту від паралельного каналу тієї ж ємності (F-5.7)
        for u, v, util in self.graph.overloaded_links(self.warn_pct):
            link = self.graph.find_link(u, v)
            cap = link.capacity_bps if link else None
            if not cap:
                continue
            eff = self.graph.what_if_add_parallel(u, v, cap)
            add("overload", "critical" if util >= self.crit_pct else "warning", _(
                "Link {src} → {dst}: utilization {util}% of {cap}. Adding a second link of the same "
                "capacity would lower utilization to about {after}. "
                "Option: move some devices to a wired connection or another Wi-Fi band."
            ).format(src=self._label(u), dst=self._label(v), util=f"{util:.0f}", cap=_mbps(cap),
                     after=_pct(eff["util_after_pct"])))

        # 2. Вузьке місце до інтернету (max-flow / min-cut, F-5.4)
        value, cut = self.graph.min_cut_to_internet()
        if value is not None:
            if value == 0:
                add("bandwidth", "critical", _(
                    "No known path from the gateway to the internet: check the connection to the router "
                    "and the provider."
                ))
            else:
                edges = ", ".join(f"{self._label(u)} → {self._label(v)}" for u, v in cut[:3])
                add("bandwidth", "info", _(
                    "Internet bandwidth is limited to {value} (bottleneck: {edges}). "
                    "The total outgoing traffic of the network cannot exceed this value."
                ).format(value=_mbps(value), edges=edges))
                if cut:
                    u, v = cut[0]
                    link = self.graph.find_link(u, v)
                    if link and link.capacity_bps:
                        eff = self.graph.what_if_add_parallel(u, v, link.capacity_bps)
                        # Інша ділянка з такою самою ємністю лишиться вузьким місцем - тоді порада нічого не дає
                        if (eff["flow_after_bps"] or 0) > value * 1.01:
                            add("bandwidth", "info", _(
                                "A second link {src} → {dst} of the same capacity would raise internet "
                                "bandwidth from {before} to {after}."
                            ).format(src=self._label(u), dst=self._label(v), before=_mbps(value),
                                     after=_mbps(eff["flow_after_bps"])))

        # 3. Точки відмови: вузол, відмова якого відриває від шлюзу інші пристрої (F-5.3)
        G = self.graph.graph.to_undirected()
        gw = self.graph.gateway_id
        if gw is None or gw not in G:
            gw = None
        for node_id in (self.graph.articulation_points() if gw else []):
            if node_id in (gw, _INTERNET_NODE_ID) or node_id.startswith(("hop:", "timeout:")):
                continue
            H = G.copy()
            H.remove_node(node_id)
            lost = G.number_of_nodes() - 1 - len(nx.node_connected_component(H, gw))
            if lost > 0:
                add("failure", "warning", ngettext(
                    "Single point of failure: {name}. Its failure cuts {lost} node off from the gateway. "
                    "A backup link or a separate router would help this segment.",
                    "Single point of failure: {name}. Its failure cuts {lost} nodes off from the gateway. "
                    "A backup link or a separate router would help this segment.",
                    lost,
                ).format(name=self._label(node_id), lost=lost))

        # 3а. Єдиний маршрут від шлюзу до інтернету - резервного аплінку немає (F-5.5, F-5.6)
        if gw and _INTERNET_NODE_ID in G:
            routes = self.graph.alternative_paths(gw, _INTERNET_NODE_ID)
            if len(routes) == 1:
                add("backup", "warning", _(
                    "There is only one route from the gateway to the internet ({hops} hops). If the provider "
                    "fails, the whole network goes offline. A backup uplink (a second provider or an LTE "
                    "modem with automatic failover) would remove this point of failure."
                ).format(hops=len(routes[0]) - 1))

        # 4. Транзитні вузли, через які проходить найбільша частка трафіку (F-5.4)
        for node_id in self.graph.bottlenecks(top_n=2):
            if node_id in (gw, _INTERNET_NODE_ID):
                continue
            add("transit", "info", _(
                "Node {name} carries the largest share of transit traffic between network devices. "
                "It is overloaded first, so it is better to offload it."
            ).format(name=self._label(node_id)))

        for provider in self.insight_providers:
            try:
                texts = list(provider())
            except Exception:      # noqa: BLE001  (одна порада не має ламати аналіз)
                logger.exception("Insight provider failed")
                continue
            for text in texts:
                add("insight", "info", text)

        return recs

    def what_if_node_text(self, name: str, before: dict, after: dict) -> str:
        """Порівняння мережі до й після уявного вузла (F-2.6, F-5.7, T-8)."""
        lines = [_("With «{name}» added:").format(name=name)]
        if before["flow_bps"] is None and after["flow_bps"] is None:
            lines.append(_("Internet bandwidth is unknown: set the WAN capacity in settings."))
        else:
            lines.append(_("Internet bandwidth: {before} → {after}.").format(
                before=_mbps(before["flow_bps"]), after=_mbps(after["flow_bps"])))
        lines.append(_("Routes from the gateway to the internet: {before} → {after}.").format(
            before=before["routes"], after=after["routes"]))
        lines.append(_("Single points of failure: {before} → {after}.").format(
            before=before["spof"], after=after["spof"]))
        if after["routes"] > before["routes"]:
            lines.append(_("The network keeps internet access if the main provider fails."))
        elif after == before:
            lines.append(_("This node does not change bandwidth or redundancy: it only extends the network."))
        return "\n".join(lines)

    def what_if_text(self, src_id: str, dst_id: str, extra_bps: float) -> str:
        """Текст результату режиму «що, якби» для додаткового каналу (F-2.6, T-8)."""
        eff = self.graph.what_if_add_parallel(src_id, dst_id, extra_bps)
        lines = [
            _("Link {src} → {dst}: capacity {before} → {after}.").format(
                src=self._label(src_id), dst=self._label(dst_id),
                before=_mbps(eff["cap_before_bps"] or None), after=_mbps(eff["cap_after_bps"])),
            _("Current load: {load}; utilization {util_before} → {util_after}.").format(
                load=_mbps(eff["load_bps"]), util_before=_pct(eff["util_before_pct"]),
                util_after=_pct(eff["util_after_pct"])),
        ]
        if eff["flow_before_bps"] is None:
            lines.append(_("Internet bandwidth is unknown: set the WAN capacity in settings."))
        else:
            lines.append(_("Internet bandwidth: {before} → {after}.").format(
                before=_mbps(eff["flow_before_bps"]), after=_mbps(eff["flow_after_bps"])))
        return "\n".join(lines)
