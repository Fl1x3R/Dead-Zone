"""
gui/i18n.py
===========
Підтримка двомовності (UA / EN) для застосунку Dead Zone.
"""

from typing import Dict, Any
from netops.gui.theme import Glyphs

_TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "uk": {
        "app_title": "DEAD ZONE",
        "tab_dashboard": " Дашборд",
        "tab_topology": " Топологія",
        "tab_events": " Події",
        "tab_recommendations": " Рекомендації",
        
        # Header
        "btn_probe": " Зондувати роутер",
        "gateway_label": "Шлюз",
        "gateway_not_found": "Шлюз не знайдено",
        "status_init": " Ініціалізація",
        "status_probing": f"{Glyphs.PROGRESS} Зондування…",
        "status_no_method": f"{Glyphs.WARNING} Метод не знайдено",
        "status_router_started": "Колектор роутера запущений",
        "status_collectors_started": "Колектори запущені",
        
        # Dashboard KPI
        "kpi_rx": "Прийом",
        "kpi_tx": "Передача",
        "kpi_rtt": "RTT",
        "kpi_jitter": "Jitter",
        "kpi_loss": "Втрати",
        "kpi_devices": "Пристроїв",
        "kpi_utilization": "Утилізація",
        "traffic_source": "Джерело трафіку:",
        "source_local": "Локальний ПК",
        "source_router": "WAN роутера",
        
        # Dashboard Time Period (F-3.4)
        "period_label": "Період:",
        "period_realtime": "Реальний час",
        "period_1min": "1 хвилина",
        "period_15min": "15 хвилин",
        "period_1hour": "1 година",
        "period_1day": "1 доба",
        "period_all": "Увесь час",
        "chart_picker": "Вікна графіків",
        "chart_picker_tooltip": "Відкрийте або закрийте вікна графіків",
        "chart_layout": "Макет",
        "chart_layout_tooltip": "Розкласти відкриті вікна графіків",
        "snap_full": "Увесь простір графіків",
        "snap_top_half": "Верхня половина",
        "snap_bottom_half": "Нижня половина",
        "snap_assist": "Виберіть графік для заповнення вільної області",
        "snap_zone_full": "Увесь простір",
        "snap_zone_top_half": "Верхня половина",
        "snap_zone_bottom_half": "Нижня половина",
        "snap_zone_left": "Ліва половина",
        "snap_zone_right": "Права половина",
        "snap_zone_top_left": "Верхній лівий кут",
        "snap_zone_top_right": "Верхній правий кут",
        "snap_zone_bottom_left": "Нижній лівий кут",
        "snap_zone_bottom_right": "Нижній правий кут",

        # Dashboard Charts
        "chart_traffic_title": "Швидкість трафіку",
        "chart_rx": "Прийом (Rx)",
        "chart_tx": "Передача (Tx)",
        "chart_latency_title": "Затримка (RTT)",
        "chart_jitter_title": "Джитер (Jitter)",
        "chart_loss_title": "Втрати пакетів",
        "chart_utilization_title": "Утилізація каналу",
        "layout_auto": "Автоматично",
        "layout_two_columns": "Поруч, 2 колонки",
        "layout_three_columns": "3 колонки",
        "layout_three_focus": "2 зверху + 1 знизу по центру",
        "layout_grid": "2×2 — чотири вікна",
        "layout_focus": "Основне вікно + бічні",
        "layout_cascade": "Каскадом",
        "unit_speed": "біт/с",
        "unit_time": "с",
        "unit_loss": "%",
        "target_gateway": "Шлюз",
        "target_dns": "DNS (1.1.1.1)",
        "target_external": "Інтернет (8.8.8.8)",
        
        # Top Devices (F-3.6)
        "top_devices_title": "Топ пристроїв за трафіком",
        "top_dev_col_name": "Пристрій",
        "top_dev_col_ip": "IP",
        "top_dev_col_rx": "Прийом",
        "top_dev_col_tx": "Передача",
        "top_dev_col_total": "Всього",
        "top_dev_no_data": "Немає даних",

        # Topology
        "topo_title": "Топологія мережі",
        "btn_fit": "Вписати",
        "btn_layout": "Розмістити",
        "btn_refresh": "Оновити",
        "node_details_title": f"{Glyphs.INFO} Деталі вузла",
        "node_details_empty": "Натисніть на вузол\nдля перегляду деталей.",
        "devices_count_fmt": "Пристроїв: {dev}  |  Хопів: {hops}  |  Всього: {total}",
        "state_online": f"{Glyphs.ONLINE} Онлайн",
        "state_offline": f"{Glyphs.OFFLINE} Офлайн",
        "state_unknown": f"{Glyphs.STATUS_UNKNOWN} Невідомо",
        "detail_type": "Тип",
        "detail_state": "Стан",
        "detail_vendor": "Виробник",
        "detail_hostname": "Hostname",
        "detail_last_seen": "Остання акт",
        
        # Events
        "col_time": "Час",
        "col_level": "Рівень",
        "col_object": "Об'єкт",
        "col_description": "Опис події",
        "btn_clear_events": " Очистити журнал",
        
        # Recommendations
        "rec_title": " Рекомендації щодо оптимізації мережі",
        "btn_analyze": " Аналізувати мережу",
        "rec_placeholder": "Натисніть «Аналізувати мережу» для запуску діагностики топології та каналів.",
        "rec_all_good": "Вузьких місць та перевантажених каналів не виявлено. Мережа функціонує в штатному режимі.",
    },
    
    "en": {
        "app_title": "DEAD ZONE",
        "tab_dashboard": " Dashboard",
        "tab_topology": " Topology",
        "tab_events": " Events",
        "tab_recommendations": " Recommendations",
        
        # Header
        "btn_probe": " Probe Router",
        "gateway_label": "Gateway",
        "gateway_not_found": "Gateway not found",
        "status_init": " Initializing",
        "status_probing": f"{Glyphs.PROGRESS} Probing…",
        "status_no_method": f"{Glyphs.WARNING} Method not found",
        "status_router_started": "Router collector active",
        "status_collectors_started": "Collectors running",
        
        # Dashboard KPI
        "kpi_rx": "Download",
        "kpi_tx": "Upload",
        "kpi_rtt": "RTT",
        "kpi_jitter": "Jitter",
        "kpi_loss": "Packet Loss",
        "kpi_devices": "Devices",
        "kpi_utilization": "Utilization",
        "traffic_source": "Traffic Source:",
        "source_local": "Local PC",
        "source_router": "Router WAN",
        
        # Dashboard Time Period (F-3.4)
        "period_label": "Period:",
        "period_realtime": "Real-time",
        "period_1min": "1 minute",
        "period_15min": "15 minutes",
        "period_1hour": "1 hour",
        "period_1day": "1 day",
        "period_all": "All time",
        "chart_picker": "Chart Windows",
        "chart_picker_tooltip": "Open or close chart windows",
        "chart_layout": "Layout",
        "chart_layout_tooltip": "Arrange open chart windows",
        "snap_full": "Full chart workspace",
        "snap_top_half": "Top half",
        "snap_bottom_half": "Bottom half",
        "snap_assist": "Choose a chart to fill the remaining area",
        "snap_zone_full": "Full area",
        "snap_zone_top_half": "Top half",
        "snap_zone_bottom_half": "Bottom half",
        "snap_zone_left": "Left half",
        "snap_zone_right": "Right half",
        "snap_zone_top_left": "Top-left quarter",
        "snap_zone_top_right": "Top-right quarter",
        "snap_zone_bottom_left": "Bottom-left quarter",
        "snap_zone_bottom_right": "Bottom-right quarter",

        # Dashboard Charts
        "chart_traffic_title": "Traffic Speed",
        "chart_rx": "Download (Rx)",
        "chart_tx": "Upload (Tx)",
        "chart_latency_title": "Latency (RTT)",
        "chart_jitter_title": "Jitter",
        "chart_loss_title": "Packet Loss",
        "chart_utilization_title": "Channel Utilization",
        "layout_auto": "Auto arrange",
        "layout_two_columns": "Side by side, 2 columns",
        "layout_three_columns": "3 columns",
        "layout_three_focus": "2 top + 1 bottom centered",
        "layout_grid": "2×2 — four windows",
        "layout_focus": "Focus + side windows",
        "layout_cascade": "Cascade",
        "unit_speed": "bps",
        "unit_time": "s",
        "unit_loss": "%",
        "target_gateway": "Gateway",
        "target_dns": "DNS (1.1.1.1)",
        "target_external": "Internet (8.8.8.8)",
        
        # Top Devices (F-3.6)
        "top_devices_title": "Top Devices by Traffic",
        "top_dev_col_name": "Device",
        "top_dev_col_ip": "IP",
        "top_dev_col_rx": "Download",
        "top_dev_col_tx": "Upload",
        "top_dev_col_total": "Total",
        "top_dev_no_data": "No data",

        # Topology
        "topo_title": "Network Topology",
        "btn_fit": "Fit View",
        "btn_layout": "Layout",
        "btn_refresh": "Refresh",
        "node_details_title": f"{Glyphs.INFO} Node Details",
        "node_details_empty": "Click on any node\nto view details.",
        "devices_count_fmt": "Devices: {dev}  |  Hops: {hops}  |  Total: {total}",
        "state_online": f"{Glyphs.ONLINE} Online",
        "state_offline": f"{Glyphs.OFFLINE} Offline",
        "state_unknown": f"{Glyphs.STATUS_UNKNOWN} Unknown",
        "detail_type": "Type",
        "detail_state": "State",
        "detail_vendor": "Vendor",
        "detail_hostname": "Hostname",
        "detail_last_seen": "Last Active",
        
        # Events
        "col_time": "Time",
        "col_level": "Level",
        "col_object": "Object",
        "col_description": "Description",
        "btn_clear_events": " Clear Log",
        
        # Recommendations
        "rec_title": " Network Optimization Recommendations",
        "btn_analyze": " Analyze Network",
        "rec_placeholder": "Click «Analyze Network» to start topology & bottleneck diagnostics.",
        "rec_all_good": "No bottlenecks or overloaded links detected. Network is operating normally.",
    }
}


def tr(key: str, lang: str = "uk", **kwargs: Any) -> str:
    """Отримати переклад рядка за ключем для вказаної мови."""
    lang_dict = _TRANSLATIONS.get(lang, _TRANSLATIONS["uk"])
    text = lang_dict.get(key, _TRANSLATIONS["uk"].get(key, key))
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text
