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
from pathlib import Path
from typing import Dict, Generator, Iterable, List, Optional

from netops.core.models import (
    DeviceOverride,
    Event, EventLevel, EventType,
    Link, LinkState, LinkType,
    Metric,
    Node, NodeState, NodeType,
)
from netops.core.paths import user_root

_MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")

_PROJECT_ROOT = user_root()

# Каталог даних відносно теки користувача (core/paths.py)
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
    updated_at  REAL NOT NULL,
    watched        INTEGER NOT NULL DEFAULT 0,    -- стежити за пристроєм (версія 0.7.0)
    watch_rtt_ms   REAL,                          -- власні пороги; NULL - спільні
    watch_loss_pct REAL
);

-- Уявні вузли режиму «Що, якби» (версія 0.7.0): переживають перезапуск, доки їх не приберуть кнопкою.
-- to_gateway = 1 - приєднано до шлюзу, яким би він не був (id шлюзу змінюється з адреси на MAC)
CREATE TABLE IF NOT EXISTS virtual_nodes (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    node_type    TEXT NOT NULL,
    connect_to   TEXT NOT NULL,
    to_gateway   INTEGER NOT NULL DEFAULT 0,
    capacity_bps REAL NOT NULL,
    uplink_bps   REAL NOT NULL DEFAULT 0
);

-- Інтервали «онлайн» пристроїв LAN (версія 0.4.4): один рядок на безперервний час у мережі,
-- а не на кожен скан. end_ts IS NULL - пристрій онлайн зараз.
CREATE TABLE IF NOT EXISTS presence (
    rowid    INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id  TEXT NOT NULL,
    start_ts REAL NOT NULL,
    end_ts   REAL
);

CREATE INDEX IF NOT EXISTS idx_presence_node ON presence (node_id, start_ts);
CREATE INDEX IF NOT EXISTS idx_presence_open ON presence (end_ts);

-- Трафік кожного клієнта з лічильників роутера (версія 0.4.6): байти за годину. hour - початок години (Unix)
-- rx - завантажено клієнтом, tx - вивантажено
CREATE TABLE IF NOT EXISTS client_traffic (
    mac  TEXT NOT NULL,
    hour REAL NOT NULL,
    rx   INTEGER NOT NULL DEFAULT 0,
    tx   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (mac, hour)
);
CREATE INDEX IF NOT EXISTS idx_client_traffic_hour ON client_traffic (hour);

-- Погодинні підсумки метрик для базової лінії й прогнозу (версія 0.5.0). hour - початок години (Unix)
CREATE TABLE IF NOT EXISTS metric_hourly (
    id          TEXT NOT NULL,
    hour        REAL NOT NULL,
    n           INTEGER NOT NULL,
    rtt_median  REAL,
    rtt_p95     REAL,
    loss_mean   REAL,
    bps_median  REAL,              -- більше з rx/tx кожного виміру
    bps_p95     REAL,
    bps_max     REAL,
    PRIMARY KEY (id, hour)
);

-- Трафік ПК на лімітному (мобільному) з'єднанні, байти за добу (версія 0.4.4). day - 'YYYY-MM-DD'
CREATE TABLE IF NOT EXISTS data_usage (
    day TEXT PRIMARY KEY,
    rx  INTEGER NOT NULL DEFAULT 0,
    tx  INTEGER NOT NULL DEFAULT 0
);
"""

# Версія схеми БД (PRAGMA user_version). Кожне підвищення - окрема функція _migrate_to_vN.
# v4 (0.4.4): таблиці presence і data_usage (створюються DDL, перенесення даних не потрібне)
# v5 (0.7.0): стеження за пристроєм у device_overrides, таблиця virtual_nodes
_SCHEMA_VERSION = 5

# Політика очищення: зберігаємо метрики не довше 7 діб
_METRICS_MAX_AGE_S: float = 7 * 24 * 3600
# Події зберігаємо 30 діб
_EVENTS_MAX_AGE_S:  float = 30 * 24 * 3600
# Погодинні підсумки метрик (базова лінія й прогноз) - 90 діб
_HOURLY_MAX_AGE_S:  float = 90 * 24 * 3600
# Історія доступності (presence) - 90 діб за замовчуванням (налаштування presence_retention_days)
_PRESENCE_DEFAULT_DAYS: float = 90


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
        self.close_dangling_presence()   # програма могла завершитись аварійно з відкритими інтервалами
        self.cleanup_old_data()   # політика зберігання: метрики 7 діб, події 30 діб (NF-3)

    def _migrate(self) -> None:
        """Підняти схему до _SCHEMA_VERSION. На свіжій БД кожен крок - no-op (таблиці вже порожні)."""
        assert self._conn
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 2:
            self._migrate_to_v2()
        if version < 3:
            self._migrate_to_v3()
        if version < 5:
            self._migrate_to_v5()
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

    def _migrate_to_v5(self) -> None:
        """Версія 0.7.0: стовпці стеження. Лише відсутні - на свіжій БД їх уже створив DDL."""
        assert self._conn
        have = {r["name"] for r in self._conn.execute("PRAGMA table_info(device_overrides)")}
        for name, kind in (("watched", "INTEGER NOT NULL DEFAULT 0"), ("watch_rtt_ms", "REAL"),
                           ("watch_loss_pct", "REAL")):
            if name not in have:
                self._conn.execute(f"ALTER TABLE device_overrides ADD COLUMN {name} {kind}")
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
                INSERT INTO device_overrides (mac, custom_name, custom_type, notes, trusted, updated_at,
                                              watched, watch_rtt_ms, watch_loss_pct)
                VALUES (:mac, :custom_name, :custom_type, :notes, :trusted, :updated_at,
                        :watched, :watch_rtt_ms, :watch_loss_pct)
                ON CONFLICT(mac) DO UPDATE SET
                    custom_name = excluded.custom_name,
                    custom_type = excluded.custom_type,
                    notes       = excluded.notes,
                    trusted     = excluded.trusted,
                    updated_at  = excluded.updated_at,
                    watched        = excluded.watched,
                    watch_rtt_ms   = excluded.watch_rtt_ms,
                    watch_loss_pct = excluded.watch_loss_pct
                """,
                {
                    "mac":         ov.mac,
                    "custom_name": ov.custom_name,
                    "custom_type": ov.custom_type.value if ov.custom_type else None,
                    "notes":       ov.notes,
                    "trusted":     int(ov.trusted),
                    "updated_at":  ov.updated_at,
                    "watched":        int(ov.watched),
                    "watch_rtt_ms":   ov.watch_rtt_ms,
                    "watch_loss_pct": ov.watch_loss_pct,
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
    # Уявні вузли «Що, якби» (0.7.0)
    # ------------------------------------------------------------------

    def save_virtual_node(self, record: dict) -> None:
        with self._cursor() as cur:
            cur.execute(
                "INSERT OR REPLACE INTO virtual_nodes (id, name, node_type, connect_to, to_gateway, capacity_bps, "
                "uplink_bps) VALUES (:id, :name, :node_type, :connect_to, :to_gateway, :capacity_bps, :uplink_bps)",
                record)

    def get_virtual_nodes(self) -> List[dict]:
        """Збережені уявні вузли в порядку створення (пізніший може бути приєднаний до ранішого)."""
        assert self._conn
        return [dict(r) for r in self._conn.execute("SELECT * FROM virtual_nodes ORDER BY rowid")]

    def clear_virtual_nodes(self) -> None:
        with self._cursor() as cur:
            cur.execute("DELETE FROM virtual_nodes")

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
        until_ts: Optional[float] = None,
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
            WHERE id = :id AND ts >= :since AND ts <= :until
            GROUP BY bucket
            ORDER BY bucket ASC
            """,
            {"id": obj_id, "since": since_ts, "bucket": bucket_s, "until": 9e18 if until_ts is None else until_ts},
        ).fetchall()
        return [dict(r) for r in rows]

    def metric_summary(self, obj_id: str, since_ts: float, until_ts: Optional[float] = None) -> dict:
        """Середні RTT і втрати, кількість вимірів і час першого виміру за проміжок (для звіту за період)."""
        assert self._conn
        until_ts = time.time() if until_ts is None else until_ts
        row = self._conn.execute(
            "SELECT AVG(rtt_ms) AS rtt, AVG(loss_pct) AS loss, AVG(rx_bps) AS rx, AVG(tx_bps) AS tx, "
            "COUNT(*) AS n, MIN(ts) AS first FROM metrics WHERE id = ? AND ts >= ? AND ts <= ?",
            (obj_id, since_ts, until_ts),
        ).fetchone()
        return {"rtt": row["rtt"], "loss": row["loss"], "avg_rx": row["rx"], "avg_tx": row["tx"],
                "count": row["n"], "first_ts": row["first"]}

    def has_replies(self, obj_id: str) -> bool:
        """Чи є в збережених вимірах хоч одна відповідь на ping (пристрій узагалі відповідає)."""
        assert self._conn
        return self._conn.execute("SELECT 1 FROM metrics WHERE id = ? AND rtt_ms IS NOT NULL LIMIT 1",
                                  (obj_id,)).fetchone() is not None

    # ------------------------------------------------------------------
    # Погодинні підсумки (базова лінія, 0.5.0)
    # ------------------------------------------------------------------

    def aggregate_hours(self, now: Optional[float] = None) -> int:
        """
        Згорнути кожну повну годину метрик, якої ще немає в metric_hourly. Викликається при запуску й раз
        на годину - сирі виміри старші за 7 діб видаляються, а підсумки лишаються. Повертає кількість годин.
        """
        from netops.core.baseline import quantile

        assert self._conn
        now = time.time() if now is None else now
        current_hour = int(now // 3600) * 3600
        last = {r[0]: r[1] for r in self._conn.execute("SELECT id, MAX(hour) FROM metric_hourly GROUP BY id")}
        todo = []
        for (metric_id,) in self._conn.execute("SELECT DISTINCT id FROM metrics").fetchall():
            since = last.get(metric_id, -3600.0) + 3600      # лише нові години (індекс id, ts)
            todo += [(metric_id, float(r[0])) for r in self._conn.execute(
                "SELECT DISTINCT CAST(ts / 3600 AS INTEGER) * 3600 FROM metrics WHERE id = ? AND ts >= ? "
                "AND ts < ?", (metric_id, since, current_hour))]
        for metric_id, hour in todo:
            data = self._conn.execute(
                "SELECT rtt_ms, loss_pct, rx_bps, tx_bps FROM metrics WHERE id = ? AND ts >= ? AND ts < ?",
                (metric_id, hour, hour + 3600)).fetchall()
            rtt = [r[0] for r in data if r[0] is not None]
            loss = [r[1] for r in data if r[1] is not None]
            bps = [max(r[2] or 0.0, r[3] or 0.0) for r in data if r[2] is not None or r[3] is not None]
            with self._cursor() as cur:
                cur.execute(
                    "INSERT OR REPLACE INTO metric_hourly VALUES (?,?,?,?,?,?,?,?,?)",
                    (metric_id, hour, len(data),
                     quantile(rtt, 0.5) if rtt else None, quantile(rtt, 0.95) if rtt else None,
                     sum(loss) / len(loss) if loss else None,
                     quantile(bps, 0.5) if bps else None, quantile(bps, 0.95) if bps else None,
                     max(bps) if bps else None))
        return len(todo)

    def hourly_rows(self, metric_id: str, since_ts: float, until_ts: Optional[float] = None) -> List[dict]:
        """Погодинні підсумки метрики за проміжок (hour у [since, until))."""
        assert self._conn
        until_ts = time.time() if until_ts is None else until_ts
        rows = self._conn.execute(
            "SELECT * FROM metric_hourly WHERE id = ? AND hour >= ? AND hour < ? ORDER BY hour",
            (metric_id, since_ts, until_ts)).fetchall()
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
        until_ts:  Optional[float] = None,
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
        if until_ts is not None:
            query += " AND ts <= ?"
            params.append(until_ts)
        query += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(query, params).fetchall()
        return [_row_to_event(r) for r in rows]

    def delete_events(self) -> int:
        """Видалити всі події з журналу (кнопка з підтвердженням на сторінці «Події»). Повертає кількість."""
        with self._cursor() as cur:
            cur.execute("DELETE FROM events")
            return cur.rowcount

    def count_events(self, since_ts: float, until_ts: Optional[float] = None) -> Dict[str, int]:
        """Кількість подій за рівнями за проміжок: {"INFO": n, "WARNING": n, "CRITICAL": n}."""
        assert self._conn
        until_ts = time.time() if until_ts is None else until_ts
        rows = self._conn.execute(
            "SELECT level, COUNT(*) FROM events WHERE ts >= ? AND ts <= ? GROUP BY level",
            (since_ts, until_ts)).fetchall()
        result = {level.value: 0 for level in EventLevel}
        result.update({r[0]: int(r[1]) for r in rows})
        return result

    # ------------------------------------------------------------------
    # Presence (історія доступності, версія 0.4.4)
    # ------------------------------------------------------------------

    def update_presence(self, online_ids: Iterable[str], ts: Optional[float] = None) -> None:
        """
        Стан після скану: відкрити інтервал для щойно онлайн-пристроїв, закрити - для тих, що зникли.
        Пристрій, що лишається онлайн, нового рядка не отримує.
        """
        ts = time.time() if ts is None else ts
        online = set(online_ids)
        with self._cursor() as cur:
            open_ids = {r[0] for r in cur.execute("SELECT node_id FROM presence WHERE end_ts IS NULL")}
            for node_id in open_ids - online:
                cur.execute("UPDATE presence SET end_ts = ? WHERE node_id = ? AND end_ts IS NULL", (ts, node_id))
            cur.executemany("INSERT INTO presence (node_id, start_ts, end_ts) VALUES (?, ?, NULL)",
                            [(node_id, ts) for node_id in sorted(online - open_ids)])

    def close_presence(self, ts: Optional[float] = None) -> None:
        """Закрити всі відкриті інтервали (вихід із програми, пауза моніторингу)."""
        ts = time.time() if ts is None else ts
        with self._cursor() as cur:
            cur.execute("UPDATE presence SET end_ts = MAX(start_ts, ?) WHERE end_ts IS NULL", (ts,))

    def close_dangling_presence(self) -> None:
        """
        Відкриті інтервали з попереднього запуску (аварійне завершення): кінець - останній раз,
        коли пристрій бачили (nodes.last_seen), але не раніше за початок інтервалу.
        """
        with self._cursor() as cur:
            cur.execute(
                """
                UPDATE presence SET end_ts = MAX(start_ts, COALESCE(
                    (SELECT last_seen FROM nodes WHERE nodes.id = presence.node_id), start_ts))
                WHERE end_ts IS NULL
                """
            )

    def presence_seconds(self, since_ts: float, until_ts: Optional[float] = None) -> Dict[str, float]:
        """Час онлайн кожного пристрою за проміжок (інтервали обрізаються його межами)."""
        assert self._conn
        until_ts = time.time() if until_ts is None else until_ts
        rows = self._conn.execute(
            """
            SELECT node_id,
                   SUM(MIN(COALESCE(end_ts, :until), :until) - MAX(start_ts, :since)) AS secs
            FROM presence
            WHERE start_ts < :until AND COALESCE(end_ts, :until) > :since
            GROUP BY node_id
            """,
            {"since": since_ts, "until": until_ts},
        ).fetchall()
        return {r["node_id"]: float(r["secs"] or 0.0) for r in rows}

    def presence_intervals(self, node_id: str, since_ts: float) -> List[tuple]:
        """Інтервали (start_ts, end_ts|None) одного пристрою, що перетинають проміжок від since_ts."""
        assert self._conn
        rows = self._conn.execute(
            "SELECT start_ts, end_ts FROM presence WHERE node_id = ? AND COALESCE(end_ts, 9e18) > ? "
            "ORDER BY start_ts", (node_id, since_ts),
        ).fetchall()
        return [(r["start_ts"], r["end_ts"]) for r in rows]

    def monitored_intervals(self, since_ts: float, until_ts: Optional[float] = None) -> List[tuple]:
        """
        Коли програма стежила за мережею: об'єднані інтервали всіх пристроїв (цей ПК онлайн завжди, поки
        вона працює). Поза ними невідомо, чи був пристрій у мережі, тож це не «офлайн».
        """
        assert self._conn
        until_ts = time.time() if until_ts is None else until_ts
        merged: List[list] = []
        for start, end in self._conn.execute(
                "SELECT MAX(start_ts, ?), MIN(COALESCE(end_ts, ?), ?) FROM presence "
                "WHERE start_ts < ? AND COALESCE(end_ts, ?) > ? ORDER BY start_ts",
                (since_ts, until_ts, until_ts, until_ts, until_ts, since_ts)):
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        return [tuple(m) for m in merged]

    # ------------------------------------------------------------------
    # Трафік клієнтів роутера (0.4.6)
    # ------------------------------------------------------------------

    def add_client_traffic(self, mac: str, ts: float, rx: int, tx: int) -> None:
        """Додати байти клієнта до години, в яку потрапляє ts."""
        if rx <= 0 and tx <= 0:
            return
        hour = float(int(ts // 3600) * 3600)
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO client_traffic (mac, hour, rx, tx) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(mac, hour) DO UPDATE SET rx = rx + excluded.rx, tx = tx + excluded.tx",
                (mac, hour, max(int(rx), 0), max(int(tx), 0)),
            )

    def client_traffic_totals(self, since_ts: float, until_ts: Optional[float] = None) -> Dict[str, tuple]:
        """{mac: (rx, tx)} за години, що перетинають проміжок."""
        assert self._conn
        until_ts = time.time() if until_ts is None else until_ts
        rows = self._conn.execute(
            "SELECT mac, SUM(rx), SUM(tx) FROM client_traffic WHERE hour > ? AND hour <= ? GROUP BY mac",
            (since_ts - 3600, until_ts),
        ).fetchall()
        return {r[0]: (int(r[1] or 0), int(r[2] or 0)) for r in rows}

    def client_traffic_hours(self, mac: str, since_ts: float, until_ts: Optional[float] = None) -> List[tuple]:
        """[(початок години, rx, tx)] одного пристрою за години, що перетинають проміжок."""
        assert self._conn
        until_ts = time.time() if until_ts is None else until_ts
        return [(r[0], int(r[1]), int(r[2])) for r in self._conn.execute(
            "SELECT hour, rx, tx FROM client_traffic WHERE mac = ? AND hour > ? AND hour <= ? ORDER BY hour",
            (mac, since_ts - 3600, until_ts))]

    # ------------------------------------------------------------------
    # Data usage (лімітне з'єднання)
    # ------------------------------------------------------------------

    def add_data_usage(self, day: str, rx: int, tx: int) -> None:
        """Додати байти до лічильника доби day ('YYYY-MM-DD')."""
        if rx <= 0 and tx <= 0:
            return
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO data_usage (day, rx, tx) VALUES (?, ?, ?) "
                "ON CONFLICT(day) DO UPDATE SET rx = rx + excluded.rx, tx = tx + excluded.tx",
                (day, max(int(rx), 0), max(int(tx), 0)),
            )

    def data_usage(self, first_day: str, last_day: str) -> tuple:
        """(rx, tx) байтів за дні first_day..last_day включно."""
        assert self._conn
        row = self._conn.execute(
            "SELECT COALESCE(SUM(rx), 0), COALESCE(SUM(tx), 0) FROM data_usage WHERE day BETWEEN ? AND ?",
            (first_day, last_day),
        ).fetchone()
        return int(row[0]), int(row[1])

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------

    def cleanup_old_data(self, presence_days: float = _PRESENCE_DEFAULT_DAYS) -> None:
        """
        Видалити застарілі метрики, події та закриті інтервали presence згідно з політикою зберігання.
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
            cur.execute(
                "DELETE FROM presence WHERE end_ts IS NOT NULL AND end_ts < ?",
                (now - presence_days * 24 * 3600,),
            )
            cur.execute("DELETE FROM metric_hourly WHERE hour < ?", (now - _HOURLY_MAX_AGE_S,))
            cur.execute(   # трафік клієнтів - як історія доступності
                "DELETE FROM client_traffic WHERE hour < ?",
                (now - presence_days * 24 * 3600,),
            )
            cur.execute(   # лічильник трафіку лімітного з'єднання - приблизно 13 місяців
                "DELETE FROM data_usage WHERE day < ?",
                (time.strftime("%Y-%m-%d", time.localtime(now - 400 * 24 * 3600)),),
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
        watched=bool(row["watched"]),
        watch_rtt_ms=row["watch_rtt_ms"],
        watch_loss_pct=row["watch_loss_pct"],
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
