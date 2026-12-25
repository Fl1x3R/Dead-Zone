"""
Dead Zone — точка входу.
Запуск: python -m netops
"""

import logging
import os
import sys
from pathlib import Path

# OpenBLAS (numpy, scipy) резервує пам'ять на кожне ядро ще під час імпорту - сотні МБ на 12 ядрах.
# Програмі вистачає одного потоку. Рядок має стояти до першого імпорту numpy.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

# Типовий рушій тексту Qt (DirectWrite) заради одного символу, якого немає в Montserrat, відкриває всі
# шрифти Windows (сотні файлів) і тримає їх у пам'яті. FreeType дає той самий вигляд і на ~45 МБ менше.
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=freetype")

from PySide6.QtCore import QElapsedTimer, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPalette
from PySide6.QtWidgets import QApplication
import netops
from netops.gui.loading_screen import LoadingScreen


def _start_minimized(app: QApplication, restored=None) -> bool:
    """Створити головне вікно без показу (лише трей). False - показати звичайний запуск."""
    from PySide6.QtWidgets import QSystemTrayIcon
    from netops.config.settings import Settings

    if not Settings.instance().get("setup_completed", False):
        return False
    from netops.gui.main_window import MainWindow

    window = MainWindow()
    window.report_restore(restored)
    app._main_window = window
    if QSystemTrayIcon.isSystemTrayAvailable():
        app.setQuitOnLastWindowClosed(False)   # вікна ще немає на екрані; вихід - з меню трея
    else:
        window.showMinimized()                 # без трея - хоча б на панелі завдань
    return True


def main() -> None:
    # Забезпечення відображення іконки у панелі завдань Windows
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("deadzone.netops.app.v1")
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.setApplicationName("Dead Zone")
    app.setApplicationVersion(getattr(netops, "__version__", "0.3.3"))

    # Встановлення іконки додатку
    icon_path = Path(__file__).resolve().parent / "assets" / "ico" / "icon.ico"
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
    palette = app.palette()
    palette.setColor(QPalette.ColorRole.Link, QColor("#e06a6a"))   # типовий синій не видно на темному тлі
    app.setPalette(palette)

    # Відновлення з копії, вибраної минулого разу: до відкриття налаштувань і бази
    restored = None
    try:
        from netops.config import settings as settings_module
        from netops.core.backup import apply_pending
        restored = apply_pending(settings_module._PROJECT_ROOT, settings_module._SETTINGS_FILE)
    except Exception:
        logging.getLogger(__name__).exception("Restore failed")

    # Мова екрана завантаження береться з налаштувань ще до створення головного вікна
    try:
        from netops.config.settings import Settings
        from netops.i18n import set_language
        set_language(Settings.instance().get("language", "uk"))
        from netops.gui.setup_screen import apply_layout_direction
        apply_layout_direction()
    except Exception:
        pass

    # Автозапуск з Windows (--minimized, версія 0.4.4): без екрана завантаження, одразу в трей.
    # Перший запуск (екран вибору мови ще не пройдено) завжди показує вікно.
    if "--minimized" in sys.argv[1:] and _start_minimized(app, restored):
        sys.exit(app.exec())

    loading = LoadingScreen()
    loading_started = QElapsedTimer()
    loading_started.start()
    loading.show()
    app.processEvents()

    def show_main_window() -> None:
        from netops.gui.main_window import MainWindow

        window = MainWindow()
        window.report_restore(restored)
        # Екран вибору мови (лише перший раз або після скидання) готується під екраном завантаження,
        # тож анімація відкриття показує одразу його, а не програму
        setup_screen = window.maybe_show_setup_screen()
        loading.attach_to(window)
        loading.set_status(window.startup_status_text())
        window.startup_progress.connect(loading.set_status)

        def finish_splash() -> None:
            def start_welcome() -> None:
                def close_loading_overlay() -> None:
                    loading.close()
                    window.raise_()
                    if setup_screen is not None:
                        setup_screen.setFocus()

                # Далі екран вибору мови - він сам вітає користувача, тож «Ласкаво просимо» не показується
                loading.show_welcome(close_loading_overlay, skip_welcome=setup_screen is not None)

            # Respect readiness and let the loading state be visible first.
            QTimer.singleShot(max(0, 1200 - loading_started.elapsed()), start_welcome)

        window.startup_ready.connect(finish_splash)
        window.show()
        loading.show()
        loading.raise_()
        app._main_window = window
        app._loading_overlay = loading

    QTimer.singleShot(0, show_main_window)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
