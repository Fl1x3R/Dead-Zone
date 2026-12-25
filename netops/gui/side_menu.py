"""
Виїзне бокове меню: панель із пружним краєм, пункти якого розтискаються один за одним,
і кнопка, риски якої складаються в хрестик.
"""

from __future__ import annotations

import math
from typing import List, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPointF,
    QRectF,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from netops.gui.animations import clamp01, ease_out, tween


class BurgerButton(QPushButton):
    """Три риски, які морфляться в хрестик (і назад)."""

    LINE_W = 22          # довжина риски
    THICK = 2.6          # товщина
    GAP = 7              # відстань між рисками
    MORPH_MS = 480       # тривалість морфінгу

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        color: str = "#969696",
        active_color: str = "#8A0F0F",
    ) -> None:
        super().__init__(parent)
        self._c1 = QColor(color)
        self._c2 = QColor(active_color)
        self._t = 0.0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFlat(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet("background: transparent; border: none;")

        # легке «пружинення» (OutBack)
        self._anim = tween(self, self.MORPH_MS, self._on_value, QEasingCurve.Type.OutBack)

    def set_open(self, on: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._t)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def _on_value(self, v) -> None:
        self._t = float(v)
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        t = self._t
        k = max(0.0, min(1.0, t))                      # для кольору і прозорості
        col = QColor(
            int(self._c1.red() + (self._c2.red() - self._c1.red()) * k),
            int(self._c1.green() + (self._c2.green() - self._c1.green()) * k),
            int(self._c1.blue() + (self._c2.blue() - self._c1.blue()) * k),
        )
        pen = QPen(col, self.THICK, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)

        cx, cy = self.width() / 2, self.height() / 2
        half = self.LINE_W / 2 * (1 - 0.3 * math.sin(math.pi * k))   # посеред морфу риски стиснуті

        # верхня риска: з'їжджає в центр і повертається на +45°
        p.save()
        p.translate(cx, cy - self.GAP * (1 - t))
        p.rotate(45 * t)
        p.drawLine(QPointF(-half, 0), QPointF(half, 0))
        p.restore()

        # середня риска: стискається й зникає
        mid = max(0.0, 1 - k)
        if mid > 0:
            c = QColor(col)
            c.setAlphaF(mid)
            p.setPen(QPen(c, self.THICK, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx - half * mid, cy), QPointF(cx + half * mid, cy))
            p.setPen(pen)

        # нижня риска: з'їжджає в центр і повертається на -45°
        p.save()
        p.translate(cx, cy + self.GAP * (1 - t))
        p.rotate(-45 * t)
        p.drawLine(QPointF(-half, 0), QPointF(half, 0))
        p.restore()


class MenuItem(QPushButton):
    """Пункт меню: під мишкою розтискається, а решта пунктів тим часом трохи стискається."""

    HOVER_SCALE = 0.10     # на скільки розтискається текст під мишкою
    DIM_SCALE = 0.05       # на скільки стискається, коли наведено на інший пункт
    HIDDEN_SCALE = 0.30    # на скільки стиснутий до появи
    HOVER_MS = 220         # швидкість hover-анімації
    DIM_OPACITY = 0.45     # наскільки тьмяніє (0.45 = -45%)

    def __init__(self, text: str, index: int = 0, accent: str = "#8A0F0F") -> None:
        super().__init__()
        self._text = text.upper()
        self._index = index
        self._accent = QColor(accent)
        self._hover = 0.0     # 0..1 — наведено на цей пункт
        self._dim = 0.0       # 0..1 — наведено на інший пункт
        self._reveal = 0.0    # 0..1 — поява при відкритті меню

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(46)
        self.setFlat(True)

        self._font = QFont("Montserrat", 11, QFont.Weight.Bold)

        self._hover_anim = self._make_anim("_hover")
        self._dim_anim = self._make_anim("_dim")

    def _make_anim(self, attr: str) -> QVariantAnimation:
        def on_value(v: float) -> None:
            setattr(self, attr, v)
            self.update()
        return tween(self, self.HOVER_MS, on_value, QEasingCurve.Type.OutCubic)

    @staticmethod
    def _go(anim: QVariantAnimation, current: float, target: float) -> None:
        anim.stop()
        anim.setStartValue(current)
        anim.setEndValue(float(target))
        anim.start()

    # --- керування станом ---
    def set_hover(self, on: bool) -> None:
        self._go(self._hover_anim, self._hover, 1.0 if on else 0.0)

    def set_dim(self, on: bool) -> None:
        self._go(self._dim_anim, self._dim, 1.0 if on else 0.0)

    def set_reveal(self, p: float) -> None:
        self._reveal = p
        self.update()

    # --- малювання ---
    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        w, h, t = self.width(), self.height(), self._hover
        opacity = self._reveal * (1 - self.DIM_OPACITY * self._dim)
        if opacity <= 0:
            return
        p.setOpacity(opacity)

        if t > 0:
            bg = QColor("#2e2f33")
            bg.setAlphaF(t)
            p.fillRect(QRectF(0, 0, w, h), bg)

        bar = QColor(self._accent)
        bar.setAlphaF(t)
        bh = h * (0.3 + 0.7 * t)
        p.fillRect(QRectF(0, (h - bh) / 2, 4, bh), bar)

        c = 0xC8 + (0xFF - 0xC8) * t
        p.setPen(QColor(int(c), int(c), int(c)))
        p.setFont(self._font)

        s = 1 + self.HOVER_SCALE * t - self.DIM_SCALE * self._dim
        p.translate(18, h / 2)       # масштаб - від лівого краю тексту
        p.scale(s * (1 - self.HIDDEN_SCALE * (1 - self._reveal)), s)
        p.drawText(QRectF(0, -h / 2, w, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
                   | Qt.AlignmentFlag.AlignAbsolute, self._text)   # AlignAbsolute: у RTL не дзеркалиться


class SideMenu(QWidget):
    """Цей віджет малює лише фон з пружною межею і ігнорує миш.
    Пункти меню живуть в окремому self._content поверх нього."""

    item_clicked = Signal(int)
    open_changed = Signal(bool)    # True — меню відкривається, False — закривається

    # --- шухляда ---
    PANEL_W = 270       # ширина меню
    EXTRA = 60          # запас справа під випинання межі
    MAX_BULGE = 40      # наскільки сильно випинається край посеред дороги
    OPEN_MS = 620
    CLOSE_MS = 620
    EDGE_COLOR = "#969696"

    # --- поява пунктів ---
    STAGGER = 50        # мс затримки між пунктами
    ITEM_DUR = 420      # мс на появу одного пункту
    START_DELAY = 120   # мс після початку виїзду меню

    def __init__(
        self,
        parent: QWidget,
        items: List[str],
        top: int = 0,
        bg: str = "#232427",
        accent: str = "#8A0F0F",
    ) -> None:
        super().__init__(parent)
        self._bg, self._top = QColor(bg), top
        self._open, self._t, self._bulge = False, 0.0, 0.0
        self._items: List[MenuItem] = []

        # фон не перехоплює миш (дітей у нього немає)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        # шар з пунктами: окремий віджет поверх фону
        self._content = QWidget(parent)
        lay = QVBoxLayout(self._content)
        lay.setContentsMargins(0, 24, 0, 24)
        lay.setSpacing(0)

        logo = QLabel("DEAD ZONE")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setStyleSheet(f"color:{accent}; font:bold 20px; padding:20px 0 30px 0; background:transparent;")
        lay.addWidget(logo)

        for idx, name in enumerate(items):
            it = MenuItem(name, idx, accent=accent)
            it.clicked.connect(lambda _=False, i=idx: (self.item_clicked.emit(i), self.close_menu()))
            it.installEventFilter(self)
            lay.addWidget(it)
            self._items.append(it)
        lay.addStretch()

        # анімація шухляди (тривалість, криву й межі задає _run)
        self._anim = tween(self, 1, self._apply, on_finished=self._on_finished)

        # анімація появи пунктів: час у мс, від 0 до total
        total = self.START_DELAY + self.STAGGER * (len(self._items) - 1) + self.ITEM_DUR
        self._reveal = tween(self, total, self._apply_reveal, end=float(total))
        self._apply_reveal(0.0)

        parent.installEventFilter(self)
        self._relayout()
        self._apply(0.0)
        self._set_visible(False)

    @property
    def is_open(self) -> bool:
        return self._open

    def set_hints(self, texts: List[str]) -> None:
        """Пояснення пунктів меню (видно з лівим Ctrl)."""
        for item, text in zip(self._items, texts):
            item.setToolTip(text)

    def set_active_index(self, idx: int) -> None:
        pass

    # --- публічне API ---
    def toggle(self) -> None:
        self.close_menu() if self._open else self.open_menu()

    def open_menu(self) -> None:
        self._open = True
        self.open_changed.emit(True)
        self._hover_item(None)
        if self._t <= 0.0:           # перервали закриття - пункти вже на місці, їх не ховати
            self._reveal.stop()
            self._apply_reveal(0.0)
            self._reveal.start()
        self._set_visible(True)
        self._run(1.0, self.OPEN_MS, QEasingCurve.Type.OutQuart)

    def close_menu(self) -> None:
        if not self._open:
            return
        self._open = False
        self.open_changed.emit(False)
        self._run(0.0, self.CLOSE_MS, QEasingCurve.Type.InOutCubic)

    def _set_visible(self, on: bool) -> None:
        self.setVisible(on)
        self._content.setVisible(on)
        if on:
            self.raise_()
            self._content.raise_()

    # --- анімація шухляди ---
    def _run(self, end: float, ms: int, curve: QEasingCurve.Type) -> None:
        start = self._t                  # нова крива одразу перераховує значення - запам'ятати до неї
        self._anim.stop()
        self._anim.setEasingCurve(curve)
        self._anim.setStartValue(start)
        self._anim.setEndValue(end)
        self._anim.setDuration(ms)
        self._anim.start()

    def _apply(self, v) -> None:
        # Положення залежить лише від v, тому напрямок можна змінити посеред дороги без стрибка
        self._t = v = float(v)
        full = self.PANEL_W + self.EXTRA
        self._bulge = self.MAX_BULGE * 4 * v * (1 - v) / 2
        x = round((v - 1) * full)
        self.move(x, self._top)
        self._content.move(x, self._top)
        self.update()

    def _on_finished(self) -> None:
        if not self._open:
            self._set_visible(False)

    # --- поява пунктів ---
    def _apply_reveal(self, ms) -> None:
        ms = float(ms)
        for i, it in enumerate(self._items):
            p = (ms - self.START_DELAY - i * self.STAGGER) / self.ITEM_DUR
            it.set_reveal(ease_out(clamp01(p)))

    # --- hover: розтиснути один, стиснути інші ---
    def _hover_item(self, hovered: Optional[MenuItem]) -> None:
        for it in self._items:
            if hovered is None:
                it.set_hover(False)
                it.set_dim(False)
            else:
                it.set_hover(it is hovered)
                it.set_dim(it is not hovered)

    # --- малювання фону ---
    def paintEvent(self, _) -> None:
        w, h, b = self.PANEL_W, self.height(), self._bulge
        path = QPainterPath()
        path.moveTo(0, 0)
        path.lineTo(w, 0)
        path.quadTo(w + 2 * b, h / 2, w, h)   # права межа-крива
        path.lineTo(0, h)
        path.closeSubpath()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillPath(path, self._bg)
        # тонка лінія по правому краю відділяє меню від вмісту вікна
        edge = QPainterPath()
        edge.moveTo(w - 0.5, 0)
        edge.quadTo(w - 0.5 + 2 * b, h / 2, w - 0.5, h)
        p.setPen(QPen(QColor(self.EDGE_COLOR), 1))
        p.drawPath(edge)

    # --- розмір під вікно ---
    def _relayout(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        h = parent.height() - self._top
        self.resize(self.PANEL_W + self.EXTRA, h)
        self._content.resize(self.PANEL_W - 3, h)      # шар пунктів не накриває лінію по краю

    def eventFilter(self, obj, e: QEvent) -> bool:
        if obj is self.parentWidget() and e.type() == QEvent.Type.Resize:
            self._relayout()
        elif obj in self._items:
            if e.type() == QEvent.Type.Enter:
                self._hover_item(obj)
            elif e.type() == QEvent.Type.Leave:
                self._hover_item(None)
        return super().eventFilter(obj, e)
