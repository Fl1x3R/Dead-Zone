"""
Animated slide drawer menu with elastic boundary, blur-fade staggered reveal,
and morphing burger/close button.
Ported from rer.py for Deadzone GUI.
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
    QGraphicsBlurEffect,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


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

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(self.MORPH_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.OutBack)   # легке «пружинення»
        self._anim.valueChanged.connect(self._on_value)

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
        half = self.LINE_W / 2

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


class BlurFadeEffect(QGraphicsBlurEffect):
    """Розмиття + прозорість: і для появи меню, і для приглушення сусідів."""

    def __init__(self) -> None:
        super().__init__()
        self._opacity = 1.0
        self.setBlurHints(QGraphicsBlurEffect.BlurHint.AnimationHint)

    def set_state(self, radius: float, opacity: float) -> None:
        self._opacity = opacity
        self.setBlurRadius(radius)
        self.setEnabled(radius > 0.05 or opacity < 0.999)  # у спокої ефект вимкнений
        self.update()

    def draw(self, painter: QPainter) -> None:
        painter.save()
        painter.setOpacity(self._opacity)
        super().draw(painter)
        painter.restore()


class MenuItem(QPushButton):
    """Пункт меню: hover-збільшення + розмиття, коли наведено на інший пункт."""

    HOVER_SCALE = 0.18     # на скільки збільшується текст (0.18 = +18%)
    HOVER_MS = 220         # швидкість hover-анімації
    MAX_BLUR = 12          # розмиття при появі меню, px
    DIM_BLUR = 5           # розмиття, коли наведено на інший пункт, px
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

        self._fx = BlurFadeEffect()
        self.setGraphicsEffect(self._fx)

        self._hover_anim = self._make_anim("_hover", repaint=True)
        self._dim_anim = self._make_anim("_dim", repaint=False)
        self._update_effect()

    @property
    def item_index(self) -> int:
        return self._index

    def set_active(self, on: bool) -> None:
        pass

    def _make_anim(self, attr: str, repaint: bool) -> QVariantAnimation:
        a = QVariantAnimation(self)
        a.setDuration(self.HOVER_MS)
        a.setEasingCurve(QEasingCurve.Type.OutCubic)

        def on_value(v) -> None:
            setattr(self, attr, float(v))
            self._update_effect()
            if repaint:
                self.update()
        a.valueChanged.connect(on_value)
        return a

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
        self._update_effect()

    def _update_effect(self) -> None:
        radius = self.MAX_BLUR * (1 - self._reveal) + self.DIM_BLUR * self._dim
        opacity = self._reveal * (1 - self.DIM_OPACITY * self._dim)
        self._fx.set_state(radius, opacity)

    # --- малювання ---
    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        w, h, t = self.width(), self.height(), self._hover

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

        s = 1 + self.HOVER_SCALE * t
        p.translate(18, h / 2)       # збільшуємо від лівого краю тексту
        p.scale(s, s)
        p.drawText(QRectF(0, -h / 2, w, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._text)


class SideMenu(QWidget):
    """Цей віджет малює лише фон з пружною межею і ігнорує миш.
    Пункти меню живуть в окремому self._content поверх нього."""

    item_clicked = Signal(int)
    open_changed = Signal(bool)    # True — меню відкривається, False — закривається

    # --- шухляда ---
    PANEL_W = 270       # ширина меню
    EXTRA = 110         # запас справа під випинання межі
    MAX_BULGE = 70      # наскільки сильно випинається край

    # --- поява пунктів ---
    STAGGER = 110       # мс затримки між пунктами
    ITEM_DUR = 450      # мс на появу одного пункту
    START_DELAY = 250   # мс після початку виїзду меню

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

        # криві плавності
        self._out_cubic = QEasingCurve(QEasingCurve.Type.OutCubic)
        self._inout_cubic = QEasingCurve(QEasingCurve.Type.InOutCubic)
        self._elastic = QEasingCurve(QEasingCurve.Type.OutElastic)
        self._elastic.setPeriod(0.5)       # менше/більше пружинних коливань
        self._elastic.setAmplitude(1.0)

        # анімація шухляди
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._apply)
        self._anim.finished.connect(self._on_finished)

        # анімація появи пунктів
        total = self.START_DELAY + self.STAGGER * (len(self._items) - 1) + self.ITEM_DUR
        self._reveal = QVariantAnimation(self)
        self._reveal.setStartValue(0.0)
        self._reveal.setEndValue(float(total))
        self._reveal.setDuration(total)
        self._reveal.valueChanged.connect(self._apply_reveal)
        self._apply_reveal(0.0)

        parent.installEventFilter(self)
        self._relayout()
        self._apply(0.0)
        self._set_visible(False)

    @property
    def is_open(self) -> bool:
        return self._open

    def set_active_index(self, idx: int) -> None:
        pass

    # --- публічне API ---
    def toggle(self) -> None:
        self.close_menu() if self._open else self.open_menu()

    def open_menu(self) -> None:
        self._open = True
        self.open_changed.emit(True)
        self._reveal.stop()
        self._apply_reveal(0.0)      # усі пункти знову розмиті й прозорі
        self._hover_item(None)
        self._set_visible(True)
        self._run(1.0, 1000)
        self._reveal.start()

    def close_menu(self) -> None:
        if not self._open:
            return
        self._open = False
        self.open_changed.emit(False)
        self._run(0.0, 420)

    def _set_visible(self, on: bool) -> None:
        self.setVisible(on)
        self._content.setVisible(on)
        if on:
            self.raise_()
            self._content.raise_()

    # --- анімація шухляди ---
    def _run(self, end: float, ms: int) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._t)
        self._anim.setEndValue(end)
        self._anim.setDuration(ms)
        self._anim.start()

    def _apply(self, v) -> None:
        v = float(v)
        self._t = v
        full = self.PANEL_W + self.EXTRA
        if self._open:   # виїзд: пружна межа
            slide = self._out_cubic.valueForProgress(v)
            self._bulge = self.MAX_BULGE * (1 - self._elastic.valueForProgress(v))
        else:            # заїзд: межа трохи «тягнеться»
            slide = self._inout_cubic.valueForProgress(v)
            self._bulge = 35 * math.sin(math.pi * v)
        x = int(-full + slide * full)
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
            p = max(0.0, min(1.0, p))
            it.set_reveal(self._out_cubic.valueForProgress(p))

    # --- hover: збільшити один, розмити інші ---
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

    # --- розмір під вікно ---
    def _relayout(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        h = parent.height() - self._top
        self.resize(self.PANEL_W + self.EXTRA, h)
        self._content.resize(self.PANEL_W, h)

    def eventFilter(self, obj, e: QEvent) -> bool:
        if obj is self.parentWidget() and e.type() == QEvent.Type.Resize:
            self._relayout()
        elif obj in self._items:
            if e.type() == QEvent.Type.Enter:
                self._hover_item(obj)
            elif e.type() == QEvent.Type.Leave:
                self._hover_item(None)
        return super().eventFilter(obj, e)
