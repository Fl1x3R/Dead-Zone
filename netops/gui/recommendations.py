"""
gui/recommendations.py
======================
Вкладка «Рекомендації» — реальні поради щодо оптимізації мережі
(джерело: Google networking best practices) + промо власного
аналізатора Dead Zone Optimizer.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QColor
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget, QGraphicsDropShadowEffect,
)

from netops.analysis.graph import NetworkGraph
from netops.analysis.recommendations import RecommendationEngine


# ---------------------------------------------------------------------------
# Реальні рекомендації (Google / RFC best practices)
# ---------------------------------------------------------------------------
_RECOMMENDATIONS = [
    {
        "icon": "⚡",
        "color": "#00bfff",
        "title": "Мінімізуйте RTT між клієнтом і сервером",
        "body": (
            "Розташовуйте серверні ресурси якомога ближче до користувачів. "
            "Використовуйте CDN (Content Delivery Network) для статичних активів. "
            "Кожні 10 мс RTT знижують TCP-throughput на ~1–2% через обмеження вікна закладення."
        ),
        "source": "Google Web Fundamentals — Network performance",
    },
    {
        "icon": "🛡️",
        "color": "#3fb950",
        "title": "Увімкніть QoS / Traffic Shaping",
        "body": (
            "Пріоритезуйте критичний трафік (VoIP, відеоконференції) над масовими "
            "завантаженнями. Використовуйте DSCP-маркування та WMM на точках доступу Wi-Fi. "
            "Cisco рекомендує 5 черг: EF (голос), AF41 (відео), AF21 (бізнес-дані), "
            "BE (звичайний), CS1 (фоновий)."
        ),
        "source": "Cisco QoS Best Practices Guide",
    },
    {
        "icon": "📡",
        "color": "#e3b341",
        "title": "Оптимізуйте налаштування Wi-Fi",
        "body": (
            "Переключіться на діапазон 5 ГГц або 6 ГГц (Wi-Fi 6E) для меншого "
            "перевантаження каналів. Встановіть ширину каналу 80 МГц (або 160 МГц для Wi-Fi 6). "
            "Увімкніть MU-MIMO та BSS Coloring. Розмістіть точку доступу у центрі приміщення "
            "на висоті 2–3 м без перешкод."
        ),
        "source": "Wi-Fi Alliance Best Practices 2024",
    },
    {
        "icon": "🔄",
        "color": "#f78166",
        "title": "Використовуйте сучасні протоколи транспортного рівня",
        "body": (
            "Увімкніть HTTP/3 (QUIC) на серверах — він краще переносить втрати пакетів "
            "порівняно з TCP. Активуйте BBR (Bottleneck Bandwidth and RTT) як алгоритм "
            "контролю перевантажень замість CUBIC для підвищення пропускної здатності "
            "на довгих або втратних каналах."
        ),
        "source": "IETF RFC 9000 (QUIC), Google BBR research",
    },
    {
        "icon": "🧩",
        "color": "#bc8cff",
        "title": "Розгляньте SD-WAN або VPN зі split tunneling",
        "body": (
            "SD-WAN дозволяє динамічно маршрутизувати трафік по найкращому каналу. "
            "Split tunneling у VPN зменшує латентність для локального трафіку. "
            "Для гомереж: налаштуйте DNS-over-HTTPS (DoH) або DNS-over-TLS (DoT) "
            "замість незашифрованого DNS для конфіденційності та захисту від спуфінгу."
        ),
        "source": "Gartner SD-WAN Magic Quadrant, Mozilla DNS Security Guide",
    },
    {
        "icon": "📊",
        "color": "#00e5a0",
        "title": "Регулярно моніторте та аналізуйте метрики",
        "body": (
            "Відстежуйте: RTT < 50 мс (локал), < 150 мс (міжнародний), "
            "Jitter < 10 мс (VoIP), Packet Loss < 0.1% (критично). "
            "Використовуйте SNMP v3 або gNMI для збору метрик з мережевого обладнання. "
            "Налаштуйте алерти при перевищенні порогів — рання реакція зменшує downtime."
        ),
        "source": "ITU-T G.1010, Cisco Network Management Best Practices",
    },
    {
        "icon": "🔐",
        "color": "#f85149",
        "title": "Захистіть периметр мережі",
        "body": (
            "Увімкніть SPI Firewall на роутері. Деактивуйте UPnP, якщо він не потрібен. "
            "Змініть стандартні облікові дані адміністратора. Регулярно оновлюйте прошивку. "
            "Увімкніть Network Address Translation (NAT) і при можливості — "
            "IDS/IPS (Intrusion Detection/Prevention System)."
        ),
        "source": "NIST SP 800-41 Guidelines on Firewalls and Firewall Policy",
    },
]


class _RecommendationCard(QFrame):
    """Картка однієї рекомендації у стилі дашборду."""

    def __init__(self, icon: str, color: str, title: str, body: str, source: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("recCard")
        self.setStyleSheet(f"""
            QFrame#recCard {{
                background-color: #0f1520;
                border: 1px solid #2a3340;
                border-left: 4px solid {color};
                border-radius: 8px;
            }}
        """)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(12)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(0, 0, 0, 80))
        self.setGraphicsEffect(shadow)

        lyt = QVBoxLayout(self)
        lyt.setContentsMargins(14, 10, 14, 10)
        lyt.setSpacing(6)

        # Заголовок
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        icon_lbl = QLabel(icon)
        icon_lbl.setStyleSheet(f"color: {color}; font-size: 18px; background: transparent; border: none;")
        icon_lbl.setFixedWidth(26)
        title_row.addWidget(icon_lbl)
        title_lbl = QLabel(title)
        title_lbl.setStyleSheet(
            f"color: {color}; font-size: 13px; font-weight: 800; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        title_lbl.setWordWrap(True)
        title_row.addWidget(title_lbl, stretch=1)
        lyt.addLayout(title_row)

        # Тіло
        body_lbl = QLabel(body)
        body_lbl.setStyleSheet(
            "color: #c9d1d9; font-size: 12px; font-weight: 500; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        body_lbl.setWordWrap(True)
        body_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        lyt.addWidget(body_lbl)

        # Джерело
        src_lbl = QLabel(f"📌 {source}")
        src_lbl.setStyleSheet(
            "color: #484f58; font-size: 10px; font-weight: 600; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        src_lbl.setWordWrap(True)
        lyt.addWidget(src_lbl)


class _OptimizerPromoCard(QFrame):
    """Промо-картка завантаження Dead Zone Optimizer."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("promoCard")
        self.setStyleSheet("""
            QFrame#promoCard {
                background: qlineargradient(
                    x1:0, y1:0, x2:1, y2:0,
                    stop:0 #0a1628,
                    stop:1 #0d1f38
                );
                border: 1px solid #00bfff;
                border-radius: 12px;
            }
        """)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 191, 255, 60))
        self.setGraphicsEffect(shadow)

        lyt = QHBoxLayout(self)
        lyt.setContentsMargins(20, 16, 20, 16)
        lyt.setSpacing(16)

        # Ліва частина — текст
        text_lyt = QVBoxLayout()
        text_lyt.setSpacing(6)

        badge = QLabel("🚀  DEAD ZONE OPTIMIZER")
        badge.setStyleSheet(
            "color: #00bfff; font-size: 11px; font-weight: 800; "
            "letter-spacing: 2px; font-family: 'Montserrat', sans-serif; "
            "background: transparent; border: none;"
        )
        text_lyt.addWidget(badge)

        title = QLabel("Автоматичний аналізатор та оптимізатор мережі")
        title.setStyleSheet(
            "color: #ffffff; font-size: 15px; font-weight: 800; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        title.setWordWrap(True)
        text_lyt.addWidget(title)

        desc = QLabel(
            "Глибокий аналіз топології, виявлення вузьких місць, точок відмови, "
            "автоматичне налаштування QoS та персональні рекомендації на основі "
            "реальних даних вашої мережі."
        )
        desc.setStyleSheet(
            "color: #8b949e; font-size: 12px; font-weight: 500; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        desc.setWordWrap(True)
        text_lyt.addWidget(desc)

        features_row = QHBoxLayout()
        features_row.setSpacing(16)
        for feat in ("✓ Аналіз трафіку", "✓ QoS Wizard", "✓ AI-рекомендації", "✓ Безкоштовно"):
            f_lbl = QLabel(feat)
            f_lbl.setStyleSheet(
                "color: #3fb950; font-size: 11px; font-weight: 700; "
                "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
            )
            features_row.addWidget(f_lbl)
        features_row.addStretch()
        text_lyt.addLayout(features_row)

        lyt.addLayout(text_lyt, stretch=1)

        # Права частина — кнопка
        btn_lyt = QVBoxLayout()
        btn_lyt.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._btn_download = QPushButton("⬇  Завантажити\nOptimizer")
        self._btn_download.setObjectName("btnDownloadOptimizer")
        self._btn_download.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_download.setFixedSize(160, 60)
        self._btn_download.setStyleSheet("""
            QPushButton#btnDownloadOptimizer {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #00bfff, stop:1 #0088cc);
                color: #0a0d14;
                border: none;
                border-radius: 10px;
                font-family: 'Montserrat', sans-serif;
                font-size: 13px;
                font-weight: 800;
            }
            QPushButton#btnDownloadOptimizer:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #33cfff, stop:1 #00aaee);
            }
            QPushButton#btnDownloadOptimizer:pressed {
                background: #0066aa;
            }
        """)
        self._btn_download.setToolTip("Незабаром — завантаження Dead Zone Optimizer")
        # Поки заглушка — кнопка неактивна, але виглядає живою
        self._btn_download.clicked.connect(self._on_download)
        btn_lyt.addWidget(self._btn_download)

        version_lbl = QLabel("v1.0  •  Windows / macOS / Linux")
        version_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        version_lbl.setStyleSheet(
            "color: #484f58; font-size: 10px; background: transparent; border: none;"
        )
        btn_lyt.addWidget(version_lbl)

        lyt.addLayout(btn_lyt)

    def _on_download(self) -> None:
        """Поки заглушка — показує tooltip/статус."""
        self._btn_download.setText("⏳  Незабаром…")
        self._btn_download.setEnabled(False)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(2500, self._reset_btn)

    def _reset_btn(self) -> None:
        self._btn_download.setText("⬇  Завантажити\nOptimizer")
        self._btn_download.setEnabled(True)


class RecommendationsTab(QWidget):
    """Вкладка рекомендацій щодо оптимізації мережі."""

    def __init__(self, graph: NetworkGraph, parent=None) -> None:
        super().__init__(parent)
        self._graph = graph
        self._engine = RecommendationEngine(graph)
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

        content = QWidget()
        content.setStyleSheet("background: transparent;")
        lyt = QVBoxLayout(content)
        lyt.setContentsMargins(20, 16, 20, 20)
        lyt.setSpacing(14)

        # ── Заголовок ───────────────────────────────────────────────────
        header_row = QHBoxLayout()
        self._header = QLabel("🌐  Рекомендації щодо оптимізації мережі")
        self._header.setStyleSheet(
            "font-size: 16px; font-weight: 800; color: #c9d1d9; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        header_row.addWidget(self._header)
        header_row.addStretch()

        self._btn_analyze = QPushButton("⟳  Аналізувати мережу")
        self._btn_analyze.setObjectName("btnAnalyzeNetwork")
        self._btn_analyze.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_analyze.setFixedHeight(34)
        self._btn_analyze.setStyleSheet("""
            QPushButton#btnAnalyzeNetwork {
                background: rgba(0, 191, 255, 0.12);
                color: #00bfff;
                border: 1px solid #00bfff;
                border-radius: 8px;
                font-family: 'Montserrat', sans-serif;
                font-weight: 700;
                font-size: 12px;
                padding: 0 16px;
            }
            QPushButton#btnAnalyzeNetwork:hover {
                background: rgba(0, 191, 255, 0.25);
            }
        """)
        self._btn_analyze.clicked.connect(self._run_analysis)
        header_row.addWidget(self._btn_analyze)
        lyt.addLayout(header_row)

        # Результат авто-аналізу (з нашого движка)
        self._analysis_frame = QFrame()
        self._analysis_frame.setObjectName("analysisFrame")
        self._analysis_frame.setStyleSheet("""
            QFrame#analysisFrame {
                background: #0f1520;
                border: 1px solid #2a3340;
                border-radius: 8px;
            }
        """)
        analysis_lyt = QVBoxLayout(self._analysis_frame)
        analysis_lyt.setContentsMargins(14, 10, 14, 10)
        self._lbl_analysis_title = QLabel("⚙  Аналіз вашої мережі")
        self._lbl_analysis_title.setStyleSheet(
            "color: #00bfff; font-size: 12px; font-weight: 800; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        analysis_lyt.addWidget(self._lbl_analysis_title)
        self._lbl_analysis_body = QLabel(
            "Натисніть «Аналізувати мережу» для запуску автоматичної перевірки топології. "
            "Система виявить точки відмови, вузькі місця та нестабільні вузли."
        )
        self._lbl_analysis_body.setStyleSheet(
            "color: #8b949e; font-size: 11px; font-weight: 500; "
            "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
        )
        self._lbl_analysis_body.setWordWrap(True)
        analysis_lyt.addWidget(self._lbl_analysis_body)
        lyt.addWidget(self._analysis_frame)

        # ── Розділювач ───────────────────────────────────────────────────
        sep_lbl = QLabel("ЗАГАЛЬНІ РЕКОМЕНДАЦІЇ (BEST PRACTICES)")
        sep_lbl.setStyleSheet(
            "color: #484f58; font-size: 10px; font-weight: 800; "
            "letter-spacing: 1px; font-family: 'Montserrat', sans-serif; "
            "background: transparent; border: none;"
        )
        lyt.addWidget(sep_lbl)

        # ── Картки рекомендацій ─────────────────────────────────────────
        for rec in _RECOMMENDATIONS:
            card = _RecommendationCard(
                icon=rec["icon"],
                color=rec["color"],
                title=rec["title"],
                body=rec["body"],
                source=rec["source"],
            )
            lyt.addWidget(card)

        # ── Промо-картка Optimizer ──────────────────────────────────────
        sep_lbl2 = QLabel("ІНСТРУМЕНТИ DEAD ZONE")
        sep_lbl2.setStyleSheet(
            "color: #484f58; font-size: 10px; font-weight: 800; "
            "letter-spacing: 1px; font-family: 'Montserrat', sans-serif; "
            "background: transparent; border: none;"
        )
        lyt.addWidget(sep_lbl2)
        lyt.addWidget(_OptimizerPromoCard())

        lyt.addStretch()
        scroll.setWidget(content)
        root.addWidget(scroll)

    def retranslate_ui(self, lang: str = "uk") -> None:
        """Перекласти текстові елементи вкладки рекомендацій."""
        if lang == "uk":
            self._header.setText("🌐  Рекомендації щодо оптимізації мережі")
            self._btn_analyze.setText("⟳  Аналізувати мережу")
        else:
            self._header.setText("🌐  Network Optimization Recommendations")
            self._btn_analyze.setText("⟳  Analyze Network")

    def _run_analysis(self) -> None:
        """Запустити власний аналізатор і показати результат."""
        recs = self._engine.get_recommendations()
        if recs:
            text = "\n".join(f"• {r}" for r in recs)
            self._lbl_analysis_body.setText(text)
            self._lbl_analysis_body.setStyleSheet(
                "color: #e3b341; font-size: 11px; font-weight: 600; "
                "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
            )
        else:
            self._lbl_analysis_body.setText(
                "✅  Проблем не виявлено. Мережа працює в нормальному режимі."
            )
            self._lbl_analysis_body.setStyleSheet(
                "color: #3fb950; font-size: 11px; font-weight: 600; "
                "font-family: 'Montserrat', sans-serif; background: transparent; border: none;"
            )
