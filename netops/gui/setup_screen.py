"""
gui/setup_screen.py
===================
Екран після завантаження: вибір мови з «рідинним» морф-переходом між двома мовами, список інших мов
і налаштування показу пакетів на топології (слайдер і «Авто»).
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import (
    QEvent, QPointF, Qt, QTimer, Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget,
)

from netops.config.settings import Settings
from netops.gui.animations import MORPH_MS, LiquidToggle, MorphText, squeeze_change, squeeze_out
from netops.gui.theme import Colors, Fonts
from netops.gui.topology import MAX_PERCENT, MIN_PERCENT, initial_percent
from netops.gui.wheel_guard import WheelGuard
from netops.i18n import _, current_language, is_rtl, set_language

_ACCENT_FILL = "#8A0F0F"

# Дві доступні мови (код, назва рідною мовою): зліва та справа
PRIMARY_LANGUAGES = (("uk", "Українська (UK)"), ("en", "English (GB)"))

# Після «Продовжити»: заголовок перетікає у привітання (600 мс), трохи тримається, потім екран зникає
_GREET_HOLD_MS = 900
_FADE_MS = 450

# Інші популярні мови (випадний список). Назви - рідними мовами.
OTHER_LANGUAGES = (
    ("zh", "中文"), ("hi", "हिन्दी"), ("es", "Español"), ("ar", "العربية"), ("fr", "Français"), ("bn", "বাংলা"),
    ("pt", "Português"), ("ur", "اردو"), ("id", "Bahasa Indonesia"), ("de", "Deutsch"), ("ja", "日本語"),
    ("tr", "Türkçe"), ("ko", "한국어"), ("vi", "Tiếng Việt"), ("it", "Italiano"), ("pl", "Polski"),
)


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


def apply_layout_direction() -> None:
    """Дзеркалити інтерфейс для мов, що пишуться справа наліво (арабська, урду), і повертати назад."""
    app = QApplication.instance()
    if app is None:
        return
    direction = Qt.LayoutDirection.RightToLeft if is_rtl() else Qt.LayoutDirection.LeftToRight
    if app.layoutDirection() != direction:
        app.setLayoutDirection(direction)


class OtherLanguagesCombo(_ArrowCombo):
    """Випадний список решти мов; перший пункт - заголовок, коли активна українська чи англійська."""

    language_chosen = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.addItem(_("Other languages…"), "")
        for code, name in OTHER_LANGUAGES:
            self.addItem(name, code)
        self.setMaxVisibleItems(len(OTHER_LANGUAGES) + 1)
        self.activated.connect(self._on_activated)
        self.sync()

    def sync(self) -> None:
        """Показати активну мову (або заголовок) і перекласти заголовок."""
        self.setItemText(0, _("Other languages…"))
        self.setCurrentIndex(max(0, self.findData(current_language())))

    def _on_activated(self, index: int) -> None:
        code = self.itemData(index)
        if code and code != current_language():
            self.language_chosen.emit(code)
        else:
            self.sync()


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

        self._morph = LiquidToggle(PRIMARY_LANGUAGES, current_language())
        self._morph.selected.connect(self._on_language_selected)
        lyt.addWidget(self._morph)

        self._cmb_other = OtherLanguagesCombo()
        self._cmb_other.language_chosen.connect(self._on_language_selected)
        lyt.addWidget(self._cmb_other)
        lyt.addSpacing(6)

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
        self._wheel_guard = WheelGuard(self)       # коліщатко не змінює мову й частку пакетів
        self._wheel_guard.protect(self)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._title.setText(_("Choose the interface language"))
        self._subtitle.setText(_("You can change it later in the settings"))
        self._cmb_other.sync()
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
        squeeze_change(self, lambda: self._switch_language(code), depth=0.03, hole=self._morph)

    def _switch_language(self, code: str) -> None:
        set_language(code)
        apply_layout_direction()
        self._morph.select(code)
        self.language_chosen.emit(code)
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
        self._greet()

    def _greet(self) -> None:
        """Привітання мовою вибору: заголовок морфом переходить у «Welcome», далі екран плавно зникає."""
        self._title.setText(_("Welcome"))
        self._subtitle.setText("")
        QTimer.singleShot(MORPH_MS + _GREET_HOLD_MS, self._start_fade)

    def _start_fade(self) -> None:
        squeeze_out(self, _FADE_MS, self._finish)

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
