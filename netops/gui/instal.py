import hashlib
import os
import re
import sys
import tempfile
import urllib.request

from netops.core.elevate import LaunchError, run_as_admin
from netops.i18n import _
from netops.gui.animations import BlurFadeEffect, tween

from PySide6.QtCore import (QEasingCurve, QPointF, QRectF, Qt, QThread, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QGraphicsBlurEffect,
                               QGraphicsPixmapItem, QGraphicsScene,
                               QGraphicsView, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

# ===================== НАЛАШТУВАННЯ =====================
# Dead Zone Optimizer (версія Pro) - окрема програма. Заповнюється, коли її EXE опубліковано:
# пряме HTTPS-посилання на файл і його SHA256 (PowerShell: Get-FileHash "файл.exe").
# Поки щось із двох порожнє, нічого не завантажується й не запускається.
DOWNLOAD_URL = "https://github.com/Clenly/just-for-fun/releases/download/v2.0.0/DeadZoneOptimazer.exe"
SHA256 = "4befa35abe6448cb44d5ebd0f618cc1a8136fce6c9774e471f416e8592451053"
EXE_NAME = "DeadZoneOptimizer.exe"
LOGO_PATH = ""                 # шлях до PNG-логотипу; порожньо = червоний текст DEAD ZONE

ACCENT = "#a31515"
CARD_BG = "#1d1e20"
CARD_BORDER = "#4a4b4e"
TEXT = "#d0d0d0"
MUTED = "#707174"
ERROR = "#d84a4a"

CARD_W, CARD_H = 560, 280
WIN_W, WIN_H = 760, 440          # вікно більше за картку: запас під збільшення

# морф-анімація завершення (мс)
T_ZOOM, T_BLUR, T_FOCUS = 520, 520, 900
ZOOM = 0.18                      # на скільки картка збільшується (0.18 = +18%)
MAX_BLUR = 20                    # максимальне розмиття, px


# ===================== ДОПОМІЖНЕ =====================
def make_font(px, bold=False, spacing=0.0):
    f = QFont("Segoe UI")
    f.setFamilies(["Montserrat", "Segoe UI", "Arial"])
    f.setPixelSize(px)
    f.setBold(bold)
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


def make_label(text, px, color, bold=False, spacing=0.0):
    lbl = QLabel(text)
    lbl.setAlignment(Qt.AlignCenter)
    lbl.setFont(make_font(px, bold, spacing))
    lbl.setStyleSheet(f"color:{color}; background:transparent;")
    return lbl


def make_logo():
    lbl = QLabel()
    lbl.setAlignment(Qt.AlignCenter)
    lbl.setFixedHeight(38)
    if LOGO_PATH and os.path.exists(LOGO_PATH):
        lbl.setPixmap(QPixmap(LOGO_PATH).scaledToHeight(36, Qt.SmoothTransformation))
    else:
        lbl.setText("DEAD ZONE")
        lbl.setFont(make_font(34, True, 2))
        lbl.setStyleSheet(f"color:{ACCENT}; background:transparent;")
    return lbl


def make_button(text, w=180, h=34):
    b = QPushButton(text)
    b.setFixedSize(w, h)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    b.setFont(make_font(11, True, 1.5))
    b.setStyleSheet(f"""
        QPushButton {{ color:{TEXT}; background:transparent;
            border:1px solid {ACCENT}; border-radius:{h // 2}px; }}
        QPushButton:hover {{ background:{ACCENT}; color:white; }}
    """)
    return b


def clamp01(x):
    return max(0.0, min(1.0, x))


def is_published() -> bool:
    """Чи задано, що саме завантажувати: HTTPS-посилання та коректний SHA256."""
    return DOWNLOAD_URL.startswith("https://") and bool(re.fullmatch(r"[0-9a-fA-F]{64}", SHA256 or ""))


def install_path() -> str:
    """
    Шлях для нового завантаження: використовуємо основну теку без створення додаткових папок.
    EXE з правами адміністратора підхоплює DLL зі своєї теки, тому в ній не повинно бути нічого стороннього.
    """
    base = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "Microsoft", "Windows", "Explorer")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, EXE_NAME)



# ===================== ЗАВАНТАЖЕННЯ =====================
class DownloadThread(QThread):
    progress = Signal(float, float)   # скачано байт, всього байт (0 якщо невідомо)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, url, dest, sha256=None):
        super().__init__()
        self.url, self.dest, self.sha256 = url, dest, sha256

    def run(self):
        if not self.sha256:
            # Без контрольної суми файл не можна перевірити - не завантажуємо нічого
            self.failed.emit(_("Download refused: no checksum to verify the file"))
            return
        if not self.url.startswith("https://"):
            self.failed.emit(_("Download refused: the address is not HTTPS"))
            return
        tmp = self.dest + ".part"
        try:
            os.makedirs(os.path.dirname(self.dest), exist_ok=True)
            h = hashlib.sha256()
            req = urllib.request.Request(self.url, headers={"User-Agent": "DeadZoneInstaller"})
            with urllib.request.urlopen(req, timeout=15) as r, open(tmp, "wb") as f:
                total = int(r.headers.get("Content-Length", 0))
                done = 0
                while chunk := r.read(64 * 1024):
                    if self.isInterruptionRequested():
                        raise InterruptedError(_("Cancelled"))
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    self.progress.emit(done, total)

            if self.sha256 and h.hexdigest().lower() != self.sha256.lower():
                raise ValueError(_("File is corrupted: hash mismatch"))

            os.replace(tmp, self.dest)
            self.finished_ok.emit(self.dest)
        except Exception as e:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            self.failed.emit(str(e))


# ===================== ТОНКА СМУЖКА =====================
class ThinBar(QWidget):
    """Смужка 130x4. Без відомого розміру крутиться як CSS-loader, інакше показує прогрес."""
    W, H = 130, 4

    def __init__(self):
        super().__init__()
        self.setFixedSize(self.W, self.H)
        self._indet = True
        self._value = 0.0
        self._phase = 0.0

        self._loop = QVariantAnimation(self)
        self._loop.setStartValue(0.0)
        self._loop.setEndValue(1.0)
        self._loop.setDuration(1000)
        self._loop.setLoopCount(-1)
        self._loop.valueChanged.connect(self._on_phase)
        self._loop.start()

        self._tween = QVariantAnimation(self)
        self._tween.setDuration(220)
        self._tween.setEasingCurve(QEasingCurve.OutCubic)
        self._tween.valueChanged.connect(self._on_tween)

    def set_indeterminate(self, on):
        self._indet = on
        if on:
            self._loop.start()
        else:
            self._loop.stop()
        self.update()

    def set_progress(self, v):
        if self._indet:
            self.set_indeterminate(False)
        self._tween.stop()
        self._tween.setStartValue(self._value)
        self._tween.setEndValue(clamp01(v))
        self._tween.start()

    def _on_phase(self, v):
        self._phase = float(v)
        self.update()

    def _on_tween(self, v):
        self._value = float(v)
        self.update()

    @staticmethod
    def _smooth(t):
        return t * t * (3 - 2 * t)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        r = self.H / 2

        p.setBrush(QColor("#6a6b6e"))
        p.drawRoundedRect(QRectF(0, 0, self.W, self.H), r, r)

        if self._indet:
            t = self._phase
            if t < 0.5:
                x1, x2 = 0, self.W * self._smooth(t / 0.5)
            else:
                x1, x2 = self.W * self._smooth((t - 0.5) / 0.5), self.W
        else:
            x1, x2 = 0, self.W * self._value

        if x2 - x1 >= 1:
            p.setBrush(QColor(ACCENT))
            p.drawRoundedRect(QRectF(x1, 0, x2 - x1, self.H), r, r)


# ===================== КАРТКИ =====================
class CardBase(QWidget):
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(CARD_BORDER), 1))
        p.setBrush(QColor(CARD_BG))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 22, 22)


class LoadingCard(CardBase):
    def __init__(self, parent):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 46, 30, 0)
        lay.setSpacing(0)

        lay.addWidget(make_logo())
        lay.addSpacing(20)

        title = make_label("Dead Zone Optimizer", 15, TEXT, True)
        title.setFixedHeight(20)
        lay.addWidget(title)
        lay.addSpacing(36)

        self.bar = ThinBar()
        lay.addWidget(self.bar, 0, Qt.AlignHCenter)
        lay.addSpacing(28)

        self.status = make_label("", 11, MUTED)
        self.status.setFixedHeight(16)
        lay.addWidget(self.status)
        lay.addSpacing(10)

        self.retry = make_button(_("RETRY"), 150, 30)
        self.retry.hide()
        self.close_button = make_button(_("CLOSE"), 150, 30)   # вікно без рамки: інакше лише Esc
        self.close_button.hide()
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.retry)
        buttons.addWidget(self.close_button)
        buttons.addStretch()
        lay.addLayout(buttons)
        lay.addStretch()

    def set_status(self, text, error=False):
        color = ERROR if error else MUTED
        self.status.setStyleSheet(f"color:{color}; background:transparent;")
        self.status.setText(text)


class CheckIcon(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(44, 44)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(ACCENT), 2.2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(2, 2, 40, 40))

        path = QPainterPath()
        path.moveTo(13, 23)
        path.lineTo(20, 30)
        path.lineTo(32, 16)
        pen = QPen(QColor("#e8e8e8"), 2.8)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawPath(path)


class DoneCard(CardBase):
    def __init__(self, parent):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 34, 30, 0)
        lay.setSpacing(0)

        lay.addWidget(make_logo())
        lay.addSpacing(16)
        lay.addWidget(CheckIcon(), 0, Qt.AlignHCenter)
        lay.addSpacing(12)

        title = make_label(_("Installation complete"), 15, TEXT, True)
        title.setFixedHeight(20)
        lay.addWidget(title)
        lay.addSpacing(6)

        sub = make_label(_("Dead Zone Optimizer has been started"), 11, MUTED)
        sub.setFixedHeight(16)
        lay.addWidget(sub)
        lay.addSpacing(18)

        self.button = make_button(_("CLOSE"))
        lay.addWidget(self.button, 0, Qt.AlignHCenter)
        lay.addStretch()


# ===================== МОРФ-АНІМАЦІЯ =====================
class MorphOverlay(QGraphicsView):
    """Збільшення -> розмиття (з перетіканням у новий екран) -> фокус."""
    played = Signal()

    def __init__(self, parent, w, h):
        super().__init__(parent)
        self.setStyleSheet("QGraphicsView { background: transparent; border: none; }")
        self.viewport().setAutoFillBackground(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setInteractive(False)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)

        self._scene = QGraphicsScene(0, 0, w, h, self)
        self.setScene(self._scene)

        self._out = QEasingCurve(QEasingCurve.OutCubic)
        self._out4 = QEasingCurve(QEasingCurve.OutQuart)
        self._inout = QEasingCurve(QEasingCurve.InOutQuad)

        total = T_ZOOM + T_BLUR + T_FOCUS
        self._anim = tween(self, total, self._tick, on_finished=self._finish, end=float(total))
        self.hide()

    def _make_item(self, pix, pos, z):
        item = QGraphicsPixmapItem(pix)
        item.setTransformationMode(Qt.SmoothTransformation)
        item.setPos(pos)
        item.setTransformOriginPoint(item.boundingRect().center())
        item.setZValue(z)
        fx = BlurFadeEffect(QGraphicsBlurEffect.BlurHint.QualityHint)
        item.setGraphicsEffect(fx)
        self._scene.addItem(item)
        return item, fx

    def play(self, pix_old, pix_new, pos):
        self._scene.clear()
        self._a, self._fa = self._make_item(pix_old, pos, 1)
        self._b, self._fb = self._make_item(pix_new, pos, 2)
        self._tick(0.0)
        self.show()
        self.raise_()
        self._anim.start()

    def _tick(self, ms):
        ms = float(ms)
        p1 = clamp01(ms / T_ZOOM)
        p2 = clamp01((ms - T_ZOOM) / T_BLUR)
        p3 = clamp01((ms - T_ZOOM - T_BLUR) / T_FOCUS)

        zoom = self._out.valueForProgress(p1)     # 1) збільшення
        mix = self._inout.valueForProgress(p2)    # 2) розмиття і перетікання
        shrink = self._out.valueForProgress(p3)   # 3) повернення до розміру
        focus = self._out4.valueForProgress(p3)   # 3) різкість

        # старий екран: збільшується, розмивається, зникає
        self._a.setScale(1 + ZOOM * zoom + 0.06 * mix)
        self._fa.set_state(MAX_BLUR * mix, 1 - mix)

        # новий екран: з'являється розмитим і збільшеним, потім фокусується
        self._b.setScale(1 + ZOOM * (1 - shrink))
        self._fb.set_state(MAX_BLUR * (1 - focus), mix)

    def _finish(self):
        self.played.emit()


# ===================== ВІКНО ІНСТАЛЕРА =====================
class Installer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(WIN_W, WIN_H)
        self._drag = None
        self.dl = None

        ox, oy = (WIN_W - CARD_W) // 2, (WIN_H - CARD_H) // 2
        self._card_pos = QPointF(ox, oy)

        self.card = LoadingCard(self)
        self.card.setGeometry(ox, oy, CARD_W, CARD_H)
        self.card.retry.clicked.connect(self.start)
        self.card.close_button.clicked.connect(self.close)
        self._downloaded = ""      # перевірений файл: повтор після відмови UAC не качає його знову

        self.done_card = DoneCard(self)
        self.done_card.setGeometry(ox, oy, CARD_W, CARD_H)
        self.done_card.button.clicked.connect(self.close)
        self.done_card.hide()

        self.overlay = MorphOverlay(self, WIN_W, WIN_H)
        self.overlay.setGeometry(0, 0, WIN_W, WIN_H)
        self.overlay.played.connect(self._show_done)

        scr = QApplication.primaryScreen().availableGeometry()
        self.move(scr.center() - self.rect().center())

    # --- завантаження ---
    def start(self):
        self.card.retry.hide()
        self.card.close_button.hide()
        if not is_published():
            self.card.bar.set_indeterminate(False)
            self.card.set_status(_("The Optimizer is not published yet"), error=True)
            self.card.close_button.show()
            return
        if self._downloaded and os.path.exists(self._downloaded):
            self._launch()
            return
        self.card.set_status(_("Connecting to the server…"))
        self.card.bar.set_indeterminate(True)

        self.dl = DownloadThread(DOWNLOAD_URL, install_path(), SHA256)
        self.dl.progress.connect(self._on_progress)
        self.dl.finished_ok.connect(self._on_ok)
        self.dl.failed.connect(self._on_fail)
        self.dl.start()

    def _on_progress(self, done, total):
        mb = 1024 * 1024
        if total > 0:
            self.card.bar.set_progress(done / total)
            self.card.set_status(
                _("Downloading components… {percent}% · {done:.1f} / {total:.1f} MB").format(
                    percent=int(done * 100 / total), done=done / mb, total=total / mb))
        else:
            self.card.set_status(_("Downloading components… {done:.1f} MB").format(done=done / mb))

    def _on_ok(self, path):
        self._downloaded = path
        self.card.bar.set_progress(1.0)
        self.card.set_status(_("Starting the Optimizer: confirm administrator rights…"))
        QTimer.singleShot(700, self._launch)      # напис встигає з'явитися до запиту UAC

    def _launch(self):
        if not self.isVisible():                  # вікно закрили: нічого не запускаємо
            return
        try:
            run_as_admin(self._downloaded, SHA256)
        except LaunchError as exc:
            self._on_fail(str(exc))
            return
        self.morph()

    def _on_fail(self, msg):
        self.card.bar.set_indeterminate(False)
        self.card.bar.set_progress(0.0)
        self.card.set_status(_("Error: {message}").format(message=msg), error=True)
        self.card.retry.show()
        self.card.close_button.show()

    # --- морф-перехід до екрана завершення ---
    def morph(self):
        pix_old = self.card.grab()

        self.done_card.layout().activate()
        self.done_card.show()
        pix_new = self.done_card.grab()
        self.done_card.hide()
        self.card.hide()

        self.overlay.play(pix_old, pix_new, self._card_pos)

    def _show_done(self):
        self.done_card.show()
        self.overlay.hide()

    # --- вікно без рамки: перетягування, Esc, коректне закриття ---
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _):
        self._drag = None

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()

    def closeEvent(self, e):
        if self.dl is not None and self.dl.isRunning():
            self.dl.requestInterruption()
            self.dl.wait(2000)
        super().closeEvent(e)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Installer()
    w.show()
    QTimer.singleShot(500, w.start)     # старт одразу після появи вікна
    sys.exit(app.exec())