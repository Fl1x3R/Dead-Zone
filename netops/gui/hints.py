"""
gui/hints.py
============
Підказки під курсором. Звичайні спливаючі підказки в програмі вимкнені; щоб їх побачити, треба
тримати лівий Ctrl і навести мишку - тоді біля курсора з'являється панель у стилі значень на графіках.
Значення, що самі ходять за мишкою на графіках, працюють як раніше.

Підказка пояснює, що це за значення чи кнопка. Береться з віджета під курсором або його батьків:
пояснення, задане ``attach()`` (перекладається під час показу), заголовок стовпця чи комірка таблиці,
елемент схеми, потім ``toolTip()``.
"""

from __future__ import annotations

import html
import re
import sys
import textwrap
from typing import List, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QApplication, QGraphicsView, QHeaderView, QWidget

from netops.gui.animations import tween
from netops.gui.theme import Colors, Fonts
from netops.i18n import _

_VK_LCONTROL = 0xA2
_POLL_MS = 100
_REFRESH_TICKS = 10          # дані карток перераховуються раз на секунду
_WRAP = 70


def left_ctrl_down() -> bool:
    """Чи затиснутий саме лівий Ctrl (Qt не розрізняє лівий і правий, тому - Windows API)."""
    if sys.platform == "win32":
        import ctypes

        return bool(ctypes.windll.user32.GetAsyncKeyState(_VK_LCONTROL) & 0x8000)
    return bool(QApplication.queryKeyboardModifiers() & Qt.KeyboardModifier.ControlModifier)


def text_lines(text: str) -> List[str]:
    """Підказка Qt (інколи з HTML) -> прості рядки не довші за _WRAP."""
    plain = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    plain = html.unescape(re.sub(r"<[^>]+>", "", plain))
    lines: List[str] = []
    for line in plain.splitlines():
        if line.strip():
            lines += textwrap.wrap(line.strip(), _WRAP) or [""]
    return lines


def attach(widget: QWidget, msgid: str) -> None:
    """Пояснення віджета: msgid виду "Назва\nЩо це означає" (перекладається під час показу)."""
    widget.setProperty("dz_hint", msgid)


class DetailPopup(QWidget):
    """Панель біля мишки: перший рядок - заголовок, решта - пояснення."""

    _PAD_X, _PAD_Y, _OFFSET, _GAP = 16, 10, 16, 4

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._lines: list = []
        self._grown = 1.0                          # 0..1 - панель розтискається, коли з'являється
        self._grow = tween(self, 180, self._set_grown, QEasingCurve.Type.OutCubic)
        self._title_font = QFont()
        self._title_font.setFamilies([Fonts.DISPLAY, Fonts.BODY])
        self._title_font.setPixelSize(14)
        self._title_font.setWeight(QFont.Weight.ExtraBold)
        self._font = QFont()
        self._font.setFamilies([Fonts.BODY])
        self._font.setPixelSize(12)
        self._font.setWeight(QFont.Weight.DemiBold)

    def _set_grown(self, value: float) -> None:
        self._grown = value
        self.update()

    def lines(self) -> list:
        return list(self._lines)

    def set_lines(self, lines: list) -> None:
        """Новий текст: розмір перераховується й вікно перемальовується лише тоді, коли текст змінився."""
        lines = list(lines)
        if lines == self._lines:
            return
        self._lines = lines
        if not lines:
            self.hide()
            return
        tm, bm = QFontMetrics(self._title_font), QFontMetrics(self._font)
        width = max([tm.horizontalAdvance(lines[0])] + [bm.horizontalAdvance(line) for line in lines[1:]]) \
            + 2 * self._PAD_X
        height = tm.height() + (len(lines) - 1) * (bm.height() + self._GAP) + 2 * self._PAD_Y + self._GAP
        if (width, height) != (self.width(), self.height()):
            self.resize(width, height)
        self.update()

    def follow(self, global_pos: QPoint) -> None:
        """Пересунути до курсора (без перерахунку тексту)."""
        if not self._lines:
            return
        width, height = self.width(), self.height()
        x, y = global_pos.x() + self._OFFSET, global_pos.y() + self._OFFSET
        screen = QApplication.screenAt(global_pos)
        if screen is not None:
            area = screen.availableGeometry()
            if x + width > area.right():                       # біля краю - з іншого боку курсора
                x = global_pos.x() - self._OFFSET - width
            if y + height > area.bottom():
                y = global_pos.y() - self._OFFSET - height
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)
        if not self.isVisible():
            self._grown = 0.0
            self._grow.start()
            self.show()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self._grown)
        scale = 0.85 + 0.15 * self._grown
        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(scale, scale)
        painter.translate(-self.width() / 2, -self.height() / 2)
        fill = QColor(Colors.APP_BG)
        fill.setAlpha(225)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(Colors.TEXT_PRIMARY), 1))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 12, 12)
        y = self._PAD_Y
        for i, line in enumerate(self._lines):
            font = self._title_font if i == 0 else self._font
            painter.setFont(font)
            painter.setPen(QColor(Colors.TEXT_PRIMARY if i == 0 else Colors.TEXT_MUTED))
            h = QFontMetrics(font).height()
            painter.drawText(QRectF(self._PAD_X, y, self.width() - 2 * self._PAD_X, h),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
            y += h + self._GAP + (self._GAP if i == 0 else 0)


def lines_at(widget: Optional[QWidget], global_pos: QPoint) -> List[str]:
    """Рядки підказки для віджета під курсором (або порожньо)."""
    current = widget
    while current is not None:
        hint = current.property("dz_hint")
        if hint:
            return text_lines(_(hint))
        parent = current.parentWidget()
        if isinstance(parent, QHeaderView) and current is parent.viewport():
            pos = current.mapFromGlobal(global_pos)
            section = parent.logicalIndexAt(pos)
            model = parent.model()
            tip = model.headerData(section, parent.orientation(), Qt.ItemDataRole.ToolTipRole) \
                if model is not None and section >= 0 else None
            if tip:
                return text_lines(str(tip))
        elif isinstance(parent, QAbstractItemView) and current is parent.viewport():
            index = parent.indexAt(current.mapFromGlobal(global_pos))
            tip = index.data(Qt.ItemDataRole.ToolTipRole) if index.isValid() else None
            if tip:
                return text_lines(str(tip))
        elif isinstance(parent, QGraphicsView) and current is parent.viewport():
            for item in parent.items(current.mapFromGlobal(global_pos)):
                if item.toolTip():
                    return text_lines(item.toolTip())
        if current.toolTip():
            return text_lines(current.toolTip())
        current = parent
    return []


class HintController(QObject):
    """Один на програму: глушить звичайні підказки й показує свою, поки тримається лівий Ctrl."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.popup = DetailPopup()
        self._target: Optional[QWidget] = None
        self._tick_no = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)
        self._timer.start(_POLL_MS)

    def eventFilter(self, watched, event) -> bool:
        return event.type() == QEvent.Type.ToolTip

    def tick(self) -> None:
        if not left_ctrl_down():
            self._target = None
            self.popup.hide()
            return
        pos = QCursor.pos()
        widget = QApplication.widgetAt(pos)
        if widget is self.popup:
            return
        self._tick_no += 1
        refresh = widget is not self._target or self._tick_no % _REFRESH_TICKS == 0 \
            or isinstance(widget, QWidget) and isinstance(widget.parentWidget(), (QAbstractItemView, QGraphicsView))
        if refresh:
            self._target = widget
            self.popup.set_lines(lines_at(widget, pos))
        if self.popup.lines():
            self.popup.follow(pos)
        else:
            self.popup.hide()


_controller: Optional[HintController] = None


def install(app) -> Optional[HintController]:
    """Увімкнути підказки з Ctrl для застосунку (один раз)."""
    global _controller
    if app is None:
        return None
    if _controller is None or _controller.parent() is not app:
        _controller = HintController(app)
        app.installEventFilter(_controller)
    return _controller
