"""
core/database.py
================
SQLite-сховище: ініціалізація схеми, CRUD, агрегація.
Схема БД визначена на тижні 1 згідно з ТЗ (NF-3).

Таблиці:
    nodes   — вузли мережі (Node)
    links   — канали між вузлами (Link)
    metrics — виміри трафіку/RTT/loss (Metric)
    events  — журнал подій та сповіщень (Event)
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import contextmanager
import sys
from pathlib import Path
from typing import Dict, Generator, List, Optional

from netops.core.models import (
    DeviceOverride,
    Event, EventLevel, EventType,
    Link, LinkState, LinkType,
    Metric,
    Node, NodeState, NodeType,
)

_MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")

if getattr(sys, "frozen", False):
    exe_dir = Path(sys.executable).parent
    # Спершу батьківська папка: exe збирається в <проєкт>\dist, а config лежить у проєкті
    if (exe_dir.parent / "config" / "settings.json").exists():
        _PROJECT_ROOT = exe_dir.parent
    elif (exe_dir / "config" / "settings.json").exists():
        _PROJECT_ROOT = exe_dir
    elif (Path.cwd() / "config" / "settings.json").exists():
        _PROJECT_ROOT = Path.cwd()
    else:
        _PROJECT_ROOT = exe_dir
else:
    _PROJECT_ROOT = Path(__file__).parent.parent.parent

# Каталог даних відносно кореня проєкту
_DEFAULT_DB_PATH = _PROJECT_ROOT / "data" / "netops.db"


# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------

_DDL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS nodes (
    id          TEXT PRIMARY KEY,
    node_type   TEXT NOT NULL DEFAULT 'unknown',
    ip          TEXT,
    mac         TEXT,
    vendor      TEXT,
    hostname    TEXT,
    state       TEXT NOT NULL DEFAULT 'unknown',
    last_seen   REAL NOT NULL,
    is_virtual  INTEGER NOT NULL DEFAULT 0,
    extra       TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS links (
    id              TEXT PRIMARY KEY,
    src_id          TEXT NOT NULL,
    dst_id          TEXT NOT NULL,
    link_type       TEXT NOT NULL DEFAULT 'unknown',
    capacity_bps    REAL,
    current_rx_bps  REAL NOT NULL DEFAULT 0,
    current_tx_bps  REAL NOT NULL DEFAULT 0,
    state           TEXT NOT NULL DEFAULT 'unknown',
    is_virtual      INTEGER NOT NULL DEFAULT 0,
    extra           TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (src_id) REFERENCES nodes(id),
    FOREIGN KEY (dst_id) REFERENCES nodes(id)
);

CREATE TABLE IF NOT EXISTS metrics (
    rowid       INTEGER PRIMARY KEY AUTOINCREMENT,
    id          TEXT NOT NULL,            -- node_id або link_id
    ts          REAL NOT NULL,
    rx_bps      REAL,
    tx_bps      REAL,
    rtt_ms      REAL,
    jitter_ms   REAL,
    loss_pct    REAL
);

CREATE INDEX IF NOT EXISTS idx_metrics_id_ts ON metrics (id, ts);

CREATE TABLE IF NOT EXISTS events (
    rowid       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    level       TEXT NOT NULL DEFAULT 'INFO',
    event_type  TEXT NOT NULL DEFAULT 'system',
    obj_id      TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_events_ts ON events (ts);

-- Налаштування користувача для пристрою LAN, окремо від даних сканера (версія 0.4.3).
CREATE TABLE IF NOT EXISTS device_overrides (
    mac         TEXT PRIMARY KEY,
    custom_name TEXT,
    custom_type TEXT,
    notes       TEXT NOT NULL DEFAULT '',
    trusted     INTEGER NOT NULL DEFAULT 0,
    updated_at  REAL NOT NULL
);
"""

# Версія схеми БД (PRAGMA user_version). Кожне підвищення - окрема функція _migrate_to_vN.
_SCHEMA_VERSION = 3

# Політика очищення: зберігаємо метрики не довше 7 діб
_METRICS_MAX_AGE_S: float = 7 * 24 * 3600
# Події зберігаємо 30 діб
_EVENTS_MAX_AGE_S:  float = 30 * 24 * 3600


class Database:
    """
    Обгортка навколо SQLite.

    Використання::

        db = Database()
        db.open()
        db.upsert_node(node)
        db.insert_metric(metric)
        db.close()

    Або як контекстний менеджер::

        with Database() as db:
            db.upsert_node(node)
    """

    def __init__(self, path: Path | str | None = None) -> None:
        # Типовий шлях береться під час виклику, а не визначення (тести підмінюють його тимчасовим)
        p = Path(path) if path is not None else _DEFAULT_DB_PATH
        if not p.is_absolute():
            p = _PROJECT_ROOT / p
        self._path = p
        self._conn: Optional[sqlite3.Connection] = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @property
    def path(self) -> Path:
        """Абсолютний шлях до файлу БД (спільний для інших модулів, напр. кешу traceroute)."""
        return self._path

    def open(self) -> None:
        """Відкрити з'єднання та ініціалізувати схему."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            self._path,
            check_same_thread=False,
            timeout=10,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_DDL)
        self._conn.commit()
        self._migrate()
        self.cleanup_old_data()   # політика зберігання: метрики 7 діб, події 30 діб (NF-3)

    def _migrate(self) -> None:
        """Підняти схему до _SCHEMA_VERSION. На свіжій БД кожен крок - no-op (таблиці вже порожні)."""
        assert self._conn
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 2:
            self._migrate_to_v2()
        if version < 3:
            self._migrate_to_v3()
        if version != _SCHEMA_VERSION:
            self._conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
            self._conn.commit()

    def _migrate_to_v2(self) -> None:
        """
        Версія 0.4.3: власна назва пристрою переїжджає з nodes.extra["custom_name"]
        у окрему таблицю device_overrides (ключ - MAC), щоб сканер її більше не перезаписував.
        """
        assert self._conn
        now = time.time()
        rows = self._conn.execute("SELECT id, mac, extra FROM nodes").fetchall()
        for row in rows:
            extra = json.loads(row["extra"] or "{}")
            if "custom_name" not in extra:
                continue
            name = extra.pop("custom_name", None)
            mac = row["mac"] or (row["id"] if _MAC_RE.match(row["id"] or "") else None)
            if name and mac:
                self._conn.execute(
                    """
                    INSERT INTO device_overrides (mac, custom_name, custom_type, notes, trusted, updated_at)
                    VALUES (?, ?, NULL, '', 0, ?)
                    ON CONFLICT(mac) DO UPDATE SET custom_name = excluded.custom_name
                    """,
                    (mac, name, now),
                )
            self._conn.execute("UPDATE nodes SET extra = ? WHERE id = ?", (json.dumps(extra), row["id"]))
        self._conn.commit()

    def _migrate_to_v3(self) -> None:
        """
        Версія 0.4.3 (виправлення): до неї вузли зберігались разом з накладеними перевизначеннями -
        custom_name/notes/trusted у nodes.extra, а власний тип - у nodes.node_type. Прибрати їх звідти
        (джерело правди - device_overrides). Назву, якої ще немає в device_overrides, перенести туди.
        Тип, що збігається з власним, скидається в 'unknown': наступний скан визначить справжній.
        """
        assert self._conn
        now = time.time()
        custom_types = {
            r["mac"]: r["custom_type"]
            for r in self._conn.execute(
                "SELECT mac, custom_type FROM device_overrides WHERE custom_type IS NOT NULL")
        }
        rows = self._conn.execute("SELECT id, mac, node_type, extra FROM nodes").fetchall()
        for row in rows:
            try:
                extra = json.loads(row["extra"] or "{}")
            except ValueError:
                extra = {}
            mac = row["mac"] or (row["id"] if _MAC_RE.match(row["id"] or "") else None)
            name = extra.pop("custom_name", None)
            had_keys = name is not None
            for key in ("notes", "trusted"):
                if key in extra:
                    extra.pop(key)
                    had_keys = True
            if name and mac:
                self._conn.execute(
                    """
                    INSERT INTO device_overrides (mac, custom_name, custom_type, notes, trusted, updated_at)
                    VALUES (?, ?, NULL, '', 0, ?)
                    ON CONFLICT(mac) DO NOTHING
                    """,
                    (mac, name, now),
                )
            node_type = row["node_type"]
            if mac and custom_types.get(mac) == node_type:
                node_type = NodeType.UNKNOWN.value
            if had_keys or node_type != row["node_type"]:
                self._conn.execute("UPDATE nodes SET node_type = ?, extra = ? WHERE id = ?",
                                   (node_type, json.dumps(extra), row["id"]))
        self._conn.commit()

    def close(self) -> None:
        """Закрити з'єднання."""
        if self._conn:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "Database":
        self.open()
        return self

    def __exit__(self, *_) -> None:
        self.close()

    @contextmanager
    def _cursor(self) -> Generator[sqlite3.Cursor, None, None]:
        assert self._conn, "Database is not open"
        cur = self._conn.cursor()
        try:
            yield cur
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        finally:
            cur.close()

    # ------------------------------------------------------------------
    # Nodes
    # ------------------------------------------------------------------

    def upsert_node(self, node: Node) -> None:
        """Зберегти або оновити вузол."""
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO nodes (id, node_type, ip, mac, vendor, hostname,
                                   state, last_seen, is_virtual, extra)
                VALUES (:id, :node_type, :ip, :mac, :vendor, :hostname,
                        :state, :last_seen, :is_virtual, :extra)
                ON CONFLICT(id) DO UPDATE SET
                    node_type  = excluded.node_type,
                    ip         = excluded.ip,
                    mac        = excluded.mac,
                    vendor     = excluded.vendor,
                    hostname   = excluded.hostname,
                    state      = excluded.state,
                    last_seen  = excluded.last_seen,
                    is_virtual = excluded.is_virtual,
                    extra      = excluded.extra
                """,
                {
                    "id":         node.id,
                    "node_type":  node.node_type.value,
                    "ip":         node.ip,
                    "mac":        node.mac,
                    "vendor":     node.vendor,
                    "hostname":   node.hostname,
                    "state":      node.state.value,
                    "last_seen":  node.last_seen,
                    "is_virtual": int(node.is_virtual),
                    "extra":      json.dumps(node.extra),
                },
            )

    def get_node(self, node_id: str) -> Optional[Node]:
        """Повернути вузол за id або None."""
        assert self._conn
        row = self._conn.execute(
            "SELECT * FROM nodes WHERE id = ?", (node_id,)
        ).fetchone()
        return _row_to_node(row) if row else None

    def get_all_nodes(self) -> List[Node]:
        """Повернути всі вузли."""
        assert self._conn
        rows = self._conn.execute("SELECT * FROM nodes").fetchall()
        return [_row_to_node(r) for r in rows]

    def delete_node(self, node_id: str) -> None:
        with self._cursor() as cur:
            cur.execute("DELETE FROM nodes WHERE id = ?", (node_id,))

    # ------------------------------------------------------------------
    # Device overrides (власні назва/тип/нотатки/довіра, версія 0.4.3)
    # ------------------------------------------------------------------

    def upsert_device_override(self, ov: DeviceOverride) -> None:
        """Зберегти або оновити перевизначення пристрою за MAC."""
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO device_overrides (mac, custom_name, custom_type, notes, trusted, updated_at)
                VALUES (:mac, :custom_name, :custom_type, :notes, :trusted, :updated_at)
                ON CONFLICT(mac) DO UPDATE SET
                    custom_name = excluded.custom_name,
                    custom_type = excluded.custom_type,
                    notes       = excluded.notes,
                    trusted     = excluded.trusted,
                    updated_at  = excluded.updated_at
                """,
                {
                    "mac":         ov.mac,
                    "custom_name": ov.custom_name,
                    "custom_type": ov.custom_type.value if ov.custom_type else None,
                    "notes":       ov.notes,
                    "trusted":     int(ov.trusted),
                    "updated_at":  ov.updated_at,
                },
            )

    def get_device_override(self, mac: str) -> Optional[DeviceOverride]:
        """Повернути перевизначення за MAC або None."""
        assert self._conn
        row = self._conn.execute("SELECT * FROM device_overrides WHERE mac = ?", (mac,)).fetchone()
        return _row_to_override(row) if row else None

    def get_all_device_overrides(self) -> Dict[str, DeviceOverride]:
        """Повернути всі перевизначення як {mac: DeviceOverride}."""
        assert self._conn
        rows = self._conn.execute("SELECT * FROM device_overrides").fetchall()
        return {r["mac"]: _row_to_override(r) for r in rows}

    def delete_device_override(self, mac: str) -> None:
        with self._cursor() as cur:
            cur.execute("DELETE FROM device_overrides WHERE mac = ?", (mac,))

    # ------------------------------------------------------------------
    # Links
    # ------------------------------------------------------------------

    def upsert_link(self, link: Link) -> None:
        """Зберегти або оновити канал."""
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO links (id, src_id, dst_id, link_type, capacity_bps,
                                   current_rx_bps, current_tx_bps, state,
                                   is_virtual, extra)
                VALUES (:id, :src_id, :dst_id, :link_type, :capacity_bps,
                        :current_rx_bps, :current_tx_bps, :state,
                        :is_virtual, :extra)
                ON CONFLICT(id) DO UPDATE SET
                    src_id         = excluded.src_id,
                    dst_id         = excluded.dst_id,
                    link_type      = excluded.link_type,
                    capacity_bps   = excluded.capacity_bps,
                    current_rx_bps = excluded.current_rx_bps,
                    current_tx_bps = excluded.current_tx_bps,
                    state          = excluded.state,
                    is_virtual     = excluded.is_virtual,
                    extra          = excluded.extra
                """,
                {
                    "id":              link.id,
                    "src_id":          link.src_id,
                    "dst_id":          link.dst_id,
                    "link_type":       link.link_type.value,
                    "capacity_bps":    link.capacity_bps,
                    "current_rx_bps":  link.current_rx_bps,
                    "current_tx_bps":  link.current_tx_bps,
                    "state":           link.state.value,
                    "is_virtual":      int(link.is_virtual),
                    "extra":           json.dumps(link.extra),
                },
            )

    def get_all_links(self) -> List[Link]:
        """Повернути всі канали."""
        assert self._conn
        rows = self._conn.execute("SELECT * FROM links").fetchall()
        return [_row_to_link(r) for r in rows]


    # ------------------------------------------------------------------
    # Metrics
    # ------------------------------------------------------------------

    def insert_metric(self, metric: Metric) -> None:
        """Записати метрику."""
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO metrics (id, ts, rx_bps, tx_bps, rtt_ms,
                                     jitter_ms, loss_pct)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    metric.id, metric.ts,
                    metric.rx_bps, metric.tx_bps,
                    metric.rtt_ms, metric.jitter_ms,
                    metric.loss_pct,
                ),
            )

    def get_metrics(
        self,
        obj_id:    str,
        since_ts:  float,
        until_ts:  Optional[float] = None,
    ) -> List[Metric]:
        """Повернути метрики для об'єкта за часовий проміжок."""
        assert self._conn
        until_ts = until_ts or time.time()
        rows = self._conn.execute(
            """
            SELECT * FROM metrics
            WHERE id = ? AND ts >= ? AND ts <= ?
            ORDER BY ts ASC
            """,
            (obj_id, since_ts, until_ts),
        ).fetchall()
        return [_row_to_metric(r) for r in rows]

    def get_aggregated_metrics(
        self,
        obj_id: str,
        since_ts: float,
        bucket_s: float = 60.0,
    ) -> List[dict]:
        """
        Агреговані метрики за bucket_s-секундними інтервалами.
        Повертає список dict з avg/max значеннями.
        """
        assert self._conn
        rows = self._conn.execute(
            """
            SELECT
                CAST(ts / :bucket AS INTEGER) * :bucket AS bucket,
                AVG(rx_bps)   AS avg_rx,
                AVG(tx_bps)   AS avg_tx,
                MAX(rx_bps)   AS max_rx,
                MAX(tx_bps)   AS max_tx,
                AVG(rtt_ms)   AS avg_rtt,
                MAX(rtt_ms)   AS max_rtt,
                AVG(loss_pct) AS avg_loss
            FROM metrics
            WHERE id = :id AND ts >= :since
            GROUP BY bucket
            ORDER BY bucket ASC
            """,
            {"id": obj_id, "since": since_ts, "bucket": bucket_s},
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def insert_event(self, event: Event) -> None:
        """Записати подію."""
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO events (ts, level, event_type, obj_id, description)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    event.ts,
                    event.level.value,
                    event.event_type.value,
                    event.obj_id,
                    event.description,
                ),
            )

    def get_events(
        self,
        since_ts:  float,
        level:     Optional[EventLevel] = None,
        obj_id:    Optional[str] = None,
        limit:     int = 500,
    ) -> List[Event]:
        """Повернути події з фільтрацією."""
        assert self._conn
        query = "SELECT * FROM events WHERE ts >= ?"
        params: list = [since_ts]
        if level:
            query += " AND level = ?"
            params.append(level.value)
        if obj_id:
            query += " AND obj_id = ?"
            params.append(obj_id)
        query += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(query, params).fetchall()
        return [_row_to_event(r) for r in rows]

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------

    def cleanup_old_data(self) -> None:
        """
        Видалити застарілі метрики та події згідно з політикою зберігання.
        Рекомендується викликати раз на добу.
        """
        now = time.time()
        with self._cursor() as cur:
            cur.execute(
                "DELETE FROM metrics WHERE ts < ?",
                (now - _METRICS_MAX_AGE_S,),
            )
            cur.execute(
                "DELETE FROM events WHERE ts < ?",
                (now - _EVENTS_MAX_AGE_S,),
            )


# ---------------------------------------------------------------------------
# Mappers (row → dataclass)
# ---------------------------------------------------------------------------

def _row_to_node(row: sqlite3.Row) -> Node:
    return Node(
        id=row["id"],
        node_type=NodeType(row["node_type"]),
        ip=row["ip"],
        mac=row["mac"],
        vendor=row["vendor"],
        hostname=row["hostname"],
        state=NodeState(row["state"]),
        last_seen=row["last_seen"],
        is_virtual=bool(row["is_virtual"]),
        extra=json.loads(row["extra"] or "{}"),
    )


def _row_to_override(row: sqlite3.Row) -> DeviceOverride:
    return DeviceOverride(
        mac=row["mac"],
        custom_name=row["custom_name"],
        custom_type=NodeType(row["custom_type"]) if row["custom_type"] else None,
        notes=row["notes"] or "",
        trusted=bool(row["trusted"]),
        updated_at=row["updated_at"],
    )


def _row_to_link(row: sqlite3.Row) -> Link:
    return Link(
        id=row["id"],
        src_id=row["src_id"],
        dst_id=row["dst_id"],
        link_type=LinkType(row["link_type"]),
        capacity_bps=row["capacity_bps"],
        current_rx_bps=row["current_rx_bps"] or 0.0,
        current_tx_bps=row["current_tx_bps"] or 0.0,
        state=LinkState(row["state"]),
        is_virtual=bool(row["is_virtual"]),
        extra=json.loads(row["extra"] or "{}"),
    )


def _row_to_metric(row: sqlite3.Row) -> Metric:
    return Metric(
        id=row["id"],
        ts=row["ts"],
        rx_bps=row["rx_bps"],
        tx_bps=row["tx_bps"],
        rtt_ms=row["rtt_ms"],
        jitter_ms=row["jitter_ms"],
        loss_pct=row["loss_pct"],
    )


def _row_to_event(row: sqlite3.Row) -> Event:
    return Event(
        ts=row["ts"],
        level=EventLevel(row["level"]),
        event_type=EventType(row["event_type"]),
        obj_id=row["obj_id"],
        description=row["description"],
    )
