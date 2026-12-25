"""Full-window modal startup overlay using the shared application palette."""

import time
from typing import Optional

from PySide6.QtCore import QEasingCurve, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import QApplication, QDialog

from netops.gui.animations import clamp01, ease_out, smoothstep, tween
from netops.gui.theme import Colors, Fonts
from netops.i18n import _


def fitted_font(family: str, weight, text: str, size: int, max_width: float, max_height: float,
                min_size: int = 8) -> QFont:
    """
    Шрифт розміром size, але не більшим, ніж дозволяє місце: текст будь-якою мовою вміщується
    в max_width x max_height в один рядок (довгі переклади просто менші, а не обрізані).
    """
    font = QFont(family, max(size, min_size), weight)
    while font.pointSize() > min_size:
        metrics = QFontMetricsF(font)
        if metrics.horizontalAdvance(text) <= max_width and metrics.height() <= max_height:
            break
        font.setPointSize(font.pointSize() - 1)
    return font


_APPEAR_S = 0.35          # поява картки
_CARD_GONE = 0.3          # частка переходу, за яку картка стискається


class LoadingScreen(QDialog):
    """Modal, animated overlay that blocks the main window until startup ends."""

    def __init__(self, parent=None, minimal: bool = False, title: Optional[str] = None) -> None:
        super().__init__(parent)
        if title is None:
            title = _("Preparing the network dashboard")
        self._start_time = time.perf_counter()
        self._status = _("Preparing charts and network services…")
        self._mode = "loading"
        self._card_mode = "loading"      # що було на картці, коли почалось відкриття програми
        self._minimal = minimal
        self._header_title = title
        self._transition_progress = 0.0
        self._on_welcome_finished = None
        self._allow_close = False
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setWindowModality(
            Qt.WindowModality.WindowModal if parent is not None else Qt.WindowModality.NonModal
        )
        self.setModal(parent is not None)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._advance)
        self._timer.start(16)
        self._welcome_animation = tween(self, 950, self._set_transition_progress,
                                        QEasingCurve.Type.InOutCubic, on_finished=self._hold_welcome)
        self._reveal_animation = tween(self, 900, self._set_transition_progress,
                                       QEasingCurve.Type.InOutCubic, on_finished=self._finish_reveal)
        if parent is None:
            self.resize(1400, 850)
            screen = QApplication.primaryScreen()
            if screen is not None:
                available = screen.availableGeometry()
                self.move(available.center() - self.rect().center())

    def attach_to(self, parent) -> None:
        """Reparent the initial full-size loader as a modal overlay on the app."""
        self.hide()
        self.setParent(
            parent,
            Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint,
        )
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setModal(True)
        top_left = parent.mapToGlobal(QPoint(0, 0))
        self.setGeometry(QRect(top_left, parent.size()))

    def detach(self) -> None:
        """Лишитися на екрані без вікна програми (воно зараз закриється)."""
        place = self.geometry()
        self.setParent(None, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setGeometry(place)
        self.show()

    def showEvent(self, event) -> None:
        parent = self.parentWidget()
        if parent is not None:
            top_left = parent.mapToGlobal(QPoint(0, 0))
            self.setGeometry(QRect(top_left, parent.size()))
        self._update_mask()
        super().showEvent(event)

    def resizeEvent(self, event) -> None:
        self._update_mask()
        super().resizeEvent(event)

    def _update_mask(self) -> None:
        rounded = QPainterPath()
        rounded.addRoundedRect(QRectF(self.rect()), 14, 14)
        self.setMask(QRegion(rounded.toFillPolygon().toPolygon()))

    def set_status(self, status: str) -> None:
        if status != self._status:
            self._status = status
            self.update()

    def show_welcome(self, on_finished=None, skip_welcome: bool = False) -> None:
        """
        Morph from the loading card into a welcome screen, then reveal the app.
        skip_welcome - одразу відкрити програму без «Ласкаво просимо» (далі йде екран вибору мови,
        який сам вітає користувача).
        """
        if self._mode != "loading":
            return
        self._on_welcome_finished = on_finished
        self._timer.stop()
        if skip_welcome:
            self._start_reveal()
            return
        self._mode = "welcome"
        self._transition_progress = 0.0
        self._welcome_animation.start()
        self.update()

    def _set_transition_progress(self, value) -> None:
        self._transition_progress = float(value)
        self.update()

    def _hold_welcome(self) -> None:
        QTimer.singleShot(850, self._start_reveal)

    def dismiss(self) -> None:
        """Прибрати екран плавно: картка стискається, вікно програми розтискається з її місця."""
        if self._mode != "loading" or not self.isVisible():
            self.finish()
            return
        self._on_welcome_finished = self.finish
        self._timer.stop()
        self._reveal_animation.setDuration(520)
        self._start_reveal()

    def _start_reveal(self) -> None:
        self._card_mode, self._mode = self._mode, "reveal"
        self._transition_progress = 0.0
        self._reveal_animation.start()
        self.update()

    def _finish_reveal(self) -> None:
        self._allow_close = True
        callback = self._on_welcome_finished
        if callback is not None:
            callback()

    def _advance(self) -> None:
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(Colors.APP_BG))

        if self._mode == "reveal":
            self._paint_reveal(painter)
            return

        # перша поява: картка розтискається
        shown = ease_out(clamp01((time.perf_counter() - self._start_time) / _APPEAR_S)) if self._mode == "loading" else 1.0
        self._paint_card(painter, self._mode, self._transition_progress, 0.88 + 0.12 * shown, shown)

    def _paint_card(self, painter: QPainter, mode: str, p: float, scale: float, opacity: float) -> None:
        """Картка з умістом режиму mode, стиснута до scale навколо середини вікна."""
        painter.save()
        painter.setOpacity(opacity)
        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(scale, scale)
        painter.translate(-self.width() / 2, -self.height() / 2)
        card_width = min(560, self.width() - 64)
        card_height = 180 if self._minimal else 280
        if mode == "welcome":
            card_width += (min(760, self.width() - 48) - card_width) * p
            card_height += (380 - card_height) * p
        card = QRectF(
            (self.width() - card_width) / 2,
            (self.height() - card_height) / 2,
            card_width,
            card_height,
        )
        painter.setPen(QPen(QColor(Colors.BORDER_SOFT), 1))
        painter.setBrush(QColor(Colors.SURFACE_RAISED))
        painter.drawRoundedRect(card, 16, 16)

        if mode == "loading":
            self._paint_loading_card(painter, card)
        else:                             # вміст завантаження стискається, привітання розтискається на його місці
            leaving, coming = clamp01(p / 0.45), clamp01((p - 0.3) / 0.7)
            self._paint_squeezed(painter, card, 1.0 - 0.25 * leaving, opacity * (1.0 - leaving), self._paint_loading_card)
            self._paint_squeezed(painter, card, 0.7 + 0.3 * coming, opacity * coming, self._paint_welcome_card)
        painter.restore()

    @staticmethod
    def _paint_squeezed(painter: QPainter, card: QRectF, scale: float, opacity: float, paint) -> None:
        if opacity <= 0.0:
            return
        painter.save()
        painter.setOpacity(opacity)
        painter.translate(card.center())
        painter.scale(scale, scale)
        painter.translate(-card.center())
        paint(painter, card)
        painter.restore()

    def finish(self) -> None:
        """Immediately stop and close the overlay (e.g. for on-demand reloads)."""
        self._timer.stop()
        self._allow_close = True
        self.accept()
        self.close()


    def _paint_loading_card(self, painter: QPainter, card: QRectF) -> None:
        if not self._minimal:
            # Логотип та заголовок (без верхнього кружечка-спінера)
            painter.setPen(QColor(Colors.ACCENT))
            painter.setFont(QFont(Fonts.DISPLAY, 28, QFont.Weight.ExtraBold))
            painter.drawText(QRectF(card.left() + 20, card.top() + 45, card.width() - 40, 42), Qt.AlignmentFlag.AlignCenter, "DEAD ZONE")

            painter.setPen(QColor(Colors.TEXT_PRIMARY))
            painter.setFont(QFont(Fonts.BODY, 12, QFont.Weight.DemiBold))
            painter.drawText(QRectF(card.left() + 20, card.top() + 98, card.width() - 40, 26), Qt.AlignmentFlag.AlignCenter, self._header_title)
            bar_top = card.top() + 160.0
            status_top = card.top() + 195.0
        else:
            # Мінімальний режим: тільки слайдер і статус
            if self._header_title:
                painter.setPen(QColor(Colors.TEXT_PRIMARY))
                painter.setFont(QFont(Fonts.BODY, 13, QFont.Weight.DemiBold))
                painter.drawText(QRectF(card.left() + 20, card.top() + 40, card.width() - 40, 26), Qt.AlignmentFlag.AlignCenter, self._header_title)
                bar_top = card.top() + 90.0
                status_top = card.top() + 115.0
            else:
                bar_top = card.center().y() - 20.0
                status_top = bar_top + 25.0

        # ── CSS-стилізований Loader зі слайдером ──
        # Width: 130px, Height: 4px, Border-radius: 30px (радіус = height / 2 = 2px)
        loader_w = 130.0
        loader_h = 4.0
        r = loader_h / 2.0
        center_x = card.center().x()
        bar_left = center_x - (loader_w / 2.0)

        # Обчислення прогресу анімації: цикл 1.0 секунда
        duration = 1.0
        t = ((time.perf_counter() - self._start_time) % duration) / duration

        if t < 0.5:
            # 0% -> 50%: ріст зліва, ширина 0 -> 100%
            p = smoothstep(t / 0.5)
            x1 = 0.0
            x2 = loader_w * p
        else:
            # 50% -> 100%: зменшення до правого краю, ширина 100% -> 0
            p = smoothstep((t - 0.5) / 0.5)
            x1 = loader_w * p
            x2 = loader_w

        # Фон лоадера (track)
        track_rect = QRectF(bar_left, bar_top, loader_w, loader_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(Colors.BORDER_SOFT))
        painter.drawRoundedRect(track_rect, r, r)

        # Активна смужка (slider)
        seg_w = x2 - x1
        if seg_w >= 1.0:
            thumb_rect = QRectF(bar_left + x1, bar_top, seg_w, loader_h)
            painter.setBrush(QColor(Colors.ACCENT))
            painter.drawRoundedRect(thumb_rect, r, r)

        # Підпис поточного статусу
        painter.setPen(QColor(Colors.TEXT_MUTED))
        painter.setFont(QFont(Fonts.BODY, 9, QFont.Weight.Medium))
        painter.drawText(QRectF(card.left() + 24, status_top, card.width() - 48, 48), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, self._status)

    def _paint_welcome_card(self, painter: QPainter, card: QRectF) -> None:
        title = _("WELCOME")
        title_rect = QRectF(card.left() + 32, card.center().y() - 62, card.width() - 64, 88)
        painter.setPen(QColor(Colors.ACCENT))
        painter.setFont(fitted_font(Fonts.DISPLAY, QFont.Weight.ExtraBold, title,
                                    64, title_rect.width(), title_rect.height()))
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignCenter, title)
        subtitle = f"DEAD ZONE · {_('NETWORK MONITOR')}"
        sub_rect = QRectF(card.left() + 24, card.center().y() + 36, card.width() - 48, 34)
        painter.setPen(QColor(Colors.TEXT_PRIMARY))
        painter.setFont(fitted_font(Fonts.BODY, QFont.Weight.DemiBold, subtitle, 12,
                                    sub_rect.width(), sub_rect.height()))
        painter.drawText(sub_rect, Qt.AlignmentFlag.AlignCenter, subtitle)

    def _paint_reveal(self, painter: QPainter) -> None:
        squeezed = clamp01(self._transition_progress / _CARD_GONE)       # спершу картка стискається в точку
        if squeezed < 1.0:
            self._paint_card(painter, self._card_mode, 1.0, 1.0 - 0.75 * squeezed, 1.0 - smoothstep(squeezed))
            return
        p = (self._transition_progress - _CARD_GONE) / (1.0 - _CARD_GONE)       # далі з неї розтискається програма
        width = 18 + (self.width() * 1.7 - 18) * p
        height = 18 + (self.height() * 1.7 - 18) * p
        opening = QRectF(
            self.width() / 2 - width / 2,
            self.height() / 2 - height / 2,
            width,
            height,
        )
        path = QPainterPath()
        path.addRoundedRect(opening, 9 + 24 * p, 9 + 24 * p)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(Colors.TEXT_PRIMARY))
        painter.drawPath(path)

    def keyPressEvent(self, event) -> None:
        # Keep startup modal; the user can interact after initialization.
        event.ignore()

    def closeEvent(self, event) -> None:
        if self._allow_close:
            event.accept()
        else:
            event.ignore()
