"""
Dead Zone — точка входу.
Запуск: python -m netops
"""

import sys
from pathlib import Path
from PySide6.QtGui import QFont, QFontDatabase, QIcon
from PySide6.QtWidgets import QApplication
import netops
from netops.gui.main_window import MainWindow


def main() -> None:
    # Забезпечення відображення іконки у панелі завдань Windows
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("deadzone.netops.app.v1")
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.setApplicationName("Dead Zone")
    app.setApplicationVersion(getattr(netops, "__version__", "0.3.0"))

    # Встановлення іконки додатку
    icon_path = Path(__file__).resolve().parent / "gui" / "icon.ico"
    if not icon_path.exists():
        icon_path = Path(__file__).resolve().parent / "gui" / "Logo.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    # Реєстрація та встановлення акцентного шрифту Montserrat та шрифту заголовка MuseoModerno
    fonts_dir = Path(__file__).resolve().parent / "assets" / "fonts"
    montserrat_path = fonts_dir / "Montserrat.ttf"
    museo_path = fonts_dir / "MuseoModerno.ttf"

    if montserrat_path.exists():
        QFontDatabase.addApplicationFont(str(montserrat_path))
    if museo_path.exists():
        QFontDatabase.addApplicationFont(str(museo_path))

    app.setFont(QFont("Montserrat", 10))

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
