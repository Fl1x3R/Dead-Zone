"""
Dead Zone — точка входу.
Запуск: python -m netops
"""

import sys
from PySide6.QtWidgets import QApplication
import netops
from netops.gui.main_window import MainWindow


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("Dead Zone")
    app.setApplicationVersion(getattr(netops, "__version__", "0.3.0"))

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
