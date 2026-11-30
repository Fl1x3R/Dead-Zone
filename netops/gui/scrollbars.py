"""
gui/scrollbars.py
=================
Єдиний вигляд смуг прокрутки в усій програмі (за прикладом користувача): тонка темна доріжка,
округлий сірий повзунок і маленькі трикутні стрілки на кінцях. Застосовується до всього застосунку,
тож діє й у списках, діалогах і випадних меню.
"""

from __future__ import annotations

from netops.gui.theme import ICONS_DIR

_TRACK = "#1f2022"
_HANDLE = "#76777a"
_HANDLE_HOVER = "#9a9b9e"


def _arrow(name: str) -> str:
    return (ICONS_DIR / f"scroll_{name}.png").as_posix()


def stylesheet() -> str:
    return f"""
QScrollBar:vertical {{ background: {_TRACK}; width: 14px; margin: 14px 0 14px 0; border: none; }}
QScrollBar:horizontal {{ background: {_TRACK}; height: 14px; margin: 0 14px 0 14px; border: none; }}
QScrollBar::handle:vertical {{ background: {_HANDLE}; min-height: 32px; margin: 0 4px; border-radius: 3px; }}
QScrollBar::handle:horizontal {{ background: {_HANDLE}; min-width: 32px; margin: 4px 0; border-radius: 3px; }}
QScrollBar::handle:hover {{ background: {_HANDLE_HOVER}; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QScrollBar::sub-line:vertical {{ background: {_TRACK}; height: 14px; subcontrol-position: top; subcontrol-origin: margin; border: none; }}
QScrollBar::add-line:vertical {{ background: {_TRACK}; height: 14px; subcontrol-position: bottom; subcontrol-origin: margin; border: none; }}
QScrollBar::sub-line:horizontal {{ background: {_TRACK}; width: 14px; subcontrol-position: left; subcontrol-origin: margin; border: none; }}
QScrollBar::add-line:horizontal {{ background: {_TRACK}; width: 14px; subcontrol-position: right; subcontrol-origin: margin; border: none; }}
QScrollBar::up-arrow:vertical {{ image: url({_arrow("up")}); width: 8px; height: 8px; }}
QScrollBar::down-arrow:vertical {{ image: url({_arrow("down")}); width: 8px; height: 8px; }}
QScrollBar::left-arrow:horizontal {{ image: url({_arrow("left")}); width: 8px; height: 8px; }}
QScrollBar::right-arrow:horizontal {{ image: url({_arrow("right")}); width: 8px; height: 8px; }}
"""


def install(app) -> None:
    """Додати стиль смуг до стилю застосунку (один раз)."""
    if app is None or app.property("dz_scrollbars"):
        return
    app.setStyleSheet(app.styleSheet() + stylesheet())
    app.setProperty("dz_scrollbars", True)
