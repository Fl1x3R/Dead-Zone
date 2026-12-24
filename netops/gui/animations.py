"""
gui/animations.py
=================
Спільні примітиви анімацій застосунку. Тут лише те, що використовується в кількох місцях:

- пом'якшення (функції ease_out, ease_in, smoothstep) - для власного малювання кадрів;
- tween(...)         - створення QVariantAnimation з одним обробником значення (замість 10 однакових блоків);
- fade_out(...)      - затухання віджета через QGraphicsOpacityEffect;
- BlurFadeEffect     - розмиття з прозорістю (один клас для меню, інсталятора й екрана першого запуску);
- MorphText          - побуквене перетікання напису між двома текстами;
- PulseButton        - головна кнопка, що пульсує, поки від користувача чекають натискання;
- LiquidToggle       - перемикач «рідинною краплею» між двома варіантами (мови).

Додавання нової анімації: якщо це просто зміна числа в часі - tween(); якщо це малювання -
переважно власний віджет із paintEvent, що бере пом'якшення звідси. Не створювати нову копію
пом'якшення чи ефекту в модулі екрана - додавати сюди.
"""
from __future__ import annotations

import math
import random
from typing import Callable, Optional, Sequence

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsBlurEffect, QGraphicsOpacityEffect, QPushButton, QSizePolicy, QWidget,
)

from netops.gui.theme import Colors, Fonts

ACCENT = "#8A0F0F"

# ---------------------------------------------------------------------------
# Пом'якшення (для власних кадрів; для QVariantAnimation - QEasingCurve)
# ---------------------------------------------------------------------------


def ease_out(t: float) -> float:
    """Кубічне гальмування: швидко на початку, м'яко в кінці."""
    return 1.0 - (1.0 - t) ** 3


def ease_in(t: float) -> float:
    """Кубічне пришвидшення в першій половині, гальмування в другій (InOutCubic)."""
    return t ** 3 if t < 0.5 else 1.0 - (-2.0 * t + 2.0) ** 3 / 2.0


def smoothstep(t: float) -> float:
    """Гладка S-подібна крива 0..1 (як ease-in-out у CSS)."""
    return t * t * (3.0 - 2.0 * t)


# ---------------------------------------------------------------------------
# Загальна фабрика аніматора
# ---------------------------------------------------------------------------


def tween(
    owner: QWidget,
    duration_ms: int,
    on_value: Callable[[float], None],
    easing: QEasingCurve.Type = QEasingCurve.Type.Linear,
    on_finished: Optional[Callable[[], None]] = None,
    start: float = 0.0,
    end: float = 1.0,
) -> QVariantAnimation:
    """Створити анімацію числа від start до end. Не запускає її: викликайте .start() сам.
    on_value(float) отримує кожен кадр; on_finished - коли анімація завершилась."""
    anim = QVariantAnimation(owner)
    anim.setDuration(duration_ms)
    anim.setStartValue(start)
    anim.setEndValue(end)
    anim.setEasingCurve(easing)
    anim.valueChanged.connect(lambda v: on_value(float(v)))
    if on_finished is not None:
        anim.finished.connect(on_finished)
    return anim


def fade_out(widget: QWidget, duration_ms: int, on_finished: Optional[Callable[[], None]] = None) -> QPropertyAnimation:
    """Плавно зробити віджет прозорим (через QGraphicsOpacityEffect). Запускається одразу."""
    effect = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)
    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration_ms)
    anim.setStartValue(1.0)
    anim.setEndValue(0.0)
    if on_finished is not None:
        anim.finished.connect(on_finished)
    anim.start()
    return anim


class BlurFadeEffect(QGraphicsBlurEffect):
    """Розмиття + прозорість в одному ефекті. hint: AnimationHint (швидко, для анімацій) або
    QualityHint (чітко, для статичного кадру)."""

    def __init__(self, hint=QGraphicsBlurEffect.BlurHint.AnimationHint) -> None:
        super().__init__()
        self._opacity = 1.0
        self.setBlurHints(hint)

    def set_state(self, radius: float, opacity: float) -> None:
        self._opacity = opacity
        self.setBlurRadius(radius)
        self.setEnabled(radius > 0.05 or opacity < 0.999)   # у спокої ефект вимкнений
        self.update()

    def draw(self, painter: QPainter) -> None:
        painter.save()
        painter.setOpacity(self._opacity)
        super().draw(painter)
        painter.restore()


# ---------------------------------------------------------------------------
# Побуквене перетікання тексту
# ---------------------------------------------------------------------------

_TITLE_MS = 600   # тривалість перетікання літер заголовка (та сама, що й у краплі)


class MorphText(QWidget):
    """Текст, літери якого «перетікають» зі старого напису в новий (хвиля зліва направо)."""

    def __init__(self, text: str, font: QFont, color: str, parent=None) -> None:
        super().__init__(parent)
        self._old = text
        self._text = text
        self._t = 1.0
        self._color = QColor(color)
        self._font = QFont(font)   # окремо: таблиця стилів діалогу перебиває setFont віджета
        self.setMinimumHeight(int(QFontMetricsF(font).height() * 1.9))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._anim = tween(self, _TITLE_MS, self._set_t, QEasingCurve.Type.Linear)

    def text(self) -> str:
        return self._text

    def setText(self, text: str, animate: bool = True) -> None:
        if text == self._text:
            return
        self._old, self._text = self._text, text
        self._anim.stop()
        if animate and self.isVisible():
            self._t = 0.0
            self._anim.start()
        else:
            self._t = 1.0
        self.update()

    def _set_t(self, value: float) -> None:
        self._t = value
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setFont(self._font)
        if self._t >= 1.0:
            painter.setPen(self._color)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._text)
            return
        self._draw_letters(painter, self._old, outgoing=True)
        self._draw_letters(painter, self._text, outgoing=False)

    def _draw_letters(self, painter: QPainter, text: str, outgoing: bool) -> None:
        metrics = QFontMetricsF(self._font)
        total = metrics.horizontalAdvance(text)
        x = (self.width() - total) / 2
        baseline = self.height() / 2 + (metrics.ascent() - metrics.descent()) / 2
        count = max(1, len(text) - 1)
        for i, char in enumerate(text):
            local = max(0.0, min(1.0, self._t * 1.6 - 0.6 * i / count))   # хвиля по літерах
            eased = ease_out(local)
            color = QColor(self._color)
            color.setAlphaF((1.0 - eased) if outgoing else eased)
            painter.setPen(color)
            dy = -14.0 * eased if outgoing else 14.0 * (1.0 - eased)
            painter.drawText(QPoint(int(x), int(baseline + dy)), char)
            x += metrics.horizontalAdvance(char)


# ---------------------------------------------------------------------------
# Кнопка, що пульсує
# ---------------------------------------------------------------------------

PULSE_MS = 1400          # один удар: темний - яскравий - темний


class PulseButton(QPushButton):
    """Звичайна кнопка зі стилем застосунку; set_pulsing(True) вмикає плавну зміну яскравості фону.
    Анімація йде, лише поки кнопку видно: на схованій сторінці вона не витрачає процесор."""

    _BRIGHT = QColor("#d63a3a")

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self._pulsing = False
        self._level = 0.0                 # 0 - звичайний колір, 1 - найяскравіший
        self._anim = tween(self, PULSE_MS, self._set_phase)
        self._anim.setLoopCount(-1)

    def is_pulsing(self) -> bool:
        return self._pulsing

    def set_pulsing(self, on: bool) -> None:
        if on == self._pulsing:
            return
        self._pulsing = on
        self._sync()

    def _sync(self) -> None:
        if self._pulsing and self.isVisible():
            self._anim.start()
        else:
            self._anim.stop()
            self._level = 0.0
            self.update()

    def _set_phase(self, t: float) -> None:
        self._level = (1.0 - math.cos(2.0 * math.pi * t)) / 2.0
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._sync()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._level <= 0.0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = QColor(ACCENT)
        for channel in ("Red", "Green", "Blue"):
            low, high = getattr(fill, channel.lower())(), getattr(self._BRIGHT, channel.lower())()
            getattr(fill, "set" + channel)(round(low + (high - low) * self._level))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(self.rect()), 6.0, 6.0)     # радіус кнопок застосунку
        painter.setFont(self.font())
        painter.setPen(QColor(Colors.TEXT_PRIMARY))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


# ---------------------------------------------------------------------------
# Рідинний перемикач (крапля між двома варіантами)
# ---------------------------------------------------------------------------

MORPH_MS = 600           # тривалість переходу краплі
SPLASH_ROOM = 56         # місце над і під кнопками для крапель, що розлітаються
_DROPLETS = 30


def _droplet_specs() -> tuple:
    """Параметри крапель (сталі між запусками): більшість відривається від хвоста, решта бризкає вперед."""
    rng = random.Random(11)
    specs = []
    for i in range(_DROPLETS):
        splash = i % 4 == 3                                    # кожна четверта - бризка переднього краю
        birth = rng.uniform(0.40, 0.66) if splash else rng.uniform(0.04, 0.60)
        specs.append((
            splash,
            birth,
            min(rng.uniform(0.28, 0.46), 1.0 - birth),         # життя: усі зникають до кінця переходу
            rng.uniform(0.80, 1.0) if splash else rng.uniform(0.02, 0.62),   # місце вздовж краплі від хвоста
            -1.0 if i % 2 else 1.0,                            # вгору чи вниз
            rng.uniform(8.0, 28.0),                            # розтікання по вертикалі
            rng.uniform(6.0, 42.0),                            # знесення по горизонталі
            rng.uniform(1.8, 5.6),                             # радіус
        ))
    return tuple(specs)


_DROPLET_SPECS = _droplet_specs()


class LiquidToggle(QWidget):
    """Перемикач з двох варіантів: вибір «перетікає» з одного в інший, як крапля рідини.
    options: [(код, назва)] - рівно два варіанти: лівий і правий.
    Код "" означає, що не вибрано жодного (активна мова - з іншого списку): краплі немає."""

    selected = Signal(str)

    _GAP = 86.0          # простір між кнопками, де тягнеться «рідина»
    _HEIGHT = 54.0

    def __init__(self, options: Sequence[tuple[str, str]], current: str, parent=None) -> None:
        super().__init__(parent)
        if len(options) != 2:
            raise ValueError("LiquidToggle needs exactly two options")
        self._options = tuple(options)
        self._code = current if current in dict(self._options) else ""
        self._to_right = self._code == self._options[1][0]
        self._t = 1.0     # 1.0 - крапля стоїть на вибраному варіанті
        self._fill = QColor(ACCENT)
        self.setMinimumSize(QSize(460, int(self._HEIGHT) + SPLASH_ROOM))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._anim = tween(self, MORPH_MS, self._set_t, QEasingCurve.Type.Linear)

    def code(self) -> str:
        return self._code

    def select(self, code: str, animate: bool = True) -> None:
        """Вибрати варіант (без сигналу)."""
        if code == self._code:
            return
        if code not in dict(self._options):
            code, animate = "", False
        self._code = code
        self._to_right = code == self._options[1][0]
        self._anim.stop()
        if animate and self.isVisible():
            self._t = 0.0
            self._anim.start()
        else:
            self._t = 1.0
        self.update()

    def play_in(self) -> None:
        """Відтворити перехід від протилежного варіанта до вибраного (наприклад, під час відкриття сторінки)."""
        self._anim.stop()
        if self.isVisible():
            self._t = 0.0
            self._anim.start()
        else:
            self._t = 1.0
        self.update()

    def _set_t(self, value: float) -> None:
        self._t = value
        self.update()

    def _slots(self) -> tuple:
        width = (self.width() - self._GAP) / 2
        top = (self.height() - self._HEIGHT) / 2
        left = QRectF(1, top, width - 2, self._HEIGHT)
        right = QRectF(width + self._GAP + 1, top, width - 2, self._HEIGHT)
        return left, right

    def blob_span(self, t: Optional[float] = None) -> tuple:
        """Лівий і правий краї краплі: передній край випереджає, задній наздоганяє (звідси розтягування)."""
        left, right = self._slots()
        t = self._t if t is None else t
        lead, trail = ease_out(t), ease_in(t)
        if self._to_right:
            x1 = left.left() + (right.left() - left.left()) * trail
            x2 = left.right() + (right.right() - left.right()) * lead
        else:
            x1 = right.left() + (left.left() - right.left()) * lead
            x2 = right.right() + (left.right() - right.right()) * trail
        return x1, x2

    def _blob_path(self) -> QPainterPath:
        left, _right = self._slots()
        x1, x2 = self.blob_span()
        top, bottom, r = left.top(), left.bottom(), 14.0
        stretch = max(0.0, min(1.0, ((x2 - x1) - left.width()) / (left.width() + self._GAP)))
        neck = self._HEIGHT * 0.40 * stretch            # що довша крапля, то тонша «шийка»
        path = QPainterPath()
        path.moveTo(x1 + r, top)
        span = x2 - x1
        path.cubicTo(x1 + span * 0.36, top + neck, x1 + span * 0.64, top + neck, x2 - r, top)
        path.quadTo(x2, top, x2, top + r)
        path.lineTo(x2, bottom - r)
        path.quadTo(x2, bottom, x2 - r, bottom)
        path.cubicTo(x1 + span * 0.64, bottom - neck, x1 + span * 0.36, bottom - neck, x1 + r, bottom)
        path.quadTo(x1, bottom, x1, bottom - r)
        path.lineTo(x1, top + r)
        path.quadTo(x1, top, x1 + r, top)
        path.closeSubpath()
        return path

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, right = self._slots()
        painter.setPen(QPen(QColor(Colors.BORDER), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(left, 14, 14)
        painter.drawRoundedRect(right, 14, 14)

        blob = self._blob_path() if self._code else QPainterPath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._fill)
        painter.drawPath(blob)
        if self._code:
            self._paint_droplets(painter)

        # Назви: приглушені поза краплею, яскраві всередині (колір «перетікає» разом із нею)
        painter.setFont(QFont(Fonts.BODY, 12, QFont.Weight.Bold))
        for rect, (_code, name) in zip((left, right), self._options):
            painter.setClipping(False)
            painter.setPen(QColor(Colors.TEXT_DIM))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, name)
            painter.setClipPath(blob)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, name)
        painter.setClipping(False)

    def droplets(self) -> list:
        """Видимі зараз краплі: (x, y, радіус, непрозорість). Кожна відривається від краю й розтікається."""
        direction = 1.0 if self._to_right else -1.0
        center_y = self.height() / 2
        edge = self._HEIGHT / 2 - 6
        result = []
        for splash, birth, life, along, side, spread, drift, size in _DROPLET_SPECS:
            age = (self._t - birth) / life
            if not 0.0 < age < 1.0:
                continue
            x1, x2 = self.blob_span(birth)              # звідки крапля відірвалась
            tail, head = (x1, x2) if self._to_right else (x2, x1)
            moved = ease_out(age)
            x = tail + (head - tail) * along + (direction if splash else -direction) * drift * moved
            y = center_y + side * (edge + spread * moved)
            radius = size * (1.0 - 0.7 * age)
            x = min(max(x, radius), self.width() - radius)
            result.append((x, y, radius, 1.0 - age * age))
        return result

    def _paint_droplets(self, painter: QPainter) -> None:
        for x, y, radius, opacity in self.droplets():
            color = QColor(self._fill)
            color.setAlphaF(opacity)
            painter.setBrush(color)
            painter.drawEllipse(QRectF(x - radius, y - radius, 2 * radius, 2 * radius))

    def mousePressEvent(self, event) -> None:
        code = self._options[0 if event.position().x() < self.width() / 2 else 1][0]
        self._choose(code)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Left:
            self._choose(self._options[0][0])
        elif event.key() == Qt.Key.Key_Right:
            self._choose(self._options[1][0])
        else:
            super().keyPressEvent(event)

    def _choose(self, code: str) -> None:
        if code != self._code:
            self.select(code)
            self.selected.emit(code)
