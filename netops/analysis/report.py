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
from pathlib import Path
from typing import List

from netops.analysis.graph import NetworkGraph
from netops.core.database import Database
from netops.core.labels import (
    event_type_label, level_label, link_state_label, link_type_label, node_name_label,
    node_state_label, node_type_label, vendor_label,
)
from netops.core.messages import render_msg
from netops.core.models import NodeState
from netops.i18n import _, current_language, pgettext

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
            w.writerow([n.id, node_type_label(n.node_type), n.ip or "", n.mac or "", vendor_label(n.vendor),
                        node_name_label(n.known_name()), _model(n), node_state_label(n.state), _ts(n.last_seen)])
    written.append(p)

    p = directory / "links.csv"
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(_columns("id", "from", "to", "type", "capacity", "rx", "tx", "util_pct", "state"))
        for lk in graph.get_all_links():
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
    nodes = graph.get_all_nodes()
    links = graph.get_all_links()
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
<html lang="{e(current_language())}"><head><meta charset="utf-8"><title>{e(title)}</title>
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
