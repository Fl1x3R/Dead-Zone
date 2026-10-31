"""
gui/i18n.py
===========
Підтримка двомовності (UA / EN) для застосунку Dead Zone.
"""

from typing import Dict, Any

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
        "status_probing": "⟳ Зондування…",
        "status_no_method": "⚠ Метод не знайдено",
        "status_router_started": "Колектор роутера запущений",
        "status_collectors_started": "Колектори запущені",
        
        # Dashboard KPI
        "kpi_rx": "Прийом",
        "kpi_tx": "Передача",
        "kpi_rtt": "RTT",
        "kpi_jitter": "Jitter",
        "kpi_loss": "Втрати",
        "kpi_devices": "Пристроїв",
        "traffic_source": "📊 Джерело трафіку:",
        "source_local": "🖥 Локальний ПК",
        "source_router": "🌐 WAN роутера",
        
        # Dashboard Charts
        "chart_traffic_title": "Швидкість трафіку",
        "chart_rx": "⬇ Прийом (Rx)",
        "chart_tx": "⬆ Передача (Tx)",
        "chart_latency_title": "Затримка та стабільність (RTT / Jitter)",
        "chart_loss_title": "Втрати пакетів",
        "unit_speed": "біт/с",
        "unit_time": "с",
        "unit_loss": "%",
        "target_gateway": "Шлюз",
        "target_dns": "DNS (1.1.1.1)",
        "target_external": "Інтернет (8.8.8.8)",
        
        # Topology
        "topo_title": "🗺 Топологія мережі",
        "btn_fit": "⊡ Вписати",
        "btn_layout": "≡ Розмістити",
        "btn_refresh": "↺ Оновити",
        "node_details_title": "ℹ Деталі вузла",
        "node_details_empty": "Натисніть на вузол\nдля перегляду деталей.",
        "devices_count_fmt": "Пристроїв: {dev}  |  Хопів: {hops}  |  Всього: {total}",
        "state_online": "🟢 Онлайн",
        "state_offline": "🔴 Офлайн",
        "state_unknown": "⚪ Невідомо",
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
        "status_probing": "⟳ Probing…",
        "status_no_method": "⚠ Method not found",
        "status_router_started": "Router collector active",
        "status_collectors_started": "Collectors running",
        
        # Dashboard KPI
        "kpi_rx": "Download",
        "kpi_tx": "Upload",
        "kpi_rtt": "RTT",
        "kpi_jitter": "Jitter",
        "kpi_loss": "Packet Loss",
        "kpi_devices": "Devices",
        "traffic_source": "📊 Traffic Source:",
        "source_local": "🖥 Local PC",
        "source_router": "🌐 Router WAN",
        
        # Dashboard Charts
        "chart_traffic_title": "Traffic Speed",
        "chart_rx": "⬇ Download (Rx)",
        "chart_tx": "⬆ Upload (Tx)",
        "chart_latency_title": "Latency & Stability (RTT / Jitter)",
        "chart_loss_title": "Packet Loss",
        "unit_speed": "bps",
        "unit_time": "s",
        "unit_loss": "%",
        "target_gateway": "Gateway",
        "target_dns": "DNS (1.1.1.1)",
        "target_external": "Internet (8.8.8.8)",
        
        # Topology
        "topo_title": "🗺 Network Topology",
        "btn_fit": "⊡ Fit View",
        "btn_layout": "≡ Layout",
        "btn_refresh": "↺ Refresh",
        "node_details_title": "ℹ Node Details",
        "node_details_empty": "Click on any node\nto view details.",
        "devices_count_fmt": "Devices: {dev}  |  Hops: {hops}  |  Total: {total}",
        "state_online": "🟢 Online",
        "state_offline": "🔴 Offline",
        "state_unknown": "⚪ Unknown",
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
