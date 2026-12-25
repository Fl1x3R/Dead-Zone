"""
analysis/graph.py
=================
Побудова та аналіз графа мережі на базі networkx (F-5.1 - F-5.8).
Версія 0.4: вузли за MAC, гістерезис offline, дерево traceroute.
Збереження - через core.database.Database (data/netops.db), окремого сховища немає.

Ідентифікатори вузлів:
    LAN-пристрій  - MAC ("AA:BB:CC:DD:EE:FF"); зміна IP не створює дубль
    хоп WAN       - "hop:<ip>"; хоп без відповіді - "hop:?<prev_id>:<N>"
    інтернет      - "internet"
    заглушка      - "ip:<ip>" (шлюз, відомий лише за IP, поки не знайдено його MAC)
"""

from __future__ import annotations

import ipaddress
import logging
import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple

import networkx as nx

from netops.core.database import Database
from netops.core.labels import is_private_vendor
from netops.core.models import (
    INTERNET_NAME, ISP_ROUTER_CGNAT, ISP_ROUTER_DOUBLE_NAT, VENDOR_PRIVATE, VENDOR_UNKNOWN,
    DeviceOverride, Link, LinkState, LinkType, Node, NodeState, NodeType,
)

logger = logging.getLogger(__name__)

_INTERNET_NODE_ID = "internet"
WATCH_LIMIT = 10                               # за скількома пристроями можна стежити одночасно
OFFLINE_AFTER_MISSES = 3                       # скільки невдалих сканів поспіль до Offline
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_MAC_RE = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")
# Поля extra, які накладає _apply_override: у таблицю nodes і в «сирі» вузли вони не потрапляють
_OVERRIDE_EXTRA_KEYS = frozenset({"custom_name", "notes", "trusted"})


_STICKY_EXTRA = ("model", "model_source", "router_port", "router_medium", "router_name", "router_source",
                 "signal_dbm", "dhcp_hostname", "dhcp_vendor", "os_hint")


def _clone(node: Node, **changes: Any) -> Node:
    """Копія Node зі зміненими полями."""
    data = dict(
        id=node.id, node_type=node.node_type, ip=node.ip, mac=node.mac,
        vendor=node.vendor, hostname=node.hostname, state=node.state,
        last_seen=node.last_seen, is_virtual=node.is_virtual, extra=node.extra,
    )
    data.update(changes)
    return Node(**data)


def _label(node: Node) -> str:
    return node.display_name()


class ClientSource:
    """
    Джерело зв'язків клієнтів LAN. Реалізації майбутнього: API роутера, SNMP, LLDP.
    """

    def get_links(self, devices: List[Node], gateway_id: Optional[str]) -> List[Link]:
        """Повернути зв'язки (id має починатися з "lan:")."""
        raise NotImplementedError


class StarClientSource(ClientSource):
    """Припущення: усі клієнти підключені до шлюзу (зірка). Ребра позначені inferred."""

    def get_links(self, devices: List[Node], gateway_id: Optional[str]) -> List[Link]:
        if not gateway_id:
            return []
        links: List[Link] = []
        for dev in devices:
            if dev.id == gateway_id:
                continue
            iface = ((dev.extra or {}).get("iface") or "").lower()
            if any(k in iface for k in ("wi-fi", "wifi", "wlan", "wireless")):
                medium = "wifi"
            elif "ethernet" in iface:
                medium = "eth"
            else:
                medium = "unknown"
            links.append(Link(
                id=f"lan:{gateway_id}->{dev.id}",
                src_id=gateway_id,
                dst_id=dev.id,
                link_type=LinkType.UNKNOWN,
                state=LinkState.UNKNOWN,
                extra={"inferred": True, "reason": "star_assumption", "medium": medium,
                       "rtt_ms": None, "loss_pct": None},
            ))
        return links


# ---------------------------------------------------------------------------
# NetworkGraph
# ---------------------------------------------------------------------------

class NetworkGraph:
    """
    Граф мережі на базі networkx.DiGraph.

    Вузли: Node.id -> attrs (node_type, ip, mac, state, asn, country ...)
    Ребра: Link.id -> attrs (link_type, medium, rtt_ms, loss_pct, capacity_bps, state ...)
    """

    def __init__(
        self,
        db: Optional[Database] = None,
        client_source: Optional[ClientSource] = None,
    ) -> None:
        self._g: nx.DiGraph = nx.DiGraph()
        self._links: Dict[str, Link] = {}
        self._nodes: Dict[str, Node] = {}
        self._raw_nodes: Dict[str, Node] = {}    # вузли без накладеного device_override (щоб override можна
                                                  # було скасувати й повернутись до виявленого сканером)
        self._overrides: Dict[str, DeviceOverride] = db.get_all_device_overrides() if db is not None else {}
        self._gateway_id: Optional[str] = None   # id вузла шлюзу (MAC або "ip:<ip>")
        self._gateway_ip: Optional[str] = None
        self._ip_index: Dict[str, str] = {}      # ip -> id LAN-вузла
        self._misses: Dict[str, int] = {}        # id -> кількість невдалих сканів поспіль
        self._hop_ids: Set[str] = set()          # вузли, створені traceroute
        self._double_nat = False
        self._db: Optional[Database] = db        # лише читання при відновленні
        self._client_source: ClientSource = client_source or StarClientSource()
        self._fdb_confirmed: Set[str] = set()    # MAC клієнтів з підтвердженим зв'язком від роутера
        self._dhcp_hints: Dict[str, Dict[str, Any]] = {}   # MAC -> дані з пасивного DHCP (до появи вузла теж)
        self._virtual: Dict[str, dict] = {}      # id уявного вузла -> запис таблиці virtual_nodes

    # ------------------------------------------------------------------
    # Відновлення
    # ------------------------------------------------------------------

    def restore_from_db(self) -> int:
        """Завантажити відомі пристрої з БД як Offline (зберігає first_seen і типи)."""
        if self._db is None:
            return 0
        count = 0
        for row in self._db.get_all_nodes():
            # Старі записи з IP-ідентифікаторами не відновлюються: вузли тепер за MAC
            if not (_MAC_RE.match(row.id) or row.id.startswith("ip:")):
                continue
            if row.node_type in (NodeType.HOP, NodeType.INTERNET) or row.id in self._nodes:
                continue
            extra = {k: v for k, v in (row.extra or {}).items() if k not in _OVERRIDE_EXTRA_KEYS}
            node = _clone(row, state=NodeState.OFFLINE, extra={**extra, "restored": True},
                          mac=None if row.id.startswith("ip:") else row.id)
            self.update_node(node)
            if node.ip:
                self._ip_index.setdefault(node.ip, node.id)
            self._misses[node.id] = OFFLINE_AFTER_MISSES
            count += 1
        self._virtual = {rec["id"]: rec for rec in self._db.get_virtual_nodes()}
        self._sync_virtual()
        if count:
            logger.info("NetworkGraph: відновлено %d пристроїв з БД", count)
        return count

    # ------------------------------------------------------------------
    # Побудова
    # ------------------------------------------------------------------

    def _ensure_internet(self) -> None:
        if _INTERNET_NODE_ID not in self._nodes:
            self.update_node(Node(
                id=_INTERNET_NODE_ID,
                node_type=NodeType.INTERNET,
                ip=None,
                hostname=INTERNET_NAME,
                state=NodeState.ONLINE,
                last_seen=time.time(),
            ))

    def set_gateway(self, gateway_ip: str) -> None:
        """Оголосити шлюз за IP. Якщо вузла ще немає - створюється заглушка "ip:<ip>"."""
        if not gateway_ip:
            return
        self._gateway_ip = gateway_ip
        gw_id = self._ip_index.get(gateway_ip)
        if gw_id is None:
            gw_id = f"ip:{gateway_ip}"
            self.update_node(Node(
                id=gw_id, node_type=NodeType.ROUTER, ip=gateway_ip,
                state=NodeState.ONLINE, last_seen=time.time(),
            ))
            self._ip_index[gateway_ip] = gw_id
        self._gateway_id = gw_id
        self._ensure_internet()
        self._sync_virtual()

    def change_gateway(self, gateway_ip: str) -> None:
        """Користувач вказав іншу адресу роутера: прибрати зв'язки зі старим і побудувати нові."""
        old = self._gateway_id
        self.set_gateway(gateway_ip)
        if old is None or old == self._gateway_id:
            return
        for link_id, link in list(self._links.items()):
            if link_id.startswith("fdb:"):
                self.remove_link(link.src_id, link.dst_id)
        self._fdb_confirmed = set()
        if old.startswith("ip:"):                # заглушка старої адреси: справжнього пристрою за нею не знайдено
            self.remove_node(old)
        self._rebuild_client_links()
        self._sync_virtual()

    def _apply_override(self, node: Node) -> Node:
        """
        Накласти перевизначення користувача (найвищий пріоритет у ланцюжку
        користувач -> пристрій сам (mDNS/UPnP) -> евристика classify_node -> OUI).
        Без MAC (хопи, шлюз-заглушка, «Інтернет») перевизначень не буває.
        """
        ov = self._overrides.get(node.mac or "") if node.mac else None
        if ov is None:
            return node
        extra = dict(node.extra or {})
        if ov.custom_name:
            extra["custom_name"] = ov.custom_name
        else:
            extra.pop("custom_name", None)
        extra["notes"] = ov.notes
        extra["trusted"] = ov.trusted
        return _clone(node, node_type=ov.custom_type or node.node_type, extra=extra)

    def update_node(self, node: Node) -> bool:
        """
        Додати або оновити вузол.

        Returns:
            True якщо вузол новий (щойно виявлений).
        """
        self._raw_nodes[node.id] = node   # без override: щоб скасування override повертало виявлений тип
        node = self._apply_override(node)
        is_new = node.id not in self._nodes
        self._nodes[node.id] = node
        ex = node.extra or {}
        self._g.add_node(node.id, **{
            "node_type":  node.node_type.value,
            "ip":         node.ip,
            "mac":        node.mac,
            "vendor":     node.vendor,
            "hostname":   node.hostname,
            "state":      node.state.value,
            "is_virtual": node.is_virtual,
            "last_seen":  node.last_seen,
            "asn":        ex.get("asn"),
            "country":    ex.get("country"),
            "is_self":    bool(ex.get("is_self")),
            "isp_router": bool(ex.get("isp_router")),
            "timed_out":  bool(ex.get("timed_out")),
        })
        return is_new

    def can_rename(self, node_id: str) -> bool:
        """Власні назву/тип/нотатки/довіру можна задати лише пристрою LAN (не хопу, «Інтернету», віртуальному)."""
        node = self._nodes.get(node_id)
        return node is not None and self._is_lan_node(node) and bool(node.mac)

    def get_override(self, node_id: str) -> Optional[DeviceOverride]:
        """Збережене перевизначення пристрою або None, якщо його немає."""
        node = self._nodes.get(node_id)
        return self._overrides.get(node.mac) if node and node.mac else None

    def is_trusted(self, node_id: str) -> bool:
        """True, якщо пристрій позначено як «свій»."""
        node = self._nodes.get(node_id)
        ov = self._overrides.get(node.mac) if node and node.mac else None
        return bool(ov and ov.trusted)

    def _set_override(self, mac: str, **changes: Any) -> None:
        """Змінити вказані поля перевизначення, зберегти (або прибрати порожній запис) і оновити вузол."""
        current = self._overrides.get(mac) or DeviceOverride(mac=mac)
        for key, value in changes.items():
            setattr(current, key, value)
        current.updated_at = time.time()
        if current.is_empty():
            self._overrides.pop(mac, None)
            if self._db is not None:
                self._db.delete_device_override(mac)
        else:
            self._overrides[mac] = current
            if self._db is not None:
                self._db.upsert_device_override(current)
        raw = self._raw_nodes.get(mac)   # з сирого вузла: скасований override не лишає чужий тип/назву
        if raw is not None:
            self.update_node(raw)

    def set_custom_name(self, node_id: str, name: str) -> Optional[Node]:
        """Задати назву пристрою (порожня - повернути виявлену). Ключ - MAC, переживає зміну IP і рестарт."""
        if not self.can_rename(node_id):
            return None
        name = " ".join(name.split())[:40]
        self._set_override(self._nodes[node_id].mac, custom_name=(name or None))
        return self.get_node(node_id)

    def set_custom_type(self, node_id: str, node_type: Optional[NodeType]) -> Optional[Node]:
        """Задати тип пристрою вручну (None - повернути тип, визначений сканером)."""
        if not self.can_rename(node_id):
            return None
        self._set_override(self._nodes[node_id].mac, custom_type=node_type)
        return self.get_node(node_id)

    def set_notes(self, node_id: str, notes: str) -> Optional[Node]:
        """Задати довільні нотатки користувача для пристрою."""
        if not self.can_rename(node_id):
            return None
        self._set_override(self._nodes[node_id].mac, notes=notes.strip()[:500])
        return self.get_node(node_id)

    def set_trusted(self, node_id: str, trusted: bool) -> Optional[Node]:
        """Позначити пристрій як «свій» (trusted) або зняти позначку."""
        if not self.can_rename(node_id):
            return None
        self._set_override(self._nodes[node_id].mac, trusted=bool(trusted))
        return self.get_node(node_id)

    # --- стеження за пристроєм (0.7.0) -------------------------------------------------------------

    def is_watched(self, node_id: str) -> bool:
        ov = self.get_override(node_id)
        return bool(ov and ov.watched)

    def can_watch(self, node_id: str) -> bool:
        """Пристрій LAN (не цей ПК), і місце є (або за ним уже стежать)."""
        if not self.can_rename(node_id) or (self._nodes[node_id].extra or {}).get("is_self"):
            return False
        return (
            self.is_watched(node_id) or sum(ov.watched for ov in self._overrides.values()) < WATCH_LIMIT)

    def set_watched(self, node_id: str, watched: bool) -> Optional[Node]:
        """Почати або припинити стежити. None - не пристрій LAN або вже стежимо за WATCH_LIMIT пристроями."""
        if not self.can_rename(node_id) or (watched and not self.can_watch(node_id)):
            return None
        self._set_override(self._nodes[node_id].mac, watched=bool(watched))
        return self.get_node(node_id)

    def watched_nodes(self) -> List[Node]:
        return [n for n in self._nodes.values() if self._is_lan_node(n) and self.is_watched(n.id)]

    def watch_targets(self) -> Dict[str, str]:
        """{MAC: IP} для частого ping; "" - адреса невідома або вже належить іншому пристрою."""
        return {n.mac: self.address_of(n.id) for n in self.watched_nodes()}

    def address_of(self, node_id: str) -> str:
        """IP пристрою або "", якщо він невідомий чи вже належить іншому пристрою."""
        node = self._nodes.get(node_id)
        if node is None or not node.ip:
            return ""
        return node.ip if self._ip_index.get(node.ip, node.id) == node.id else ""

    def unknown_nodes(self) -> List[Node]:
        """Пристрої LAN, які користувач не позначив своїми (без шлюзу й цього ПК): спершу ті, що онлайн."""
        nodes = [n for n in self._nodes.values()
                 if self._is_lan_node(n) and n.mac and n.id != self._gateway_id
                 and not (n.extra or {}).get("is_self") and not self.is_trusted(n.id)]
        return sorted(nodes, key=lambda n: (n.state != NodeState.ONLINE, -(n.last_seen or 0.0)))

    def set_overrides(self, node_id: str, *, name: str, node_type: Optional[NodeType],
                      notes: str, trusted: bool, watch: Optional[Dict[str, Any]] = None) -> Optional[Node]:
        """
        Зберегти всі поля перевизначення разом (діалог редагування: один запис замість чотирьох).
        watch - поля стеження (watched, watch_rtt_ms, watch_loss_pct); None - не змінювати їх.
        """
        if not self.can_rename(node_id):
            return None
        watch = dict(watch or {})
        if watch.get("watched") and not self.can_watch(node_id):
            watch["watched"] = False
        name = " ".join(name.split())[:40]
        self._set_override(
            self._nodes[node_id].mac,
            custom_name=(name or None), custom_type=node_type, notes=notes.strip()[:500], trusted=bool(trusted),
            **watch,
        )
        return self.get_node(node_id)

    def mark_all_known_as_trusted(self) -> List[str]:
        """Масова дія «Позначити всі поточні як свої»: усі ще не довірені LAN-пристрої. Повертає їх id."""
        marked: List[str] = []
        for node in list(self._nodes.values()):
            if self._is_lan_node(node) and node.mac and not self.is_trusted(node.id):
                self._set_override(node.mac, trusted=True)
                marked.append(node.id)
        return marked

    def possible_match(self, node_id: str) -> Optional[str]:
        """
        М'яка підказка (без автоматичного злиття вузлів): офлайн LAN-пристрій з тим самим виявленим
        ім'ям і типом, що й новий вузол з випадковою MAC-адресою. Типовий випадок - телефон, що
        змінив приватну адресу Wi-Fi і тому з'явився як «новий» пристрій.
        """
        node = self._nodes.get(node_id)
        if node is None or not node.hostname or not is_private_vendor(node.vendor):
            return None
        for other_id, other in self._nodes.items():
            if other_id == node_id or not self._is_lan_node(other) or other.state != NodeState.OFFLINE:
                continue
            if other.hostname == node.hostname and other.node_type == node.node_type:
                return other_id
        return None

    def update_link(self, link: Link) -> None:
        """Додати або оновити канал (ребро)."""
        ex = link.extra or {}
        self._links[link.id] = link
        self._g.add_edge(link.src_id, link.dst_id, **{
            "link_id":      link.id,
            "link_type":    link.link_type.value,
            "medium":       ex.get("medium"),
            "rtt_ms":       ex.get("rtt_ms"),
            "loss_pct":     ex.get("loss_pct"),
            "capacity_bps": link.capacity_bps or 0,
            "rx_bps":       link.current_rx_bps,
            "tx_bps":       link.current_tx_bps,
            "state":        link.state.value,
            "is_virtual":   link.is_virtual,
            "inferred":     bool(ex.get("inferred")),
        })

    def mark_node_offline(self, node_id: str) -> None:
        """Позначити вузол як офлайн."""
        if node_id in self._nodes:
            self._nodes[node_id] = _clone(self._nodes[node_id], state=NodeState.OFFLINE)
            if node_id in self._raw_nodes:
                self._raw_nodes[node_id] = _clone(self._raw_nodes[node_id], state=NodeState.OFFLINE)
            if node_id in self._g:
                self._g.nodes[node_id]["state"] = NodeState.OFFLINE.value

    def remove_node(self, node_id: str) -> None:
        if node_id in self._g:
            self._g.remove_node(node_id)
        self._nodes.pop(node_id, None)
        self._raw_nodes.pop(node_id, None)
        self._misses.pop(node_id, None)
        self._hop_ids.discard(node_id)
        self._ip_index = {ip: nid for ip, nid in self._ip_index.items() if nid != node_id}
        if node_id == self._gateway_id:
            self._gateway_id = None
        self._links = {k: v for k, v in self._links.items()
                       if v.src_id != node_id and v.dst_id != node_id}

    def remove_link(self, src_id: str, dst_id: str) -> None:
        if self._g.has_edge(src_id, dst_id):
            self._g.remove_edge(src_id, dst_id)
        self._links = {k: v for k, v in self._links.items()
                       if not (v.src_id == src_id and v.dst_id == dst_id)}

    # ------------------------------------------------------------------
    # Топологія LAN (вузли за MAC)
    # ------------------------------------------------------------------

    @staticmethod
    def _is_lan_node(node: Node) -> bool:
        return (not node.id.startswith("hop:")
                and node.node_type not in (NodeType.HOP, NodeType.INTERNET)
                and not node.is_virtual)

    def _merge_lan_node(self, old: Optional[Node], new: Node) -> Node:
        """Нове сканування не стирає раніше відоме ім'я/виробника/тип/модель."""
        if old is None:
            return new
        vague = (None, "", VENDOR_UNKNOWN)
        # «Приватна адреса» не витісняє виробника, якого пристрій колись повідомив сам
        keep_vendor = new.vendor in vague or (new.vendor == VENDOR_PRIVATE and old.vendor not in vague)
        extra = dict(new.extra or {})
        # швидкий скан ще не має mDNS/UPnP (власна назва/тип/нотатки - окремо, в device_overrides);
        # дані з роутера й DHCP приходять іншими колекторами і не мають зникати після кожного скану
        for key in _STICKY_EXTRA:
            if key not in extra and key in (old.extra or {}):
                extra[key] = old.extra[key]
        return _clone(
            new,
            hostname=new.hostname or old.hostname,
            vendor=(old.vendor or new.vendor) if keep_vendor else new.vendor,
            node_type=new.node_type if new.node_type != NodeType.UNKNOWN else old.node_type,
            extra=extra,
        )

    def _release_ip(self, dev: Node) -> None:
        """Прибрати з індексу IP, який перейшов до іншого вузла (DHCP / заглушка шлюзу)."""
        holder = self._ip_index.get(dev.ip) if dev.ip else None
        if holder and holder != dev.id:
            del self._ip_index[dev.ip]
            if holder.startswith("ip:"):
                self.remove_node(holder)

    def build_topology_from_lan(
        self,
        devices: List[Node],
        gateway_ip: Optional[str] = None,
        count_misses: bool = True,
    ) -> Tuple[List[str], List[str]]:
        """
        Побудувати / оновити топологію за виявленими LAN-пристроями.

        Args:
            devices:      вузли з id == MAC (LanScanCollector).
            gateway_ip:   IP шлюзу; якщо None - береться вузол з extra["is_gateway"].
            count_misses: False для проміжних (devices_partial) результатів: вони
                          додають/оновлюють вузли, але не рахуються як скан.

        Offline ставиться лише після OFFLINE_AFTER_MISSES невдалих сканів поспіль.

        Returns:
            (new_ids, offline_ids) - id нових та щойно переведених в Offline пристроїв.
        """
        new_ids: List[str] = []
        offline_ids: List[str] = []
        seen: Set[str] = set()
        flagged_gw: Optional[str] = None

        for dev in devices:
            seen.add(dev.id)
            if (dev.extra or {}).get("is_gateway") and dev.ip:
                flagged_gw = dev.ip
            self._release_ip(dev)
            old = self._raw_nodes.get(dev.id)
            merged = self._with_dhcp_hint(self._merge_lan_node(old, dev))

            # Шлюз не є «новим пристроєм» (інакше на першому скані з'являється зайва подія)
            is_gw = bool((dev.extra or {}).get("is_gateway")) or (
                dev.ip is not None and dev.ip == (gateway_ip or self._gateway_ip))
            if old is None:
                if not is_gw:
                    new_ids.append(dev.id)
            elif old.ip and merged.ip and old.ip != merged.ip:
                if self._ip_index.get(old.ip) == dev.id:
                    del self._ip_index[old.ip]

            self.update_node(merged)
            if merged.ip:
                self._ip_index[merged.ip] = merged.id
            self._misses[dev.id] = 0

        gw_ip = gateway_ip or flagged_gw or self._gateway_ip
        if gw_ip:
            gw_id = self._ip_index.get(gw_ip)
            if gw_id is None:
                self.set_gateway(gw_ip)
            else:
                self._gateway_ip, self._gateway_id = gw_ip, gw_id
                self._ensure_internet()

        if count_misses:
            for node_id, node in list(self._nodes.items()):
                if node_id in seen or not self._is_lan_node(node):
                    continue
                if node.state != NodeState.ONLINE:
                    continue
                self._misses[node_id] = self._misses.get(node_id, 0) + 1
                if self._misses[node_id] >= OFFLINE_AFTER_MISSES:
                    self.mark_node_offline(node_id)
                    offline_ids.append(node_id)

        self._rebuild_client_links()
        self._sync_virtual()
        return new_ids, offline_ids

    def _with_dhcp_hint(self, node: Node) -> Node:
        hint = self._dhcp_hints.get(node.id)
        if not hint:
            return node
        extra = dict(node.extra or {})
        for key, src in (("dhcp_hostname", "hostname"), ("dhcp_vendor", "vendor_class"), ("os_hint", "os")):
            if hint.get(src):
                extra[key] = hint[src]
        return _clone(node, hostname=node.hostname or hint.get("hostname") or None, extra=extra)

    def apply_dhcp_hint(self, info: Dict[str, Any]) -> Optional[Node]:
        """
        Дані з пасивного DHCP: ім'я хоста, клас вендора, підказка про ОС.
        Запам'ятовуються й для MAC, якого ще немає в графі (пристрій щойно підключився). Ім'я з DHCP
        не витісняє вже відоме ім'я (mDNS / роутер). Повертає оновлений вузол або None.
        """
        mac = str(info.get("mac") or "").upper()
        if not mac:
            return None
        hint = dict(self._dhcp_hints.get(mac, {}))
        hint.update({k: v for k, v in info.items() if v})
        self._dhcp_hints[mac] = hint
        node = self._raw_nodes.get(mac)
        if node is None:
            return None
        updated = self._with_dhcp_hint(node)    # IP не чіпаємо: його й індекс IP веде LAN-скан
        self.update_node(updated)
        return updated

    def apply_router_clients(self, clients: List[Dict[str, Any]], source: str = "snmp") -> List[str]:
        """
        Підтверджені зв'язки з роутера / свіча (SNMP FDB): клієнт -> порт роутера.

        Пристрої, які роутер бачить, але ARP-скан не знайшов, додаються як вузли.
        Для клієнтів з підтвердженим портом «зірка» (припущення) не малюється,
        а з'являється канал inferred=False з позначкою порту та типу медіа.
        Повертає id пристроїв, яких у графі ще не було.
        """
        gw = self._gateway_id
        if not gw:
            return []
        new_ids: List[str] = []
        now = time.time()
        confirmed: Dict[str, Dict[str, Any]] = {}
        for c in clients:
            mac = str(c.get("mac") or "").upper()
            if not mac or mac == gw:
                continue
            port_name = c.get("port_name", "") or ""
            medium = c.get("medium", "unknown") or "unknown"
            active = c.get("active", True) is not False
            hostname = (c.get("hostname") or "").strip()
            ex_new: Dict[str, Any] = {"router_port": port_name, "router_medium": medium, "router_source": source}
            if hostname:
                ex_new["router_name"] = hostname
            if c.get("signal_dbm") is not None:
                ex_new["signal_dbm"] = c["signal_dbm"]
            if mac in self._raw_nodes:
                old = self._raw_nodes[mac]
                ex = dict(old.extra or {})
                ex.update(ex_new)
                self.update_node(_clone(old, ip=old.ip or (c.get("ip") or None),
                                        hostname=old.hostname or hostname or None, extra=ex))
            elif active:
                # Пристрій, якого ARP-скан не знайшов (інша підмережа Wi-Fi, сплячий телефон)
                self.update_node(Node(
                    id=mac, node_type=NodeType.UNKNOWN, ip=(c.get("ip") or None), mac=mac,
                    hostname=hostname or None, state=NodeState.ONLINE, last_seen=now,
                    extra={**ex_new, "source": "router"},
                ))
                new_ids.append(mac)
            else:
                continue
            # Підтверджений зв'язок «клієнт -> порт роутера» лише коли порт справді відомий: оренда DHCP
            # без порту не доводить, що пристрій підключено до роутера напряму (а не через свіч чи mesh)
            if not active or (not port_name and medium == "unknown"):
                continue
            confirmed[mac] = c
            wifi = medium == "wifi"
            self.update_link(Link(
                id=f"fdb:{gw}->{mac}", src_id=gw, dst_id=mac,
                link_type=LinkType.WIFI if wifi else (LinkType.ETHERNET if medium == "wired" else LinkType.UNKNOWN),
                state=LinkState.OK,
                extra={"inferred": False, "reason": f"{source}_fdb",
                       "medium": "wifi" if wifi else ("eth" if medium == "wired" else "unknown"),
                       "port": port_name, "rtt_ms": None, "loss_pct": None},
            ))

        # Клієнт зник з таблиці роутера - прибираємо підтверджений канал
        for link_id, link in list(self._links.items()):
            if link_id.startswith("fdb:") and link.dst_id not in confirmed:
                self.remove_link(link.src_id, link.dst_id)
        self._fdb_confirmed = set(confirmed)
        self._rebuild_client_links()
        self._sync_virtual()
        return new_ids

    def _rebuild_client_links(self) -> None:
        """Перебудувати ребра клієнтів ("lan:...") через ClientSource."""
        if not self._gateway_id:
            return
        lan_nodes = [n for n in self._nodes.values() if self._is_lan_node(n)]
        wanted = [lk for lk in self._client_source.get_links(lan_nodes, self._gateway_id)
                  if lk.dst_id not in self._fdb_confirmed]
        wanted_ids = {lk.id for lk in wanted}
        for link_id in list(self._links):
            if link_id.startswith("lan:") and link_id not in wanted_ids:
                self._remove_link_id(link_id)
        for link in wanted:
            self.update_link(link)

    def _remove_link_id(self, link_id: str) -> None:
        """Прибрати один канал за id. remove_link(src, dst) прибрав би й підтверджений канал fdb:
        між тією ж парою вузлів (припущений «lan:» і підтверджений «fdb:» з'єднують ті самі вузли)."""
        link = self._links.pop(link_id, None)
        if link is None:
            return
        rest = [lk for lk in self._links.values() if lk.src_id == link.src_id and lk.dst_id == link.dst_id]
        if self._g.has_edge(link.src_id, link.dst_id):
            self._g.remove_edge(link.src_id, link.dst_id)
        for other in rest:                      # ребро networkx одне на пару - відновити атрибути з того, що лишився
            self.update_link(other)

    # ------------------------------------------------------------------
    # Топологія WAN (дерево traceroute)
    # ------------------------------------------------------------------

    def _add_hop_node(self, hop: Node, prev_id: Optional[str], new_hop_ids: Set[str]) -> str:
        """Додати/злити вузол хопа в граф; повернути id вузла."""
        ex = dict(hop.extra or {})

        if ex.get("timed_out"):
            node_id = f"hop:?{prev_id}:{ex.get('hop')}"
            self.update_node(_clone(hop, id=node_id, ip=None))
            new_hop_ids.add(node_id)
            return node_id

        lan_id = self._ip_index.get(hop.ip) if hop.ip else None
        if lan_id is not None and lan_id in self._nodes:
            # Хоп збігається з LAN-вузлом (зазвичай шлюз): не перезаписуємо MAC/vendor/override.
            old = self._raw_nodes.get(lan_id, self._nodes[lan_id])
            merged = dict(old.extra or {})
            merged.update({k: ex.get(k) for k in ("hop", "rtt_ms", "loss_pct", "target") if k in ex})
            self.update_node(_clone(old, extra=merged))
            return lan_id

        node_id = f"hop:{hop.ip}"
        node = _clone(hop, id=node_id)
        try:
            ip_obj = ipaddress.ip_address(hop.ip)
        except ValueError:
            ip_obj = None
        if ip_obj is not None and (ip_obj in _CGNAT_NET or ip_obj.is_private):
            # Приватний/CGNAT хоп за межами LAN: роутер провайдера (подвійний NAT).
            cgnat = ip_obj in _CGNAT_NET
            ex.update({"isp_router": True, "cgnat": cgnat, "dns_name": hop.hostname})
            node = _clone(
                node, node_type=NodeType.ROUTER, extra=ex,
                hostname=ISP_ROUTER_CGNAT if cgnat else ISP_ROUTER_DOUBLE_NAT,
            )
        self.update_node(node)
        new_hop_ids.add(node_id)
        return node_id

    def build_topology_from_paths(
        self,
        paths: Dict[str, List[Node]],
        gateway_ip: Optional[str] = None,
    ) -> None:
        """
        Побудувати дерево WAN з кількох traceroute: шлюз -> хопи -> інтернет.

        Спільні хопи різних цілей об'єднуються (однакові id), тому виходить дерево.
        Хопи без відповіді мають id за (попередній вузол, номер хопа): однакові
        префікси шляхів зливаються. Якщо жоден шлях не містить хопів, попередня
        топологія WAN лишається без змін.

        Атрибути ребер: rtt_ms (RTT до кінця ребра від цього ПК), loss_pct, medium="wan".
        """
        if not any(paths.values()):
            return
        gw_ip = gateway_ip or self._gateway_ip
        if gw_ip:
            self.set_gateway(gw_ip)
        else:
            self._ensure_internet()

        new_hop_ids: Set[str] = set()
        new_links: Set[str] = set()
        found_isp = False

        for hops in paths.values():
            prev_id = self._gateway_id
            last_real: Optional[str] = None
            for hop in hops:
                node_id = self._add_hop_node(hop, prev_id, new_hop_ids)
                ex = hop.extra or {}
                if (self._nodes[node_id].extra or {}).get("isp_router"):
                    found_isp = True
                if prev_id is not None and node_id != prev_id:
                    link_id = f"hop:{prev_id}->{node_id}"
                    timed_out = bool(ex.get("timed_out"))
                    self.update_link(Link(
                        id=link_id, src_id=prev_id, dst_id=node_id,
                        link_type=LinkType.WAN,
                        state=LinkState.UNKNOWN if timed_out else LinkState.OK,
                        extra={"medium": "wan", "rtt_ms": ex.get("rtt_ms"),
                               "loss_pct": ex.get("loss_pct"), "target": ex.get("target")},
                    ))
                    new_links.add(link_id)
                prev_id = node_id
                if not ex.get("timed_out"):
                    last_real = node_id
            if last_real is not None and last_real != _INTERNET_NODE_ID:
                link_id = f"hop:{last_real}->{_INTERNET_NODE_ID}"
                self.update_link(Link(
                    id=link_id, src_id=last_real, dst_id=_INTERNET_NODE_ID,
                    link_type=LinkType.WAN, state=LinkState.OK,
                    extra={"medium": "wan", "rtt_ms": None, "loss_pct": None},
                ))
                new_links.add(link_id)

        # Маршрут міг змінитися: прибираємо ребра та вузли попереднього traceroute.
        for link_id, link in list(self._links.items()):
            if link_id.startswith("hop:") and link_id not in new_links:
                self.remove_link(link.src_id, link.dst_id)
        for node_id in self._hop_ids - new_hop_ids:
            self.remove_node(node_id)
        self._hop_ids = new_hop_ids
        self._double_nat = found_isp

    def build_topology_from_hops(
        self,
        hops: List[Node],
        gateway_ip: Optional[str] = None,
    ) -> None:
        """Сумісність: один ланцюжок хопів. Усередині викликає build_topology_from_paths."""
        if not hops:
            return
        target = str((hops[0].extra or {}).get("target", "?"))
        self.build_topology_from_paths({target: hops}, gateway_ip)

    # ------------------------------------------------------------------
    # Читання
    # ------------------------------------------------------------------

    def get_node(self, node_id: str) -> Optional[Node]:
        return self._nodes.get(node_id)

    def get_node_for_storage(self, node_id: str) -> Optional[Node]:
        """
        Вузол для запису в таблицю nodes: об'єднані дані сканера БЕЗ перевизначень користувача.
        Назва/тип/нотатки/довіра живуть лише в device_overrides - інакше скасований власний тип
        «прилипав» би з БД після перезапуску.
        """
        node = self._raw_nodes.get(node_id) or self._nodes.get(node_id)
        if node is None:
            return None
        extra = {k: v for k, v in (node.extra or {}).items() if k not in _OVERRIDE_EXTRA_KEYS}
        return _clone(node, extra=extra)

    def get_all_nodes(self) -> List[Node]:
        """Всі вузли графа у вигляді Node-об'єктів."""
        return list(self._nodes.values())

    def get_all_links(self) -> List[Link]:
        """Всі канали графа у вигляді Link-об'єктів."""
        return list(self._links.values())

    def get_link(self, link_id: str) -> Optional[Link]:
        return self._links.get(link_id)

    def node_id_for_ip(self, ip: str) -> Optional[str]:
        """id вузла за IP: LAN-вузол або хоп traceroute; None, якщо адреса невідома."""
        nid = self._ip_index.get(ip)
        if nid is not None and nid in self._nodes:
            return nid
        hop = f"hop:{ip}"
        return hop if hop in self._nodes else None

    def self_node_id(self) -> Optional[str]:
        """id вузла цього ПК (позначений is_self сканером LAN)."""
        for node in self._nodes.values():
            if (node.extra or {}).get("is_self"):
                return node.id
        return None

    def route(self, src_id: str, dst_id: str) -> List[str]:
        """Найкоротший шлях між вузлами по каналах графа (напрямок ребер ігнорується)."""
        if src_id == dst_id or src_id not in self._g or dst_id not in self._g:
            return []
        try:
            return nx.shortest_path(self._g.to_undirected(as_view=True), src_id, dst_id)
        except nx.NetworkXNoPath:
            return []

    @property
    def gateway_id(self) -> Optional[str]:
        """id вузла шлюзу (MAC або "ip:<ip>"). Для IP див. gateway_ip."""
        return self._gateway_id

    @property
    def gateway_ip(self) -> Optional[str]:
        return self._gateway_ip

    @property
    def double_nat(self) -> bool:
        """True, якщо traceroute показав приватний/CGNAT хоп за шлюзом."""
        return self._double_nat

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

    def bottlenecks(self, top_n: int = 3) -> List[str]:
        """Вузли з найбільшою часткою транзитного трафіку (betweenness centrality, F-5.4)."""
        G = self._g.to_undirected()
        if G.number_of_nodes() < 3:
            return []
        bc = nx.betweenness_centrality(G)
        ranked = sorted(((v, k) for k, v in bc.items() if v > 0), reverse=True)
        return [k for _, k in ranked[:top_n]]

    # ------------------------------------------------------------------
    # Навантаження каналів, вузьке місце (min-cut), режим «що, якби»
    # ------------------------------------------------------------------

    def set_link_capacity(self, link_id: str, capacity_bps: float) -> None:
        link = self._links.get(link_id)
        if link is not None and capacity_bps > 0:
            link.capacity_bps = float(capacity_bps)
            self.update_link(link)

    def set_link_load(self, link_id: str, rx_bps: float, tx_bps: float,
                      warn_pct: float = 70.0, crit_pct: float = 90.0) -> None:
        """Записати поточне навантаження каналу і оновити його стан (норма/попередження/критично)."""
        link = self._links.get(link_id)
        if link is None:
            return
        link.current_rx_bps = float(rx_bps or 0)
        link.current_tx_bps = float(tx_bps or 0)
        util = link.utilization
        if (link.extra or {}).get("down"):
            link.state = LinkState.DOWN               # відмова важливіша за навантаження
        elif util is None:
            link.state = LinkState.UNKNOWN
        elif util >= crit_pct:
            link.state = LinkState.CRITICAL
        elif util >= warn_pct:
            link.state = LinkState.WARNING
        else:
            link.state = LinkState.OK
        self.update_link(link)

    def set_link_down(self, link_id: str, down: bool, warn_pct: float = 70.0, crit_pct: float = 90.0) -> bool:
        """
        Відмова каналу (F-2.4): зв'язку через нього немає. Після відновлення стан знову рахується
        за навантаженням. Повертає True, якщо стан змінився.
        """
        link = self._links.get(link_id)
        if link is None:
            return False
        was_down = bool((link.extra or {}).get("down"))
        if was_down == down:
            return False
        link.extra = dict(link.extra or {})
        if down:
            link.extra["down"] = True
        else:
            link.extra.pop("down", None)
        self.set_link_load(link_id, link.current_rx_bps, link.current_tx_bps, warn_pct, crit_pct)
        return True

    def down_links(self) -> List[Link]:
        return [link for link in self._links.values() if link.state == LinkState.DOWN]

    def wan_link_id(self) -> Optional[str]:
        """id каналу, що веде до вузла «Інтернет» (останній хоп traceroute)."""
        for link in self._links.values():
            if link.dst_id == _INTERNET_NODE_ID:
                return link.id
        return None

    def find_link(self, src_id: str, dst_id: str) -> Optional[Link]:
        for link in self._links.values():
            if link.src_id == src_id and link.dst_id == dst_id:
                return link
        return None

    def _flow_graph(self, extra: Optional[Tuple[str, str, float]] = None) -> nx.DiGraph:
        """Копія графа з ємностями для max-flow. Канали без відомої ємності вважаються необмеженими."""
        INF = 1e15
        H = nx.DiGraph()
        for u, v, a in self._g.edges(data=True):
            cap = float(a.get("capacity_bps") or 0)
            H.add_edge(u, v, capacity=cap if cap > 0 else INF)
        if extra is not None:
            u, v, add = extra
            if H.has_edge(u, v):
                H[u][v]["capacity"] = min(H[u][v]["capacity"] + add, INF)
            else:
                H.add_edge(u, v, capacity=add)
        return H

    def min_cut_to_internet(self) -> Tuple[Optional[float], List[Tuple[str, str]]]:
        """
        Мінімальний розріз між шлюзом і інтернетом (F-5.4, max-flow/min-cut).
        Повертає (пропускна здатність у біт/с, канали розрізу). (None, []) якщо обмеження невідоме.
        """
        src, sink = self._gateway_id, _INTERNET_NODE_ID
        if not src or src not in self._g or sink not in self._g:
            return None, []
        H = self._flow_graph()
        try:
            value, (S, T) = nx.minimum_cut(H, src, sink, capacity="capacity")
        except (nx.NetworkXError, nx.NetworkXUnbounded):
            return None, []
        if value >= 1e15:
            return None, []
        cut = [(u, v) for u in S for v in H.successors(u) if v in T]
        return float(value), cut

    def what_if_add_parallel(self, src_id: str, dst_id: str, extra_bps: float) -> Dict[str, Any]:
        """
        Режим «що, якби» (F-5.7, F-2.6): як зміниться навантаження каналу і пропускна здатність
        до інтернету, якщо додати паралельний канал ємністю extra_bps. Граф не змінюється.
        """
        link = self.find_link(src_id, dst_id)
        cap = float(link.capacity_bps or 0) if link else 0.0
        load = max(link.current_rx_bps, link.current_tx_bps) if link else 0.0
        flow_before, _ = self.min_cut_to_internet()
        flow_after, _ = self.min_cut_to_internet_with(src_id, dst_id, extra_bps)
        return {
            "src": src_id, "dst": dst_id, "load_bps": load,
            "cap_before_bps": cap, "cap_after_bps": cap + extra_bps,
            "util_before_pct": (load / cap * 100) if cap else None,
            "util_after_pct": (load / (cap + extra_bps) * 100) if (cap + extra_bps) else None,
            "flow_before_bps": flow_before, "flow_after_bps": flow_after,
        }

    def min_cut_to_internet_with(self, src_id: str, dst_id: str, extra_bps: float) -> Tuple[Optional[float], List[Tuple[str, str]]]:
        src, sink = self._gateway_id, _INTERNET_NODE_ID
        if not src or src not in self._g or sink not in self._g:
            return None, []
        H = self._flow_graph(extra=(src_id, dst_id, extra_bps))
        try:
            value, (S, T) = nx.minimum_cut(H, src, sink, capacity="capacity")
        except (nx.NetworkXError, nx.NetworkXUnbounded):
            return None, []
        if value >= 1e15:
            return None, []
        return float(value), [(u, v) for u in S for v in H.successors(u) if v in T]

    # ------------------------------------------------------------------
    # «Що, якби» з вузлами (F-2.6, версія 0.4.5): віртуальні вузли; з 0.7.0 переживають перезапуск
    # ------------------------------------------------------------------

    def add_virtual_node(self, name: str, node_type: NodeType, connect_to: str, capacity_bps: float,
                         uplink_bps: float = 0.0) -> Optional[str]:
        """
        Додати уявний вузол (другий роутер, mesh-точку, LTE-модем), з'єднаний з connect_to каналом
        capacity_bps; uplink_bps > 0 - у нього власний канал до інтернету (резервний аплінк).
        Вузли й канали позначені is_virtual і зберігаються окремо (таблиця virtual_nodes), а не серед
        справжніх пристроїв. Повертає id вузла або None.
        """
        if connect_to not in self._nodes or capacity_bps <= 0:
            return None
        n = 1
        while f"whatif:{n}" in self._nodes or f"whatif:{n}" in self._virtual:
            n += 1
        node_id = f"whatif:{n}"
        name = " ".join(str(name or "").split())[:40] or f"What-if {n}"
        record = {"id": node_id, "name": name, "node_type": node_type.value, "connect_to": connect_to,
                  "to_gateway": int(connect_to == self._gateway_id), "capacity_bps": float(capacity_bps),
                  "uplink_bps": float(uplink_bps or 0)}
        self._virtual[node_id] = record
        if self._db is not None:
            self._db.save_virtual_node(record)
        self._place_virtual(record, connect_to)
        return node_id

    def _sync_virtual(self) -> None:
        """
        Повернути уявні вузли на місце: після запуску, коли шлюз замінив адресу-заглушку на MAC або змінився.
        Якщо вузла, до якого приєднували, немає, - тимчасово приєднати до шлюзу.
        """
        for record in self._virtual.values():
            target = self._gateway_id if record["to_gateway"] else record["connect_to"]
            if target not in self._nodes:
                target = self._gateway_id
            if target in self._nodes:
                self._place_virtual(record, target)

    def _place_virtual(self, record: dict, connect_to: str) -> None:
        node_id, uplink_bps = record["id"], record["uplink_bps"]
        link_id = f"whatif:{connect_to}->{node_id}"
        if node_id in self._nodes and link_id in self._links:
            return
        for link in list(self._links.values()):              # приєднання до попереднього вузла
            if link.dst_id == node_id and link.id.startswith("whatif:"):
                self._remove_link_id(link.id)
        self.update_node(Node(id=node_id, node_type=NodeType(record["node_type"]), hostname=record["name"],
                              state=NodeState.ONLINE, is_virtual=True, extra={"what_if": True}))
        self.update_link(Link(id=link_id, src_id=connect_to, dst_id=node_id,
                              link_type=LinkType.VIRTUAL, capacity_bps=record["capacity_bps"], state=LinkState.OK,
                              is_virtual=True, extra={"virtual": True}))
        if uplink_bps > 0:
            if _INTERNET_NODE_ID not in self._nodes:
                self.update_node(Node(id=_INTERNET_NODE_ID, node_type=NodeType.INTERNET, hostname=INTERNET_NAME,
                                      state=NodeState.ONLINE))
            self.update_link(Link(id=f"whatif:{node_id}->{_INTERNET_NODE_ID}", src_id=node_id,
                                  dst_id=_INTERNET_NODE_ID, link_type=LinkType.VIRTUAL,
                                  capacity_bps=float(uplink_bps), state=LinkState.OK, is_virtual=True,
                                  extra={"virtual": True}))

    def virtual_nodes(self) -> List[Node]:
        return [n for n in self._nodes.values() if n.is_virtual and n.id.startswith("whatif:")]

    def clear_virtual(self) -> int:
        """Прибрати всі уявні вузли й канали. Повертає кількість прибраних вузлів."""
        ids = [n.id for n in self.virtual_nodes()]
        self._virtual.clear()
        if self._db is not None:
            self._db.clear_virtual_nodes()
        for node_id in ids:
            self.remove_node(node_id)
        return len(ids)

    def network_summary(self) -> Dict[str, Any]:
        """Пропускна здатність до інтернету, маршрути від шлюзу, точки відмови - для порівняння «що, якби»."""
        flow, _cut = self.min_cut_to_internet()
        gw = self._gateway_id
        routes = len(self.alternative_paths(gw, _INTERNET_NODE_ID)) if gw else 0
        spof = [n for n in self.articulation_points()
                if n not in (gw, _INTERNET_NODE_ID) and not str(n).startswith(("hop:", "timeout:"))]
        return {"flow_bps": flow, "routes": routes, "spof": len(spof)}

    def alternative_paths(self, src: str, dst: str, cutoff: int = 20, limit: int = 10) -> List[List[str]]:
        """
        Альтернативні маршрути між вузлами (F-5.5), найкоротші першими. cutoff - найбільша довжина
        (traceroute дає до 12 хопів), limit - не більше стількох маршрутів (перебір не вибухає).
        """
        from itertools import islice

        if src not in self._g or dst not in self._g:
            return []
        try:
            paths = list(islice(nx.all_simple_paths(self._g.to_undirected(), src, dst, cutoff=cutoff), limit))
        except Exception:
            return []
        return sorted(paths, key=len)
