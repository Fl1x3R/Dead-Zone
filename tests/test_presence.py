"""Історія доступності: інтервали замість кожного скану, підрахунок часу онлайн, очищення, аварійне завершення."""
import time

import pytest

from netops.core.database import Database, _SCHEMA_VERSION
from netops.core.models import Node, NodeState, NodeType

A, B = "AA:00:00:00:00:01", "AA:00:00:00:00:02"


@pytest.fixture
def db(tmp_path):
    with Database(tmp_path / "presence.db") as database:
        yield database


def _rows(db):
    return db._conn.execute("SELECT node_id, start_ts, end_ts FROM presence ORDER BY rowid").fetchall()


def test_interval_per_continuous_stay_not_per_scan(db):
    db.update_presence({A, B}, ts=100)
    db.update_presence({A, B}, ts=160)      # обидва далі онлайн - нових рядків немає
    db.update_presence({A}, ts=220)         # B зник
    db.update_presence({A, B}, ts=280)      # B повернувся - новий інтервал
    rows = [tuple(r) for r in _rows(db)]
    assert rows == [(A, 100, None), (B, 100, 220), (B, 280, None)]


def test_presence_seconds_clips_to_period(db):
    db.update_presence({A}, ts=100)
    db.update_presence(set(), ts=400)       # A онлайн 100..400
    db.update_presence({A}, ts=1000)        # і з 1000 досі
    assert db.presence_seconds(0, 2000) == {A: 300 + 1000}
    assert db.presence_seconds(200, 1100) == {A: 200 + 100}
    assert db.presence_seconds(500, 900) == {}


def test_close_presence_on_exit(db):
    db.update_presence({A}, ts=100)
    db.close_presence(ts=150)
    assert tuple(_rows(db)[0]) == (A, 100, 150)


def test_dangling_interval_closed_at_last_seen_on_reopen(tmp_path):
    path = tmp_path / "crash.db"
    t0 = time.time() - 3600   # недавно, щоб інтервал не прибрало очищення за давністю
    with Database(path) as db:
        db.upsert_node(Node(id=A, node_type=NodeType.PHONE, mac=A, state=NodeState.ONLINE, last_seen=t0 + 400))
        db.update_presence({A}, ts=t0)
        # аварійне завершення: close_presence не викликано
    with Database(path) as db:
        assert tuple(_rows(db)[0]) == (A, t0, t0 + 400)


def test_old_closed_intervals_removed_by_retention(db):
    now = time.time()
    db.update_presence({A}, ts=now - 100 * 86400)
    db.update_presence(set(), ts=now - 95 * 86400)
    db.update_presence({B}, ts=now - 10)
    db.cleanup_old_data(presence_days=90)
    assert [r["node_id"] for r in _rows(db)] == [B]


def test_schema_version_is_current(db):
    assert db._conn.execute("PRAGMA user_version").fetchone()[0] == _SCHEMA_VERSION == 4
