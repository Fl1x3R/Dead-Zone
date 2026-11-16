"""Shared visual tokens for the Dead Zone interface.

Keep application colors and font families here so tabs and dialogs use the
same visual language. Component geometry and state-dependent behavior remain
with the component that owns them.
"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from netops.core.models import NodeType


class Colors:
    # ── Палітра Dead Zone ──────────────────────────────────────────────
    # Основний фон та поверхні
    APP_BG = "#252627"           # carbon_black: Основний фон
    SURFACE = "#252627"          # Панелі та контейнери
    SURFACE_ALT = "#252627"      # Альтернативна поверхня
    PANEL = "#252627"            # Темні панелі
    PANEL_DARK = "#252627"       # Фон графіків
    PANEL_CARD = "#252627"       # Фон KPI-карток
    SURFACE_RAISED = "#1d1e1f"   # Затемнена поверхня під вікнами графіків
    SURFACE_CARD = "#212223"     # Темна поверхня карток
    PANEL_ALT = "#252627"        # Чергування таблиць
    GRID = "#252627"             # Сітка
    HOVER = "rgba(138, 15, 15, 46)"  # Ненав'язливе підсвічування акцентом
    SELECT = "#252627"           # Вибір елемента
    INPUT = "#252627"            # Поля вводу

    # Рамки та межі
    BORDER = "#969696"           # bg_card: Рамки (#969696)
    BORDER_SOFT = "#737373"      # М'які розділювачі (#737373)
    BORDER_INPUT = "#737373"     # Рамки інпутів (#737373)

    # Текст
    TEXT = "#CAC9C9"             # text_primary: Основний текст (#CAC9C9)
    TEXT_PRIMARY = "#CAC9C9"     # Основний текст
    TEXT_BRIGHT = "#CAC9C9"      # Найсвітліший колір тексту палітри
    TEXT_MUTED = "#737373"       # text_muted: Приглушений текст (#737373)
    TEXT_DIM = "#969696"         # Текст додаткових позначок

    # Акцентні кольори
    ACCENT = "#aa1212"           # Основний акцент
    ACCENT_ALT = "#969696"       # Другорядний акцент
    ACCENT_HOVER = "#a62121"     # Наведення на акцент
    ACCENT_PRESSED = "#5c0a0a"   # Натискання на акцент

    # Іконки
    ICON = "#969696"             # Іконки інтерфейсу (#969696)

    # Семантичні показники. Восьмизначні зразки з дизайну трактуємо як
    # #RRGGBBAA: прозорість задаємо окремо для пензлів і заливок.
    SUCCESS = "#00cd0e"          # green: Позитивні показники (#00cd0e)
    SUCCESS_RGBA = "rgba(0, 205, 14, 143)"
    SUCCESS_RGBA_TUPLE = (0, 205, 14, 143)
    CRITICAL = "#c01414"         # red: Негативні показники / втрати (#c01414)
    CRITICAL_RGBA = "rgba(192, 20, 20, 255)"  # #c01414ff
    EVENT_CRITICAL = "#cd4800"   # accent_orange: Попередження / трафік (#cd4800)
    WARNING = "#e0c00e"          # yellow: Попередження (#e0c00e)
    JITTER = "#6d0bb7"           # purple: Затримка / jitter (#6d0bb7)
    RTT = WARNING                 # Затримка RTT
    JITTER_RGBA = "rgba(109, 11, 183, 181)"
    JITTER_RGBA_TUPLE = (109, 11, 183, 181)
    INTERNET = "#6d0bb7"         # purple: Зовнішній інтернет (#6d0bb7)
    TOPOLOGY_ONLINE = "#17851e"  # Онлайн-вузли в топології
    TOPOLOGY_HOP = "#CAC9C9"     # Вузли-хопи; іконки зберігають Colors.ICON
    TOPOLOGY_LINK = BORDER       # Невідомий або WAN-зв'язок
    TOPOLOGY_EDGE_LABEL = TEXT_MUTED
    RX = SUCCESS                 # Прийом у дашборді й графіку
    TX = CRITICAL                # Передача у дашборді й графіку
    DEVICES = ACCENT_ALT          # Кількість пристроїв у дашборді
    OFFLINE = "#737373"          # text_muted: Офлайн (#737373)
    GOLD = "#e0c00e"             # 1-е місце
    SILVER = "#969696"           # 2-е місце
    BRONZE = "#cd4800"           # 3-є місце


class Fonts:
    BODY = "Montserrat"
    DISPLAY = "MuseoModerno"
    MONOSPACE = "Consolas"


ICONS_DIR = Path(__file__).resolve().parents[1] / "assets" / "ico"


class Icons:
    """Paths to the PNG icon set in assets/ico."""
    MENU = ICONS_DIR / "icons_menu.png"
    SETTINGS = ICONS_DIR / "settings.png"
    CHART_WINDOWS = ICONS_DIR / "CHART_WINDOWS.png"
    LAYOUT = ICONS_DIR / "LAYOUT.png"
    FIT = ICONS_DIR / "FIT.png"
    SETTINGS_SMALL = SETTINGS
    ARRANGE = SETTINGS_SMALL
    ARRANGE_SIZE = (14, 14)
    ONLINE = ICONS_DIR / "ONLINE.png"
    OFFLINE = ICONS_DIR / "OFFLINE.png"
    STATUS_UNKNOWN = ICONS_DIR / "STATUS_UNKNOWN.png"
    REFRESH = ICONS_DIR / "REFRESH.png"
    PROGRESS = REFRESH
    SEARCH = ICONS_DIR / "SEARCH.png"
    DOWNLOAD = ICONS_DIR / "DOWNLOAD.png"
    UPLOAD = ICONS_DIR / "UPLOAD.png"
    DASHBOARD = ICONS_DIR / "DASHBOARD.png"
    TOPOLOGY = ICONS_DIR / "TOPOLOGY.png"
    EVENTS = ICONS_DIR / "EVENTS.png"
    RECOMMENDATIONS = ICONS_DIR / "RECOMMENDATIONS.png"
    TRAFFIC = ICONS_DIR / "TRAFFIC.png"
    UTILIZATION = ICONS_DIR / "UTILIZATION.png"
    LATENCY = ICONS_DIR / "LATENCY.png"
    LOSS = ICONS_DIR / "LOSS.png"
    JITTER = ICONS_DIR / "JITTER.png"
    DEVICE = ICONS_DIR / "DEVICE.png"
    COMPUTER = ICONS_DIR / "COMPUTER.png"
    TOP_DEVICES = ICONS_DIR / "TOP_DEVICES.png"
    GATEWAY = ICONS_DIR / "GATEWAY.png"
    DNS = ICONS_DIR / "DNS.png"
    INTERNET = ICONS_DIR / "INTERNET.png"
    WARNING = ICONS_DIR / "WARNING.png"
    UNKNOWN = ICONS_DIR / "UNKNOWN.png"


class Glyphs:
    """Текстові заглушки без емодзі для сумісності."""
    MENU = ""
    SETTINGS = ""
    CHART_WINDOWS = ""
    LAYOUT = ""
    FIT = ""
    ARRANGE = ""
    ONLINE = ""
    OFFLINE = ""
    STATUS_UNKNOWN = ""
    PROGRESS = ""
    UK_FLAG = ""
    GB_FLAG = ""
    TRACEROUTE = ""
    INFO = ""
    REFRESH = ""
    SEARCH = ""
    DOWNLOAD = ""
    UPLOAD = ""
    DASHBOARD = ""
    TOPOLOGY = ""
    EVENTS = ""
    RECOMMENDATIONS = ""
    TRAFFIC = ""
    UTILIZATION = ""
    LATENCY = ""
    LOSS = ""
    JITTER = ""
    DEVICE = ""
    COMPUTER = ""
    TOP_DEVICES = ""
    GATEWAY = ""
    DNS = ""
    INTERNET = ""
    WARNING = ""
    UNKNOWN = ""


NODE_ICONS = {
    NodeType.PC: Icons.COMPUTER,
    NodeType.ROUTER: ICONS_DIR / "ROUTER.png",
    NodeType.SWITCH: ICONS_DIR / "SWITCH.png",
    NodeType.PHONE: ICONS_DIR / "PHONE.png",
    NodeType.TV: ICONS_DIR / "TV.png",
    NodeType.IOT: ICONS_DIR / "IOT.png",
    NodeType.HOP: ICONS_DIR / "HOP.png",
    NodeType.INTERNET: Icons.INTERNET,
    NodeType.UNKNOWN: Icons.UNKNOWN,
}

NODE_GLYPHS = {
    NodeType.PC: "",
    NodeType.ROUTER: "",
    NodeType.SWITCH: "",
    NodeType.PHONE: "",
    NodeType.TV: "",
    NodeType.IOT: "",
    NodeType.HOP: "",
    NodeType.INTERNET: "",
    NodeType.UNKNOWN: "",
}


def asset_path(name: str) -> Path:
    """Resolve a bundled GUI asset independently of the current directory."""
    gui_dir = Path(__file__).resolve().parent
    candidates = (gui_dir / name, gui_dir.parent / "assets" / name)
    return next((path for path in candidates if path.exists()), candidates[0])


# Image resources live beside this module; callers use these shared paths.
LOGO_PATH = asset_path("Logo.png")
APP_ICON_PATH = asset_path("icon.ico")


def qcolor(value: str) -> QColor:
    """Create a QColor from a shared theme token."""
    return QColor(value)


def themed_pixmap(path: Path, color: str = Colors.ICON) -> QPixmap:
    """Load a monochrome PNG and tint it for the dark interface."""
    source = QPixmap(str(path))
    if source.isNull():
        return QPixmap()

    tinted = QPixmap(source.size())
    tinted.fill(Qt.GlobalColor.transparent)
    painter = QPainter(tinted)
    painter.drawPixmap(0, 0, source)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(tinted.rect(), QColor(color))
    painter.end()
    return tinted


def themed_icon(path: Path, color: str = Colors.ICON) -> QIcon:
    """Create a tinted QIcon from a shared PNG asset."""
    pixmap = themed_pixmap(path, color)
    return QIcon(pixmap) if not pixmap.isNull() else QIcon()
