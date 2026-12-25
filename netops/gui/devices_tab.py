"""
gui/devices_tab.py
===================
Вкладка «Пристрої» (версія 0.4.3): таблиця всіх пристроїв LAN з пошуком, фільтрами,
масовим позначенням «своїх» і редагуванням (назва/тип/нотатки/довіра).

Оновлюється таймером, поки вкладка відкрита (як і TopologyTab) - без власного опитування мережі,
дані беруться з уже наявного NetworkGraph.
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QSortFilterProxyModel, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
    QMenu, QPushButton, QScrollArea, QTableView, QVBoxLayout, QWidget,
)

from netops.analysis.graph import NetworkGraph
from netops.core.data_usage import format_bytes
from netops.core.database import Database
from netops.core.labels import is_private_vendor, node_state_label, node_type_label, vendor_label
from netops.core.models import Node, NodeType
from netops.gui import hints
from netops.gui.animations import SqueezeStack
from netops.gui.theme import ICONS_DIR, SEARCH_STYLE, Colors
from netops.i18n import N_, _

_COLUMNS = ("name", "type", "vendor", "model", "ip", "mac", "state", "trusted", "online_7d", "traffic_24h",
            "last_seen")
_HEADERS: Dict[str, str] = {
    "name": N_("Name"), "type": N_("Type"), "vendor": N_("Vendor"), "model": N_("Model"),
    "ip": "IP", "mac": "MAC", "state": N_("State"), "trusted": N_("Own"),
    "online_7d": N_("Online, 7 days"), "traffic_24h": N_("Traffic, 24 h"), "last_seen": N_("Last Active"),
}
_HEADER_HINTS: Dict[str, str] = {
    "name": N_("Name\nName you gave the device, or the one the device reports."),
    "type": N_("Type\nKind of device: phone, PC, TV, router and so on (can be set by hand)."),
    "vendor": N_("Vendor\nManufacturer of the network card, found by the MAC address."),
    "model": N_("Model\nDevice model, if it reports one itself."),
    "ip": N_("IP address\nAddress of the device in your network; the router may change it."),
    "mac": N_("MAC address\nHardware address of the network card; phones may use a random one."),
    "state": N_("State\nOnline if the device answered the last scans, otherwise offline."),
    "trusted": N_("Own\nWhether you marked the device as yours. Others are treated as unknown."),
    "online_7d": N_("Online, 7 days\nHow long the device was in the network during the last week."),
    "traffic_24h": N_("Traffic, 24 h\nDownloaded and uploaded for a day. Only routers with per-device counters."),
    "last_seen": N_("Last active\nWhen the device was seen for the last time."),
}
_REFRESH_MS = 3000
_MIN_COLUMN = 40
_NAME_MIN = 120
_HEADER_EXTRA = 24             # відступи заголовка й місце для стрілки сортування
# Випадні списки: відступ зліва, щоб текст не прилягав до краю (і в самому списку теж)
_COMBO_STYLE = ("QComboBox { padding-left: 12px; padding-right: 8px; min-height: 28px; } "
                "QComboBox QAbstractItemView { padding-left: 6px; } "
                "QComboBox QAbstractItemView::item { min-height: 26px; padding-left: 8px; }")
# Таблиця: лінії 1 px, рівні стрілки сортування праворуч від назви стовпця
_TABLE_STYLE = """
QTableView {{ background: #252627; alternate-background-color: #2a2b2d; border: 1px solid #555759;
             gridline-color: #3a3b3d; }}
QHeaderView {{ border: none; }}
QHeaderView::section {{ background: #252627; color: #969696; font-weight: bold; border: none;
                       border-right: 1px solid #555759; border-bottom: 1px solid #555759;
                       padding: 5px 20px 5px 8px; }}
QHeaderView::section:last {{ border-right: none; }}
QHeaderView::up-arrow {{ image: url({up}); width: 10px; height: 10px; subcontrol-position: center right;
                        subcontrol-origin: padding; right: 6px; }}
QHeaderView::down-arrow {{ image: url({down}); width: 10px; height: 10px; subcontrol-position: center right;
                          subcontrol-origin: padding; right: 6px; }}
"""
_SORT_ROLE = Qt.ItemDataRole.UserRole   # сортування за значенням (години онлайн - числом, а не текстом)
_WEEK_S = 7 * 86400


def _lan_nodes(graph: NetworkGraph) -> List[Node]:
    """Пристрої LAN з графа: без транзитних хопів, «Інтернету» й віртуальних (what-if) вузлів."""
    return [n for n in graph.get_all_nodes()
            if n.node_type not in (NodeType.HOP, NodeType.INTERNET) and not n.is_virtual]


class _DevicesModel(QAbstractTableModel):
    """Таблиця над списком Node; довіра ("свій"/"чужий") передається окремо з графа."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._nodes: List[Node] = []
        self.trusted: Dict[str, bool] = {}
        self.online_s: Dict[str, float] = {}   # час онлайн за 7 днів (історія доступності, 0.4.4)
        self.traffic: Dict[str, tuple] = {}    # mac -> (rx, tx) за 24 год з лічильників роутера (0.4.6)

    def set_rows(self, nodes: List[Node], trusted: Dict[str, bool],
                 online_s: Optional[Dict[str, float]] = None, traffic: Optional[Dict[str, tuple]] = None) -> None:
        self.beginResetModel()
        self._nodes = nodes
        self.trusted = trusted
        self.online_s = online_s or {}
        self.traffic = traffic or {}
        self.endResetModel()

    def node_at(self, row: int) -> Optional[Node]:
        return self._nodes[row] if 0 <= row < len(self._nodes) else None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._nodes)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(_COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return _(_HEADERS[_COLUMNS[section]])
        if role == Qt.ItemDataRole.ToolTipRole and orientation == Qt.Orientation.Horizontal:
            return _(_HEADER_HINTS[_COLUMNS[section]])
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        node = self._nodes[index.row()]
        column = _COLUMNS[index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(node, column)
        if role == _SORT_ROLE:
            if column == "online_7d":
                return self.online_s.get(node.id, 0.0)
            if column == "traffic_24h":
                return float(sum(self.traffic.get(node.mac or node.id, (0, 0))))
            if column == "last_seen":
                return node.last_seen or 0.0
            return self._text(node, column).lower()
        if role == Qt.ItemDataRole.ForegroundRole and column == "state":
            online = node.state.value == "online"
            return QColor(Colors.TOPOLOGY_ONLINE if online else Colors.TEXT_MUTED)
        if role == Qt.ItemDataRole.TextAlignmentRole and column in ("trusted", "state"):
            return Qt.AlignmentFlag.AlignCenter
        return None

    def _text(self, node: Node, column: str) -> str:
        dash = "—"
        if column == "name":
            return node.display_name()
        if column == "type":
            return node_type_label(node.node_type)
        if column == "vendor":
            return vendor_label(node.vendor) or dash
        if column == "model":
            return (node.extra or {}).get("model", "") or dash
        if column == "ip":
            return node.ip or dash
        if column == "mac":
            return node.mac or dash
        if column == "state":
            return node_state_label(node.state)
        if column == "trusted":
            return _("Yes") if self.trusted.get(node.id) else _("No")
        if column == "online_7d":
            secs = self.online_s.get(node.id, 0.0)
            hours, rem = divmod(int(secs), 3600)
            return _("{h} h {m} min").format(h=hours, m=rem // 60) if secs else dash
        if column == "traffic_24h":
            rx, tx = self.traffic.get(node.mac or node.id, (0, 0))
            return f"↓ {format_bytes(rx)}  ↑ {format_bytes(tx)}" if rx or tx else dash
        if column == "last_seen":
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(node.last_seen)) if node.last_seen else dash
        return ""


class _DevicesFilter(QSortFilterProxyModel):
    """Пошук текстом і фільтри за типом / станом / довірою / приватним MAC понад _DevicesModel."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._text = ""
        self._node_type: Optional[NodeType] = None
        self._state: Optional[str] = None
        self._trust: Optional[bool] = None
        self._private_only = False
        self.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

    def _set(self, attr: str, value) -> None:
        """Змінити критерій фільтра (begin/endFilterChange замість застарілого invalidateRowsFilter)."""
        self.beginFilterChange()
        setattr(self, attr, value)
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def set_text(self, text: str) -> None:
        self._set("_text", text.strip().lower())

    def set_node_type(self, node_type: Optional[NodeType]) -> None:
        self._set("_node_type", node_type)

    def set_state(self, state: Optional[str]) -> None:
        self._set("_state", state)

    def set_trust(self, trust: Optional[bool]) -> None:
        self._set("_trust", trust)

    def set_private_only(self, on: bool) -> None:
        self._set("_private_only", bool(on))

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model: _DevicesModel = self.sourceModel()
        node = model.node_at(source_row)
        if node is None:
            return False
        if self._node_type is not None and node.node_type != self._node_type:
            return False
        if self._state is not None and node.state.value != self._state:
            return False
        if self._trust is not None and bool(model.trusted.get(node.id)) != self._trust:
            return False
        if self._private_only and not is_private_vendor(node.vendor):
            return False
        if self._text:
            haystack = " ".join(filter(None, [
                node.display_name(), node.ip, node.mac, node.vendor, (node.extra or {}).get("model", ""),
            ])).lower()
            if self._text not in haystack:
                return False
        return True


class UnknownList(QScrollArea):
    """Пристрої, не позначені своїми (0.7.0): по рядку на пристрій з кнопками «Мій» і «Перейменувати»."""

    mine = Signal(str)
    rename = Signal(str)
    opened = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._shown: Optional[list] = None
        self.rows: Dict[str, QFrame] = {}

    def set_nodes(self, nodes: List[Node], force: bool = False) -> None:
        """Перебудувати рядки, лише якщо щось змінилось: кнопка не зникає під мишкою щотри секунди."""
        shown = [(n.id, n.display_name(), n.ip, n.vendor, n.state.value, (n.extra or {}).get("model")) for n in nodes]
        if shown == self._shown and not force:
            return
        self._shown = shown
        scroll = self.verticalScrollBar().value()
        body = QWidget()
        lyt = QVBoxLayout(body)
        lyt.setContentsMargins(0, 0, 6, 0)
        lyt.setSpacing(6)
        self.rows = {}
        for node in nodes:
            self.rows[node.id] = self._row(node)
            lyt.addWidget(self.rows[node.id])
        if not nodes:
            empty = QLabel(_("No unknown devices: everything on the network is marked as yours."))
            empty.setStyleSheet(f"color: {Colors.TEXT_MUTED};")
            lyt.addWidget(empty)
        lyt.addStretch()
        self.setWidget(body)              # попередній вміст видаляє сам QScrollArea
        self.verticalScrollBar().setValue(scroll)

    def _row(self, node: Node) -> QFrame:
        row = QFrame()
        row.setObjectName("unknownRow")
        row.setStyleSheet("QFrame#unknownRow { border: 1px solid #555759; border-radius: 6px; }")
        lyt = QHBoxLayout(row)
        texts = QVBoxLayout()
        name = QLabel(node.display_name())
        name.setStyleSheet("font-weight: 700;")
        details = [node_state_label(node.state), vendor_label(node.vendor), (node.extra or {}).get("model"), node.ip,
                   node.mac]
        about = QLabel(" · ".join(str(d) for d in details if d))
        about.setStyleSheet(f"color: {Colors.TEXT_MUTED}; font-size: 11px;")
        for label in (name, about):
            label.setTextFormat(Qt.TextFormat.PlainText)      # ім'я задає сам пристрій у мережі
            texts.addWidget(label)
        lyt.addLayout(texts, stretch=1)
        for text, signal, key in ((_("Mine"), self.mine, "btnMine"), (_("Rename"), self.rename, "btnRename"),
                                  (_("Details"), self.opened, "btnOpen")):
            button = QPushButton(text)
            button.setObjectName(key)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, s=signal, i=node.id: s.emit(i))
            lyt.addWidget(button)
        return row


class DevicesTab(QWidget):
    """
    Таблиця всіх пристроїв мережі: пошук, фільтри, редагування, масове «позначити своїми».
    Замість таблиці може показуватись список незнайомих пристроїв або сторінка одного пристрою (0.7.0).
    """

    node_activated = Signal(str)        # подвійний клік по рядку -> відкрити сторінку пристрою (node_id)
    topology_requested = Signal(str)    # показати вузол на топології
    dashboard_requested = Signal(str)   # показати пристрій на дашборді

    def __init__(self, graph: NetworkGraph, db: Optional[Database] = None, parent=None) -> None:
        super().__init__(parent)
        self._graph = graph
        self._db = db                     # історія доступності (колонка «Онлайн, 7 днів»)
        self._client_traffic = None       # трафік за 24 год (ClientTrafficTracker, 0.4.6)
        self._model = _DevicesModel()
        self._proxy = _DevicesFilter()
        self._proxy.setSourceModel(self._model)
        self._proxy.setSortRole(_SORT_ROLE)
        self._setup_ui()
        # Лічильник «Пристроїв: N» - одразу після будь-якої зміни видимих рядків (пошук, фільтри, оновлення)
        for signal in (self._proxy.rowsInserted, self._proxy.rowsRemoved,
                       self._proxy.modelReset, self._proxy.layoutChanged):
            signal.connect(self._update_count)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    # ------------------------------------------------------------------
    # Активність вкладки: оновлення лише поки вона відкрита (як топологія)
    # ------------------------------------------------------------------

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh()
        self._timer.start(_REFRESH_MS)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()

    # ------------------------------------------------------------------
    # Інтерфейс
    # ------------------------------------------------------------------

    def _setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._pages = SqueezeStack()          # список пристроїв / сторінка одного пристрою
        outer.addWidget(self._pages)
        self._list_page = QWidget()
        self._pages.addWidget(self._list_page)
        self._device_page = None                # створюється, коли її вперше відкриють

        root = QVBoxLayout(self._list_page)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self._txt_search = QLineEdit()
        self._txt_search.textChanged.connect(self._proxy.set_text)
        toolbar.addWidget(self._txt_search, stretch=1)

        self._cmb_type = QComboBox()
        self._cmb_type.currentIndexChanged.connect(
            lambda _i: self._proxy.set_node_type(self._cmb_type.currentData()))
        toolbar.addWidget(self._cmb_type)

        self._cmb_state = QComboBox()
        self._cmb_state.currentIndexChanged.connect(
            lambda _i: self._proxy.set_state(self._cmb_state.currentData()))
        toolbar.addWidget(self._cmb_state)

        self._cmb_trust = QComboBox()
        self._cmb_trust.currentIndexChanged.connect(
            lambda _i: self._proxy.set_trust(self._cmb_trust.currentData()))
        toolbar.addWidget(self._cmb_trust)

        self._chk_private = QCheckBox()
        self._chk_private.toggled.connect(self._proxy.set_private_only)
        toolbar.addWidget(self._chk_private)

        self._btn_unknown = QPushButton()
        self._btn_unknown.setCheckable(True)
        self._btn_unknown.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_unknown.setStyleSheet("QPushButton:checked { background: #8A0F0F; }")
        self._btn_unknown.toggled.connect(self._show_unknown)
        hints.attach(self._btn_unknown, N_("Unknown devices\nDevices you have not marked as yours. Check them: "
                                           "a stranger may be using your network."))
        toolbar.addWidget(self._btn_unknown)

        self._btn_trust_all = QPushButton()
        self._btn_trust_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_trust_all.clicked.connect(self._on_trust_all)
        hints.attach(self._btn_trust_all, N_("Mark all as own\nEvery device seen now becomes yours; unknown ones will be new from now on."))
        toolbar.addWidget(self._btn_trust_all)
        root.addLayout(toolbar)

        hints.attach(self._txt_search, N_("Search\nFind devices by name, IP, MAC or vendor."))
        hints.attach(self._cmb_type, N_("Type filter\nShow only devices of one kind."))
        hints.attach(self._cmb_state, N_("State filter\nShow only online or only offline devices."))
        hints.attach(self._cmb_trust, N_("Own filter\nShow your devices or unknown ones."))
        hints.attach(self._chk_private, N_("Private MAC\nShow only devices that use a random (private) MAC address."))
        self._table = QTableView()
        self._table.setModel(self._proxy)
        self._table.setSortingEnabled(True)
        self._table.setAlternatingRowColors(True)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.setStyleSheet(_TABLE_STYLE.format(up=(ICONS_DIR / "scroll_up.png").as_posix(),
                                                      down=(ICONS_DIR / "scroll_down.png").as_posix()))
        # Стовпці самі займають усю ширину вікна (_fit_columns): за вмістом, пропорційно стиснуті чи розтягнуті
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setMinimumSectionSize(_MIN_COLUMN)
        self._table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._table.viewport().installEventFilter(self)
        self._txt_search.setStyleSheet(SEARCH_STYLE)
        for combo in (self._cmb_type, self._cmb_state, self._cmb_trust):
            combo.setStyleSheet(_COMBO_STYLE)
            combo.setMinimumWidth(150)
        self._txt_search.setMinimumWidth(220)
        self._table.doubleClicked.connect(self._on_row_activated)
        self._table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._on_context_menu)
        self._unknown = UnknownList()
        self._unknown.mine.connect(lambda node_id: self._toggle_trust(node_id, True))
        self._unknown.rename.connect(self.rename_node)
        self._unknown.opened.connect(self.node_activated.emit)
        self._views = SqueezeStack()
        self._views.addWidget(self._table)
        self._views.addWidget(self._unknown)
        root.addWidget(self._views, stretch=1)

        self._lbl_count = QLabel()
        hints.attach(self._lbl_count, N_("Devices\nHow many devices are shown with the current filters."))
        self._lbl_count.setStyleSheet(f"color: {Colors.TEXT_MUTED}; font-size: 11px;")
        root.addWidget(self._lbl_count)

        self.retranslate_ui()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize and watched is self._table.viewport():
            self._fit_columns()
        return super().eventFilter(watched, event)

    def _fit_columns(self) -> None:
        """Ширини стовпців за вмістом, масштабовані так, щоб разом заповнити видиму ширину таблиці."""
        available = self._table.viewport().width()
        header = self._table.horizontalHeader()
        count = header.count()
        if available <= 0 or not count:
            return
        wanted = [max(header.sectionSizeHint(i) + _HEADER_EXTRA, self._table.sizeHintForColumn(i), _MIN_COLUMN)
                  for i in range(count)]
        scale = available / sum(wanted)
        widths = [max(_MIN_COLUMN, int(w * scale)) for w in wanted]
        widths[0] = max(widths[0], min(wanted[0], _NAME_MIN))   # назву не стискати до кількох літер
        # різницю (залишок чи надлишок) бере на себе найширший з інших стовпців
        widest = max(range(1, count), key=widths.__getitem__) if count > 1 else 0
        widths[widest] = max(_MIN_COLUMN, widths[widest] + available - sum(widths))
        for i, width in enumerate(widths):
            header.resizeSection(i, width)

    def retranslate_ui(self) -> None:
        self._txt_search.setPlaceholderText(_("Search: name, IP, MAC, vendor…"))
        self._fill_combo(self._cmb_type, [(None, _("All types"))] +
                         [(t, node_type_label(t)) for t in NodeType if t not in (NodeType.HOP, NodeType.INTERNET)])
        self._fill_combo(self._cmb_state, [(None, _("Any state")), ("online", _("Online")), ("offline", _("Offline"))])
        self._fill_combo(self._cmb_trust, [(None, _("Own and unknown")), (True, _("Own only")), (False, _("Unknown only"))])
        self._chk_private.setText(_("Private MAC only"))
        self._btn_trust_all.setText(_("Mark all as own"))
        self._update_unknown(force=True)
        if self._device_page is not None:
            self._device_page.retranslate_ui()
        self._update_count()

    @staticmethod
    def _fill_combo(combo: QComboBox, items: list) -> None:
        """Перебудувати пункти combo-боксу новою мовою, зберігши поточний вибір."""
        current = combo.currentData() if combo.count() else items[0][0]
        combo.blockSignals(True)
        combo.clear()
        for value, label in items:
            combo.addItem(label, value)
        idx = combo.findData(current)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)

    # ------------------------------------------------------------------
    # Дані
    # ------------------------------------------------------------------

    def refresh(self) -> None:
        nodes = _lan_nodes(self._graph)
        trusted = {n.id: self._graph.is_trusted(n.id) for n in nodes}
        online_s = self._db.presence_seconds(time.time() - _WEEK_S) if self._db is not None else {}
        selected_id = self._selected_node_id()
        scroll = self._table.verticalScrollBar().value()   # скидання моделі прокручує вгору - повернути
        traffic = self._client_traffic.totals(time.time() - 86400) if self._client_traffic is not None else {}
        self._model.set_rows(nodes, trusted, online_s, traffic)
        if selected_id:
            self._reselect(selected_id)
        self._table.verticalScrollBar().setValue(scroll)
        self._fit_columns()
        self._update_unknown()
        self._update_count()

    # ------------------------------------------------------------------
    # Незнайомі пристрої та сторінка пристрою (0.7.0)
    # ------------------------------------------------------------------

    def _update_unknown(self, force: bool = False) -> None:
        nodes = self._graph.unknown_nodes()
        self._btn_unknown.setText(_("Unknown: {n}").format(n=len(nodes)))
        if self._btn_unknown.isChecked():
            self._unknown.set_nodes(nodes, force)

    def _show_unknown(self, on: bool) -> None:
        self._views.setCurrentWidget(self._unknown if on else self._table)
        for widget in (self._txt_search, self._cmb_type, self._cmb_state, self._cmb_trust, self._chk_private):
            widget.setEnabled(not on)            # фільтри стосуються лише таблиці
        self._update_unknown(force=True)
        self._update_count()

    def show_unknown(self) -> None:
        """Відкрити список незнайомих пристроїв (натиснуто сповіщення про новий пристрій)."""
        self.close_device()
        self._btn_unknown.setChecked(True)

    def open_device(self, node_id: str) -> None:
        """Показати сторінку пристрою."""
        if self._db is None or self._graph.get_node(node_id) is None:
            return
        if self._device_page is None:
            from netops.gui.device_page import DevicePage

            page = self._device_page = DevicePage(self._graph, self._db)
            page.set_client_traffic(self._client_traffic)
            page.back_requested.connect(self.close_device)
            page.edit_requested.connect(self.edit_node)
            page.topology_requested.connect(self.topology_requested.emit)
            page.dashboard_requested.connect(self.dashboard_requested.emit)
            page.changed.connect(self.refresh)
            self._pages.addWidget(page)
        self._device_page.show_device(node_id)
        self._pages.setCurrentWidget(self._device_page)

    def close_device(self) -> None:
        self._pages.setCurrentWidget(self._list_page)

    def open_device_id(self) -> str:
        """Пристрій, сторінку якого зараз видно на екрані; "" - жодного."""
        page = self._device_page
        return page.node_id if page is not None and page.isVisible() else ""

    def rename_node(self, node_id: str) -> None:
        node = self._graph.get_node(node_id)
        if node is None:
            return
        name, ok = QInputDialog.getText(self, _("Rename"), _("Device name:"), text=node.display_name())
        if ok:
            self._graph.set_custom_name(node_id, name)
            self.refresh()

    def set_client_traffic(self, tracker) -> None:
        """Трекер трафіку клієнтів роутера (колонка «Трафік, 24 год»)."""
        self._client_traffic = tracker
        if self._device_page is not None:
            self._device_page.set_client_traffic(tracker)

    def _update_count(self, *_args) -> None:
        shown = len(self._unknown.rows) if self._btn_unknown.isChecked() else self._proxy.rowCount()
        self._lbl_count.setText(_("Devices: {n}").format(n=shown))

    def _selected_node_id(self) -> Optional[str]:
        sel = self._table.selectionModel()
        rows = sel.selectedRows() if sel else []
        if not rows:
            return None
        node = self._model.node_at(self._proxy.mapToSource(rows[0]).row())
        return node.id if node else None

    def _reselect(self, node_id: str) -> None:
        for row in range(self._proxy.rowCount()):
            node = self._model.node_at(self._proxy.mapToSource(self._proxy.index(row, 0)).row())
            if node is not None and node.id == node_id:
                self._table.selectRow(row)
                return

    # ------------------------------------------------------------------
    # Дії
    # ------------------------------------------------------------------

    def _on_row_activated(self, index: QModelIndex) -> None:
        node = self._model.node_at(self._proxy.mapToSource(index).row())
        if node is not None:
            self.node_activated.emit(node.id)

    def _on_trust_all(self) -> None:
        count = sum(1 for n in _lan_nodes(self._graph)
                    if self._graph.can_rename(n.id) and not self._graph.is_trusted(n.id))
        if count == 0 or not self._confirm_trust_all(count):
            return
        self._graph.mark_all_known_as_trusted()
        self.refresh()

    def _confirm_trust_all(self, count: int) -> bool:
        """Масова дія: спершу підтвердження (окремий метод - тести його підмінюють)."""
        from PySide6.QtWidgets import QMessageBox

        answer = QMessageBox.question(
            self, _("Mark all as own"),
            _("Mark {n} unknown devices as your own?").format(n=count),
        )
        return answer == QMessageBox.StandardButton.Yes

    def _on_context_menu(self, pos) -> None:
        index = self._table.indexAt(pos)
        if not index.isValid():
            return
        node = self._model.node_at(self._proxy.mapToSource(index).row())
        if node is None:
            return
        menu = QMenu(self)
        menu.addAction(_("Details"), lambda: self.node_activated.emit(node.id))
        menu.addAction(_("Show on the topology"), lambda: self.topology_requested.emit(node.id))
        if not self._graph.can_rename(node.id):
            menu.exec(self._table.viewport().mapToGlobal(pos))
            return
        menu.addSeparator()
        menu.addAction(_("Edit…"), lambda: self.edit_node(node.id))
        trusted_now = self._graph.is_trusted(node.id)
        label = _("Mark as unknown") if trusted_now else _("Mark as own")
        menu.addAction(label, lambda: self._toggle_trust(node.id, not trusted_now))
        menu.exec(self._table.viewport().mapToGlobal(pos))

    def _toggle_trust(self, node_id: str, trusted: bool) -> None:
        self._graph.set_trusted(node_id, trusted)
        self.refresh()

    def edit_node(self, node_id: str) -> None:
        """Відкрити діалог редагування пристрою (назва/тип/нотатки/довіра/стеження)."""
        from netops.gui.device_edit_dialog import edit_device

        if edit_device(self._graph, node_id, self) is not None:
            self.refresh()
            if self._device_page is not None:
                self._device_page.refresh()
