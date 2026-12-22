"""
Картинки вікна інсталятора з netops/assets/ico/icon.ico, щоб заміна значка діяла й тут.
Запускає installer\\build_installer.bat; аргумент - тека для готових PNG.
"""
import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QLinearGradient, QPainter

ICON = Path(__file__).resolve().parent.parent / "netops" / "assets" / "ico" / "icon.ico"


def largest_frame(path: Path) -> QImage:
    reader = QImageReader(str(path))
    frames = []
    for index in range(max(1, reader.imageCount())):
        reader.jumpToImage(index)
        frames.append(reader.read())
    best = max(frames, key=QImage.width)
    if best.isNull():
        raise SystemExit(f"Cannot read {path}")
    return best


def scaled(image: QImage, size: int) -> QImage:
    return image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    icon = largest_frame(ICON)
    # Inno Setup сам бере найближчий розмір до масштабу екрана (100-250 %)
    for size in (58, 87, 116, 147):
        if not scaled(icon, size).save(str(out / f"small-{size}.png")):
            raise SystemExit("Cannot write wizard images")
    for scale in (1, 2):
        width, height = 164 * scale, 314 * scale
        page = QImage(width, height, QImage.Format.Format_RGB32)
        painter = QPainter(page)
        gradient = QLinearGradient(0, 0, 0, height)
        gradient.setColorAt(0, QColor("#24262a"))
        gradient.setColorAt(1, QColor("#121316"))
        painter.fillRect(QRectF(0, 0, width, height), gradient)
        logo = scaled(icon, 120 * scale)
        painter.drawImage((width - logo.width()) // 2, (height - logo.height()) // 2, logo)
        painter.end()
        if not page.save(str(out / f"large-{width}.png")):
            raise SystemExit("Cannot write wizard images")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
