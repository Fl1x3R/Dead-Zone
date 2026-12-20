"""
analysis/report.py
==================
Експорт звіту (F-6.6): CSV (вузли, канали, події) та HTML-звіт зі зведенням, рекомендаціями і таблицями.
Мова звіту - активна мова інтерфейсу.
"""
from __future__ import annotations

import csv
import html
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from netops.analysis.graph import NetworkGraph
from netops.core.database import Database
from netops.core.labels import (
    event_type_label, level_label, link_state_label, link_type_label, node_name_label,
    node_state_label, node_type_label, vendor_label,
)
from netops.analysis.forecast import forecast_text, wan_forecast
from netops.core.data_usage import format_bytes
from netops.core.messages import render_msg
from netops.core.models import EventType, NodeState, NodeType
from netops.i18n import N_, _, current_language, is_rtl, pgettext

_EVENTS_DAYS = 30
_HTML_EVENTS_LIMIT = 200
_OVERLOAD_PCT = 70


def _ts(value: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value)) if value else ""


def _model(node) -> str:
    """Модель з mDNS/UPnP; порожньо, якщо пристрій її не повідомив. Текст від пристрою вже очищено сканером."""
    return str((node.extra or {}).get("model", "") or "")


def _events(db: Database, limit: int) -> list:
    return db.get_events(since_ts=time.time() - _EVENTS_DAYS * 86400, limit=limit)


def _columns(*names: str) -> List[str]:
    """Заголовки таблиць активною мовою (за кодом стовпця)."""
    table = {
        "id": _("id"), "type": _("Type"), "ip": _("IP"), "mac": _("MAC"), "vendor": _("Vendor"),
        "name": _("Name"), "model": _("Model"), "state": _("State"), "last_seen": _("Last active"), "from": _("From"),
        "to": _("To"), "capacity": _("Capacity, Mbps"), "rx": _("Receive, bps"), "tx": _("Transmit, bps"),
        "util": pgettext("report column", "Utilization"), "util_pct": _("Utilization, %"),
        "time": _("Time"), "level": _("Level"), "object": _("Object"),
        "desc": pgettext("report column", "Description"),
    }
    return [table[n] for n in names]


def export_csv(directory: Path, graph: NetworkGraph, db: Database) -> List[Path]:
    """Записати nodes.csv, links.csv і events.csv у каталог. Роздільник «;» (зручно для Excel)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []

    p = directory / "nodes.csv"
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(_columns("id", "type", "ip", "mac", "vendor", "name", "model", "state", "last_seen"))
        for n in graph.get_all_nodes():
            if n.is_virtual:
                continue                       # уявні вузли «що, якби» - не частина мережі
            w.writerow([n.id, node_type_label(n.node_type), n.ip or "", n.mac or "", vendor_label(n.vendor),
                        node_name_label(n.known_name()), _model(n), node_state_label(n.state), _ts(n.last_seen)])
    written.append(p)

    p = directory / "links.csv"
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(_columns("id", "from", "to", "type", "capacity", "rx", "tx", "util_pct", "state"))
        for lk in graph.get_all_links():
            if lk.is_virtual:
                continue
            util = lk.utilization
            w.writerow([lk.id, lk.src_id, lk.dst_id, link_type_label(lk.link_type),
                        f"{(lk.capacity_bps or 0) / 1e6:.1f}" if lk.capacity_bps else "",
                        f"{lk.current_rx_bps:.0f}", f"{lk.current_tx_bps:.0f}",
                        "" if util is None else f"{util:.1f}", link_state_label(lk.state)])
    written.append(p)

    p = directory / "events.csv"
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(_columns("time", "level", "type", "object", "desc"))
        for ev in _events(db, limit=5000):
            w.writerow([_ts(ev.ts), level_label(ev.level), event_type_label(ev.event_type), ev.obj_id,
                        render_msg(ev.description)])
    written.append(p)
    return written


def export_html(path: Path, graph: NetworkGraph, db: Database, recommendations: List[str],
                title: str = "") -> Path:
    """Самодостатній HTML-звіт: зведення, рекомендації, вузли, канали, події."""
    title = title or _("Dead Zone — network report")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    nodes = [n for n in graph.get_all_nodes() if not n.is_virtual]     # без уявних вузлів «що, якби»
    links = [lk for lk in graph.get_all_links() if not lk.is_virtual]
    lan = [n for n in nodes if n.node_type.value != "hop" and n.node_type.value != "internet"]
    online = sum(1 for n in lan if n.state == NodeState.ONLINE)
    offline = sum(1 for n in lan if n.state == NodeState.OFFLINE)
    overloaded = len(graph.overloaded_links(float(_OVERLOAD_PCT)))
    e = html.escape

    def row(cells) -> str:
        return "<tr>" + "".join(f"<td>{e(str(c))}</td>" for c in cells) + "</tr>"

    def head(*names: str) -> str:
        return "<tr>" + "".join(f"<th>{e(c)}</th>" for c in _columns(*names)) + "</tr>"

    recs_html = "".join(f"<li>{e(r)}</li>" for r in recommendations) or f"<li>{e(_('No problems found.'))}</li>"
    node_rows = "".join(row([node_name_label(n.known_name()), n.ip or "", n.mac or "", vendor_label(n.vendor),
                             _model(n), node_type_label(n.node_type), node_state_label(n.state), _ts(n.last_seen)])
                        for n in nodes)
    link_rows = "".join(row([lk.src_id, lk.dst_id, link_type_label(lk.link_type),
                             f"{(lk.capacity_bps or 0) / 1e6:.1f}" if lk.capacity_bps else "—",
                             "—" if lk.utilization is None else f"{lk.utilization:.1f}%",
                             link_state_label(lk.state)]) for lk in links)
    event_rows = "".join(row([_ts(ev.ts), level_label(ev.level), ev.obj_id, render_msg(ev.description)])
                         for ev in _events(db, limit=_HTML_EVENTS_LIMIT))
    nat = _("yes") if graph.double_nat else _("no")
    overloaded_label = _("Overloaded links (> {thr} %)").format(thr=_OVERLOAD_PCT)
    events_title = _("Events (last {n})").format(n=_HTML_EVENTS_LIMIT)

    doc = f"""<!doctype html>
<html lang="{e(current_language())}" dir="{'rtl' if is_rtl() else 'ltr'}"><head><meta charset="utf-8"><title>{e(title)}</title>
<style>
body {{ font-family: Segoe UI, Arial, sans-serif; margin: 24px; color: #222; background: #fff; }}
h1 {{ color: #8A0F0F; }} h2 {{ margin-top: 28px; border-bottom: 2px solid #8A0F0F; padding-bottom: 4px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ border: 1px solid #ccc; padding: 4px 6px; text-align: left; vertical-align: top; }}
th {{ background: #f3f3f3; }} .kpi td {{ font-size: 15px; }}
</style></head><body>
<h1>{e(title)}</h1>
<p>{e(_("Generated: {ts}").format(ts=_ts(time.time())))}</p>
<h2>{e(_("Summary"))}</h2>
<table class="kpi">
<tr><td>{e(_("Devices online"))}</td><td>{online}</td></tr>
<tr><td>{e(_("Devices offline"))}</td><td>{offline}</td></tr>
<tr><td>{e(pgettext("summary count", "Links"))}</td><td>{len(links)}</td></tr>
<tr><td>{e(overloaded_label)}</td><td>{overloaded}</td></tr>
<tr><td>{e(_("Double NAT / CGNAT on the path to the internet"))}</td><td>{e(nat)}</td></tr>
</table>
<h2>{e(_("Recommendations"))}</h2><ul>{recs_html}</ul>
<h2>{e(_("Nodes"))}</h2>
<table>{head("name", "ip", "mac", "vendor", "model", "type", "state", "last_seen")}{node_rows}</table>
<h2>{e(_("Links"))}</h2>
<table>{head("from", "to", "type", "capacity", "util", "state")}{link_rows}</table>
<h2>{e(events_title)}</h2>
<table>{head("time", "level", "object", "desc")}{event_rows}</table>
</body></html>
"""
    path.write_text(doc, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Звіт за період (версія 0.4.4): час онлайн пристроїв, нові пристрої, події, RTT і втрати
# ---------------------------------------------------------------------------

_PING_TARGETS = (("gateway", N_("Gateway")), ("dns", N_("DNS 1.1.1.1")), ("external", N_("Internet 8.8.8.8")))


@dataclass
class DeviceUptime:
    node_id: str
    name: str
    ip: str
    mac: str
    online_s: float
    share_pct: float
    rx_bytes: int = 0          # трафік за період з лічильників роутера (0.4.6); 0 - немає даних
    tx_bytes: int = 0


@dataclass
class PeriodReport:
    since: float
    until: float
    days: int
    devices: List[DeviceUptime] = field(default_factory=list)
    new_devices: List[Tuple[float, str]] = field(default_factory=list)        # (час, назва)
    event_counts: Dict[str, int] = field(default_factory=dict)                 # рівень -> кількість
    ping: List[Tuple[str, Optional[float], Optional[float], int]] = field(default_factory=list)
    metrics_since: Optional[float] = None    # з якого часу є виміри ping (метрики зберігаються 7 діб)
    has_traffic: bool = False                # роутер давав трафік клієнтів за період
    forecast: str = ""                       # прогноз заповнення каналу (звіт за місяць, 0.5.0)


def build_period_report(db: Database, graph: NetworkGraph, days: int, now: Optional[float] = None,
                        capacity_bps: float = 0.0) -> PeriodReport:
    """Зібрати звіт за останні `days` діб з таблиць presence, events і metrics."""
    until = time.time() if now is None else now
    since = until - days * 86400
    report = PeriodReport(since=since, until=until, days=days)
    period = until - since

    online = db.presence_seconds(since, until)
    traffic = db.client_traffic_totals(since, until)
    report.has_traffic = bool(traffic)
    for node in graph.get_all_nodes():
        if node.node_type in (NodeType.HOP, NodeType.INTERNET) or node.is_virtual:
            continue
        secs = online.get(node.id, 0.0)
        report.devices.append(DeviceUptime(
            node_id=node.id, name=node_name_label(node.known_name()) or node.id, ip=node.ip or "",
            mac=node.mac or "", online_s=secs, share_pct=100.0 * secs / period if period else 0.0,
            rx_bytes=traffic.get(node.mac or node.id, (0, 0))[0], tx_bytes=traffic.get(node.mac or node.id, (0, 0))[1]))
    report.devices.sort(key=lambda d: (-d.online_s, d.name.lower()))

    for ev in db.get_events(since_ts=since, limit=100000):
        if ev.ts > until:
            continue
        report.event_counts[ev.level.value] = report.event_counts.get(ev.level.value, 0) + 1
        if ev.event_type == EventType.NODE_DISCOVERED:
            node = graph.get_node(ev.obj_id)
            report.new_devices.append((ev.ts, node_name_label(node.known_name()) if node else ev.obj_id))
    report.new_devices.sort()

    firsts = []
    for key, label in _PING_TARGETS:
        summary = db.metric_summary(f"ping:{key}", since, until)
        report.ping.append((_(label), summary["rtt"], summary["loss"], int(summary["count"] or 0)))
        if summary["first_ts"]:
            firsts.append(summary["first_ts"])
    report.metrics_since = min(firsts) if firsts else None
    if days >= 28:
        result = wan_forecast(db, capacity_bps, until)
        report.forecast = forecast_text(result) if result else ""
    return report


def _duration(seconds: float) -> str:
    hours, rem = divmod(int(seconds), 3600)
    return _("{h} h {m} min").format(h=hours, m=rem // 60)


def _uptime_svg(devices: List[DeviceUptime]) -> str:
    """Горизонтальні смуги «частка часу онлайн» - вбудований SVG без зовнішніх бібліотек."""
    rows = devices[:40]
    bar_w, row_h, label_w = 420, 22, 220
    height = row_h * len(rows) + 8
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{label_w + bar_w + 70}" height="{height}" '
             f'role="img" font-family="Segoe UI, Arial, sans-serif" font-size="12">']
    for i, dev in enumerate(rows):
        y = 4 + i * row_h
        width = max(0.0, min(100.0, dev.share_pct)) / 100 * bar_w
        name = html.escape(dev.name[:32])
        parts.append(f'<text x="0" y="{y + 15}" fill="#222">{name}</text>')
        parts.append(f'<rect x="{label_w}" y="{y + 3}" width="{bar_w}" height="14" fill="#eee"/>')
        parts.append(f'<rect x="{label_w}" y="{y + 3}" width="{width:.1f}" height="14" fill="#8A0F0F"/>')
        parts.append(f'<text x="{label_w + bar_w + 6}" y="{y + 15}" fill="#222">{dev.share_pct:.0f}%</text>')
    parts.append("</svg>")
    return "".join(parts)


def export_period_html(path: Path, report: PeriodReport) -> Path:
    """Самодостатній HTML-звіт за період (тиждень / місяць)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    e = html.escape
    title = _("Dead Zone — report for {days} days").format(days=report.days)
    period = _("Period: {start} — {end}").format(start=_ts(report.since), end=_ts(report.until))

    def row(cells) -> str:
        return "<tr>" + "".join(f"<td>{e(str(c))}</td>" for c in cells) + "</tr>"

    def traffic_cells(d) -> list:
        return [format_bytes(d.rx_bytes), format_bytes(d.tx_bytes)] if report.has_traffic else []

    device_rows = "".join(row([d.name, d.ip, d.mac, _duration(d.online_s), f"{d.share_pct:.1f}%"] + traffic_cells(d))
                          for d in report.devices)
    down_h, up_h = e(_("Downloaded")), e(_("Uploaded"))
    traffic_head = f"<th>{down_h}</th><th>{up_h}</th>" if report.has_traffic else ""
    new_rows = "".join(row([_ts(ts), name]) for ts, name in report.new_devices) \
        or row([_("No new devices."), ""])
    event_rows = "".join(row([level_label(code), report.event_counts.get(code, 0)])
                         for code in ("CRITICAL", "WARNING", "INFO"))
    ping_rows = "".join(row([label, "—" if rtt is None else f"{rtt:.0f}", "—" if loss is None else f"{loss:.1f}",
                             n]) for label, rtt, loss, n in report.ping)
    forecast_html = ""
    if report.forecast:
        heading = e(_("Forecast of the internet link"))
        forecast_html = f"<h2>{heading}</h2><p>{e(report.forecast)}</p>\n"
    note = ""
    if report.metrics_since and report.metrics_since > report.since + 86400:
        note = "<p>" + e(_("Latency measurements are kept for 7 days: averages cover the period since {ts}.")
                         .format(ts=_ts(report.metrics_since))) + "</p>"

    doc = f"""<!doctype html>
<html lang="{e(current_language())}" dir="{'rtl' if is_rtl() else 'ltr'}"><head><meta charset="utf-8"><title>{e(title)}</title>
<style>
body {{ font-family: Segoe UI, Arial, sans-serif; margin: 24px; color: #222; background: #fff; }}
h1 {{ color: #8A0F0F; }} h2 {{ margin-top: 28px; border-bottom: 2px solid #8A0F0F; padding-bottom: 4px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ border: 1px solid #ccc; padding: 4px 6px; text-align: left; vertical-align: top; }}
th {{ background: #f3f3f3; }}
</style></head><body>
<h1>{e(title)}</h1>
<p>{e(period)}</p>
<h2>{e(_("Time online"))}</h2>
{_uptime_svg(report.devices)}
<table><tr><th>{e(_("Name"))}</th><th>IP</th><th>MAC</th><th>{e(_("Time online"))}</th>
<th>{e(_("Share of the period"))}</th>{traffic_head}</tr>{device_rows}</table>
<h2>{e(_("New devices"))}</h2>
<table><tr><th>{e(_("Time"))}</th><th>{e(_("Name"))}</th></tr>{new_rows}</table>
<h2>{e(_("Events"))}</h2>
<table><tr><th>{e(_("Level"))}</th><th>{e(_("Count"))}</th></tr>{event_rows}</table>
{forecast_html}<h2>{e(_("Latency and packet loss"))}</h2>
{note}
<table><tr><th>{e(_("Target"))}</th><th>{e(_("Average RTT, ms"))}</th><th>{e(_("Average loss, %"))}</th>
<th>{e(_("Samples"))}</th></tr>{ping_rows}</table>
</body></html>
"""
    path.write_text(doc, encoding="utf-8")
    return path


def _prepare_for_pdf(html_text: str) -> str:
    """
    QTextDocument розуміє лише частину CSS: ширину таблиць і рамки задаємо атрибутами, розміри шрифтів -
    у пунктах, а перший рядок із <th> загортаємо в <thead>, щоб заголовок повторювався на кожній сторінці.
    """
    import re

    css = ("body { color: #222222; } h1 { color: #8A0F0F; font-size: 16pt; } "
           "h2 { color: #222222; font-size: 12pt; margin-top: 12px; } "
           "td, th { font-size: 8pt; } th { background-color: #f3f3f3; text-align: left; }")
    text = re.sub(r"<style>.*?</style>", f"<style>{css}</style>", html_text, flags=re.S)
    attrs = 'border="1" cellspacing="0" cellpadding="3" style="border-color:#bbbbbb; border-style:solid;"'
    text = re.sub(r'<table class="kpi">', f'<table width="55%" {attrs}>', text)
    text = text.replace("<table>", f'<table width="100%" {attrs}>')
    return re.sub(r"(<table[^>]*>)\s*(<tr><th>.*?</tr>)", r"\1<thead>\2</thead>", text, flags=re.S)


def html_to_pdf(html_text: str, pdf_path: Path) -> Path:
    """
    PDF зі звіту HTML (F-6.6, версія 0.4.6) засобами Qt, без нових залежностей: QTextDocument + QPdfWriter.
    QTextDocument не малює вбудований <svg>, тому кожна діаграма рендериться QSvgRenderer у зображення
    й підставляється як ресурс документа. Потрібен запущений QApplication (програма або тест).
    """
    import re

    from PySide6.QtCore import QByteArray, QMarginsF, QUrl
    from PySide6.QtGui import QColor, QFont, QImage, QPageLayout, QPageSize, QPainter, QPdfWriter, QTextDocument
    from PySide6.QtSvg import QSvgRenderer

    pdf_path = Path(pdf_path)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc = QTextDocument()
    images = []

    def replace(match) -> str:
        renderer = QSvgRenderer(QByteArray(match.group(0).encode("utf-8")))
        size = renderer.defaultSize()
        if not renderer.isValid() or size.isEmpty():
            return ""
        image = QImage(size * 2, QImage.Format.Format_ARGB32)        # удвічі - чіткіше в PDF
        image.fill(QColor("white"))
        painter = QPainter(image)
        renderer.render(painter)
        painter.end()
        name = f"svg{len(images)}"
        images.append((name, image))
        return f'<p><img src="{name}" width="{size.width()}" height="{size.height()}"></p>'

    body = _prepare_for_pdf(re.sub(r"<svg\b.*?</svg>", replace, html_text, flags=re.S))
    doc.setDefaultFont(QFont("Segoe UI", 9))
    for name, image in images:
        doc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), image)
    doc.setHtml(body)
    writer = QPdfWriter(str(pdf_path))
    # 96 dpi - як у екрана: інакше розміри в px зі стилів друкуються при 1200 dpi й текст таблиць не видно
    writer.setResolution(96)
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Landscape,
                                     QMarginsF(10, 10, 10, 10), QPageLayout.Unit.Millimeter))
    writer.setTitle(re.search(r"<title>(.*?)</title>", html_text, re.S).group(1) if "<title>" in html_text else "")
    writer.setCreator("Dead Zone")
    doc.print_(writer)
    return pdf_path


def export_pdf_from_html(export_fn, pdf_path: Path, *args) -> Path:
    """Зібрати HTML-звіт функцією export_fn(path, *args) у тимчасовий файл і перетворити на PDF."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="deadzone_report_") as tmp:
        html_path = export_fn(Path(tmp) / "report.html", *args)
        return html_to_pdf(Path(html_path).read_text(encoding="utf-8"), pdf_path)


def export_period_csv(directory: Path, report: PeriodReport) -> List[Path]:
    """uptime_<N>d.csv: час онлайн кожного пристрою за період."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    p = directory / f"uptime_{report.days}d.csv"
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow([_("Name"), "IP", "MAC", _("Time online, h"), _("Share of the period"),
                    _("Downloaded, MB"), _("Uploaded, MB")])
        for d in report.devices:
            w.writerow([d.name, d.ip, d.mac, f"{d.online_s / 3600:.2f}", f"{d.share_pct:.1f}",
                        f"{d.rx_bytes / 1e6:.1f}" if report.has_traffic else "",
                        f"{d.tx_bytes / 1e6:.1f}" if report.has_traffic else ""])
    return [p]
