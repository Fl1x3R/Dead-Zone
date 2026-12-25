"""
gui/recommendations.py
======================
Вкладка «Рекомендації»: показники мережі, поради за її аналізом (кожна - окрема картка), Dead Zone Optimizer
і загальні поради з галузевих настанов. Картки - у стилі дашборду (gui/cards.py).
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from pathlib import Path

from PySide6.QtWidgets import (
    QBoxLayout, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from netops.analysis.graph import _INTERNET_NODE_ID, NetworkGraph
from netops.analysis.recommendations import Advice, RecommendationEngine, _mbps
from netops.analysis.report import (
    build_period_report, export_csv, export_html, export_pdf_from_html, export_period_csv, export_period_html,
)
from netops.gui import hints
from netops.gui.animations import squeeze_change
from netops.gui.cards import NAME_STYLE, NOTE_STYLE, TITLE_STYLE, Card, card_style
from netops.gui.dashboard import _KpiCard
from netops.gui.flow_layout import FlowLayout
from netops.gui.theme import Colors, Icons
from netops.i18n import N_, _


# ---------------------------------------------------------------------------
# Реальні рекомендації (Google / RFC best practices)
# ---------------------------------------------------------------------------
_RECOMMENDATIONS = [
    {
        "icon": "RTT",
        "color": "#8A0F0F",
        "title": N_("Minimize RTT between client and server"),
        "body": N_(
            "Place server resources as close to users as possible. Use a CDN (Content Delivery "
            "Network) for static assets. Every 10 ms of RTT lowers TCP throughput by roughly 1–2% "
            "because of the window size limit."
        ),
        "source": "Google Web Fundamentals — Network performance",
    },
    {
        "icon": "QoS",
        "color": "#00cd0e",
        "title": N_("Enable QoS / Traffic Shaping"),
        "body": N_(
            "Prioritize critical traffic (VoIP, video calls) over bulk downloads. Use DSCP "
            "marking and WMM on Wi-Fi access points. Cisco recommends 5 queues: EF (voice), AF41 "
            "(video), AF21 (business data), BE (best effort), CS1 (background)."
        ),
        "source": "Cisco QoS Best Practices Guide",
    },
    {
        "icon": "Wi-Fi",
        "color": "#e0c00e",
        "title": N_("Optimize Wi-Fi settings"),
        "body": N_(
            "Switch to the 5 GHz or 6 GHz band (Wi-Fi 6E) for less channel congestion. Set the "
            "channel width to 80 MHz (or 160 MHz for Wi-Fi 6). Enable MU-MIMO and BSS Coloring. "
            "Place the access point in the middle of the room at a height of 2–3 m without "
            "obstacles."
        ),
        "source": "Wi-Fi Alliance Best Practices 2024",
    },
    {
        "icon": "QUIC",
        "color": "#cd4800",
        "title": N_("Use modern transport protocols"),
        "body": N_(
            "Enable HTTP/3 (QUIC) on servers — it tolerates packet loss better than TCP. Use BBR "
            "(Bottleneck Bandwidth and RTT) as the congestion control algorithm instead of CUBIC "
            "to raise throughput on long or lossy links."
        ),
        "source": "IETF RFC 9000 (QUIC), Google BBR research",
    },
    {
        "icon": "DNS",
        "color": "#6d0bb7",
        "title": N_("Consider SD-WAN or a VPN with split tunneling"),
        "body": N_(
            "SD-WAN routes traffic dynamically over the best link. Split tunneling in a VPN "
            "reduces latency for local traffic. For home networks: set up DNS-over-HTTPS (DoH) or "
            "DNS-over-TLS (DoT) instead of plain DNS for privacy and protection against spoofing."
        ),
        "source": "Gartner SD-WAN Magic Quadrant, Mozilla DNS Security Guide",
    },
    {
        "icon": "SNMP",
        "color": "#969696",
        "title": N_("Monitor and analyze metrics regularly"),
        "body": N_(
            "Track: RTT < 50 ms (local), < 150 ms (international), Jitter < 10 ms (VoIP), Packet "
            "Loss < 0.1% (critical). Use SNMP v3 or gNMI to collect metrics from network "
            "equipment. Set up alerts on threshold breaches — early reaction reduces downtime."
        ),
        "source": "ITU-T G.1010, Cisco Network Management Best Practices",
    },
    {
        "icon": "SEC",
        "color": "#c01414",
        "title": N_("Secure the network perimeter"),
        "body": N_(
            "Enable the SPI firewall on the router. Disable UPnP if you do not need it. Change "
            "the default administrator credentials. Update the firmware regularly. Enable Network "
            "Address Translation (NAT) and, where possible, an IDS/IPS (Intrusion "
            "Detection/Prevention System)."
        ),
        "source": "NIST SP 800-41 Guidelines on Firewalls and Firewall Policy",
    },
]


_PROMO_FEATURES = (N_("Traffic analysis"), N_("QoS Wizard"), N_("AI recommendations"), N_("Free"))
_ANALYSIS_HINT = N_(
    "Click “Analyze Network” to run an automatic topology check. "
    "The system will find single points of failure, bottlenecks and unstable nodes."
)


_WIDE_PX = 900          # від цієї ширини загальні поради йдуть у два стовпці, а показники - в один рядок
_ADVICE_TITLES = {
    "overload":  N_("Overloaded link"),
    "bandwidth": N_("Internet bandwidth"),
    "failure":   N_("Single point of failure"),
    "backup":    N_("No backup uplink"),
    "transit":   N_("Busiest node"),
    "insight":   N_("Wi-Fi, DNS and forecast"),
}
_LEVEL_COLORS = {"info": Colors.BORDER, "warning": Colors.WARNING, "critical": Colors.CRITICAL}

_BTN_STYLE = """
    QPushButton { background: %s; color: #CAC9C9; border: 1px solid %s; border-radius: 6px;
                  font-family: 'Montserrat', sans-serif; font-weight: 700; font-size: 12px; padding: 0 16px; }
    QPushButton:hover { background: #a62121; border-color: #a62121; }
    QPushButton:pressed { background: #5c0a0a; }
"""
_BTN_PRIMARY, _BTN_PLAIN = _BTN_STYLE % ("#8A0F0F", "#8A0F0F"), _BTN_STYLE % (Colors.APP_BG, Colors.BORDER)


class _AdviceCard(QFrame):
    """Одна порада за аналізом мережі: смужка кольору важливості, тема й текст."""

    def __init__(self, advice: Advice, parent=None) -> None:
        super().__init__(parent)
        color = _LEVEL_COLORS[advice.level]
        self.setObjectName("adviceCard")
        self.setStyleSheet(f"QFrame#adviceCard {{ background-color: {Colors.APP_BG}; border: 1px solid #3a3b3d; "
                           f"border-left: 4px solid {color}; border-radius: 6px; }}")
        lyt = QVBoxLayout(self)
        lyt.setContentsMargins(12, 8, 12, 9)
        lyt.setSpacing(3)
        title = QLabel(_(_ADVICE_TITLES[advice.kind]))
        title.setStyleSheet(NOTE_STYLE + f"color: {color}; font-weight: 700;")
        lyt.addWidget(title)
        text = QLabel(advice.text)
        text.setTextFormat(Qt.TextFormat.PlainText)     # імена пристроїв і мереж Wi-Fi задають не ми
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        text.setWordWrap(True)
        text.setStyleSheet(NAME_STYLE + "font-size: 12px;")
        lyt.addWidget(text)


class _RecommendationCard(QFrame):
    """Картка однієї загальної рекомендації у стилі дашборду."""

    def __init__(self, icon: str, color: str, title: str, body: str, source: str, parent=None) -> None:
        """title і body - англійські msgid (перекладаються під час показу), source - назва джерела."""
        super().__init__(parent)
        self._title, self._body, self._source = title, body, source
        self.setObjectName("recCard")
        self.setStyleSheet(card_style("recCard", color))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        lyt = QVBoxLayout(self)
        lyt.setContentsMargins(12, 9, 12, 9)
        lyt.setSpacing(5)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        # Бейдж з абревіатурою: ширина за текстом; колір теми - лише в рамці, бо темні тони на фоні не читаються
        icon_lbl = QLabel(icon)
        icon_lbl.setObjectName("recBadge")
        icon_lbl.setStyleSheet(
            f"QLabel#recBadge {{ color: {Colors.TEXT}; font-size: 10px; font-weight: 800; "
            f"font-family: 'Montserrat', sans-serif; background: transparent; "
            f"border: 1px solid {color}; border-radius: 4px; padding: 1px 5px; }}"
        )
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        title_row.addWidget(icon_lbl, alignment=Qt.AlignmentFlag.AlignTop)
        self._title_lbl = QLabel(_(title))
        self._title_lbl.setStyleSheet(NAME_STYLE + "font-weight: 800;")
        self._title_lbl.setWordWrap(True)
        title_row.addWidget(self._title_lbl, stretch=1)
        lyt.addLayout(title_row)

        self._body_lbl = QLabel(_(body))
        self._body_lbl.setStyleSheet(NAME_STYLE + "font-size: 12px; font-weight: 500;")
        self._body_lbl.setWordWrap(True)
        self._body_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        lyt.addWidget(self._body_lbl, stretch=1)

        self._src_lbl = QLabel(_("Source: {source}").format(source=source))
        self._src_lbl.setStyleSheet(NOTE_STYLE + f"color: {Colors.TEXT_MUTED}; font-size: 10px;")
        self._src_lbl.setWordWrap(True)
        lyt.addWidget(self._src_lbl)

    def retranslate(self) -> None:
        """Підставити тексти картки активною мовою."""
        self._title_lbl.setText(_(self._title))
        self._body_lbl.setText(_(self._body))
        self._src_lbl.setText(_("Source: {source}").format(source=self._source))


_PROMO_NARROW_PX = 700


class _OptimizerPromoCard(QFrame):
    """Промо-картка завантаження Dead Zone Optimizer."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("promoCard")
        self.setStyleSheet(card_style("promoCard", "#8A0F0F"))

        lyt = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._row = lyt
        self.setMinimumWidth(1)            # на вузькому вікні кнопка переходить під текст (resizeEvent)
        lyt.setContentsMargins(16, 10, 16, 10)
        lyt.setSpacing(16)

        # Ліва частина — текст
        text_lyt = QVBoxLayout()
        text_lyt.setSpacing(3)

        badge = QLabel("DEAD ZONE OPTIMIZER")
        badge.setWordWrap(True)
        badge.setStyleSheet(
            "color: #c01414; font-size: 10px; font-weight: 800; "
            "letter-spacing: 2px; font-family: 'Montserrat', sans-serif; "
            "background: transparent; border: none;"
        )
        text_lyt.addWidget(badge)

        self._promo_title = title = QLabel(_("Automatic network analyzer and optimizer"))
        title.setStyleSheet(
            "color: #CAC9C9; font-size: 13px; font-weight: 800; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        title.setWordWrap(True)
        text_lyt.addWidget(title)

        self._promo_desc = desc = QLabel(_("Deep topology analysis, detection of bottlenecks and single points of failure, automatic QoS setup and personal recommendations based on your real network data."))
        desc.setStyleSheet(
            "color: #969696; font-size: 11px; font-weight: 500; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        desc.setWordWrap(True)
        text_lyt.addWidget(desc)

        # Один рядок з переносом: окремі мітки в QHBoxLayout розпирали вкладку вшир
        self._promo_features = QLabel(self._features_text())
        self._promo_features.setWordWrap(True)
        self._promo_features.setStyleSheet(
            "color: #00cd0e; font-size: 11px; font-weight: 700; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        text_lyt.addWidget(self._promo_features)

        lyt.addLayout(text_lyt, stretch=1)

        # Права частина — кнопка
        btn_lyt = QVBoxLayout()
        btn_lyt.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._btn_download = QPushButton(_("Download\nOptimizer"))
        self._btn_download.setObjectName("btnDownloadOptimizer")
        self._btn_download.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_download.setFixedSize(150, 46)
        self._btn_download.setStyleSheet("""
            QPushButton#btnDownloadOptimizer {
                background: #8A0F0F;
                color: #CAC9C9;
                border: none;
                border-radius: 6px;
                font-family: 'Montserrat', sans-serif;
                font-size: 12px;
                font-weight: 700;
            }
            QPushButton#btnDownloadOptimizer:hover {
                background: #a62121;
            }
            QPushButton#btnDownloadOptimizer:pressed {
                background: #5c0a0a;
            }
        """)
        self._btn_download.setToolTip(self._download_tip())
        self._btn_download.clicked.connect(self._on_download)
        btn_lyt.addWidget(self._btn_download)
        self._installer_window = None

        version_lbl = QLabel("v1.0  •  Windows")
        version_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        version_lbl.setStyleSheet(
            "color: #737373; font-size: 10px; background: transparent; border: none;"
        )
        btn_lyt.addWidget(version_lbl)

        lyt.addLayout(btn_lyt)

    def resizeEvent(self, event) -> None:
        direction = QBoxLayout.Direction.TopToBottom if event.size().width() < _PROMO_NARROW_PX \
            else QBoxLayout.Direction.LeftToRight
        if self._row.direction() != direction:
            self._row.setDirection(direction)
        super().resizeEvent(event)

    def retranslate(self) -> None:
        self._promo_title.setText(_("Automatic network analyzer and optimizer"))
        self._promo_desc.setText(_("Deep topology analysis, detection of bottlenecks and single points of failure, automatic QoS setup and personal recommendations based on your real network data."))
        self._promo_features.setText(self._features_text())
        self._btn_download.setText(_("Download\nOptimizer"))
        self._btn_download.setToolTip(self._download_tip())

    @staticmethod
    def _features_text() -> str:
        return "    ".join(f"• {_(feature)}" for feature in _PROMO_FEATURES)

    @staticmethod
    def _download_tip() -> str:
        from netops.gui.instal import is_published

        if not is_published():
            return _("Coming soon — Dead Zone Optimizer download")
        return _("Download and start Dead Zone Optimizer (administrator rights are required)")

    def _on_download(self) -> None:
        """Вікно завантаження й запуску Dead Zone Optimizer."""
        from PySide6.QtCore import QTimer
        from netops.gui.instal import Installer

        if self._installer_window is not None and self._installer_window.isVisible():
            self._installer_window.raise_()          # друге натискання не запускає друге завантаження
            return
        # Зберігаємо посилання на інсталер, щоб його не видалив garbage collector
        self._installer_window = Installer(self.window())
        self._installer_window.show()
        QTimer.singleShot(400, self._installer_window.start)


class RecommendationsTab(QWidget):
    """Вкладка рекомендацій щодо оптимізації мережі."""

    graph_changed = Signal()      # «що, якби» додав або прибрав уявні вузли - перемалювати топологію

    def __init__(self, graph: NetworkGraph, db=None, parent=None,
                 warn_pct: float = 70.0, crit_pct: float = 90.0) -> None:
        super().__init__(parent)
        self._graph = graph
        self._db = db
        self._engine = RecommendationEngine(graph, warn_pct=warn_pct, crit_pct=crit_pct)
        self._setup_ui()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Скролюючий контейнер
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._content = content = QWidget()
        content.setStyleSheet("background: transparent;")
        lyt = QVBoxLayout(content)
        lyt.setContentsMargins(12, 12, 12, 16)
        lyt.setSpacing(10)

        # ── Заголовок ───────────────────────────────────────────────────
        header_row = FlowLayout(spacing=8)
        # Кнопки переносяться на новий рядок, якщо вікно вузьке (FlowLayout)

        self._btn_analyze = QPushButton(_("Analyze Network"))
        self._btn_analyze.setStyleSheet(_BTN_PRIMARY)
        self._btn_analyze.clicked.connect(lambda: self._squeeze(self._run_analysis))
        header_row.addWidget(self._btn_analyze)

        self._btn_what_if = QPushButton(_("Test"))
        self._btn_what_if.setStyleSheet(_BTN_PLAIN)
        self._what_if_menu = QMenu(self._btn_what_if)
        self._what_if_menu.setStyleSheet(f"""
            QMenu {{ background: {Colors.APP_BG}; color: {Colors.TEXT_PRIMARY}; border: 1px solid {Colors.BORDER}; }}
            QMenu::item {{ padding: 6px 28px 6px 10px; }}
            QMenu::item:selected {{ background: #8A0F0F; }}
            QMenu::item:disabled {{ color: {Colors.TEXT_MUTED}; background: transparent; }}
        """)
        self._act_link = self._what_if_menu.addAction("", self._run_what_if)
        self._act_node = self._what_if_menu.addAction("", self._run_what_if_node)
        self._what_if_menu.addSeparator()
        self._act_clear = self._what_if_menu.addAction("", self._clear_what_if)
        self._what_if_menu.aboutToShow.connect(
            lambda: self._act_clear.setEnabled(bool(self._graph.virtual_nodes())))
        self._btn_what_if.setMenu(self._what_if_menu)
        self._retranslate_what_if()
        header_row.addWidget(self._btn_what_if)

        self._btn_export = QPushButton(_("Export report"))
        self._btn_export.setStyleSheet(_BTN_PLAIN)
        self._btn_export.clicked.connect(self._export_report)
        header_row.addWidget(self._btn_export)
        for btn in (self._btn_analyze, self._btn_what_if, self._btn_export):
            btn.setFixedHeight(34)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumWidth(1)         # дуже вузьке вікно: кнопка вужчає, а не вилазить за край
        lyt.addLayout(header_row)

        # ── Показники мережі ────────────────────────────────────────────
        self._kpi_flow = _KpiCard("", Colors.RX, Icons.INTERNET)
        self._kpi_routes = _KpiCard("", Colors.BORDER, Icons.TOPOLOGY)
        self._kpi_spof = _KpiCard("", Colors.CRITICAL, Icons.LOSS)
        self._kpi_advice = _KpiCard("", Colors.WARNING, Icons.UTILIZATION)
        self._kpis = (self._kpi_flow, self._kpi_routes, self._kpi_spof, self._kpi_advice)
        self._kpi_grid = QGridLayout()
        self._kpi_grid.setSpacing(8)
        for card in self._kpis:
            card.setMinimumWidth(1)        # на вузькому вікні картка вужчає, а не розпирає сторінку
        lyt.addLayout(self._kpi_grid)

        # ── Аналіз мережі: підказка чи результат «що, якби» текстом, поради - картками ───────────
        self._analysis_frame = Card(Icons.TOPOLOGY)
        self._lbl_analysis_title = self._analysis_frame.title
        self._analysis_state = "hint"   # hint | ok | advice | custom
        self._analysis_render = None    # для custom: функція () -> текст (перераховується при зміні мови)
        self._lbl_analysis_body = QLabel(_(_ANALYSIS_HINT))
        self._lbl_analysis_body.setTextFormat(Qt.TextFormat.PlainText)
        self._lbl_analysis_body.setStyleSheet(NOTE_STYLE)
        self._lbl_analysis_body.setWordWrap(True)
        self._analysis_frame.body.addWidget(self._lbl_analysis_body)
        self._advice_lyt = QVBoxLayout()
        self._advice_lyt.setSpacing(6)
        self._analysis_frame.body.addLayout(self._advice_lyt)
        self._advice_cards: list = []
        lyt.addWidget(self._analysis_frame)

        hints.attach(self._btn_analyze, N_("Analyze network\nCheck links, bottlenecks, Wi-Fi, DNS and the forecast and list advice."))
        hints.attach(self._btn_what_if, N_("Test\nTry an extra link or device and see how the network would change."))
        hints.attach(self._btn_export, N_("Export report\nSave a report as HTML, PDF or CSV, also for a week or a month."))
        hints.attach(self._analysis_frame, N_("Your network analysis\nAdvice based on what Dead Zone sees in your network."))

        # ── Промо-картка Optimizer ──────────────────────────────────────
        self._sep_tools = sep_lbl2 = QLabel(_("DEAD ZONE TOOLS"))
        sep_lbl2.setWordWrap(True)
        sep_lbl2.setStyleSheet(TITLE_STYLE + "font-size: 11px; letter-spacing: 1px;")
        lyt.addWidget(sep_lbl2)
        self._promo = _OptimizerPromoCard()
        hints.attach(self._promo, N_("Dead Zone Optimizer\nA separate program with extra tools, downloaded only when you ask."))
        lyt.addWidget(self._promo)

        # ── Розділювач ───────────────────────────────────────────────────
        self._sep_best = sep_lbl = QLabel(_("GENERAL RECOMMENDATIONS (BEST PRACTICES)"))
        sep_lbl.setWordWrap(True)
        sep_lbl.setStyleSheet(TITLE_STYLE + "font-size: 11px; letter-spacing: 1px;")
        lyt.addWidget(sep_lbl)

        # ── Картки рекомендацій ─────────────────────────────────────────
        self._cards = []
        self._cards_grid = QGridLayout()
        self._cards_grid.setSpacing(8)
        for rec in _RECOMMENDATIONS:
            card = _RecommendationCard(
                icon=rec["icon"],
                color=rec["color"],
                title=rec["title"],
                body=rec["body"],
                source=rec["source"],
            )
            hints.attach(card, N_("Best practice\nGeneral advice from industry guidance; it does not depend on your network."))
            self._cards.append(card)
        lyt.addLayout(self._cards_grid)
        self._wide = None
        self._arrange(False)
        self._retranslate_analysis()

        lyt.addStretch()
        scroll.setWidget(content)
        root.addWidget(scroll)

    def _arrange(self, wide: bool) -> None:
        """Розкласти картки: широко - загальні поради у два стовпці, вузько - в один."""
        if wide == self._wide:
            return
        self._wide = wide
        kpi_cols, cols, last = (4, 2, len(self._cards) - 1) if wide else (2, 1, -1)
        for grid, cards, count in ((self._kpi_grid, self._kpis, kpi_cols), (self._cards_grid, self._cards, cols)):
            for card in cards:
                grid.removeWidget(card)
            for col in range(4):
                grid.setColumnStretch(col, 1 if col < count else 0)
            for i, card in enumerate(cards):
                alone = cards is self._cards and i == last and i % 2 == 0      # непарна остання - на всю ширину
                grid.addWidget(card, i // count, i % count, 1, 2 if alone else 1)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange(event.size().width() >= _WIDE_PX)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_kpis()

    def _refresh_kpis(self) -> None:
        """Показники поточного графа; чого програма ще не знає - «—», а не нуль."""
        gateway = self._graph.gateway_id and self._graph.get_node(self._graph.gateway_id)
        internet = gateway and self._graph.get_node(_INTERNET_NODE_ID)
        data = self._graph.network_summary() if gateway else {}
        flow = data.get("flow_bps") if internet else None
        extra = ", ".join(f"+ {node.display_name()}" for node in self._graph.virtual_nodes())   # уявні вузли враховано
        self._kpi_flow.set_value("—" if flow is None else _mbps(flow), extra)
        self._kpi_routes.set_value(str(data["routes"]) if internet else "—", extra)
        self._kpi_spof.set_value(str(data["spof"]) if gateway else "—", extra)
        self._kpi_spof.set_color(Colors.CRITICAL if data.get("spof") else Colors.BORDER)      # нуль - це добре
        known = self._analysis_state in ("ok", "advice")
        self._kpi_advice.set_value(str(len(self._advice_cards)) if known else "—")

    def _retranslate_analysis(self) -> None:
        self._kpi_flow.set_title(_("Internet bandwidth"))
        self._kpi_routes.set_title(_("Routes to the internet"))
        self._kpi_spof.set_title(_("Points of failure"))
        self._kpi_advice.set_title(_("Advice"))
        self._lbl_analysis_title.setText(_("Your network analysis"))

    def retranslate_ui(self) -> None:
        """Перекласти текстові елементи вкладки рекомендацій."""
        self._btn_analyze.setText(_("Analyze Network"))
        self._btn_what_if.setText(_("Test"))
        self._retranslate_what_if()
        self._btn_export.setText(_("Export report"))
        self._retranslate_analysis()
        if self._analysis_state in ("ok", "advice"):
            self._run_analysis()                       # тексти порад складаються мовою інтерфейсу
        elif self._analysis_state == "hint":
            self._lbl_analysis_body.setText(_(_ANALYSIS_HINT))
        else:
            self._lbl_analysis_body.setText(self._analysis_render())
        self._refresh_kpis()
        self._sep_best.setText(_("GENERAL RECOMMENDATIONS (BEST PRACTICES)"))
        self._sep_tools.setText(_("DEAD ZONE TOOLS"))
        for card in self._cards:
            card.retranslate()
        self._promo.retranslate()

    def _show_text(self, state: str, text: str, color: str = "", render=None) -> None:
        """Показати в блоці аналізу текст (підказка, «проблем немає», результат «що, якби») замість карток порад."""
        self._analysis_state, self._analysis_render = state, render
        self._set_advice([])
        self._lbl_analysis_body.setText(text)
        self._lbl_analysis_body.setStyleSheet(
            NAME_STYLE + f"color: {color}; font-size: 12px;" if color else NOTE_STYLE)
        self._refresh_kpis()

    def _set_advice(self, advice: list) -> None:
        for card in self._advice_cards:
            self._advice_lyt.removeWidget(card)
            card.hide()
            card.deleteLater()
        self._advice_cards = [_AdviceCard(item) for item in advice]
        for card in self._advice_cards:
            self._advice_lyt.addWidget(card)
        self._lbl_analysis_body.setVisible(not advice)

    def _squeeze(self, change) -> None:
        """Новий результат змінює висоту блоку й зсуває все під ним - уся сторінка переходить плавно."""
        squeeze_change(self, change, depth=0.04)

    def _run_analysis(self) -> None:
        """Запустити власний аналізатор і показати поради картками."""
        advice = self._engine.get_advice()
        if not advice:
            self._show_text("ok", _("No problems found. The network is operating normally."), Colors.SUCCESS)
            return
        self._analysis_state, self._analysis_render = "advice", None
        self._set_advice(advice)
        self._refresh_kpis()

    def _run_what_if(self) -> None:
        """Режим «що, якби»: ємність додаткового каналу на найслабшому місці (F-2.6, T-8)."""
        _value, cut = self._graph.min_cut_to_internet()
        if cut:
            src, dst = cut[0]
        else:
            candidates = [lk for lk in self._graph.get_all_links() if lk.capacity_bps]
            if not candidates:
                QMessageBox.information(self, _("Test"), _("No links with known capacity."))
                return
            busiest = max(candidates, key=lambda lk: lk.utilization or 0)
            src, dst = busiest.src_id, busiest.dst_id
        mbps, ok = QInputDialog.getDouble(
            self, _("Test"),
            _("Capacity of the additional link {src} → {dst}, Mbps:").format(src=src, dst=dst),
            100.0, 1.0, 100000.0, 0,
        )
        if not ok:
            return
        extra_bps = mbps * 1e6
        self._show_what_if(lambda: self._engine.what_if_text(src, dst, extra_bps))

    def _show_what_if(self, render) -> None:
        self._squeeze(lambda: self._show_text("custom", render(), Colors.TEXT, render))

    def set_insights(self, providers: list) -> None:
        """Поради від головного вікна: Wi-Fi, DNS, прогноз заповнення каналу (0.5.0)."""
        self._engine.insight_providers = list(providers)

    def _retranslate_what_if(self) -> None:
        self._act_link.setText(_("Additional link at the bottleneck…"))
        self._act_node.setText(_("Add a node (router, mesh, LTE modem)…"))
        self._act_clear.setText(_("Remove what-if nodes"))

    def _what_if_candidates(self) -> list:
        """Куди можна під'єднати уявний вузол: шлюз першим, далі роутери, комутатори й ПК (без хопів)."""
        from netops.core.models import NodeType

        gw = self._graph.gateway_id
        nodes = [n for n in self._graph.get_all_nodes()
                 if n.node_type not in (NodeType.HOP, NodeType.INTERNET)]
        order = {NodeType.ROUTER: 1, NodeType.SWITCH: 2, NodeType.PC: 3}
        return sorted(nodes, key=lambda n: (n.id != gw, order.get(n.node_type, 9), n.display_name()))

    def ask_what_if_node(self, candidates: list):
        """Діалог уявного вузла: значення або None (тести підмінюють)."""
        from netops.gui.what_if_dialog import WhatIfNodeDialog

        dlg = WhatIfNodeDialog(candidates, self)
        return dlg.values() if dlg.exec() == QDialog.DialogCode.Accepted else None

    def _run_what_if_node(self) -> None:
        """«Що, якби» з вузлом (F-2.6): уявний вузол на графі й порівняння до / після."""
        candidates = self._what_if_candidates()
        if not candidates:
            QMessageBox.information(self, _("Test"), _("The network has not been discovered yet."))
            return
        values = self.ask_what_if_node(candidates)
        if not values:
            return
        before = self._graph.network_summary()
        node_id = self._graph.add_virtual_node(
            values["name"], values["node_type"], values["connect_to"], values["capacity_bps"],
            values["uplink_bps"])
        if node_id is None:
            return
        after = self._graph.network_summary()
        name = self._graph.get_node(node_id).display_name()
        self._show_what_if(lambda: self._engine.what_if_node_text(name, before, after))
        self.graph_changed.emit()

    def _clear_what_if(self) -> None:
        if self._graph.clear_virtual():
            self._show_text("hint", _(_ANALYSIS_HINT))
            self.graph_changed.emit()

    def _ask_export_format(self) -> str:
        """Запитати формат звіту: "html", "csv" або "" (скасовано). Кнопки перекладені самою програмою."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(_("Export report"))
        box.setText(_("Choose the report format."))
        html_btn = box.addButton(_("HTML report"), QMessageBox.ButtonRole.AcceptRole)
        csv_btn = box.addButton(_("CSV files"), QMessageBox.ButtonRole.AcceptRole)
        week_btn = box.addButton(_("Week report"), QMessageBox.ButtonRole.AcceptRole)
        month_btn = box.addButton(_("Month report"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(_("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        choices = {html_btn: "html", csv_btn: "csv", week_btn: "week", month_btn: "month"}
        return next((value for btn, value in choices.items() if clicked is btn), "")

    def _wan_capacity(self) -> float:
        link_id = self._graph.wan_link_id()
        link = self._graph.get_link(link_id) if link_id else None
        return float(link.capacity_bps or 0) if link else 0.0

    def _export_report(self) -> None:
        """Експорт звіту (F-6.6): HTML-файл або CSV-файли у вибрану папку."""
        if self._db is None:
            QMessageBox.warning(self, _("Export"), _("Database is unavailable."))
            return
        choice = self._ask_export_format()
        try:
            if choice == "html":
                path, _filter = QFileDialog.getSaveFileName(
                    self, _("Save report"), "deadzone_report.html", "HTML (*.html);;PDF (*.pdf)")
                if path:
                    recs = self._engine.get_recommendations()
                    if path.lower().endswith(".pdf"):
                        export_pdf_from_html(export_html, Path(path), self._graph, self._db, recs)
                    else:
                        export_html(Path(path), self._graph, self._db, recs)
                    QMessageBox.information(self, _("Export"), _("Report saved:\n{path}").format(path=path))
            elif choice == "csv":
                folder = QFileDialog.getExistingDirectory(self, _("CSV folder"))
                if folder:
                    files = export_csv(Path(folder), self._graph, self._db)
                    QMessageBox.information(
                        self, _("Export"), _("Saved:\n{files}").format(files="\n".join(str(f) for f in files)))
            elif choice in ("week", "month"):
                days = 7 if choice == "week" else 30
                path, _filter = QFileDialog.getSaveFileName(
                    self, _("Save report"), f"deadzone_{days}d.html", "HTML (*.html);;PDF (*.pdf);;CSV (*.csv)")
                if path:
                    report = build_period_report(self._db, self._graph, days, capacity_bps=self._wan_capacity())
                    if path.lower().endswith(".csv"):
                        files = export_period_csv(Path(path).parent, report)
                        saved = "\n".join(str(f) for f in files)
                    elif path.lower().endswith(".pdf"):
                        saved = str(export_pdf_from_html(export_period_html, Path(path), report))
                    else:
                        saved = str(export_period_html(Path(path), report))
                    QMessageBox.information(self, _("Export"), _("Report saved:\n{path}").format(path=saved))
        except OSError as exc:
            QMessageBox.warning(self, _("Export"), _("Could not write the file: {exc}").format(exc=exc))
