"""
Dead Zone — точка входу.
Запуск: python -m netops
"""

import sys
from pathlib import Path
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication
import netops
from netops.gui.main_window import MainWindow


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("Dead Zone")
    app.setApplicationVersion(getattr(netops, "__version__", "0.3.0"))

    # Реєстрація та встановлення акцентного шрифту Montserrat
    font_path = Path(__file__).resolve().parent / "assets" / "fonts" / "Montserrat.ttf"
    if font_path.exists():
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        if font_id != -1:
            families = QFontDatabase.applicationFontFamilies(font_id)
            if families:
                app.setFont(QFont(families[0], 10))
            else:
                app.setFont(QFont("Montserrat", 10))
        else:
            app.setFont(QFont("Montserrat", 10))
    else:
        app.setFont(QFont("Montserrat", 10))

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
