"""
gui/animations.py
=================
Спільний рух застосунку. Усе в одному стилі - стискання й розтискання: старе стискається й гасне,
нове розтискається на його місці, а рухомі позначки розтягуються в дорозі й стискаються, коли прибули.

- пом'якшення (ease_out, ease_in, smoothstep) - для власного малювання кадрів;
- tween(...)          - створення QVariantAnimation з одним обробником значення;
- SqueezeSpan         - відрізок на двох пружинах (перемикач мов, позначка меню, перемикачі);
- squeeze_change(...) - будь-яка різка зміна віджета (сторінка, мова, розкладка) стає плавною;
- squeeze_out(...)    - прибрати віджет поверх вікна;
- SqueezeTabs, SqueezeStack - вкладки й стопка сторінок з цим переходом;
- glide_scroll(...)   - плавна прокрутка до місця;
- press_squeeze(...)  - кнопка стискається під натиском;
- SqueezeLabel, MorphText - напис, що змінюється стисканням;
- PulseButton         - головна кнопка, що «дихає», поки від користувача чекають натискання;
- LiquidToggle        - перемикач між двома варіантами (мови);
- BlurFadeEffect      - розмиття з прозорістю (вікно інсталятора).

Перехід малюється зі знімків «до» і «після»: справжні віджети під ним не перемальовуються, тому
важка сторінка (графіки) не гальмує рух. Коли віджет не видно, зміна відбувається одразу.
Нову анімацію складати з цих частин; не створювати копію пом'якшення в модулі екрана.
"""
from __future__ import annotations

import math
from typing import Callable, Optional, Sequence

from PySide6.QtCore import (
    QCoreApplication, QEasingCurve, QEvent, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRegion
from PySide6.QtWidgets import (
    QGraphicsBlurEffect, QGraphicsEffect, QLabel, QPushButton, QScrollBar, QSizePolicy, QStackedWidget, QTabWidget,
    QWidget,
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


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def mix(first: QColor, second: QColor, t: float) -> QColor:
    """Колір між двома: 0 - перший, 1 - другий."""
    t = clamp01(t)
    return QColor.fromRgbF(*(a + (b - a) * t for a, b in zip(first.getRgbF(), second.getRgbF())))


# ---------------------------------------------------------------------------
# Пружини
# ---------------------------------------------------------------------------

SPAN_MS = 720            # за цей час обидві пружини відрізка заспокоюються
_LEAD = (0.20, 0.85)     # передній край: (період, с; згасання) - швидкий
_TRAIL = (0.50, 0.62)    # задній наздоганяє й трохи перелітає: відрізок стискається і розтискається


def spring(start: float, speed: float, target: float, t: float, period: float, damping: float) -> tuple:
    """Затухаюча пружина (точний розв'язок, не залежить від частоти кадрів): (значення, швидкість) через t секунд."""
    omega = 2.0 * math.pi / period
    decay, wave = damping * omega, omega * math.sqrt(1.0 - damping * damping)
    a = start - target
    b = (speed + decay * a) / wave
    fade, cos, sin = math.exp(-decay * t), math.cos(wave * t), math.sin(wave * t)
    value = fade * (a * cos + b * sin)
    return target + value, fade * (wave * (b * cos - a * sin)) - decay * value


class SqueezeSpan:
    """Відрізок [a, b], що переїжджає на нове місце: передній край випереджає (розтягування), задній
    перелітає й повертається (стискання). Нову ціль можна дати посеред руху - швидкість зберігається."""

    def __init__(self, a: float = 0.0, b: float = 0.0) -> None:
        self.snap(a, b)

    def snap(self, a: float, b: float) -> None:
        """Стати на місце без руху."""
        self._from = self._to = (a, b)
        self._speed = (0.0, 0.0)

    def go(self, a: float, b: float, t: float = SPAN_MS / 1000) -> None:
        """Рушити до [a, b]; t - скільки секунд триває попередній рух."""
        self._from, self._speed = self._state(t)
        self._to = (a, b)

    def _state(self, t: float) -> tuple:
        if t >= SPAN_MS / 1000:
            return self._to, (0.0, 0.0)
        forward = sum(self._to) >= sum(self._from)
        ends = []
        for i in (0, 1):
            leading = (i == 1) == forward
            value, speed = spring(self._from[i], self._speed[i], self._to[i], t, *(_LEAD if leading else _TRAIL))
            passed = value > self._to[i] if forward else value < self._to[i]
            if leading and passed:                    # передній край упирається в межу, а не вилазить за неї
                value, speed = self._to[i], 0.0
            ends.append((value, speed))
        return (ends[0][0], ends[1][0]), (ends[0][1], ends[1][1])

    def at(self, t: float) -> tuple:
        """Краї через t секунд після go()."""
        return self._state(t)[0]


# ---------------------------------------------------------------------------
# Перехід між двома виглядами віджета
# ---------------------------------------------------------------------------

CHANGE_MS = 420
_DEPTH = 0.08            # на скільки стискається сторінка


def _can_animate(widget: Optional[QWidget]) -> bool:
    return (widget is not None and widget.isVisible() and not widget.window().isMinimized()
            and widget.width() > 1 and widget.height() > 1)


class SqueezeOverlay(QWidget):
    """Шар поверх host на час переходу: знімок «до» стискається й гасне, «після» - розтискається.
    Шар непрозорий, тож під ним нічого не перемальовується; мишу пропускає до справжніх віджетів."""

    def __init__(self, host: QWidget, before: QPixmap, after: QPixmap, ms: int, depth: float,
                 hole: Optional[QWidget], on_finished: Optional[Callable[[], None]]) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._before, self._after, self._depth = before, after, depth
        self._on_finished = on_finished
        self._t = 0.0
        self.setGeometry(host.rect())
        if hole is not None and hole.isVisible():     # цей віджет рухається сам - його видно наживо
            corner = hole.mapTo(host, hole.rect().topLeft())
            self.setMask(QRegion(self.rect()) - QRegion(hole.rect().translated(corner)))
        host.installEventFilter(self)
        self._anim = tween(self, ms, self._set_t, on_finished=self.finish)
        self.show()
        self.raise_()
        self._anim.start()

    def _set_t(self, value: float) -> None:
        self._t = value
        self.update()

    def finish(self) -> None:
        """Прибрати шар і показати справжній віджет (кінець руху, зміна розміру, новий перехід)."""
        if self._before is None:
            return
        self._before = self._after = None
        self._anim.stop()
        self.hide()
        self.deleteLater()
        if self._on_finished is not None:
            self._on_finished()

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Hide):
            self.finish()
        return False

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(Colors.APP_BG))
        if self._before is None:
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        # Нове проступає, поки старе ще видно: без темного провалу посередині
        leaving, coming = clamp01(self._t / 0.5), clamp01((self._t - 0.08) / 0.92)
        if self._depth <= 0.0:                        # без руху: те, що не змінилось, не ворушиться й не блимає
            self._draw(painter, self._before, 1.0, 1.0)
            self._draw(painter, self._after, 1.0, smoothstep(coming))
            return
        self._draw(painter, self._before, 1.0 - self._depth * leaving ** 2, 1.0 - smoothstep(leaving))
        self._draw(painter, self._after, 1.0 - self._depth * (1.0 - coming) ** 4, smoothstep(clamp01(coming / 0.45)))

    def _draw(self, painter: QPainter, picture: QPixmap, scale: float, opacity: float) -> None:
        if opacity <= 0.0:
            return
        painter.save()
        painter.setOpacity(opacity)
        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(scale, scale)
        painter.drawPixmap(QPointF(-self.width() / 2, -self.height() / 2), picture)
        painter.restore()


def _settle_layouts() -> None:
    """Розкладка після зміни рахується відкладено; знімок «після» має бути вже з готовою."""
    for _pass in range(2):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)


def _drop_overlays(host: QWidget) -> None:
    for overlay in host.findChildren(SqueezeOverlay, options=Qt.FindChildOption.FindDirectChildrenOnly):
        overlay.finish()


def squeeze_change(host: QWidget, change: Callable[[], None], ms: int = CHANGE_MS, depth: float = _DEPTH,
                   hole: Optional[QWidget] = None, on_finished: Optional[Callable[[], None]] = None) -> None:
    """Виконати change() одразу, а на екрані показати плавний перехід від старого вигляду host до нового.
    hole - дочірній віджет, який має власну анімацію й лишається видимим наживо.
    depth=0 - без стискання: нове лише проступає поверх старого."""
    if not _can_animate(host):
        change()
        if on_finished is not None:
            on_finished()
        return
    before = host.grab()                  # незавершений перехід теж потрапляє на знімок - рух не перескочить
    _drop_overlays(host)
    change()
    if not _can_animate(host):
        if on_finished is not None:
            on_finished()
        return
    _settle_layouts()
    _drop_overlays(host)                  # change() міг сам запустити перехід усередині
    SqueezeOverlay(host, before, host.grab(), ms, depth, hole, on_finished)


def squeeze_out(widget: QWidget, ms: int, on_finished: Optional[Callable[[], None]] = None) -> None:
    """Прибрати віджет, що лежить поверх батьківського: він стискається, а вміст під ним розтискається."""
    host = widget.parentWidget()
    if host is None:
        widget.hide()
        if on_finished is not None:
            on_finished()
        return
    squeeze_change(host, widget.hide, ms=ms, on_finished=on_finished)


class SqueezeTabs(QTabWidget):
    """QTabWidget, сторінки якого змінюються плавно."""

    def setCurrentIndex(self, index: int) -> None:
        if index == self.currentIndex() or not 0 <= index < self.count():
            return
        squeeze_change(self, lambda: QTabWidget.setCurrentIndex(self, index))

    def setCurrentWidget(self, widget: QWidget) -> None:
        self.setCurrentIndex(self.indexOf(widget))


class SqueezeStack(QStackedWidget):
    """QStackedWidget, сторінки якого змінюються плавно."""

    def setCurrentIndex(self, index: int) -> None:
        if index == self.currentIndex() or not 0 <= index < self.count():
            return
        squeeze_change(self, lambda: QStackedWidget.setCurrentIndex(self, index))

    def setCurrentWidget(self, widget: QWidget) -> None:
        self.setCurrentIndex(self.indexOf(widget))


# ---------------------------------------------------------------------------
# Прокрутка й натискання
# ---------------------------------------------------------------------------


def glide_scroll(bar: QScrollBar, value: int, ms: int = 460,
                 on_finished: Optional[Callable[[], None]] = None) -> Optional[QVariantAnimation]:
    """Плавно прокрутити до value. Якщо користувач тим часом прокрутив сам, рух поступається йому."""
    value = max(bar.minimum(), min(bar.maximum(), value))
    if not _can_animate(bar.window()) or value == bar.value():
        bar.setValue(value)
        if on_finished is not None:
            on_finished()
        return None
    expected = [bar.value()]

    def step(position: float) -> None:
        if bar.value() != expected[0]:
            anim.stop()
            if on_finished is not None:    # stop() сигналу finished не дає
                on_finished()
            return
        bar.setValue(round(position))
        expected[0] = bar.value()

    anim = tween(bar, ms, step, QEasingCurve.Type.InOutCubic, on_finished, float(bar.value()), float(value))
    anim.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)
    return anim


class SqueezeEffect(QGraphicsEffect):
    """Малює віджет стиснутим до середини (стан кнопки під натиском)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.scale = 1.0

    def set_scale(self, value: float) -> None:
        self.scale = value
        self.update()

    def draw(self, painter: QPainter) -> None:
        if self.scale >= 0.9995:
            self.drawSource(painter)
            return
        box = self.sourceBoundingRect()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(box.center())
        painter.scale(self.scale, self.scale)
        painter.translate(-box.center())
        self.drawSource(painter)
        painter.restore()


def press_squeeze(button: QPushButton, scale: float = 0.94) -> None:
    """Кнопка стискається, поки натиснута, і пружно розтискається після відпускання."""
    if button.graphicsEffect() is not None or not button.isEnabled() or not _can_animate(button):
        return
    effect = SqueezeEffect(button)
    button.setGraphicsEffect(effect)
    down = tween(button, 90, effect.set_scale, QEasingCurve.Type.OutCubic, start=1.0, end=scale)
    back = tween(button, 300, effect.set_scale, QEasingCurve.Type.OutBack, start=scale, end=1.0)

    def release() -> None:
        button.released.disconnect(release)
        down.stop()
        back.setStartValue(effect.scale)
        back.start()

    def done() -> None:
        button.setGraphicsEffect(None)
        down.deleteLater()
        back.deleteLater()

    back.finished.connect(done)
    button.released.connect(release)
    down.start()


# ---------------------------------------------------------------------------
# Написи
# ---------------------------------------------------------------------------

_TEXT_MS = 420


def _text_phases(t: float) -> tuple:
    """((масштаб, непрозорість) старого напису, те саме для нового) на кадрі t."""
    leaving, coming = clamp01(t / 0.45), clamp01((t - 0.25) / 0.75)
    return ((1.0 - 0.35 * leaving ** 2, 1.0 - smoothstep(leaving)),
            (1.0 - 0.35 * (1.0 - coming) ** 3, smoothstep(coming)))


class SqueezeLabel(QLabel):
    """QLabel, новий текст якого розтискається від лівого краю на місці старого."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self._old, self._t = text, 1.0
        self._anim = tween(self, _TEXT_MS, self._set_t)

    def setText(self, text: str) -> None:
        if text == self.text():
            return
        self._old = self.text()
        super().setText(text)
        self._anim.stop()
        self._t = 1.0
        if _can_animate(self):
            self._t = 0.0
            self._anim.start()

    def _set_t(self, value: float) -> None:
        self._t = value
        self.update()

    def paintEvent(self, event) -> None:
        if self._t >= 1.0:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        box = QRectF(self.contentsRect())
        for text, (scale, opacity) in zip((self._old, self.text()), _text_phases(self._t)):
            painter.save()
            painter.setOpacity(opacity)
            painter.translate(box.left(), 0)
            painter.scale(scale, 1.0)
            painter.drawText(QRectF(0, box.top(), 4096, box.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute
                             | Qt.AlignmentFlag.AlignVCenter, text)
            painter.restore()


class MorphText(QWidget):
    """Напис посередині: старий текст стискається до центру, новий розтискається. Малюється цілим рядком,
    а не по літерах, тож арабська, гінді й інші злиті письма лишаються правильними."""

    def __init__(self, text: str, font: QFont, color: str, parent=None) -> None:
        super().__init__(parent)
        self._old = text
        self._text = text
        self._t = 1.0
        self._color = QColor(color)
        self._font = QFont(font)   # окремо: таблиця стилів діалогу перебиває setFont віджета
        self.setMinimumHeight(int(QFontMetricsF(font).height() * 1.9))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._anim = tween(self, _TEXT_MS, self._set_t)

    def text(self) -> str:
        return self._text

    def setText(self, text: str, animate: bool = True) -> None:
        if text == self._text:
            return
        self._old, self._text = self._text, text
        self._anim.stop()
        self._t = 1.0
        if animate and self.isVisible():
            self._t = 0.0
            self._anim.start()
        self.update()

    def _set_t(self, value: float) -> None:
        self._t = value
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setFont(self._font)
        painter.setPen(self._color)
        if self._t >= 1.0:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._text)
            return
        box = QRectF(-self.width() / 2, -self.height() / 2, self.width(), self.height())
        for text, (scale, opacity) in zip((self._old, self._text), _text_phases(self._t)):
            painter.save()
            painter.setOpacity(opacity)
            painter.translate(self.width() / 2, self.height() / 2)
            painter.scale(scale, 1.0)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            painter.restore()


# ---------------------------------------------------------------------------
# Кнопка, що дихає
# ---------------------------------------------------------------------------

PULSE_MS = 1400          # один подих: стиснута темна - розтиснута яскрава - стиснута


class PulseButton(QPushButton):
    """Звичайна кнопка зі стилем застосунку; set_pulsing(True) вмикає плавне «дихання» (розмір і яскравість).
    Анімація йде, лише поки кнопку видно: на схованій сторінці вона не витрачає процесор."""

    _BRIGHT = QColor("#d63a3a")
    _INSET = 2.0                          # на стільки px стискається кнопка посеред подиху

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self._pulsing = False
        self._level = 0.0                 # 0 - звичайний вигляд, 1 - найяскравіший
        self._anim = tween(self, PULSE_MS, self._set_phase)
        self._anim.setLoopCount(-1)
        self._settle = tween(self, 260, self._set_level, QEasingCurve.Type.OutCubic)

    def is_pulsing(self) -> bool:
        return self._pulsing

    def set_pulsing(self, on: bool) -> None:
        if on == self._pulsing:
            return
        self._pulsing = on
        self._sync()

    def _sync(self) -> None:
        self._settle.stop()
        if self._pulsing and self.isVisible():
            self._anim.start()
            return
        self._anim.stop()
        if self.isVisible() and self._level > 0.0:        # не гасне різко, а доходить до спокою
            self._settle.setStartValue(self._level)
            self._settle.setEndValue(0.0)
            self._settle.start()
        else:
            self._set_level(0.0)

    def _set_level(self, value: float) -> None:
        self._level = value
        self.update()

    def _set_phase(self, t: float) -> None:
        self._set_level((1.0 - math.cos(2.0 * math.pi * t)) / 2.0)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._sync()

    def paintEvent(self, event) -> None:
        if self._level <= 0.0:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        inset = self._INSET * math.sin(math.pi * self._level)       # 0 у спокої та на вершині подиху
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(mix(QColor(ACCENT), self._BRIGHT, self._level))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(inset, inset, -inset, -inset), 6.0, 6.0)
        painter.setFont(self.font())
        painter.setPen(QColor(Colors.TEXT_PRIMARY))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


# ---------------------------------------------------------------------------
# Перемикач між двома варіантами
# ---------------------------------------------------------------------------

MORPH_MS = SPAN_MS


class LiquidToggle(QWidget):
    """Перемикач з двох варіантів на спільній доріжці. Повзунок стискається під пальцем, розтягується
    в бік вибору, а біля краю стискається й пружно розтискається. Під час руху можна передумати.
    options: [(код, назва)] - рівно два варіанти: лівий і правий.
    Код "" означає, що не вибрано жодного (активна мова - з іншого списку): повзунка немає."""

    selected = Signal(str)

    _HEIGHT = 56.0
    _INSET = 4.0

    def __init__(self, options: Sequence[tuple[str, str]], current: str, parent=None) -> None:
        super().__init__(parent)
        if len(options) != 2:
            raise ValueError("LiquidToggle needs exactly two options")
        self._options = tuple(options)
        self._code = current if current in dict(self._options) else ""
        side = float(self._code == self._options[1][0])
        self._span = SqueezeSpan(side, side)       # краї повзунка: 0 - на лівому варіанті, 1 - на правому
        self._shown = (float(bool(self._code)),) * 2   # видимість повзунка на початку й наприкінці руху
        self._t = 1.0                              # 1.0 - повзунок стоїть на вибраному варіанті
        self._press = 0.0                          # 0..1 - натиснуто
        self._hover = [0.0, 0.0]                   # 0..1 - мишка над варіантом
        self._over = -1
        self.setMinimumSize(QSize(460, int(self._HEIGHT)))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self._keyboard = False                     # рамка фокуса - лише для клавіатури
        self._anim = tween(self, MORPH_MS, self._set_t)
        self._press_anim = tween(self, 160, self._set_press, QEasingCurve.Type.OutCubic)
        self._hover_anim = tween(self, 180, self._set_hover, QEasingCurve.Type.OutCubic)
        self._hover_from = (0.0, 0.0)

    def code(self) -> str:
        return self._code

    # --- стан -------------------------------------------------------------

    def select(self, code: str, animate: bool = True) -> None:
        """Вибрати варіант (без сигналу)."""
        if self._aim(code):
            self._play(animate)

    def _aim(self, code: str) -> bool:
        """Нова ціль повзунка; рух починається з того місця й тієї швидкості, які є зараз."""
        if code not in dict(self._options):
            code = ""
        if code == self._code:
            return False
        shown = self._visibility()
        side = float(code == self._options[1][0])
        if not code:                               # зникає там, де стояв
            self._span.snap(*self._span.at(self._seconds()))
        elif shown <= 0.0:                         # з'являється одразу на своєму місці
            self._span.snap(side, side)
        else:
            self._span.go(side, side, self._seconds())
        self._shown = (shown, float(bool(code)))
        self._code = code
        return True

    def _play(self, animate: bool = True) -> None:
        self._anim.stop()
        self._t = 1.0
        if animate and self.isVisible():
            self._t = 0.0
            self._anim.start()
        self.update()

    def _seconds(self) -> float:
        return self._t * MORPH_MS / 1000

    def _visibility(self) -> float:
        start, end = self._shown
        return start + (end - start) * ease_out(clamp01(self._t * 2.2))

    def _set_t(self, value: float) -> None:
        self._t = value
        self.update()

    def _set_press(self, value: float) -> None:
        self._press = value
        self.update()

    def _set_hover(self, value: float) -> None:
        for i in (0, 1):
            self._hover[i] = self._hover_from[i] + (float(i == self._over) - self._hover_from[i]) * value
        self.update()

    # --- геометрія ----------------------------------------------------------

    def _track(self) -> QRectF:
        return QRectF(0.5, (self.height() - self._HEIGHT) / 2 + 0.5, self.width() - 1.0, self._HEIGHT - 1.0)

    def _slots(self) -> tuple:
        inner = self._track().adjusted(self._INSET, self._INSET, -self._INSET, -self._INSET)
        half = inner.width() / 2
        return QRectF(inner.left(), inner.top(), half, inner.height()), \
            QRectF(inner.left() + half, inner.top(), half, inner.height())

    def blob_span(self, t: Optional[float] = None) -> tuple:
        """Лівий і правий краї повзунка в частці t переходу (0..1)."""
        left, right = self._slots()
        a, b = self._span.at((self._t if t is None else t) * MORPH_MS / 1000)
        travel = right.left() - left.left()
        return left.left() + travel * a, left.right() + travel * b

    def thumb(self) -> QRectF:
        """Повзунок зараз: розтягнутий - нижчий, притиснутий чи щойно з'явлений - менший."""
        left, _right = self._slots()
        x1, x2 = self.blob_span()
        stretch = clamp01((x2 - x1) / left.width() - 1.0)
        shown = self._visibility()
        narrow = (x2 - x1) * (0.05 * self._press + 0.45 * (1.0 - shown)) / 2
        low = left.height() * (0.16 * stretch + 0.08 * self._press + 0.45 * (1.0 - shown)) / 2
        return QRectF(x1 + narrow, left.top() + low, x2 - x1 - 2 * narrow, left.height() - 2 * low)

    # --- малювання -----------------------------------------------------------

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track, shown = self._track(), self._visibility()
        painter.setPen(QPen(QColor(Colors.TEXT if self._keyboard and self.hasFocus() else Colors.BORDER_SOFT), 1))
        painter.setBrush(QColor(Colors.APP_BG))
        painter.drawRoundedRect(track, 14, 14)

        thumb, shape = self.thumb(), QPainterPath()
        shape.addRoundedRect(thumb, 10, 10)
        if shown > 0.0:
            fill = QLinearGradient(thumb.topLeft(), thumb.bottomLeft())
            fill.setColorAt(0.0, QColor("#a01616"))
            fill.setColorAt(1.0, QColor("#7a0c0c"))
            painter.setOpacity(shown)
            painter.setPen(QPen(QColor(255, 255, 255, 26), 1))
            painter.setBrush(fill)
            painter.drawPath(shape)
            painter.setOpacity(1.0)

        painter.setFont(QFont(Fonts.BODY, 12, QFont.Weight.Bold))
        for i, (slot, (_code, name)) in enumerate(zip(self._slots(), self._options)):
            overlap = max(0.0, min(thumb.right(), slot.right()) - max(thumb.left(), slot.left()))
            covered = clamp01(overlap / slot.width()) * shown
            scale = 0.94 + 0.06 * covered - 0.04 * self._press * covered      # вибрана назва розтискається
            box = QRectF(-slot.width() / 2, -slot.height() / 2, slot.width(), slot.height())
            for inside in (False, True):           # поза повзунком приглушено, всередині біле
                if inside and shown <= 0.0:
                    continue
                painter.save()
                if inside:
                    painter.setClipPath(shape)
                    painter.setOpacity(shown)
                    painter.setPen(QColor("#ffffff"))
                else:
                    painter.setPen(mix(QColor(Colors.TEXT_DIM), QColor(Colors.TEXT), self._hover[i]))
                    if shown >= 1.0:               # під білою назвою не просвічує сіра
                        outside = QPainterPath()
                        outside.addRect(QRectF(self.rect()))
                        painter.setClipPath(outside.subtracted(shape))
                painter.translate(slot.center())
                painter.scale(scale, scale)
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, name)
                painter.restore()

    # --- миша й клавіатура ----------------------------------------------------

    def _side_at(self, event) -> int:
        return int(event.position().x() >= self.width() / 2)

    def _animate_press(self, target: float) -> None:
        self._press_anim.stop()
        self._press_anim.setStartValue(self._press)
        self._press_anim.setEndValue(target)
        self._press_anim.start()

    def _hover_side(self, side: int) -> None:
        if side != self._over:
            self._over, self._hover_from = side, tuple(self._hover)
            self._hover_anim.stop()
            self._hover_anim.start()

    def mousePressEvent(self, event) -> None:
        self._keyboard = False
        if event.button() == Qt.MouseButton.LeftButton:
            self._animate_press(1.0)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._animate_press(0.0)
        if self.rect().contains(event.position().toPoint()):     # відпущено поза перемикачем - передумали
            self._choose(self._options[self._side_at(event)][0])

    def mouseMoveEvent(self, event) -> None:
        self._hover_side(self._side_at(event))

    def leaveEvent(self, event) -> None:
        self._hover_side(-1)

    def keyPressEvent(self, event) -> None:
        self._keyboard = True
        if event.key() == Qt.Key.Key_Left:
            self._choose(self._options[0][0])
        elif event.key() == Qt.Key.Key_Right:
            self._choose(self._options[1][0])
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        self._keyboard = event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        super().focusInEvent(event)

    def _choose(self, code: str) -> None:
        if self._aim(code):
            self._t = 0.0 if self.isVisible() else 1.0
            self.selected.emit(code)       # переклад вікна блокує його на кілька кадрів - рух починається після
            self._play()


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
