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
    # Surfaces
    APP_BG = "#252627"
    SURFACE = "#1a1e24"
    SURFACE_ALT = "#1e2229"
    PANEL = "#161b22"
    PANEL_DARK = "#0d1117"
    PANEL_CARD = "#0f1520"
    PANEL_ALT = "#141b26"
    GRID = "#161b22"
    HOVER = "#2a3340"
    SELECT = "#21262d"
    INPUT = "#1f2530"

    # Text and accents
    TEXT = "#CAC9C9"
    TEXT_BRIGHT = "#ffffff"
    TEXT_PRIMARY = "#c9d1d9"
    TEXT_MUTED = "#8b949e"
    TEXT_DIM = "#7aa3c8"
    BORDER = "#30363d"
    BORDER_SOFT = "#2a3340"
    BORDER_INPUT = "#3d495c"
    ACCENT = "#00bfff"
    ACCENT_ALT = "#58a6ff"
    ACCENT_PRESSED = "#0a0d14"
    ACCENT_HOVER = "#33ccff"

    # Semantic status colors
    SUCCESS = "#3fb950"
    WARNING = "#e3b341"
    CRITICAL = "#f85149"
    EVENT_CRITICAL = "#f78166"
    OFFLINE = "#484f58"
    INTERNET = "#bc8cff"
    GOLD = "#ffd700"
    SILVER = "#c0c0c0"
    BRONZE = "#cd7f32"


class Fonts:
    BODY = "Montserrat"
    DISPLAY = "MuseoModerno"
    MONOSPACE = "Consolas"
    EMOJI = "Segoe UI Emoji"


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
    """Text symbols used where a widget only accepts text (for example, plot legends)."""
    MENU = "☰"
    SETTINGS = "⚙"
    CHART_WINDOWS = "🗔"
    LAYOUT = "▦"
    FIT = "⊡"
    ARRANGE = "≡"
    ONLINE = "🟢"
    OFFLINE = "🔴"
    STATUS_UNKNOWN = "⚪"
    PROGRESS = "⟳"
    UK_FLAG = "🇺🇦"
    GB_FLAG = "🇬🇧"
    TRACEROUTE = "🛤"
    INFO = "ℹ"
    REFRESH = "↺"
    SEARCH = "🔍"
    DOWNLOAD = "⬇"
    UPLOAD = "⬆"
    DASHBOARD = "📊"
    TOPOLOGY = "🗺"
    EVENTS = "🔔"
    RECOMMENDATIONS = "💡"
    TRAFFIC = "📈"
    UTILIZATION = "📊"
    LATENCY = "⏱"
    LOSS = "📉"
    JITTER = "〰"
    DEVICE = "💻"
    COMPUTER = "🖥"
    TOP_DEVICES = "🏆"
    GATEWAY = "🏠"
    DNS = "🛡"
    INTERNET = "🌐"
    WARNING = "⚠"
    UNKNOWN = "❓"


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
    NodeType.PC: "🖥",
    NodeType.ROUTER: "📡",
    NodeType.SWITCH: "🔀",
    NodeType.PHONE: "📱",
    NodeType.TV: "📺",
    NodeType.IOT: "🔌",
    NodeType.HOP: "●",
    NodeType.INTERNET: "🌐",
    NodeType.UNKNOWN: "❓",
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


def themed_pixmap(path: Path, color: str = Colors.TEXT_BRIGHT) -> QPixmap:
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


def themed_icon(path: Path, color: str = Colors.ACCENT) -> QIcon:
    """Create a tinted QIcon from a shared PNG asset."""
    pixmap = themed_pixmap(path, color)
    return QIcon(pixmap) if not pixmap.isNull() else QIcon()
