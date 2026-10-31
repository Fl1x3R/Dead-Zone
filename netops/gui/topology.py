"""
gui/topology.py
===============
Вкладка «Топологія» (F-2.1 — F-2.5). Реалізовано на тижні 3 (версія 0.3).

Відображає:
    • Інтерактивна схема мережі на QGraphicsScene
    • Вузли: іконка + тип + IP + MAC + виробник + стан (онлайн/офлайн)
    • Канали: лінія з підписом (ємність, % навантаження)
    • Колірна індикація: норма (зелений) / попередження (жовтий) / критично (червоний) / невідомо (сірий)
    • Масштабування коліщатком, переміщення вузлів, деталі за кліком
    • Автоматичне розташування вузлів (радіальне дерево від роутера)
"""
from __future__ import annotations

import logging
import math
import time
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QPointF, QRectF, Signal, Slot, QTimer
from PySide6.QtGui import (
    QBrush, QColor, QFont, QPainter, QPainterPath, QPen,
    QRadialGradient, QWheelEvent,
)
from PySide6.QtWidgets import (
    QFrame, QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem,
    QGraphicsScene, QGraphicsTextItem, QGraphicsView, QHBoxLayout,
    QLabel, QSplitter, QTextEdit, QVBoxLayout, QWidget, QPushButton,
    QGraphicsRectItem,
)

from netops.analysis.graph import NetworkGraph
from netops.core.models import Node, Link, NodeState, LinkState, NodeType, LinkType
from netops.gui.i18n import tr

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Кольори за станами
# ---------------------------------------------------------------------------
_COLOR_ONLINE   = QColor("#3fb950")   # зелений — норма
_COLOR_WARNING  = QColor("#e3b341")   # жовтий — попередження
_COLOR_CRITICAL = QColor("#f85149")   # червоний — критично
_COLOR_OFFLINE  = QColor("#484f58")   # сірий — офлайн/невідомо
_COLOR_HOP      = QColor("#58a6ff")   # синій — транзитний хоп
_COLOR_INTERNET = QColor("#bc8cff")   # фіолетовий — інтернет

_BG_COLOR      = QColor("#0d1117")
_GRID_COLOR    = QColor("#161b22")
_TEXT_COLOR    = QColor("#c9d1d9")
_EDGE_COLOR    = QColor("#30363d")
_EDGE_WARN     = QColor("#e3b341")
_EDGE_CRIT     = QColor("#f85149")
_EDGE_OK       = QColor("#3fb950")

# Іконки типів вузлів
_NODE_ICONS: Dict[NodeType, str] = {
    NodeType.PC:       "🖥",
    NodeType.ROUTER:   "📡",
    NodeType.SWITCH:   "🔀",
    NodeType.PHONE:    "📱",
    NodeType.TV:       "📺",
    NodeType.IOT:      "🔌",
    NodeType.HOP:      "●",
    NodeType.INTERNET: "🌐",
    NodeType.UNKNOWN:  "❓",
}

_NODE_RADIUS = 28   # радіус кола вузла


# ---------------------------------------------------------------------------
# NodeItem — графічний елемент вузла
# ---------------------------------------------------------------------------

class NodeItem(QGraphicsEllipseItem):
    """Інтерактивний вузол на QGraphicsScene."""

    def __init__(self, node: Node, scene: "TopologyScene", parent=None) -> None:
        r = _NODE_RADIUS
        super().__init__(-r, -r, 2 * r, 2 * r, parent)
        self._node   = node
        self._scene  = scene

        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self._update_appearance()

        # Підпис під вузлом
        self._label = QGraphicsTextItem(self)
        self._label.setDefaultTextColor(_TEXT_COLOR)
        self._label.setFont(QFont("Montserrat", 8, QFont.Weight.Bold))
        self._update_label()

        # Іконка всередині вузла
        self._icon_item = QGraphicsTextItem(self)
        icon_font = QFont("Segoe UI Emoji", 14)
        self._icon_item.setFont(icon_font)
        self._icon_item.setDefaultTextColor(QColor("#ffffff"))
        icon_text = _NODE_ICONS.get(node.node_type, "❓")
        self._icon_item.setPlainText(icon_text)
        self._icon_item.setPos(-10, -14)

    # ------------------------------------------------------------------

    def node(self) -> Node:
        return self._node

    def update_node(self, node: Node) -> None:
        self._node = node
        self._update_appearance()
        self._update_label()

    def _update_appearance(self) -> None:
        node = self._node
        color = _node_color(node)
        grad = QRadialGradient(0, 0, _NODE_RADIUS)
        grad.setColorAt(0.0, color.lighter(140))
        grad.setColorAt(0.7, color)
        grad.setColorAt(1.0, color.darker(150))
        self.setBrush(QBrush(grad))
        self.setPen(QPen(color.lighter(120), 2))

    def _update_label(self) -> None:
        node = self._node
        name = node.hostname or node.ip or node.id
        # Обрізати довгі імена
        if len(name) > 18:
            name = name[:15] + "…"
        self._label.setPlainText(name)
        # Центрувати підпис
        bw = self._label.boundingRect().width()
        self._label.setPos(-bw / 2, _NODE_RADIUS + 2)

    # ------------------------------------------------------------------
    # Hover / Selection

    def hoverEnterEvent(self, event) -> None:
        self.setScale(1.15)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        self.setScale(1.0)
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:
        self._scene.node_selected(self._node)
        super().mousePressEvent(event)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self._scene.update_edges_for_node(self._node.id)
        return super().itemChange(change, value)


# ---------------------------------------------------------------------------
# EdgeItem — графічний елемент каналу між вузлами
# ---------------------------------------------------------------------------

class EdgeItem(QGraphicsLineItem):
    """Лінія між двома вузлами."""

    def __init__(
        self,
        src_item: NodeItem,
        dst_item: NodeItem,
        link: Optional[Link] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._src = src_item
        self._dst = dst_item
        self._link = link

        self.setZValue(-1)

        # Підпис каналу
        self._label = QGraphicsTextItem()
        self._label.setDefaultTextColor(QColor("#8b949e"))
        self._label.setFont(QFont("Montserrat", 7, QFont.Weight.Bold))

        self._update_appearance()
        self._update_label()
        self._update_pos()

    def set_link(self, link: Optional[Link]) -> None:
        self._link = link
        self._update_appearance()
        self._update_label()

    def _update_appearance(self) -> None:
        if self._link is None:
            color = QColor("#58a6ff")
            width = 2.0
        else:
            state = self._link.state
            if state == LinkState.CRITICAL:
                color = _EDGE_CRIT
            elif state == LinkState.WARNING:
                color = _EDGE_WARN
            elif state == LinkState.OK:
                src_n = self.src_id()
                dst_n = self.dst_id()
                if "internet" in (src_n, dst_n) or (self._link.link_type == LinkType.WAN):
                    color = QColor("#58a6ff")
                else:
                    color = _EDGE_OK
            else:
                color = QColor("#58a6ff")
            width = 2.5

        pen = QPen(color, width, Qt.PenStyle.SolidLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.setPen(pen)

    def _update_label(self) -> None:
        if self._link and self._link.capacity_bps:
            cap = self._link.capacity_bps
            util = self._link.utilization
            cap_str = _bps_short(cap)
            util_str = f"  {util:.0f}%" if util is not None else ""
            self._label.setPlainText(f"{cap_str}{util_str}")
        else:
            self._label.setPlainText("")

    def update_pos(self) -> None:
        self._update_pos()

    def _update_pos(self) -> None:
        src_pos = self._src.scenePos()
        dst_pos = self._dst.scenePos()
        self.setLine(src_pos.x(), src_pos.y(), dst_pos.x(), dst_pos.y())
        # Розмістити підпис посередині
        mx = (src_pos.x() + dst_pos.x()) / 2
        my = (src_pos.y() + dst_pos.y()) / 2
        bw = self._label.boundingRect().width()
        self._label.setPos(mx - bw / 2, my - 10)

    def label_item(self) -> QGraphicsTextItem:
        return self._label

    def src_id(self) -> str:
        return self._src.node().id

    def dst_id(self) -> str:
        return self._dst.node().id


# ---------------------------------------------------------------------------
# TopologyScene
# ---------------------------------------------------------------------------

class TopologyScene(QGraphicsScene):
    """Сцена топології мережі."""

    node_clicked = Signal(object)  # Node

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setBackgroundBrush(QBrush(_BG_COLOR))
        self._node_items: Dict[str, NodeItem] = {}   # node_id → NodeItem
        self._edge_items: List[EdgeItem] = []

    # ------------------------------------------------------------------
    # Public API

    def update_nodes(self, nodes: List[Node]) -> None:
        """Оновити або додати вузли на сцену."""
        for node in nodes:
            if node.id in self._node_items:
                self._node_items[node.id].update_node(node)
            else:
                item = NodeItem(node, self)
                self.addItem(item)
                self._node_items[node.id] = item
                # Підпис також додаємо на сцену (він дочірній до item)

    def set_edges(self, edges: List[Tuple[str, str, Optional[Link]]]) -> None:
        """Оновити ребра (src_id, dst_id, link_or_None)."""
        # Видалити старі ребра
        for edge in self._edge_items:
            self.removeItem(edge)
            self.removeItem(edge.label_item())
        self._edge_items.clear()

        for src_id, dst_id, link in edges:
            src_item = self._node_items.get(src_id)
            dst_item = self._node_items.get(dst_id)
            if src_item is None or dst_item is None:
                continue
            edge = EdgeItem(src_item, dst_item, link)
            self.addItem(edge)
            self.addItem(edge.label_item())
            self._edge_items.append(edge)

    def layout_radial(self, center_id: str) -> None:
        """Радіальне розташування вузлів навколо центрального."""
        if center_id not in self._node_items:
            return
        items = list(self._node_items.values())
        n = len(items)
        if n == 0:
            return

        # Центральний вузол — в центрі
        center_item = self._node_items[center_id]
        center_item.setPos(0, 0)
        others = [it for it in items if it.node().id != center_id]

        if not others:
            return

        # Перший рівень (прямі сусіди центру) — внутрішнє кільце
        r1 = max(120, n * 15)
        for i, item in enumerate(others):
            angle = 2 * math.pi * i / len(others)
            x = r1 * math.cos(angle)
            y = r1 * math.sin(angle)
            item.setPos(x, y)

        self.update_all_edges()

    def layout_tree(self, ordered_nodes: List[str]) -> None:
        """Лінійне розташування хопів (для traceroute)."""
        n = len(ordered_nodes)
        if n == 0:
            return
        spacing = 140
        total_w = (n - 1) * spacing
        for i, node_id in enumerate(ordered_nodes):
            item = self._node_items.get(node_id)
            if item:
                item.setPos(-total_w / 2 + i * spacing, 0)
        self.update_all_edges()

    def node_selected(self, node: Node) -> None:
        self.node_clicked.emit(node)

    def update_edges_for_node(self, node_id: str) -> None:
        for edge in self._edge_items:
            if edge.src_id() == node_id or edge.dst_id() == node_id:
                edge.update_pos()

    def update_all_edges(self) -> None:
        for edge in self._edge_items:
            edge.update_pos()

    def get_node_item(self, node_id: str) -> Optional[NodeItem]:
        return self._node_items.get(node_id)


# ---------------------------------------------------------------------------
# TopologyView
# ---------------------------------------------------------------------------

class TopologyView(QGraphicsView):
    """Відображення сцени з масштабуванням коліщатком."""

    def __init__(self, scene: TopologyScene, parent=None) -> None:
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QBrush(_BG_COLOR))
        self.setStyleSheet("border: none;")
        self._zoom = 1.0

    def wheelEvent(self, event: QWheelEvent) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        new_zoom = self._zoom * factor
        if 0.1 <= new_zoom <= 10.0:
            self.scale(factor, factor)
            self._zoom = new_zoom

    def fit_view(self) -> None:
        self.fitInView(self.scene().itemsBoundingRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom = 1.0


# ---------------------------------------------------------------------------
# NodeDetailPanel — панель деталей вузла
# ---------------------------------------------------------------------------

class NodeDetailPanel(QFrame):
    """Бічна панель з деталями вибраного вузла."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._lang = "uk"
        self._current_node: Optional[Node] = None
        self.setFixedWidth(270)
        self.setStyleSheet("""
            QFrame {
                background: #161b22;
                border-left: 1px solid #30363d;
                font-family: 'Montserrat', sans-serif;
            }
            QLabel { color: #c9d1d9; font-family: 'Montserrat', sans-serif; }
        """)

        lyt = QVBoxLayout(self)
        lyt.setContentsMargins(14, 14, 14, 14)
        lyt.setSpacing(8)

        self._title = QLabel("ℹ Деталі вузла")
        self._title.setStyleSheet("color: #58a6ff; font-weight: 800; font-size: 13px; font-family: 'Montserrat', sans-serif;")
        lyt.addWidget(self._title)

        self._detail_text = QTextEdit()
        self._detail_text.setReadOnly(True)
        self._detail_text.setStyleSheet("""
            QTextEdit {
                background: #0d1117;
                color: #c9d1d9;
                border: 1px solid #30363d;
                border-radius: 6px;
                font-family: 'Montserrat', 'Consolas', monospace;
                font-size: 11px;
                font-weight: 500;
                padding: 8px;
            }
        """)
        lyt.addWidget(self._detail_text, stretch=1)

        self.show_empty()

    def retranslate_ui(self, lang: str = "uk") -> None:
        self._lang = lang
        self._title.setText(tr("node_details_title", lang))
        if self._current_node:
            self.show_node(self._current_node)
        else:
            self.show_empty()

    def show_empty(self) -> None:
        self._current_node = None
        self._detail_text.setPlainText(tr("node_details_empty", self._lang))

    def show_node(self, node: Node) -> None:
        self._current_node = node
        lang = self._lang
        icon = _NODE_ICONS.get(node.node_type, "❓")
        state_str = {
            NodeState.ONLINE:  tr("state_online", lang),
            NodeState.OFFLINE: tr("state_offline", lang),
            NodeState.UNKNOWN: tr("state_unknown", lang),
        }.get(node.state, str(node.state))

        lines = [
            f"{icon} {node.display_name()}",
            "─" * 28,
            f"{tr('detail_type', lang)}:        {node.node_type.value}",
            f"{tr('detail_state', lang)}:       {state_str}",
            f"IP:          {node.ip or '—'}",
            f"MAC:         {node.mac or '—'}",
            f"{tr('detail_vendor', lang)}:   {node.vendor or '—'}",
            f"{tr('detail_hostname', lang)}:   {node.hostname or '—'}",
        ]

        if node.extra:
            lines.append("─" * 28)
            for k, v in node.extra.items():
                if v is not None:
                    label = {
                        "hop": "Hop #" if lang == "en" else "Хоп №",
                        "rtt_ms": "RTT",
                        "target": "Target" if lang == "en" else "Ціль",
                    }.get(k, k)
                    val_str = f"{v:.1f} ms" if k == "rtt_ms" and isinstance(v, float) else str(v)
                    lines.append(f"{label:12s}{val_str}")

        ts = time.strftime("%H:%M:%S", time.localtime(node.last_seen))
        lines += ["─" * 28, f"{tr('detail_last_seen', lang)}: {ts}"]

        self._detail_text.setPlainText("\n".join(lines))


# ---------------------------------------------------------------------------
# TopologyTab
# ---------------------------------------------------------------------------

class TopologyTab(QWidget):
    """Вкладка інтерактивної топології мережі (F-2.1 – F-2.5)."""

    def __init__(self, graph: NetworkGraph, parent=None) -> None:
        super().__init__(parent)
        self._graph = graph
        self._setup_ui()
        # Таймер оновлення сцени (кожні 5 с)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._refresh_from_graph)
        self._refresh_timer.start(5000)

    def _setup_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Ліва частина: панель інструментів + графічна сцена
        left = QWidget()
        left_lyt = QVBoxLayout(left)
        left_lyt.setContentsMargins(0, 0, 0, 0)
        left_lyt.setSpacing(0)

        # Сцена
        self._scene = TopologyScene()
        self._scene.node_clicked.connect(self._on_node_clicked)
        self._view = TopologyView(self._scene)

        # Тулбар
        toolbar = self._build_toolbar()
        left_lyt.addWidget(toolbar)
        left_lyt.addWidget(self._view, stretch=1)

        # Статус кількості вузлів
        self._lbl_count = QLabel("Пристроїв: 0  |  Хопів: 0")
        self._lbl_count.setStyleSheet(
            "color: #8b949e; font-size: 11px; padding: 4px 12px;"
            "background: #161b22; border-top: 1px solid #30363d;"
        )
        left_lyt.addWidget(self._lbl_count)

        # Права частина: деталі вузла
        self._detail_panel = NodeDetailPanel()

        root.addWidget(left, stretch=1)
        root.addWidget(self._detail_panel)

    def _build_toolbar(self) -> QWidget:
        bar = QFrame()
        bar.setFixedHeight(44)
        bar.setStyleSheet(
            "background: #161b22; border-bottom: 1px solid #30363d;"
        )
        lyt = QHBoxLayout(bar)
        lyt.setContentsMargins(10, 0, 10, 0)
        lyt.setSpacing(8)

        self._toolbar_title = QLabel("🗺 Топологія мережі")
        self._toolbar_title.setStyleSheet("color: #58a6ff; font-weight: 800; font-size: 13px; font-family: 'Montserrat', sans-serif;")
        lyt.addWidget(self._toolbar_title)
        lyt.addStretch()

        self._btn_fit = QPushButton("⊡ Вписати")
        self._btn_fit.setFixedWidth(95)
        self._btn_fit.setStyleSheet("font-family: 'Montserrat', sans-serif; font-weight: 700;")
        self._btn_fit.clicked.connect(self._view.fit_view)
        lyt.addWidget(self._btn_fit)

        self._btn_layout = QPushButton("≡ Розмістити")
        self._btn_layout.setFixedWidth(115)
        self._btn_layout.setStyleSheet("font-family: 'Montserrat', sans-serif; font-weight: 700;")
        self._btn_layout.clicked.connect(self._do_layout)
        lyt.addWidget(self._btn_layout)

        self._btn_refresh = QPushButton("↺ Оновити")
        self._btn_refresh.setFixedWidth(95)
        self._btn_refresh.setStyleSheet("font-family: 'Montserrat', sans-serif; font-weight: 700;")
        self._btn_refresh.clicked.connect(self._refresh_from_graph)
        lyt.addWidget(self._btn_refresh)

        return bar

    def retranslate_ui(self, lang: str = "uk") -> None:
        """Перекласти всі текстові елементи вкладки топології."""
        self._lang = lang
        self._toolbar_title.setText(tr("topo_title", lang))
        self._btn_fit.setText(tr("btn_fit", lang))
        self._btn_layout.setText(tr("btn_layout", lang))
        self._btn_refresh.setText(tr("btn_refresh", lang))
        self._detail_panel.retranslate_ui(lang)
        self._update_count()

    # ------------------------------------------------------------------
    # Public slots — підключаються з MainWindow

    @Slot(object)
    def on_devices_found(self, nodes: list) -> None:
        """Отримати нові вузли від LanScanCollector / NetworkGraph."""
        all_nodes = list(nodes)
        existing_ids = {n.id for n in all_nodes}
        for gn in self._graph.get_all_nodes():
            if gn.id not in existing_ids:
                all_nodes.append(gn)
                existing_ids.add(gn.id)
        self._scene.update_nodes(all_nodes)
        self._rebuild_edges()
        self._do_layout()
        self._update_count()

    @Slot(object)
    def on_hops_found(self, hops: list) -> None:
        """Отримати хопи від TracerouteCollector."""
        all_nodes = list(hops)
        existing_ids = {n.id for n in all_nodes}
        for gn in self._graph.get_all_nodes():
            if gn.id not in existing_ids:
                all_nodes.append(gn)
                existing_ids.add(gn.id)
        self._scene.update_nodes(all_nodes)
        self._rebuild_edges()
        self._do_layout()
        self._update_count()

    # ------------------------------------------------------------------
    # Internal

    @Slot()
    def _refresh_from_graph(self) -> None:
        """Синхронізувати сцену з NetworkGraph."""
        g = self._graph.graph
        if g.number_of_nodes() == 0:
            return

        nodes_data = []
        from netops.core.models import NodeType as NT, NodeState as NS
        for node_id, attrs in g.nodes(data=True):
            node = Node(
                id=node_id,
                node_type=NT(attrs.get("node_type", "unknown")),
                ip=attrs.get("ip"),
                mac=attrs.get("mac"),
                hostname=attrs.get("hostname"),
                state=NS(attrs.get("state", "unknown")),
            )
            nodes_data.append(node)

        self._scene.update_nodes(nodes_data)
        self._rebuild_edges()
        self._do_layout()
        self._update_count()

    def _do_layout(self) -> None:
        """Ієрархічне розміщення: Інтернет → Хопи → Роутер → LAN-пристрої."""
        items = self._scene._node_items
        if not items:
            return

        from netops.core.models import NodeType as NT

        # Розподілити вузли по ярусах
        internet_ids = [nid for nid, it in items.items() if it.node().node_type == NT.INTERNET]
        hop_ids      = [nid for nid, it in items.items() if it.node().node_type == NT.HOP]
        router_ids   = [nid for nid, it in items.items() if it.node().node_type == NT.ROUTER]
        lan_ids      = [nid for nid, it in items.items()
                        if it.node().node_type not in (NT.INTERNET, NT.HOP, NT.ROUTER)]

        # Параметри ярусів (зверху вниз)
        tier_spacing_y = 160
        node_spacing_x = 120

        tiers = [internet_ids, hop_ids, router_ids, lan_ids]
        for tier_idx, tier in enumerate(tiers):
            if not tier:
                continue
            y = (tier_idx - len(tiers) / 2) * tier_spacing_y
            total_w = (len(tier) - 1) * node_spacing_x
            for i, node_id in enumerate(tier):
                item = items.get(node_id)
                if item:
                    x = -total_w / 2 + i * node_spacing_x
                    item.setPos(x, y)

        self._scene.update_all_edges()

    def _rebuild_edges(self) -> None:
        """Перебудувати ребра на основі NetworkGraph та з'єднати всі наявні вузли."""
        g = self._graph.graph
        edges = []
        existing: set[Tuple[str, str]] = set()

        # 1. Ребра з NetworkGraph
        for src_id, dst_id in g.edges():
            link = self._graph.get_link(f"{src_id}->{dst_id}") or self._graph.get_link(f"{dst_id}->{src_id}")
            if link is None:
                link = Link(
                    id=f"{src_id}->{dst_id}",
                    src_id=src_id,
                    dst_id=dst_id,
                    link_type=LinkType.ETHERNET if "internet" not in (src_id, dst_id) else LinkType.WAN,
                    state=LinkState.OK,
                )
            edges.append((src_id, dst_id, link))
            existing.add((src_id, dst_id))
            existing.add((dst_id, src_id))

        items = self._scene._node_items
        from netops.core.models import NodeType as NT
        gw_id = self._graph._gateway_id
        if not gw_id or gw_id not in items:
            for nid, it in items.items():
                if it.node().node_type == NT.ROUTER:
                    gw_id = nid
                    break

        # 2. Якщо в сцені є роутер/шлюз, з'єднуємо всі пристрої LAN зі шлюзом
        if gw_id and gw_id in items:
            for nid, it in items.items():
                if nid != gw_id and it.node().node_type not in (NT.INTERNET, NT.HOP):
                    if (gw_id, nid) not in existing:
                        link = Link(
                            id=f"{gw_id}->{nid}",
                            src_id=gw_id,
                            dst_id=nid,
                            link_type=LinkType.ETHERNET,
                            state=LinkState.OK,
                        )
                        edges.append((gw_id, nid, link))
                        existing.add((gw_id, nid))
                        existing.add((nid, gw_id))

        # 3. З'єднуємо ланцюжок хопів traceroute, якщо вони є в сцені
        hop_nodes = [it.node() for it in items.values() if it.node().node_type == NT.HOP]
        if hop_nodes:
            def _hop_sort_key(n):
                if n.extra and "hop" in n.extra:
                    try:
                        return int(n.extra["hop"])
                    except Exception:
                        pass
                return str(n.id)
            sorted_hops = sorted(hop_nodes, key=_hop_sort_key)
            prev_id = gw_id
            for h in sorted_hops:
                if prev_id and (prev_id, h.id) not in existing:
                    link = Link(
                        id=f"{prev_id}->{h.id}",
                        src_id=prev_id,
                        dst_id=h.id,
                        link_type=LinkType.WAN,
                        state=LinkState.OK,
                    )
                    edges.append((prev_id, h.id, link))
                    existing.add((prev_id, h.id))
                    existing.add((h.id, prev_id))
                prev_id = h.id

            inet_id = "internet"
            if inet_id in items and prev_id and (prev_id, inet_id) not in existing:
                link = Link(
                    id=f"{prev_id}->{inet_id}",
                    src_id=prev_id,
                    dst_id=inet_id,
                    link_type=LinkType.WAN,
                    state=LinkState.OK,
                )
                edges.append((prev_id, inet_id, link))
                existing.add((prev_id, inet_id))
                existing.add((inet_id, prev_id))
        elif gw_id and gw_id in items:
            # Якщо хопів немає, але є роутер та інтернет-вузол
            inet_id = "internet"
            if inet_id in items and (gw_id, inet_id) not in existing:
                link = Link(
                    id=f"{gw_id}->{inet_id}",
                    src_id=gw_id,
                    dst_id=inet_id,
                    link_type=LinkType.WAN,
                    state=LinkState.OK,
                )
                edges.append((gw_id, inet_id, link))
                existing.add((gw_id, inet_id))
                existing.add((inet_id, gw_id))

        self._scene.set_edges(edges)
        self._scene.update_all_edges()

    def _update_count(self) -> None:
        from netops.core.models import NodeType as NT
        items = self._scene._node_items
        total = len(items)
        hops = sum(1 for it in items.values() if it.node().node_type == NT.HOP)
        devices = total - hops
        lang = getattr(self, "_lang", "uk")
        self._lbl_count.setText(tr("devices_count_fmt", lang, dev=devices, hops=hops, total=total))

    @Slot(object)
    def _on_node_clicked(self, node: Node) -> None:
        self._detail_panel.show_node(node)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _node_color(node: Node) -> QColor:
    """Визначити колір вузла за типом та станом."""
    if node.node_type == NodeType.HOP:
        return _COLOR_HOP
    if node.node_type == NodeType.INTERNET:
        return _COLOR_INTERNET
    if node.state == NodeState.ONLINE:
        return _COLOR_ONLINE
    if node.state == NodeState.OFFLINE:
        return _COLOR_OFFLINE
    return _COLOR_OFFLINE


def _bps_short(bps: float) -> str:
    """Коротке відображення пропускної здатності."""
    if bps >= 1e9:
        return f"{bps/1e9:.0f}Гбіт"
    if bps >= 1e6:
        return f"{bps/1e6:.0f}Мбіт"
    if bps >= 1e3:
        return f"{bps/1e3:.0f}Кбіт"
    return f"{bps:.0f}б"
