"""
gui/setup_screen.py
===================
Екран після завантаження: вибір мови з «рідинним» морф-переходом між двома мовами, список інших мов
(поки заглушки) і налаштування показу пакетів на топології (слайдер і «Авто»).
"""
from __future__ import annotations

import random
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QVariantAnimation, Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QSlider, QSizePolicy,
    QVBoxLayout, QWidget,
)

from netops.config.settings import Settings
from netops.gui.theme import Colors, Fonts
from netops.gui.topology import MAX_PERCENT, MIN_PERCENT, initial_percent
from netops.i18n import _, current_language, set_language

_ACCENT_FILL = "#8A0F0F"

# Дві доступні мови (код, назва рідною мовою): зліва та справа
PRIMARY_LANGUAGES = (("uk", "Українська (UK)"), ("en", "English (GB)"))

# Інші популярні мови - поки заглушки (перекладів ще немає). Назви - рідними мовами.
PLANNED_LANGUAGES = (
    ("zh", "中文"), ("hi", "हिन्दी"), ("es", "Español"), ("ar", "العربية"), ("fr", "Français"), ("bn", "বাংলা"),
    ("pt", "Português"), ("ur", "اردو"), ("id", "Bahasa Indonesia"), ("de", "Deutsch"), ("ja", "日本語"),
    ("tr", "Türkçe"), ("ko", "한국어"), ("vi", "Tiếng Việt"), ("it", "Italiano"), ("pl", "Polski"),
)


def _ease_out(t: float) -> float:
    return 1.0 - (1.0 - t) ** 3


def _ease_in(t: float) -> float:
    return t ** 3 if t < 0.5 else 1.0 - (-2.0 * t + 2.0) ** 3 / 2.0


_MORPH_MS = 600          # тривалість переходу між мовами
_TITLE_MS = 540          # тривалість перетікання літер заголовка
_SPLASH_ROOM = 56        # місце над і під кнопками для крапель, що розлітаються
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
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(_TITLE_MS)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._set_t)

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

    def _set_t(self, value) -> None:
        self._t = float(value)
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
            eased = _ease_out(local)
            color = QColor(self._color)
            color.setAlphaF((1.0 - eased) if outgoing else eased)
            painter.setPen(color)
            dy = -14.0 * eased if outgoing else 14.0 * (1.0 - eased)
            painter.drawText(QPoint(int(x), int(baseline + dy)), char)
            x += metrics.horizontalAdvance(char)


class LanguageMorph(QWidget):
    """Дві мови ліворуч і праворуч; вибір «перетікає» з однієї в іншу, як крапля рідини."""

    selected = Signal(str)

    _GAP = 86.0          # простір між кнопками, де тягнеться «рідина»
    _HEIGHT = 54.0

    def __init__(self, current: str, parent=None) -> None:
        super().__init__(parent)
        self._code = current if current in dict(PRIMARY_LANGUAGES) else PRIMARY_LANGUAGES[0][0]
        self._to_right = self._code == PRIMARY_LANGUAGES[1][0]
        self._t = 1.0     # 1.0 - крапля стоїть на вибраній мові
        self.setMinimumSize(QSize(460, int(self._HEIGHT) + _SPLASH_ROOM))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(_MORPH_MS)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._anim.valueChanged.connect(self._set_t)

    def code(self) -> str:
        return self._code

    def select(self, code: str, animate: bool = True) -> None:
        """Вибрати мову (без сигналу)."""
        if code == self._code or code not in dict(PRIMARY_LANGUAGES):
            return
        self._code = code
        self._to_right = code == PRIMARY_LANGUAGES[1][0]
        self._anim.stop()
        if animate and self.isVisible():
            self._t = 0.0
            self._anim.start()
        else:
            self._t = 1.0
        self.update()

    def _set_t(self, value) -> None:
        self._t = float(value)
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
        lead, trail = _ease_out(t), _ease_in(t)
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

        blob = self._blob_path()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(_ACCENT_FILL))
        painter.drawPath(blob)
        self._paint_droplets(painter)

        # Назви: приглушені поза краплею, яскраві всередині (колір «перетікає» разом із нею)
        font = QFont(Fonts.BODY, 12, QFont.Weight.Bold)
        painter.setFont(font)
        for rect, (_code, name) in zip((left, right), PRIMARY_LANGUAGES):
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
            moved = _ease_out(age)
            x = tail + (head - tail) * along + (direction if splash else -direction) * drift * moved
            y = center_y + side * (edge + spread * moved)
            radius = size * (1.0 - 0.7 * age)
            x = min(max(x, radius), self.width() - radius)
            result.append((x, y, radius, 1.0 - age * age))
        return result

    def _paint_droplets(self, painter: QPainter) -> None:
        for x, y, radius, opacity in self.droplets():
            color = QColor(_ACCENT_FILL)
            color.setAlphaF(opacity)
            painter.setBrush(color)
            painter.drawEllipse(QRectF(x - radius, y - radius, 2 * radius, 2 * radius))

    def mousePressEvent(self, event) -> None:
        code = PRIMARY_LANGUAGES[0 if event.position().x() < self.width() / 2 else 1][0]
        self._choose(code)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Left:
            self._choose(PRIMARY_LANGUAGES[0][0])
        elif event.key() == Qt.Key.Key_Right:
            self._choose(PRIMARY_LANGUAGES[1][0])
        else:
            super().keyPressEvent(event)

    def _choose(self, code: str) -> None:
        if code != self._code:
            self.select(code)
            self.selected.emit(code)


class _ArrowCombo(QComboBox):
    """Випадний список без рамки навколо стрілки: стандартну стрілку приховано, малюється лише шеврон."""

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(Colors.TEXT_PRIMARY), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        x, y = self.width() - 18.0, self.height() / 2
        painter.drawPolyline([QPointF(x - 5, y - 2.5), QPointF(x, y + 2.5), QPointF(x + 5, y - 2.5)])


class SetupScreen(QWidget):
    """
    Екран поверх вмісту головного вікна: мова та показ пакетів на топології.
    Це звичайний віджет усередині вікна (не окремий модальний діалог), тому вікно програми можна
    рухати, змінювати його розмір і закривати, а під час появи не видно самої програми.
    """

    language_chosen = Signal(str)
    confirmed = Signal()            # вибір збережено в налаштуваннях; головне вікно має його застосувати
    closed = Signal()               # екран зник після анімації

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._settings = Settings.instance()
        self._done = False
        self._fade: Optional[QPropertyAnimation] = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if parent is not None:
            parent.installEventFilter(self)
            self.setGeometry(parent.rect())
        else:
            self.resize(1200, 800)
        self._build_ui()
        self._load_values()

    # ------------------------------------------------------------------
    # Інтерфейс
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self.setStyleSheet(f"""
            QFrame#setupCard {{
                background: {Colors.SURFACE_RAISED}; border: 1px solid {Colors.BORDER_SOFT}; border-radius: 16px;
            }}
            QLabel {{ background: transparent; border: none; color: {Colors.TEXT_PRIMARY};
                      font-family: '{Fonts.BODY}'; }}
            QComboBox {{ background: {Colors.APP_BG}; color: {Colors.TEXT_PRIMARY}; border: 1px solid {Colors.BORDER};
                         border-radius: 8px; padding: 6px 34px 6px 12px; font-family: '{Fonts.BODY}';
                         font-weight: 600; }}
            QComboBox::drop-down {{ border: none; background: transparent; width: 30px; }}
            QComboBox::down-arrow {{ image: none; border: none; width: 0; height: 0; }}
            QComboBox QAbstractItemView {{ background: {Colors.APP_BG}; color: {Colors.TEXT_PRIMARY};
                                           selection-background-color: {_ACCENT_FILL}; }}
            QPushButton {{ background: transparent; color: {Colors.TEXT_PRIMARY}; border: 1px solid {Colors.BORDER};
                           border-radius: 8px; padding: 6px 16px; font-family: '{Fonts.BODY}'; font-weight: 700; }}
            QPushButton:hover {{ border-color: {_ACCENT_FILL}; }}
            QPushButton:checked {{ background: {_ACCENT_FILL}; border-color: {_ACCENT_FILL}; color: #ffffff; }}
            QPushButton#continueButton {{ background: {_ACCENT_FILL}; border: none; color: #ffffff;
                                          padding: 10px 40px; font-size: 13px; }}
            QPushButton#continueButton:hover {{ background: #a62121; }}
            QSlider {{ background: transparent; border: none; }}
            QSlider::groove:horizontal {{ height: 6px; background: {Colors.BORDER}; border: none;
                                          border-radius: 3px; }}
            QSlider::add-page:horizontal {{ background: {Colors.BORDER}; border-radius: 3px; }}
            QSlider::sub-page:horizontal {{ background: {_ACCENT_FILL}; border-radius: 3px; }}
            QSlider::handle:horizontal {{ background: {Colors.TEXT_PRIMARY}; width: 16px; margin: -6px 0;
                                          border-radius: 8px; }}
        """)
        outer = QHBoxLayout(self)
        outer.addStretch()
        column = QVBoxLayout()
        column.addStretch()
        card = QFrame()
        card.setObjectName("setupCard")
        card.setFixedWidth(640)
        column.addWidget(card)
        column.addStretch()
        outer.addLayout(column)
        outer.addStretch()

        lyt = QVBoxLayout(card)
        lyt.setContentsMargins(36, 28, 36, 28)
        lyt.setSpacing(12)

        self._title = MorphText(_("Choose the interface language"),
                                QFont(Fonts.BODY, 17, QFont.Weight.ExtraBold), Colors.TEXT_PRIMARY)
        lyt.addWidget(self._title)
        self._subtitle = MorphText(_("You can change it later in the settings"),
                                   QFont(Fonts.BODY, 9, QFont.Weight.Medium), Colors.TEXT_DIM)
        lyt.addWidget(self._subtitle)

        self._morph = LanguageMorph(current_language())
        self._morph.selected.connect(self._on_language_selected)
        lyt.addWidget(self._morph)

        self._cmb_other = _ArrowCombo()
        self._cmb_other.addItem(_("Other languages…"), "")
        for code, name in PLANNED_LANGUAGES:
            self._cmb_other.addItem(name, code)
        self._cmb_other.setMaxVisibleItems(len(PLANNED_LANGUAGES) + 1)
        self._cmb_other.activated.connect(self._on_other_language)
        lyt.addWidget(self._cmb_other)
        self._lbl_soon = QLabel("")
        self._lbl_soon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_soon.setStyleSheet(f"color: {Colors.WARNING}; font-size: 11px;")
        self._lbl_soon.setMinimumHeight(18)
        lyt.addWidget(self._lbl_soon)
        self._soon_name = ""

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet(f"background: {Colors.BORDER_SOFT}; border: none; max-height: 1px;")
        lyt.addWidget(line)

        self._lbl_traffic = QLabel()
        self._lbl_traffic.setStyleSheet("font-size: 13px; font-weight: 800;")
        lyt.addWidget(self._lbl_traffic)
        row = QHBoxLayout()
        row.setSpacing(12)
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(MIN_PERCENT, MAX_PERCENT)
        self._slider.valueChanged.connect(self._on_slider)
        row.addWidget(self._slider, stretch=1)
        self._lbl_percent = QLabel()
        self._lbl_percent.setMinimumWidth(44)
        row.addWidget(self._lbl_percent)
        self._btn_auto = QPushButton()
        self._btn_auto.setCheckable(True)
        self._btn_auto.toggled.connect(self._on_auto)
        row.addWidget(self._btn_auto)
        lyt.addLayout(row)
        self._lbl_hint = QLabel()
        self._lbl_hint.setWordWrap(True)
        self._lbl_hint.setStyleSheet(f"color: {Colors.TEXT_DIM}; font-size: 11px;")
        lyt.addWidget(self._lbl_hint)

        lyt.addSpacing(6)
        self._btn_continue = QPushButton()
        self._btn_continue.setObjectName("continueButton")
        self._btn_continue.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_continue.clicked.connect(self.confirm)
        lyt.addWidget(self._btn_continue, alignment=Qt.AlignmentFlag.AlignCenter)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._title.setText(_("Choose the interface language"))
        self._subtitle.setText(_("You can change it later in the settings"))
        self._cmb_other.setItemText(0, _("Other languages…"))
        self._lbl_soon.setText(
            _("{language} will be added in a future version").format(language=self._soon_name)
            if self._soon_name else "")
        self._lbl_traffic.setText(_("Packet traffic on the topology"))
        self._btn_auto.setText(_("Auto (recommended)"))
        self._lbl_hint.setText(_("Auto chooses the share of packets itself so the diagram stays smooth. "
                                 "Turn it off to set the share by hand."))
        self._btn_continue.setText(_("Continue"))

    # ------------------------------------------------------------------
    # Дії
    # ------------------------------------------------------------------

    def _load_values(self) -> None:
        self._slider.setValue(initial_percent(self._settings))
        auto = self._settings.get("packet_auto_fps")
        self._btn_auto.setChecked(True if auto is None else bool(auto))   # поки не вибрано - «Авто»
        self._on_slider(self._slider.value())
        self._on_auto(self._btn_auto.isChecked())

    def _on_language_selected(self, code: str) -> None:
        set_language(code)
        self._soon_name = ""
        self.language_chosen.emit(code)
        self.retranslate_ui()

    def _on_other_language(self, index: int) -> None:
        if index <= 0:
            return
        self._soon_name = self._cmb_other.itemText(index)   # перекладу ще немає: мова не змінюється
        self._cmb_other.setCurrentIndex(0)
        self.retranslate_ui()

    def _on_slider(self, _value: int) -> None:
        self._update_percent_label()

    def _on_auto(self, checked: bool) -> None:
        self._slider.setEnabled(not checked)
        self._update_percent_label()

    def _update_percent_label(self) -> None:
        """Коли «Авто» увімкнено, замість числа показується слово auto."""
        self._lbl_percent.setText("auto" if self._btn_auto.isChecked() else f"{self._slider.value()}%")

    def confirm(self) -> None:
        """Зберегти вибір і плавно закрити екран."""
        if self._done:
            return
        self._done = True
        self._settings.set("packet_display_percent", int(self._slider.value()))
        self._settings.set("packet_auto_fps", bool(self._btn_auto.isChecked()))
        self._settings.set("setup_completed", True)   # наступні запуски екран не показують
        self._settings.save()
        self.confirmed.emit()
        if not self.isVisible():
            self._finish()
            return
        effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(effect)
        self._fade = QPropertyAnimation(effect, b"opacity", self)
        self._fade.setDuration(450)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._finish)
        self._fade.start()

    def _finish(self) -> None:
        self.hide()
        self.closed.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
            self.confirm()
        else:
            super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # Розмір і фон: екран повністю закриває вміст вікна
    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:
        QPainter(self).fillRect(self.rect(), QColor(Colors.APP_BG))

    def eventFilter(self, watched, event) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self.raise_()
        super().showEvent(event)
