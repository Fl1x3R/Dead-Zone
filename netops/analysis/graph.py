"""
analysis/graph.py
=================
Побудова та аналіз графа мережі на базі networkx (F-5.1 — F-5.8).
Версія 0.3: повноцінна побудова топології з виявлених пристроїв LAN та хопів.
"""

from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional, Set, Tuple

import networkx as nx

from netops.core.models import Link, LinkState, LinkType, Node, NodeState, NodeType

logger = logging.getLogger(__name__)

_INTERNET_NODE_ID = "internet"


class NetworkGraph:
    """
    Граф мережі на базі networkx.DiGraph.

    Вузли: Node.id → attrs (node_type, ip, mac, state …)
    Ребра: Link.id → attrs (capacity_bps, current_rx_bps, current_tx_bps, state …)
    """

    def __init__(self) -> None:
        self._g: nx.DiGraph = nx.DiGraph()
        self._links: Dict[str, Link] = {}       # link_id → Link
        self._nodes: Dict[str, Node] = {}       # node_id → Node
        self._gateway_id: Optional[str] = None  # IP шлюзу
        # Час першого виявлення кожного вузла (для детекції нових)
        self._first_seen: Dict[str, float] = {}

    # ------------------------------------------------------------------
    # Побудова
    # ------------------------------------------------------------------

    def set_gateway(self, gateway_ip: str) -> None:
        """Оголосити шлюз і гарантувати його присутність у графі."""
        self._gateway_id = gateway_ip
        if gateway_ip and gateway_ip not in self._nodes:
            gw_node = Node(
                id=gateway_ip,
                node_type=NodeType.ROUTER,
                ip=gateway_ip,
                state=NodeState.ONLINE,
                last_seen=time.time(),
            )
            self.update_node(gw_node)
        # Гарантуємо наявність інтернет-вузла
        if _INTERNET_NODE_ID not in self._nodes:
            inet_node = Node(
                id=_INTERNET_NODE_ID,
                node_type=NodeType.INTERNET,
                ip=None,
                hostname="Інтернет",
                state=NodeState.ONLINE,
                last_seen=time.time(),
            )
            self.update_node(inet_node)

    def update_node(self, node: Node) -> bool:
        """
        Додати або оновити вузол.

        Returns:
            True якщо вузол новий (щойно виявлений).
        """
        is_new = node.id not in self._nodes
        self._nodes[node.id] = node
        if is_new:
            self._first_seen[node.id] = time.time()
        self._g.add_node(node.id, **{
            "node_type":  node.node_type.value,
            "ip":         node.ip,
            "mac":        node.mac,
            "vendor":     node.vendor,
            "hostname":   node.hostname,
            "state":      node.state.value,
            "is_virtual": node.is_virtual,
            "last_seen":  node.last_seen,
        })
        return is_new

    def update_link(self, link: Link) -> None:
        """Додати або оновити канал (ребро)."""
        self._links[link.id] = link
        self._g.add_edge(link.src_id, link.dst_id, **{
            "link_id":      link.id,
            "link_type":    link.link_type.value,
            "capacity_bps": link.capacity_bps or 0,
            "rx_bps":       link.current_rx_bps,
            "tx_bps":       link.current_tx_bps,
            "state":        link.state.value,
            "is_virtual":   link.is_virtual,
        })

    def mark_node_offline(self, node_id: str) -> None:
        """Позначити вузол як офлайн."""
        if node_id in self._nodes:
            node = self._nodes[node_id]
            self._nodes[node_id] = Node(
                id=node.id,
                node_type=node.node_type,
                ip=node.ip,
                mac=node.mac,
                vendor=node.vendor,
                hostname=node.hostname,
                state=NodeState.OFFLINE,
                last_seen=node.last_seen,
                is_virtual=node.is_virtual,
                extra=node.extra,
            )
            if node_id in self._g:
                self._g.nodes[node_id]["state"] = NodeState.OFFLINE.value

    def remove_node(self, node_id: str) -> None:
        if node_id in self._g:
            self._g.remove_node(node_id)
        self._nodes.pop(node_id, None)
        self._links = {k: v for k, v in self._links.items()
                       if v.src_id != node_id and v.dst_id != node_id}

    def remove_link(self, src_id: str, dst_id: str) -> None:
        if self._g.has_edge(src_id, dst_id):
            self._g.remove_edge(src_id, dst_id)
        self._links = {k: v for k, v in self._links.items()
                       if not (v.src_id == src_id and v.dst_id == dst_id)}

    # ------------------------------------------------------------------
    # Побудова топології після сканування LAN (тиждень 3)
    # ------------------------------------------------------------------

    def build_topology_from_lan(
        self,
        devices: List[Node],
        gateway_ip: Optional[str] = None,
    ) -> Tuple[List[str], List[str]]:
        """
        Побудувати / оновити топологію на основі виявлених LAN-пристроїв.

        Алгоритм:
          1. Визначити шлюз (gateway_ip або перший пристрій типу ROUTER).
          2. Додати всі виявлені пристрої у граф.
          3. Побудувати ребра: шлюз → кожен пристрій.
          4. Виявити нові вузли та вузли, що зникли.

        Returns:
            (new_ids, offline_ids) — id нових та зниклих пристроїв.
        """
        gw_ip = gateway_ip or self._gateway_id
        if gw_ip:
            self.set_gateway(gw_ip)

        current_scan_ids: Set[str] = set()
        new_ids: List[str] = []

        for device in devices:
            is_new = self.update_node(device)
            current_scan_ids.add(device.id)
            if is_new:
                new_ids.append(device.id)

            # Ребро: шлюз → пристрій
            if gw_ip and device.ip != gw_ip:
                link_id = f"{gw_ip}->{device.ip}"
                link = Link(
                    id=link_id,
                    src_id=gw_ip,
                    dst_id=device.ip or device.id,
                    link_type=LinkType.UNKNOWN,
                    state=LinkState.UNKNOWN,
                    extra={"inferred": True, "reason": "lan_host_reachable_via_gateway"},
                )
                self.update_link(link)

        # Виявити вузли, що зникли (не відповідали в поточному скані)
        # Ігноруємо: шлюз, інтернет-вузол, хопи (вони мають окремий цикл)
        offline_ids: List[str] = []
        skip_types = {NodeType.HOP.value, NodeType.INTERNET.value}
        for node_id, node in list(self._nodes.items()):
            if node_id == gw_ip or self._g.nodes.get(node_id, {}).get("node_type") in skip_types:
                continue
            if node.is_virtual:
                continue
            if node_id not in current_scan_ids and node.state == NodeState.ONLINE:
                self.mark_node_offline(node_id)
                offline_ids.append(node_id)

        return new_ids, offline_ids

    def build_topology_from_hops(
        self,
        hops: List[Node],
        gateway_ip: Optional[str] = None,
    ) -> None:
        """
        Побудувати ланцюжок хопів traceroute у графі.

        Топологія: шлюз → хоп1 → хоп2 → … → інтернет.
        """
        gw_ip = gateway_ip or self._gateway_id
        if gw_ip:
            self.set_gateway(gw_ip)

        # A route can change after reconnects or network reconfiguration.
        # Remove the previous traceroute chain before storing the new one.
        for link_id, link in list(self._links.items()):
            if link_id.startswith("hop:"):
                self.remove_link(link.src_id, link.dst_id)

        for hop in hops:
            self.update_node(hop)

        # Будуємо ланцюжок: перший від шлюзу, останній → інтернет
        if not hops:
            return

        prev_id = gw_ip or hops[0].id
        for hop in hops:
            if hop.ip == gw_ip:
                prev_id = hop.ip
                continue
            link = Link(
                id=f"hop:{prev_id}->{hop.ip}",
                src_id=prev_id,
                dst_id=hop.ip or hop.id,
                link_type=LinkType.WAN,
                state=LinkState.OK,
            )
            self.update_link(link)
            prev_id = hop.ip or hop.id

        # З'єднати останній хоп із вузлом "Інтернет"
        if prev_id and prev_id != _INTERNET_NODE_ID:
            self.update_link(Link(
                id=f"hop:{prev_id}->{_INTERNET_NODE_ID}",
                src_id=prev_id,
                dst_id=_INTERNET_NODE_ID,
                link_type=LinkType.WAN,
                state=LinkState.OK,
            ))

    # ------------------------------------------------------------------
    # Читання
    # ------------------------------------------------------------------

    def get_node(self, node_id: str) -> Optional[Node]:
        return self._nodes.get(node_id)

    def get_all_nodes(self) -> List[Node]:
        """Всі вузли графа у вигляді Node-об'єктів."""
        return list(self._nodes.values())

    def get_all_links(self) -> List[Link]:
        """Всі канали графа у вигляді Link-об'єктів."""
        return list(self._links.values())

    def get_link(self, link_id: str) -> Optional[Link]:
        return self._links.get(link_id)

    @property
    def gateway_id(self) -> Optional[str]:
        return self._gateway_id

    @property
    def graph(self) -> nx.DiGraph:
        return self._g

    # ------------------------------------------------------------------
    # Аналіз (тиждень 6)
    # ------------------------------------------------------------------

    def overloaded_links(self, threshold_pct: float = 70.0) -> List[Tuple[str, str, float]]:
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
        try:
            return list(nx.articulation_points(self._g.to_undirected()))
        except Exception:
            return []

    def bridges(self) -> List[Tuple[str, str]]:
        """Критичні канали (F-5.3)."""
        try:
            return list(nx.bridges(self._g.to_undirected()))
        except Exception:
            return []

    def bottlenecks(self) -> List[str]:
        """Вузькі місця за betweenness centrality (F-5.4)."""
        # TODO: тиждень 6
        return []

    def alternative_paths(self, src: str, dst: str) -> List[List[str]]:
        """Альтернативні маршрути між вузлами (F-5.5)."""
        try:
            return list(nx.all_simple_paths(self._g.to_undirected(), src, dst, cutoff=5))
        except Exception:
            return []
