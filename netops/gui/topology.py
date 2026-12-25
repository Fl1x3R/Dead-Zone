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

import html
import ipaddress
import json
import logging
import math
import time
from collections import deque
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QEasingCurve, QPointF, Qt, Signal, Slot, QTimer, QSize
from PySide6.QtGui import (
    QKeySequence, QShortcut,
    QBrush, QColor, QFont, QPainter, QPen, QWheelEvent, QTransform,
)
from PySide6.QtWidgets import (
    QMessageBox,
    QCheckBox, QComboBox, QDialog, QFrame, QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem,
    QGraphicsScene, QGraphicsTextItem, QGraphicsPixmapItem, QGraphicsView, QHBoxLayout,
    QInputDialog, QLabel, QSlider, QTextEdit, QVBoxLayout, QWidget, QPushButton,
)

from netops.analysis.graph import NetworkGraph
from netops.config.settings import Settings
from netops.core.packet_bus import bus
from netops.core.models import Node, Link, NodeState, LinkState, NodeType, LinkType
from netops.core.labels import (
    device_caption, is_private_vendor, node_name_label, node_state_label, node_type_label, vendor_label,
)
from netops.gui import hints
from netops.gui.animations import spring, tween
from netops.gui.loading_screen import LoadingScreen
from netops.gui.theme import Colors, Fonts, Icons, NODE_ICONS, themed_pixmap, themed_icon
from netops.gui.wheel_guard import WheelGuard
from netops.i18n import N_, _, pgettext

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Кольори за станами
# ---------------------------------------------------------------------------
_COLOR_ONLINE   = QColor(Colors.TOPOLOGY_ONLINE) # зелений — норма
_COLOR_WARNING  = QColor(Colors.WARNING)   # жовтий — попередження
_COLOR_CRITICAL = QColor(Colors.CRITICAL)  # червоний — критично
_COLOR_OFFLINE  = QColor(Colors.OFFLINE)    # сірий — офлайн/невідомо
_COLOR_HOP      = QColor(Colors.TOPOLOGY_HOP) # транзитний хоп
_COLOR_INTERNET = QColor(Colors.INTERNET)   # фіолетовий — інтернет

_BG_COLOR      = QColor(Colors.PANEL_DARK)
_GRID_COLOR    = QColor(Colors.GRID)
_TEXT_COLOR    = QColor(Colors.TEXT_PRIMARY)
_EDGE_COLOR    = QColor(Colors.BORDER)
_EDGE_WARN     = QColor(Colors.WARNING)
_EDGE_CRIT     = QColor(Colors.CRITICAL)
_EDGE_OK       = QColor(Colors.SUCCESS)
_EDGE_DOWN     = QColor(Colors.CRITICAL).darker(160)   # відмова: темно-червоний, лінія крапками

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
        self._label.setFont(QFont(Fonts.BODY, 8, QFont.Weight.Bold))
        # Другий рядок: виробник і модель
        self._sublabel = QGraphicsTextItem(self)
        self._sublabel.setDefaultTextColor(QColor(Colors.TEXT_DIM))
        self._sublabel.setFont(QFont(Fonts.BODY, 7))
        self._update_label()

        # Іконка всередині вузла
        self._icon_item = QGraphicsPixmapItem(self)
        self._update_icon()

    # ------------------------------------------------------------------

    def node(self) -> Node:
        return self._node

    def update_node(self, node: Node) -> None:
        self._node = node
        self._update_appearance()
        self._update_label()
        self._update_icon()

    def _update_icon(self) -> None:
        icon_path = NODE_ICONS.get(self._node.node_type, Icons.UNKNOWN)
        pixmap = themed_pixmap(icon_path, Colors.ICON)
        if not pixmap.isNull():
            pixmap = pixmap.scaled(
                22, 22,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        self._icon_item.setPixmap(pixmap)
        self._icon_item.setOffset(-pixmap.width() / 2, -pixmap.height() / 2)

    def _update_appearance(self) -> None:
        node = self._node
        color = _node_color(node)
        self.setBrush(QBrush(color))
        self.setPen(QPen(color, 2))

    def _update_label(self) -> None:
        node = self._node
        name = node_name_label(node.known_name()) or node.ip or node.id
        # Обрізати довгі імена
        if len(name) > 18:
            name = name[:15] + "…"
        self._label.setPlainText(name)
        # Центрувати підпис
        bw = self._label.boundingRect().width()
        self._label.setPos(-bw / 2, _NODE_RADIUS + 2)

        model = (node.extra or {}).get("model", "")
        caption = device_caption(node.vendor, model)
        if caption == node.hostname:          # ім'я вже містить те саме - не дублюємо
            caption = ""
        if len(caption) > 24:
            caption = caption[:23] + "…"
        self._sublabel.setPlainText(caption)
        sw = self._sublabel.boundingRect().width()
        self._sublabel.setPos(-sw / 2, _NODE_RADIUS + 15)
        self._update_tooltip(model)

    def _update_tooltip(self, model: str) -> None:
        node = self._node
        rows = [node_name_label(node.known_name()) or node.ip or node.id,
                "{}: {}".format(_("Type"), node_type_label(node.node_type))]
        if node.vendor:
            rows.append("{}: {}".format(_("Vendor"), vendor_label(node.vendor)))
        if model:
            rows.append("{}: {}".format(_("Model"), model))
        rows += [f"{key}: {value}" for key, value in (("IP", node.ip), ("MAC", node.mac)) if value]
        if is_private_vendor(node.vendor):
            rows.append(_("The device uses a random MAC address, so its vendor cannot be determined"))
        # Назви приходять від пристроїв мережі: екрануємо, щоб Qt не показав їх як HTML
        self.setToolTip("<qt>" + "<br>".join(html.escape(row) for row in rows) + "</qt>")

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
        self._label.setDefaultTextColor(QColor(Colors.TOPOLOGY_EDGE_LABEL))
        self._label.setFont(QFont(Fonts.BODY, 7, QFont.Weight.Bold))

        self._update_appearance()
        self._update_label()
        # Дві точки, що біжать по каналу (анімація): позиції оновлює TopologyScene._tick
        self._phase = 0.0
        self._dots = []
        for _i in range(_BULLETS_PER_LINK):
            dot = QGraphicsEllipseItem(-2.5, -2.5, 5.0, 5.0)
            dot.setBrush(QBrush(QColor(Colors.TEXT_PRIMARY)))
            dot.setPen(QPen(Qt.PenStyle.NoPen))
            dot.setZValue(1)
            self._dots.append(dot)
        self._update_pos()


    def set_link(self, link: Optional[Link]) -> None:
        """Оновити дані каналу без перестворення елемента (стан, навантаження, підпис)."""
        self._link = link
        self._update_appearance()
        self._update_label()

    def _update_appearance(self) -> None:
        if self._link is None:
            color = QColor(Colors.TOPOLOGY_LINK)
            width = 2.0
        else:
            state = self._link.state
            if state == LinkState.DOWN:
                color = _EDGE_DOWN
            elif state == LinkState.CRITICAL:
                color = _EDGE_CRIT
            elif state == LinkState.WARNING:
                color = _EDGE_WARN
            elif state == LinkState.OK:
                src_n = self.src_id()
                dst_n = self.dst_id()
                if "internet" in (src_n, dst_n) or (self._link.link_type == LinkType.WAN):
                    color = QColor(Colors.TOPOLOGY_LINK)
                else:
                    color = _EDGE_OK
            else:
                color = QColor(Colors.TOPOLOGY_LINK)
            width = 2.5

        # Припущений зв'язок (зірка без підтвердження роутером) малюється пунктиром
        # Відмова - крапками (відрізняється від припущеного пунктиру і без кольору)
        inferred = bool(self._link and (self._link.extra or {}).get("inferred"))
        down = bool(self._link and self._link.state == LinkState.DOWN)
        virtual = bool(self._link and self._link.is_virtual)          # «що, якби» - штрих-пунктир
        if down:
            style = Qt.PenStyle.DotLine
        elif virtual:
            style = Qt.PenStyle.DashDotLine
        else:
            style = Qt.PenStyle.DashLine if inferred else Qt.PenStyle.SolidLine
        pen = QPen(color, width, style)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.setPen(pen)

    def _update_label(self) -> None:
        extra = (self._link.extra or {}) if self._link else {}
        if self._link and self._link.state == LinkState.DOWN:
            self._label.setPlainText(_("failure"))
        elif self._link and self._link.capacity_bps:
            cap = self._link.capacity_bps
            util = self._link.utilization
            cap_str = _bps_short(cap)
            util_str = f"  {util:.0f}%" if util is not None else ""
            self._label.setPlainText(f"{cap_str}{util_str}")
        elif extra.get("inferred"):
            self._label.setPlainText(_("inferred"))
        elif str(extra.get("reason", "")).endswith("_fdb"):
            port = extra.get("port") or ""
            self._label.setPlainText(_("router: {port}").format(port=port) if port else _("router"))
        else:
            self._label.setPlainText("")

    def update_pos(self) -> None:
        self._update_pos()

    def _update_pos(self) -> None:
        src_pos = self._src.scenePos()
        dst_pos = self._dst.scenePos()
        self.setLine(src_pos.x(), src_pos.y(), dst_pos.x(), dst_pos.y())
        self._place_dots()
        # Розмістити підпис посередині
        mx = (src_pos.x() + dst_pos.x()) / 2
        my = (src_pos.y() + dst_pos.y()) / 2
        bw = self._label.boundingRect().width()
        self._label.setPos(mx - bw / 2, my - 10)

    def retranslate(self) -> None:
        """Перебудувати підпис каналу після зміни мови."""
        self._update_label()
        self._update_pos()

    def dot_items(self) -> List[QGraphicsEllipseItem]:
        return list(self._dots)

    def advance(self) -> None:
        """Крок анімації: точки рухаються швидше на завантаженішому каналі."""
        util = (self._link.utilization if self._link else None) or 0.0
        # швидкість не залежить від частоти кадрів: крок масштабується на _ANIM_MS / 40 мс (еталон)
        step = (0.004 + 0.012 * min(util, 100.0) / 100.0) * _ANIM_MS / 40.0
        self._phase = (self._phase + step) % 1.0
        self._place_dots()

    def _place_dots(self) -> None:
        src = self._src.scenePos()
        dst = self._dst.scenePos()
        for i, dot in enumerate(self._dots):
            t = (self._phase + i / _BULLETS_PER_LINK) % 1.0
            dot.setPos(src.x() + (dst.x() - src.x()) * t, src.y() + (dst.y() - src.y()) * t)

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
        # Анімація: точки, що рухаються по каналах (швидкість залежить від завантаження)
        self._particles: list = []      # [крапка, шлях (id вузлів), пройдена відстань, px]
        self._idle_dots = True          # «кулі» на каналах увімкнено за замовчуванням (стиль amCharts)
        self._anim = QTimer(self)
        self._anim.timeout.connect(self._tick)   # запускає TopologyTab, коли вкладка відкрита

    def set_animating(self, on: bool) -> None:
        """Увімкнути анімацію (кроки таймера). Вимкнено - сцена не витрачає ресурсів."""
        if on and not self._anim.isActive():
            self._anim.start(_ANIM_MS)
        elif not on and self._anim.isActive():
            self._anim.stop()

    def clear_particles(self) -> None:
        """Прибрати всі крапки-пакети (після закриття вкладки вони вже застарілі)."""
        for dot, _path, _dist in self._particles:
            self.removeItem(dot)
        self._particles.clear()

    def set_idle_dots(self, on: bool) -> None:
        """Фонові декоративні точки на каналах (не відображають реальні пакети)."""
        self._idle_dots = on
        for edge in self._edge_items:
            for dot in edge.dot_items():
                dot.setVisible(on)

    def spawn_packet(self, path: List[str], color: str, real: bool = True, size: int = 64) -> bool:
        """
        Запустити крапку-пакет по шляху (список id вузлів). Справжній пакет - заповнена крапка,
        оцінка потоку - порожнє коло. Розмір крапки залежить від розміру пакета.
        """
        if len(path) < 2 or len(self._particles) >= _MAX_PARTICLES:
            return False
        if any(self._node_items.get(nid) is None for nid in path):
            return False
        r = 2.5 + min(max(size, 0), 1500) / 1500.0 * 2.5
        dot = QGraphicsEllipseItem(-r, -r, 2 * r, 2 * r)
        c = QColor(color)
        if real:
            dot.setBrush(QBrush(c))
            dot.setPen(QPen(Qt.PenStyle.NoPen))
        else:
            dot.setBrush(QBrush(Qt.GlobalColor.transparent))
            dot.setPen(QPen(c, 1.5))
        dot.setZValue(5)
        self.addItem(dot)
        self._particles.append([dot, list(path), 0.0])
        return True

    @staticmethod
    def _point_along(points, dist: float):
        """Точка на ламаній на відстані dist від початку; None, якщо шлях закінчився."""
        for a, b in zip(points, points[1:]):
            seg = ((b.x() - a.x()) ** 2 + (b.y() - a.y()) ** 2) ** 0.5
            if dist <= seg:
                t = dist / seg if seg else 1.0
                return a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t
            dist -= seg
        return None

    def _tick(self) -> None:
        if self._idle_dots:
            for edge in self._edge_items:
                edge.advance()
        step = _PACKET_SPEED * _ANIM_MS / 1000.0
        for particle in list(self._particles):
            dot, path, dist = particle
            points = []
            for nid in path:
                item = self._node_items.get(nid)
                if item is None:
                    break
                points.append(item.scenePos())
            pos = None
            if len(points) == len(path):
                dist += step
                pos = self._point_along(points, dist)
            if pos is None:   # шлях закінчився або вузол зник
                self.removeItem(dot)
                self._particles.remove(particle)
            else:
                particle[2] = dist
                dot.setPos(pos[0], pos[1])

    def prune(self, keep: set) -> None:
        """Прибрати вузли, яких більше немає в графі (зайві дублікати, застарілі хопи)."""
        for nid in list(self._node_items):
            if nid not in keep:
                self.removeItem(self._node_items.pop(nid))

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
        """
        Синхронізувати ребра (src_id, dst_id, link_or_None). Існуючі елементи оновлюються на місці,
        створюються лише нові, видаляються лише зниклі (без перестворення всієї сцени кожні 5 с).
        """
        old = {(e.src_id(), e.dst_id()): e for e in self._edge_items}
        keep: List[EdgeItem] = []
        for src_id, dst_id, link in edges:
            src_item = self._node_items.get(src_id)
            dst_item = self._node_items.get(dst_id)
            if src_item is None or dst_item is None:
                continue
            edge = old.pop((src_id, dst_id), None)
            if edge is not None and edge._src is src_item and edge._dst is dst_item:
                edge.set_link(link)
            else:
                if edge is not None:
                    self._remove_edge(edge)
                edge = EdgeItem(src_item, dst_item, link)
                self.addItem(edge)
                self.addItem(edge.label_item())
                for dot in edge.dot_items():
                    dot.setVisible(self._idle_dots)
                    self.addItem(dot)
            keep.append(edge)
        for edge in old.values():          # ребра, яких більше немає в графі
            self._remove_edge(edge)
        self._edge_items = keep

    def _remove_edge(self, edge: "EdgeItem") -> None:
        self.removeItem(edge)
        self.removeItem(edge.label_item())
        for dot in edge.dot_items():
            self.removeItem(dot)

    def node_selected(self, node: Node) -> None:
        self.node_clicked.emit(node)

    def update_edges_for_node(self, node_id: str) -> None:
        for edge in self._edge_items:
            if edge.src_id() == node_id or edge.dst_id() == node_id:
                edge.update_pos()

    def update_all_edges(self) -> None:
        for edge in self._edge_items:
            edge.update_pos()



# ---------------------------------------------------------------------------
# TopologyView
# ---------------------------------------------------------------------------

_CAMERA_MS = 520
_CANVAS = 100_000      # половина сторони «нескінченного» полотна
_ZOOM_MS = 360
_ZOOM_SPRING = (0.22, 0.999)     # період, с; згасання (без перельоту)


def _same_view(first: tuple, second: tuple) -> bool:
    """Чи однаковий це вигляд (масштаб, центр) на око: до 1 % і 3 пікселів."""
    (scale_a, a), (scale_b, b) = first, second
    shift = (a - b) * scale_b
    return abs(scale_a / scale_b - 1.0) < 0.01 and math.hypot(shift.x(), shift.y()) < 3.0


class TopologyView(QGraphicsView):
    """Відображення сцени з масштабуванням коліщатком."""

    def __init__(self, scene: TopologyScene, parent=None) -> None:
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)      # місце задає _place()
        self.setBackgroundBrush(QBrush(_BG_COLOR))
        self.setStyleSheet("border: none;")
        # Умовно нескінченне полотно: схему можна тягнути мишкою в будь-який бік, смуг прокрутки немає
        self.setSceneRect(-_CANVAS, -_CANVAS, 2 * _CANVAS, 2 * _CANVAS)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._centered = False
        self._zoom = 1.0
        self._camera = tween(self, _CAMERA_MS, self._move_camera, QEasingCurve.Type.InOutCubic)
        self._camera_path = None                  # (масштаб і центр на початку, у кінці)
        self._zoom_anim = tween(self, _ZOOM_MS, self._zoom_step)
        self._zoom_from = (0.0, 0.0)              # логарифм масштабу і його швидкість на початку руху
        self._zoom_speed = 0.0
        self._zoom_pin = (QPointF(), QPointF())   # точка схеми і місце курсора, під яким вона лишається
        self._zoom_target = 1.0
        self._overlay: Optional[QWidget] = None   # панель поверх сцени (лічильник пакетів і слайдер)
        self.frames = 0                           # кадрів намальовано з моменту останнього скидання (для «Авто»)

    def set_overlay(self, widget: QWidget) -> None:
        """Прикріпити панель до правого верхнього кута сцени (вона не масштабується разом зі схемою)."""
        self._overlay = widget
        widget.setParent(self)
        self._place_overlay()
        widget.show()

    def _place_overlay(self) -> None:
        if self._overlay is None:
            return
        self._overlay.adjustSize()
        self._overlay.move(self.viewport().width() - self._overlay.width() - 12, 12)
        self._overlay.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_overlay()

    def center_once(self) -> None:
        """Перший показ: поставити схему в центр (далі користувач рухає полотно сам)."""
        bounds = self.scene().itemsBoundingRect()
        if self._centered or bounds.isEmpty() or not self.isVisible():
            return
        self.centerOn(bounds.center())
        self._centered = True

    def paintEvent(self, event) -> None:
        self.frames += 1
        super().paintEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        self._camera.stop()
        if self._zoom_anim.state() != self._zoom_anim.State.Running:
            self._zoom_target, self._zoom_speed = self._zoom, 0.0
        target = self._zoom_target * (1.15 if event.angleDelta().y() > 0 else 1 / 1.15)
        if 0.1 <= target <= 10.0:
            self._zoom_target = target            # кілька клацань поспіль складаються в один рух
            self._zoom_anim.stop()
            self._zoom_from = (math.log(self._zoom), self._zoom_speed)      # швидкість зберігається: без ривка
            self._zoom_pin = (self._scene_at(event.position()), event.position())
            self._zoom_anim.start()

    def _zoom_step(self, t: float) -> None:
        value, self._zoom_speed = spring(*self._zoom_from, math.log(self._zoom_target), t * _ZOOM_MS / 1000,
                                         *_ZOOM_SPRING)
        zoom = self._zoom_target if t >= 1.0 else math.exp(value)
        self._place(*self._zoom_pin, self.transform().m11() * zoom / self._zoom)
        self._zoom = zoom

    def _scene_at(self, position: QPointF) -> QPointF:
        """Точка схеми під місцем вікна (mapToScene округлює місце до цілого пікселя)."""
        return self.viewportTransform().inverted()[0].map(position)

    def _middle(self) -> QPointF:
        return QPointF(self.viewport().width() / 2, self.viewport().height() / 2)

    def _place(self, point: QPointF, position: QPointF, scale: float) -> None:
        """Масштаб scale, за якого point схеми видно точно в position. Прокрутка буває лише на цілий піксель,
        тож дробова частина йде в зсув перетворення - інакше схема дрижить під час руху."""
        x, y = point.x() * scale - position.x(), point.y() * scale - position.y()
        left, top = math.floor(x), math.floor(y)
        self.setTransform(QTransform(scale, 0, 0, scale, left - x, top - y))
        bar = self.horizontalScrollBar()
        bar.setValue(bar.minimum() + bar.maximum() - left if self.isRightToLeft() else left)
        self.verticalScrollBar().setValue(top)

    def fly_to(self, center: QPointF, scale: Optional[float] = None) -> None:
        """Плавно пересунути (і за потреби змінити масштаб), щоб center опинився посередині."""
        self._zoom_anim.stop()
        start = (self.transform().m11(), self._scene_at(self._middle()))
        end = (scale or start[0], center)
        flying = self._camera.state() == self._camera.State.Running
        if _same_view(self._camera_path[1] if flying else start, end):
            return                                # уже там або вже туди летить (F кілька разів поспіль)
        self._camera_path = (start, end)
        self._camera.stop()
        if self.isVisible():
            self._camera.start()
        else:
            self._move_camera(1.0)

    def _move_camera(self, t: float) -> None:
        (scale_a, a), (scale_b, b) = self._camera_path
        self._place(a + (b - a) * t, self._middle(), scale_a * (scale_b / scale_a) ** t)

    def mousePressEvent(self, event) -> None:
        self._camera.stop()                       # користувач узявся за полотно - рух поступається
        self._zoom_anim.stop()
        super().mousePressEvent(event)

    def fit_view(self) -> None:
        bounds = self.scene().itemsBoundingRect()
        if bounds.isEmpty():
            return
        box, port = bounds.adjusted(-30, -30, 30, 30), self.viewport().rect()
        self.fly_to(bounds.center(), max(0.01, min(port.width() / box.width(), port.height() / box.height())))
        self._centered = True
        self._zoom = self._zoom_target = 1.0


# ---------------------------------------------------------------------------
# NodeDetailPanel — панель деталей вузла
# ---------------------------------------------------------------------------

class NodeDetailPanel(QFrame):
    """Бічна панель з деталями вибраного вузла."""

    edit_requested = Signal(object)  # Node

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._current_node: Optional[Node] = None
        self.routes_fn = None          # node_id -> список маршрутів до інтернету (задає TopologyTab)
        self.setFixedWidth(270)
        self.setObjectName("nodeDetail")
        # Лінія зліва - лише самій панелі: правило для всіх QFrame малювало її й перед написами (QLabel - теж QFrame)
        self.setStyleSheet(f"""
            QFrame#nodeDetail {{
                background: {Colors.SURFACE_RAISED};
                border-left: 1px solid {Colors.BORDER};
            }}
            QLabel {{ color: {Colors.TEXT_PRIMARY}; background: transparent; border: none;
                     font-family: 'Montserrat', sans-serif; }}
        """)

        lyt = QVBoxLayout(self)
        lyt.setContentsMargins(14, 14, 14, 14)
        lyt.setSpacing(8)

        self._title = QLabel(_("Node Details"))
        self._title.setStyleSheet(f"color: {Colors.ACCENT}; font-weight: 800; font-size: 13px; font-family: 'Montserrat', sans-serif;")
        lyt.addWidget(self._title)

        self._detail_text = QTextEdit()
        self._detail_text.setReadOnly(True)
        self._detail_text.setStyleSheet(f"""
            QTextEdit {{
                background: {Colors.PANEL_DARK};
                color: {Colors.TEXT_PRIMARY};
                border: 1px solid {Colors.BORDER};
                border-radius: 6px;
                font-family: 'Montserrat', 'Consolas', monospace;
                font-size: 11px;
                font-weight: 500;
                padding: 8px;
            }}
        """)
        lyt.addWidget(self._detail_text, stretch=1)

        self._btn_rename = QPushButton(_("Edit…"))
        self._btn_rename.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_rename.setStyleSheet(
            f"QPushButton {{ background: {Colors.PANEL_DARK}; color: {Colors.TEXT_PRIMARY}; "
            f"border: 1px solid {Colors.BORDER}; border-radius: 6px; padding: 6px 12px; font-weight: 700; }}"
            f"QPushButton:hover {{ border-color: {Colors.ACCENT}; }}")
        self._btn_rename.clicked.connect(lambda: self.edit_requested.emit(self._current_node))
        lyt.addWidget(self._btn_rename)

        self.show_empty()

    def retranslate_ui(self) -> None:
        self._title.setText(_("Node Details"))
        self._btn_rename.setText(_("Edit…"))
        if self._current_node:
            self.show_node(self._current_node)
        else:
            self.show_empty()

    def _routes_text(self, node: Node) -> str:
        """«Маршрутів до інтернету: 2» (F-5.5); один маршрут - позначка «без резерву»."""
        if self.routes_fn is None or node.node_type in (NodeType.INTERNET, NodeType.HOP) or node.is_virtual:
            return ""
        try:
            paths = self.routes_fn(node.id)
        except Exception:
            return ""
        if not paths:
            return "{}:   {}".format(_("Routes to the internet"), _("not found yet"))
        text = "{}:   {}".format(_("Routes to the internet"), len(paths))
        if len(paths) == 1:
            text += " — " + _("no backup")
        return text

    def show_empty(self) -> None:
        self._current_node = None
        self._btn_rename.setVisible(False)
        self._detail_text.setPlainText(_("Click on any node\nto view details."))

    def _set_details(self, lines: list) -> None:
        """Рядки деталей; None - роздільник на всю ширину (однакові відступи зліва й справа)."""
        parts = []
        for line in lines:
            if line is None:
                parts.append(f'<hr style="background-color: {Colors.BORDER};">')
            else:
                parts.append(f'<p style="margin: 2px 0; white-space: pre-wrap;">{html.escape(str(line))}</p>')
        self._detail_text.setHtml("".join(parts))

    def show_node(self, node: Node) -> None:
        self._current_node = node
        # Кнопка є для кожного вузла: якщо змінювати не можна, програма пояснить чому
        self._btn_rename.setVisible(True)
        dash = "—"
        lines = [
            node_name_label(node.display_name()),
            None,
            "{}:        {}".format(_("Type"), node_type_label(node.node_type)),
            "{}:       {}".format(_("State"), node_state_label(node.state)),
            f"IP:          {node.ip or dash}",
            f"MAC:         {node.mac or dash}",
            "{}:   {}".format(_("Vendor"), vendor_label(node.vendor) or dash),
            "{}:   {}".format(_("Hostname"), node.hostname or dash),
        ]
        extra = node.extra or {}
        model = extra.get("model")
        lines.insert(-1, "{}:   {}".format(
            _("Model"), "{} ({})".format(model, extra.get("model_source", "")) if model else dash))
        if node.node_type not in (NodeType.HOP, NodeType.INTERNET) and not node.is_virtual:
            lines.append("{}:   {}".format(_("Own device"), _("Yes") if extra.get("trusted") else _("No")))
        if extra.get("notes"):
            lines.append("{}:   {}".format(_("Notes"), extra["notes"]))
        routes_text = self._routes_text(node)
        if routes_text:
            lines.append(routes_text)

        if node.extra:
            lines.append(None)
            labels = {"hop": _("Hop #"), "rtt_ms": "RTT", "target": _("Target"), "os_guess": _("OS (guess)")}
            _hidden = ("model", "model_source", "custom_name", "trusted", "notes")   # показано вище
            for k, v in node.extra.items():
                if v is not None and k not in _hidden:
                    if k == "rtt_ms" and isinstance(v, float):
                        val_str = "{:.1f} {}".format(v, _("ms"))
                    else:
                        # відомі msgid (напр. ОС за TTL) перекладаються; порожній рядок не можна давати gettext
                        val_str = _(v) if isinstance(v, str) and v else str(v)
                    lines.append(f"{labels.get(k, k):12s}{val_str}")

        ts = time.strftime("%H:%M:%S", time.localtime(node.last_seen))
        lines += [None, "{}: {}".format(_("Last Active"), ts)]
        self._set_details(lines)


# ---------------------------------------------------------------------------
# TopologyTab
# ---------------------------------------------------------------------------

class TopologyTab(QWidget):
    """Вкладка інтерактивної топології мережі (F-2.1 – F-2.5)."""

    refresh_requested = Signal()

    def __init__(self, graph: NetworkGraph, parent=None) -> None:
        super().__init__(parent)
        self._graph = graph
        self._loading_overlay: Optional[LoadingScreen] = None
        self._moving: dict = {}                      # вузол -> (звідки, куди) під час зміни розміщення
        self._nodes_anim = tween(self, _CAMERA_MS, self._move_nodes, QEasingCurve.Type.InOutCubic)
        self._placed_ids: set = set()   # вузли, уже розміщені на сцені (не перескакують)
        self._pkt_queue: deque = deque(maxlen=600)   # події пакетів; черга згладжує сплески
        self._pkt_count = 0                          # випущено крапок за поточну секунду
        self._route_cache: Dict[Tuple[str, str], List[str]] = {}   # (src, dst) -> шлях вузлів
        self._active = False                         # вкладка відкрита (показана користувачу)
        self._pkt_acc = 0                            # акумулятор рівномірного прорідження (відсотки пакетів)
        self._percent = initial_percent(Settings.instance())
        self._auto_on = bool(Settings.instance().get("packet_auto_fps", False))
        self._auto_timer = QTimer(self)              # раз на секунду: скоригувати слайдер за кадрами
        self._auto_timer.setInterval(1000)
        self._auto_timer.timeout.connect(self._auto_tick)
        self._setup_ui()
        # Таймер оновлення сцени (кожні 5 с) - працює лише поки вкладка відкрита
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._refresh_from_graph)

        # Анімація пакетів: події з шини -> черга -> крапки на сцені (таймери запускає showEvent)
        bus().packet.connect(self._on_packet)
        self._drain_timer = QTimer(self)
        self._drain_timer.timeout.connect(self._drain_packets)
        self._stats_timer = QTimer(self)
        self._stats_timer.timeout.connect(self._update_pkt_stats)

    # ------------------------------------------------------------------
    # Активність вкладки: коли топологію закрито, нічого не рахується й не малюється
    # ------------------------------------------------------------------

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._view.setFocus()
        QTimer.singleShot(0, self._view.center_once)
        self._set_active(True)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._set_active(False)

    def _set_active(self, on: bool) -> None:
        if on == self._active:
            return
        self._active = on
        bus().set_enabled(on)           # колектори більше не формують події пакетів
        self._scene.set_animating(on)   # кадри сцени (крапки каналів) лише для відкритої вкладки
        if on:
            self._refresh_timer.start(5000)
            self._drain_timer.start(30)
            self._stats_timer.start(1000)
            self._refresh_from_graph()       # наздогнати зміни, що прийшли під час закриття
            if self._auto_on:
                self._view.frames = 0
                self._auto_timer.start()
        else:
            self._refresh_timer.stop()
            self._drain_timer.stop()
            self._stats_timer.stop()
            self._auto_timer.stop()
            self._pkt_queue.clear()
            self._pkt_count = 0
            self._scene.clear_particles()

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
        self._view.set_overlay(self._build_packet_overlay())
        self.set_packet_percent(self._percent)

        # Статус кількості вузлів
        self._lbl_count = QLabel(_("Devices: {dev}  |  Hops: {hops}  |  Total: {total}").format(dev=0, hops=0, total=0))
        self._lbl_count.setStyleSheet(
            f"color: {Colors.TEXT_MUTED}; font-size: 11px; padding: 4px 12px;"
            f"background: {Colors.SURFACE_RAISED}; border-top: 1px solid {Colors.BORDER};"
        )
        left_lyt.addWidget(self._lbl_count)

        # Права частина: деталі вузла
        self._detail_panel = NodeDetailPanel()
        self._detail_panel.edit_requested.connect(self._on_edit_node)
        # Альтернативні маршрути до інтернету в панелі деталей (F-5.5)
        self._detail_panel.routes_fn = lambda node_id: self._graph.alternative_paths(node_id, "internet")

        root.addWidget(left, stretch=1)
        root.addWidget(self._detail_panel)

    def _build_toolbar(self) -> QWidget:
        bar = QFrame()
        bar.setFixedHeight(44)
        bar.setStyleSheet(
            f"background: {Colors.SURFACE_RAISED}; border-bottom: 1px solid {Colors.BORDER};"
        )
        lyt = QHBoxLayout(bar)
        lyt.setContentsMargins(10, 0, 10, 0)
        lyt.setSpacing(8)

        self._toolbar_icon = QLabel()
        self._toolbar_icon.setStyleSheet("background: transparent; border: none;")
        title_icon = themed_pixmap(Icons.TOPOLOGY).scaled(
            18, 18,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._toolbar_icon.setPixmap(title_icon)
        lyt.addWidget(self._toolbar_icon)

        self._toolbar_title = QLabel(_("Network Topology"))
        self._toolbar_title.setStyleSheet(f"color: {Colors.ACCENT}; font-weight: 800; font-size: 13px; font-family: 'Montserrat', sans-serif;")
        lyt.addWidget(self._toolbar_title)
        lyt.addStretch()

        self._btn_fit = QPushButton(_("Fit View"))
        self._btn_fit.setIcon(themed_icon(Icons.FIT))
        self._btn_fit.setIconSize(QSize(16, 16))
        self._btn_fit.clicked.connect(self._view.fit_view)
        # «F» - те саме, що кнопка «Вписати» (поки фокус на сторінці топології)
        self._fit_shortcut = QShortcut(QKeySequence("F"), self)
        self._fit_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._fit_shortcut.activated.connect(self._view.fit_view)
        lyt.addWidget(self._btn_fit)

        self._btn_layout = QPushButton(pgettext("button", "Layout"))
        self._btn_layout.setIcon(themed_icon(Icons.ARRANGE))
        self._btn_layout.setIconSize(QSize(*Icons.ARRANGE_SIZE))
        self._btn_layout.clicked.connect(lambda: self._do_layout(force=True))
        lyt.addWidget(self._btn_layout)

        self._btn_refresh = QPushButton(_("Refresh"))
        self._btn_refresh.setIcon(themed_icon(Icons.REFRESH))
        self._btn_refresh.setIconSize(QSize(16, 16))
        self._btn_refresh.clicked.connect(self._on_refresh_clicked)
        lyt.addWidget(self._btn_refresh)

        # Варіанти розміщення (networkx) та збережені розміщення
        self._cmb_layout = QComboBox()
        self._cmb_layout.setMinimumWidth(200)
        for kind, text in _LAYOUT_KINDS.items():
            self._cmb_layout.addItem(_(text), kind)
        self._cmb_layout.setToolTip(_("Node layout"))
        lyt.addWidget(self._cmb_layout)
        self._reload_saved_layouts()

        self._btn_save_layout = QPushButton(_("Save layout"))
        self._btn_save_layout.clicked.connect(self._save_current_layout)
        lyt.addWidget(self._btn_save_layout)

        hints.attach(self._btn_fit, N_("Fit view (F)\nScale the diagram so that all devices are visible."))
        hints.attach(self._btn_layout, N_("Layout\nArrange the nodes again using the layout chosen in the list."))
        hints.attach(self._btn_refresh, N_("Refresh\nScan the network and trace the route again right now."))
        hints.attach(self._btn_save_layout, N_("Save layout\nRemember the node positions under a name, so you can return to them."))
        self._btn_layout.clicked.disconnect()
        self._btn_layout.clicked.connect(self._on_layout_chosen)

        # Анімація пакетів
        self._chk_packets = QCheckBox(_("Packets"))
        self._chk_packets.setChecked(True)
        self._chk_packets.setToolTip(_("Packet animation over the diagram.\nA filled dot is a real packet, an empty circle is a flow estimate from counters.\nColors: ARP yellow, ICMP blue, DNS purple, TCP/HTTPS green, UDP orange."))
        self._chk_packets.toggled.connect(self._on_packets_toggled)
        lyt.addWidget(self._chk_packets)

        self._chk_idle = QCheckBox(_("Background dots"))
        self._chk_idle.setToolTip(_("Dots flowing along links from source to target (amCharts style).\nThey do not show real packets: this is decoration of the flow."))
        self._chk_idle.setChecked(True)
        self._chk_idle.toggled.connect(lambda on: self._scene.set_idle_dots(on))
        lyt.addWidget(self._chk_idle)

        return bar

    def _build_packet_overlay(self) -> QFrame:
        """Лічильник пакетів і слайдер відсотків у правому верхньому куті схеми (під лічильником)."""
        panel = QFrame()
        panel.setObjectName("packetOverlay")
        panel.setStyleSheet(
            f"QFrame#packetOverlay {{ background: rgba(37, 38, 39, 215); border: 1px solid {Colors.BORDER};"
            f" border-radius: 8px; }}"
            f"QLabel {{ background: transparent; border: none; color: {Colors.TEXT_MUTED}; font-size: 11px; }}"
            f"QSlider::groove:horizontal {{ height: 6px; background: {Colors.BORDER}; border-radius: 3px; }}"
            "QSlider::sub-page:horizontal { background: #8A0F0F; border-radius: 3px; }"
            f"QSlider::handle:horizontal {{ background: {Colors.TEXT_PRIMARY}; width: 14px; margin: -5px 0;"
            " border-radius: 7px; }"
        )
        lyt = QVBoxLayout(panel)
        lyt.setContentsMargins(10, 6, 10, 8)
        lyt.setSpacing(4)

        self._lbl_pkt = QLabel(_("packets/s: {n}").format(n=0))
        lyt.addWidget(self._lbl_pkt)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._lbl_div_title = QLabel(_("Show"))
        row.addWidget(self._lbl_div_title)
        self._sld_divisor = QSlider(Qt.Orientation.Horizontal)   # назва лишилась з часів 1/N; значення - відсотки
        self._sld_divisor.setRange(MIN_PERCENT, MAX_PERCENT)
        self._sld_divisor.setMinimumWidth(180)
        self._sld_divisor.setToolTip(_("Share of packets shown on the diagram (100% - all packets)"))
        self._sld_divisor.valueChanged.connect(self._on_divisor_slider)
        row.addWidget(self._sld_divisor, stretch=1)
        self._lbl_div_value = QLabel()
        self._lbl_div_value.setMinimumWidth(40)
        row.addWidget(self._lbl_div_value)
        self._btn_auto = QPushButton(_("Auto"))
        self._btn_auto.setCheckable(True)
        self._btn_auto.setChecked(self._auto_on)
        self._btn_auto.setFixedHeight(22)
        self._btn_auto.setToolTip(_("Automatically choose the share of packets so the diagram runs at 45 fps"))
        self._btn_auto.setStyleSheet(
            "QPushButton { background: transparent; color: #CAC9C9; border: 1px solid #969696; border-radius: 5px;"
            " padding: 1px 8px; font-size: 11px; font-weight: 700; }"
            "QPushButton:checked { background: #8A0F0F; border-color: #8A0F0F; }"
            "QPushButton:hover { border-color: #8A0F0F; }"
        )
        self._btn_auto.toggled.connect(self._on_auto_toggled)
        row.addWidget(self._btn_auto)
        lyt.addLayout(row)
        self._apply_auto_state()
        self._wheel_guard = WheelGuard(self)       # коліщатко не змінює частку пакетів
        self._wheel_guard.protect(panel)
        return panel

    def _on_divisor_slider(self, value: int) -> None:
        self.set_packet_percent(value, save=True)

    def _on_auto_toggled(self, checked: bool) -> None:
        self.set_auto(checked, save=True)

    def _apply_auto_state(self) -> None:
        """Коли «Авто» увімкнено, слайдер керується автоматично і не редагується вручну."""
        if hasattr(self, "_sld_divisor"):
            self._sld_divisor.setEnabled(not self._auto_on)
        if hasattr(self, "_btn_auto") and self._btn_auto.isChecked() != self._auto_on:
            self._btn_auto.setChecked(self._auto_on)

    def set_auto(self, on: bool, save: bool = False) -> None:
        """Режим «Авто»: раз на секунду підбирати відсоток пакетів так, щоб схема йшла з частотою _TARGET_FPS."""
        self._auto_on = bool(on)
        self._apply_auto_state()
        if self._auto_on and self._active:
            self._view.frames = 0
            self._auto_timer.start()
        else:
            self._auto_timer.stop()
        if save:
            settings = Settings.instance()
            settings.set("packet_auto_fps", self._auto_on)
            settings.save()

    def _auto_tick(self) -> None:
        """Кожну секунду: мало кадрів - прорідити (більший N); багато - показати більше пакетів."""
        fps = self._view.frames
        self._view.frames = 0
        if not self._auto_on:
            return
        # Плавна підгонка: крок пропорційний до відставання від цільової частоти (з обмеженням одного кроку)
        # мінімальний крок ±1 %, інакше від малих значень (напр. 1 %) множення не зрушить його з місця
        if fps < _TARGET_FPS:
            ratio = max(0.5, fps / _TARGET_FPS)
            self.set_packet_percent(min(self._percent - 1, round(self._percent * ratio)))
        elif fps > _TARGET_FPS + _AUTO_HYSTERESIS:
            ratio = min(1.2, fps / _TARGET_FPS)
            self.set_packet_percent(max(self._percent + 1, round(self._percent * ratio)))

    def set_packet_percent(self, value: int, save: bool = False) -> None:
        """Показувати заданий відсоток пакетів (1..100 %). save - записати в налаштування."""
        value = max(MIN_PERCENT, min(MAX_PERCENT, int(value)))
        self._percent = value
        if self._sld_divisor.value() != value:
            self._sld_divisor.blockSignals(True)
            self._sld_divisor.setValue(value)
            self._sld_divisor.blockSignals(False)
        self._lbl_div_value.setText(f"{value}%")
        self._pkt_queue.clear()
        self._pkt_acc = 0
        if save:
            settings = Settings.instance()
            settings.set("packet_display_percent", value)
            settings.save()

    def retranslate_ui(self) -> None:
        """Перекласти всі текстові елементи вкладки топології."""
        self._toolbar_title.setText(_("Network Topology"))
        self._btn_fit.setText(_("Fit View"))
        self._btn_layout.setText(pgettext("button", "Layout"))
        self._btn_refresh.setText(_("Refresh"))
        self._btn_save_layout.setText(_("Save layout"))
        self._chk_packets.setText(_("Packets"))
        self._chk_packets.setToolTip(_("Packet animation over the diagram.\nA filled dot is a real packet, an empty circle is a flow estimate from counters.\nColors: ARP yellow, ICMP blue, DNS purple, TCP/HTTPS green, UDP orange."))
        self._chk_idle.setText(_("Background dots"))
        self._chk_idle.setToolTip(_("Dots flowing along links from source to target (amCharts style).\nThey do not show real packets: this is decoration of the flow."))
        self._lbl_pkt.setText(_("packets/s: {n}").format(n=self._pkt_count))
        self._lbl_div_title.setText(_("Show"))
        self._btn_auto.setText(_("Auto"))
        self._btn_auto.setToolTip(_("Automatically choose the share of packets so the diagram runs at 45 fps"))
        self._sld_divisor.setToolTip(_("Share of packets shown on the diagram (100% - all packets)"))
        self._cmb_layout.setToolTip(_("Node layout"))
        for i in range(self._cmb_layout.count()):
            data = str(self._cmb_layout.itemData(i))
            if data in _LAYOUT_KINDS:
                self._cmb_layout.setItemText(i, _(_LAYOUT_KINDS[data]))
            elif data.startswith("saved:"):
                self._cmb_layout.setItemText(i, _("Saved: {name}").format(name=data[len("saved:"):]))
        for edge in self._scene._edge_items:
            edge.retranslate()
        for item in self._scene._node_items.values():
            item._update_label()
        self._detail_panel.retranslate_ui()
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
        self._view.center_once()


    # ------------------------------------------------------------------
    # Internal & Refresh overlay
    # ------------------------------------------------------------------

    @Slot()
    def _on_refresh_clicked(self) -> None:
        """Показати лоадер зі статусом та запитати оновлення у головного вікна."""
        self.show_loading_overlay(title="", status=_("Scanning topology…"))
        self.refresh_requested.emit()
        self._refresh_from_graph()

    def show_loading_overlay(self, title: str = "", status: str = "") -> None:
        """Показати модальний екран завантаження зі слайдером та статусом."""
        status = status or _("Updating topology…")
        if self._loading_overlay is not None:
            self._loading_overlay.finish()
            self._loading_overlay = None

        parent_win = self.window()
        self._loading_overlay = LoadingScreen(parent=parent_win, minimal=True, title=title)
        self._loading_overlay.set_status(status)
        self._loading_overlay.show()


    def hide_loading_overlay(self) -> None:
        """Приховати та закрити екран завантаження."""
        if self._loading_overlay is not None:
            self._loading_overlay.dismiss()
            self._loading_overlay = None

    # ------------------------------------------------------------------
    # Анімація пакетів
    # ------------------------------------------------------------------

    @Slot(bool)
    def _on_packets_toggled(self, on: bool) -> None:
        if not on:
            self._pkt_queue.clear()

    @Slot(object)
    def _on_packet(self, event: dict) -> None:
        """Подія з шини -> у чергу (випуск крапок згладжується таймером).
        Прорідження за відсотками рівномірне: акумулятор додає відсоток на кожну подію і бере подію, коли набирається 100."""
        if not self._chk_packets.isChecked():
            return
        self._pkt_acc += self._percent
        if self._pkt_acc < 100:
            return
        self._pkt_acc -= 100
        self._pkt_queue.append(event)

    def _resolve_endpoint(self, addr: str) -> Optional[str]:
        """id вузла для адреси події: SELF, BROADCAST, INTERNET або IP."""
        if addr == "SELF":
            return self._graph.self_node_id() or self._graph.gateway_id
        if addr == "BROADCAST":
            return self._graph.gateway_id
        if addr == "INTERNET":
            return "internet" if "internet" in self._graph.graph else None
        nid = self._graph.node_id_for_ip(addr)
        if nid:
            return nid
        try:
            if ipaddress.ip_address(addr).is_global and "internet" in self._graph.graph:
                return "internet"
        except ValueError:
            pass
        return None

    def _drain_packets(self) -> None:
        """Випустити до 4 крапок за тік (~130/с): сплески (tracert, скан) розтягуються в часі."""
        for _i in range(4):
            if not self._pkt_queue:
                return
            event = self._pkt_queue.popleft()
            src = self._resolve_endpoint(event.get("src", ""))
            dst = self._resolve_endpoint(event.get("dst", ""))
            if not src or not dst or src == dst:
                continue
            path = self._route_cache.get((src, dst))
            if path is None:
                path = self._route_cache[(src, dst)] = self._graph.route(src, dst)
            color = _PROTO_COLORS.get(str(event.get("proto", "")).lower(), "#CAC9C9")
            if path and self._scene.spawn_packet(path, color, bool(event.get("real", True)),
                                                 int(event.get("size", 64))):
                self._pkt_count += 1

    def _update_pkt_stats(self) -> None:
        self._lbl_pkt.setText(_("packets/s: {n}").format(n=self._pkt_count))
        self._pkt_count = 0

    @Slot(object)
    def on_hops_found(self, hops: list) -> None:
        """Хопи traceroute вже є в графі (id "hop:<ip>"); сцена синхронізується з графом, без дублів."""
        self._refresh_from_graph()

    # ------------------------------------------------------------------
    # Варіанти розміщення та збережені розміщення
    # ------------------------------------------------------------------

    def _layouts_path(self) -> Path:
        from netops.core.database import _PROJECT_ROOT
        return Path(_PROJECT_ROOT) / "data" / "layouts.json"

    def _read_layouts(self) -> Dict[str, Dict[str, List[float]]]:
        try:
            return json.loads(self._layouts_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write_layouts(self, data: Dict[str, Dict[str, List[float]]]) -> None:
        path = self._layouts_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _reload_saved_layouts(self) -> None:
        cur = self._cmb_layout.currentData()
        for i in reversed(range(self._cmb_layout.count())):
            if str(self._cmb_layout.itemData(i)).startswith("saved:"):
                self._cmb_layout.removeItem(i)
        for name in sorted(k for k in self._read_layouts() if not k.startswith("_")):
            self._cmb_layout.addItem(_("Saved: {name}").format(name=name), f"saved:{name}")
        idx = self._cmb_layout.findData(cur)
        if idx >= 0:
            self._cmb_layout.setCurrentIndex(idx)

    def _positions_force(self, G, R: float) -> Dict[str, Tuple[float, float]]:
        """Силове розміщення (kamada_kawai) кожної компоненти зв'язності окремо, поряд."""
        import networkx as nx

        out: Dict[str, Tuple[float, float]] = {}
        offset = 0.0
        for comp in nx.connected_components(G):
            nodes = list(comp)
            if len(nodes) == 1:
                pos = {nodes[0]: (0.0, 0.0)}
            else:
                sub = G.subgraph(nodes)
                scale = _NODE_SPACING_X * max(2.0, len(nodes) ** 0.5)
                try:
                    pos = nx.kamada_kawai_layout(sub, scale=scale)
                except ImportError:  # немає scipy
                    logger.warning("topology: scipy не встановлено - використано spring_layout")
                    pos = nx.spring_layout(sub, scale=scale, seed=1)
            xs = [float(p[0]) for p in pos.values()]
            x0 = min(xs)
            for nid, p in pos.items():
                out[nid] = (float(p[0]) - x0 + offset, float(p[1]))
            offset += (max(xs) - x0) + _NODE_SPACING_X * 2
        return out

    def _positions_for(self, kind: str) -> Dict[str, Tuple[float, float]]:
        """Координати всіх вузлів сцени для обраного варіанта розміщення (networkx)."""
        import networkx as nx

        G = nx.Graph()
        for nid, it in self._scene._node_items.items():
            G.add_node(nid, layer=_tier_of(it.node().node_type))
        for edge in self._scene._edge_items:
            G.add_edge(edge.src_id(), edge.dst_id())

        n = max(G.number_of_nodes(), 1)
        R = max(300.0, _NODE_SPACING_X * (n ** 0.5) * 2)
        if kind == "force":
            return self._positions_force(G, R)
        if kind == "tiers":
            pos = nx.multipartite_layout(G, subset_key="layer", align="horizontal")
            per_tier: Dict[int, int] = {}
            for nid in G.nodes:
                layer = G.nodes[nid]["layer"]
                per_tier[layer] = per_tier.get(layer, 0) + 1
            half_w = max(300.0, max(per_tier.values()) * _NODE_SPACING_X / 2)
            return {nid: (float(x) * half_w, (G.nodes[nid]["layer"] - 1.5) * _TIER_SPACING_Y)
                    for nid, (x, _y) in pos.items()}
        if kind == "shell":
            shells = [[nid for nid in G.nodes if G.nodes[nid]["layer"] == t] for t in range(4)]
            pos = nx.shell_layout(G, nlist=[s for s in shells if s], scale=R)
        elif kind == "circular":
            pos = nx.circular_layout(G, scale=R)
        else:  # spring
            pos = nx.spring_layout(G, seed=1, scale=R)
        return {nid: (float(p[0]), float(p[1])) for nid, p in pos.items()}

    def _apply_positions(self, pos: Dict[str, Tuple[float, float]]) -> None:
        items = self._scene._node_items
        for nid, (x, y) in pos.items():
            item = items.get(nid)
            if item is not None:
                item.setPos(x, y)
                self._placed_ids.add(nid)
        self._scene.update_all_edges()

    def _apply_layout_key(self, key) -> None:
        """Застосувати варіант розміщення або збережене розміщення ("saved:<назва>")."""
        items = self._scene._node_items
        if not items:
            return
        key = str(key or "tiers")
        if key.startswith("saved:"):
            saved = self._read_layouts().get(key[len("saved:"):], {})
            self._apply_positions({nid: (float(v[0]), float(v[1]))
                                   for nid, v in saved.items() if nid in items})
            self._layout_new_nodes(items)  # вузли, яких немає в збереженому, - справа в ярусах
        else:
            self._apply_positions(self._positions_for(key))

    @Slot(object)
    def _on_layout_chosen(self, *_args) -> None:
        self._finish_moving()
        items = self._scene._node_items
        before = {nid: item.pos() for nid, item in items.items()}
        self._apply_layout_key(self._cmb_layout.currentData())
        if not self.isVisible():
            return
        self._moving = {nid: (before[nid], item.pos()) for nid, item in items.items()
                        if nid in before and before[nid] != item.pos()}
        if self._moving:
            self._move_nodes(0.0)
            self._nodes_anim.start()

    def _move_nodes(self, t: float) -> None:
        """Кадр переїзду вузлів між двома розміщеннями."""
        for nid, (a, b) in self._moving.items():
            item = self._scene._node_items.get(nid)
            if item is not None:
                item.setPos(a + (b - a) * t)
        self._scene.update_all_edges()

    def _finish_moving(self) -> None:
        """Поставити вузли на кінцеві місця (перед збереженням чи новим розміщенням)."""
        self._nodes_anim.stop()
        self._move_nodes(1.0)
        self._moving = {}

    def _save_current_layout(self) -> None:
        """Зберегти поточні координати вузлів під назвою (відновлюються після перезапуску)."""
        name, ok = QInputDialog.getText(self, pgettext("dialog title", "Save layout"), _("Layout name:"))
        name = name.strip()
        if not ok or not name or name.startswith("_"):
            return
        self._finish_moving()
        data = self._read_layouts()
        data[name] = {nid: [it.pos().x(), it.pos().y()] for nid, it in self._scene._node_items.items()}
        data["_default"] = data[name]  # застосовується при запуску програми
        self._write_layouts(data)
        self._reload_saved_layouts()

    def _do_layout(self, force: bool = False) -> None:
        """
        Розміщення вузлів. Перший раз - збережене за замовчуванням або ярусне.
        Далі нові вузли додаються справа в своєму ярусі, вже розміщені не переміщуються.
        """
        items = self._scene._node_items
        if not items:
            return
        if force:
            self._apply_layout_key(self._cmb_layout.currentData())
        elif not self._placed_ids:
            self._apply_layout_key("saved:_default" if "_default" in self._read_layouts() else "tiers")
        else:
            self._layout_new_nodes(items)
        self._scene.update_all_edges()

    @Slot()
    def refresh_from_graph(self) -> None:
        """Перемалювати сцену з графа (після «що, якби»: уявні вузли з'являються / зникають)."""
        self._refresh_from_graph()

    def _refresh_from_graph(self) -> None:
        """Синхронізувати сцену з NetworkGraph повними Node (виробник, порти, сервіси, TTL не губляться)."""
        if self._graph.graph.number_of_nodes() == 0:
            return
        self._route_cache.clear()      # граф міг змінитися: маршрути пакетів перераховуються
        nodes = self._graph.get_all_nodes()
        self._scene.update_nodes(nodes)
        self._scene.prune({n.id for n in nodes})
        self._rebuild_edges()
        self._do_layout()
        self._update_count()



    def _layout_new_nodes(self, items) -> None:
        """Нові вузли - справа в своєму ярусі; вже розміщені не переміщуються (без накладання)."""
        new_by_tier: Dict[int, List[str]] = {}
        for nid, it in items.items():
            if nid not in self._placed_ids:
                new_by_tier.setdefault(_tier_of(it.node().node_type), []).append(nid)

        for tier, ids in new_by_tier.items():
            y = (tier - 1.5) * _TIER_SPACING_Y
            existing = [it.pos().x() for nid, it in items.items()
                        if nid in self._placed_ids and _tier_of(it.node().node_type) == tier]
            if existing:
                x = max(existing) + _NODE_SPACING_X
            else:
                x = -(len(ids) - 1) * _NODE_SPACING_X / 2
            for nid in sorted(ids):
                items[nid].setPos(x, y)
                self._placed_ids.add(nid)   # розміщений раз - далі користувач може його перетягувати без повернення
                x += _NODE_SPACING_X


    def _rebuild_edges(self) -> None:
        """Відобразити графові ребра та логічні LAN-зв'язки зі шлюзом."""
        g = self._graph.graph
        edges = []

        # 1. Ребра з NetworkGraph
        for src_id, dst_id, attrs in g.edges(data=True):
            link_id = attrs.get("link_id", f"{src_id}->{dst_id}")
            link = self._graph.get_link(link_id)
            if link is None:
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

        # A discovered LAN host is reachable through the gateway, but the
        # scan cannot identify the physical switch/AP path. Draw this as an
        # unknown, inferred relation rather than claiming Ethernet.
        items = self._scene._node_items
        from netops.core.models import NodeType as NT
        gateway_id = self._graph.gateway_id
        if not gateway_id or gateway_id not in items:
            gateway_id = next(
                (node_id for node_id, item in items.items()
                 if item.node().node_type == NT.ROUTER),
                None,
            )
        known = {(src, dst) for src, dst, _link in edges}
        if gateway_id in items:
            for node_id, item in items.items():
                if node_id == gateway_id or item.node().node_type in (NT.HOP, NT.INTERNET) \
                        or item.node().is_virtual:
                    continue
                if (gateway_id, node_id) in known or (node_id, gateway_id) in known:
                    continue
                inferred_link = Link(
                    id=f"inferred:{gateway_id}->{node_id}",
                    src_id=gateway_id,
                    dst_id=node_id,
                    link_type=LinkType.UNKNOWN,
                    state=LinkState.UNKNOWN,
                    extra={"inferred": True, "reason": "lan_host_reachable_via_gateway"},
                )
                self._graph.update_link(inferred_link)
                edges.append((gateway_id, node_id, inferred_link))

        self._scene.set_edges(edges)
        self._scene.update_all_edges()

    def _update_count(self) -> None:
        from netops.core.models import NodeType as NT
        items = self._scene._node_items
        total = len(items)
        hops = sum(1 for it in items.values() if it.node().node_type == NT.HOP)
        devices = total - hops
        self._lbl_count.setText(_("Devices: {dev}  |  Hops: {hops}  |  Total: {total}").format(dev=devices, hops=hops, total=total))

    @Slot(object)
    def _on_node_clicked(self, node: Node) -> None:
        self._detail_panel.show_node(node)

    @Slot(object)
    def _on_edit_node(self, node: Node) -> None:
        """Відкрити діалог редагування (назва, тип, нотатки, «свій») і застосувати зміни."""
        if node is None:
            return
        reason = self.edit_block_reason(node)
        if reason:
            self.show_edit_blocked(reason)
            return
        from netops.gui.device_edit_dialog import edit_device

        updated = edit_device(self._graph, node.id, self)
        if updated is None:
            return
        item = self._scene._node_items.get(updated.id)
        if item is not None:
            item.update_node(updated)
        self._detail_panel.show_node(updated)

    def edit_block_reason(self, node) -> str:
        """Чому вузлу не можна задати назву, тип, нотатки; "" - можна."""
        if node.is_virtual:
            return _("This is a what-if node: it exists only for the analysis and disappears when you remove "
                     "the what-if nodes.")
        if node.node_type == NodeType.INTERNET:
            return _("This is the Internet, not a device of your network.")
        if node.node_type == NodeType.HOP or node.id.startswith(("hop:", "timeout:")):
            return _("This is a transit router on the way to the internet. It belongs to your provider, so it "
                     "cannot be changed.")
        if not node.mac:
            return _("The MAC address of this device is unknown (it is outside your local network segment), "
                     "and device settings are stored by MAC address.")
        if not self._graph.can_rename(node.id):
            return _("This node is not a device of your local network.")
        return ""

    def show_edit_blocked(self, reason: str) -> None:
        """Повідомлення про те, що вузол не редагується (тести підмінюють)."""
        QMessageBox.information(self, _("This node cannot be edited"), reason)

    def focus_node(self, node_id: str) -> None:
        """Відцентрувати сцену на вузлі й показати його деталі (виклик з таблиці пристроїв)."""
        item = self._scene._node_items.get(node_id)
        if item is None:
            return
        self._view.fly_to(item.scenePos())
        node = self._graph.get_node(node_id)
        if node is not None:
            self._scene.node_selected(node)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Варіанти розміщення: код -> назва (msgid, перекладається під час показу)
_LAYOUT_KINDS = {
    "tiers": N_("Tiered"),
    "force": N_("Force-directed (Kamada-Kawai)"),
    "circular": N_("Circular"),
    "shell": N_("Concentric (shells)"),
    "spring": N_("Spring"),
}

# Параметри розміщення ярусів (зверху вниз) і відстань між вузлами
_TIER_SPACING_Y = 160
_NODE_SPACING_X = 130

# Анімація пакетів: швидкість (px/с), ліміт крапок одночасно, кольори за протоколом
_PACKET_SPEED = 420.0
_MAX_PARTICLES = 300
_BULLETS_PER_LINK = 3   # «кулі» на каналі (як у amCharts Animated Bullets), рівномірно по лінії
MIN_PERCENT = 1         # слайдер показу пакетів: від 1 % до 100 %
MAX_PERCENT = 100
_ANIM_MS = 20           # крок анімації (50 Гц); достатньо для цільових 45 кадрів/с
_TARGET_FPS = 45        # режим «Авто» підтримує таку частоту кадрів схеми
_AUTO_HYSTERESIS = 8    # діапазон, в якому «Авто» нічого не змінює (щоб не коливався слайдер)
_PROTO_COLORS = {
    "arp": "#f0b429", "icmp": "#4aa3ff", "tracert": "#4aa3ff", "dns": "#b48cff",
    "tcp": "#3fb950", "https": "#3fb950", "http": "#3fb950", "udp": "#ff8a4a",
    "snmp": "#ff8a4a", "upnp": "#e0e0e0", "flow": "#CAC9C9",
}


def initial_percent(settings) -> int:
    """Відсоток пакетів зі збережених налаштувань; старий параметр 1/N (packet_display_divisor) переводиться у %."""
    if settings.get("packet_display_percent") is not None:
        value = settings.get("packet_display_percent")
    elif settings.get("packet_display_divisor") is not None:
        value = 100 // max(1, int(settings.get("packet_display_divisor")))
    else:
        value = MAX_PERCENT
    return max(MIN_PERCENT, min(MAX_PERCENT, int(value)))


def _tier_of(node_type: NodeType) -> int:
    """Ярус вузла: 0 Інтернет, 1 Хопи, 2 Роутер, 3 LAN-пристрої."""
    return {NodeType.INTERNET: 0, NodeType.HOP: 1, NodeType.ROUTER: 2}.get(node_type, 3)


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
        return "{:.0f}{}".format(bps / 1e9, pgettext("short unit", "Gbit"))
    if bps >= 1e6:
        return "{:.0f}{}".format(bps / 1e6, pgettext("short unit", "Mbit"))
    if bps >= 1e3:
        return "{:.0f}{}".format(bps / 1e3, pgettext("short unit", "Kbit"))
    return "{:.0f}{}".format(bps, pgettext("short unit", "b"))
