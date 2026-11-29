"""Міграція БД на версію 0.4.3: custom_name з nodes.extra переїжджає в device_overrides."""
import json
import sqlite3
import time

from netops.core.database import Database, _SCHEMA_VERSION
from netops.core.models import DeviceOverride, NodeType

MAC = "AA:BB:CC:DD:EE:01"


def _make_old_db(path) -> None:
    """Створити БД у форматі «до 0.4.3»: лише базові таблиці, user_version=0, custom_name в extra."""
    con = sqlite3.connect(path)
    con.execute("""
        CREATE TABLE nodes (
            id TEXT PRIMARY KEY, node_type TEXT NOT NULL DEFAULT 'unknown', ip TEXT, mac TEXT,
            vendor TEXT, hostname TEXT, state TEXT NOT NULL DEFAULT 'unknown', last_seen REAL NOT NULL,
            is_virtual INTEGER NOT NULL DEFAULT 0, extra TEXT NOT NULL DEFAULT '{}'
        )
    """)
    con.execute(
        "INSERT INTO nodes (id, node_type, ip, mac, vendor, hostname, last_seen, extra) VALUES (?,?,?,?,?,?,?,?)",
        (MAC, "phone", "192.168.0.5", MAC, "Apple", "iphone", time.time(),
         json.dumps({"model": "iPhone14,5", "custom_name": "Мамин телефон"})),
    )
    con.commit()
    con.close()


def test_old_database_migrates_custom_name_into_overrides(tmp_path):
    path = tmp_path / "old.db"
    _make_old_db(path)

    with Database(path) as db:
        node = db.get_node(MAC)
        assert "custom_name" not in node.extra and node.extra.get("model") == "iPhone14,5"   # інші дані збережено

        ov = db.get_device_override(MAC)
        assert ov is not None and ov.custom_name == "Мамин телефон"
        assert ov.custom_type is None and ov.trusted is False

        version = db._conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == _SCHEMA_VERSION


def test_migration_runs_once_and_is_idempotent_on_reopen(tmp_path):
    path = tmp_path / "old.db"
    _make_old_db(path)
    with Database(path):
        pass
    # Повторне відкриття: user_version вже піднято, друга міграція не повинна нічого зламати чи дублювати
    with Database(path) as db:
        assert db.get_device_override(MAC).custom_name == "Мамин телефон"


def test_v2_database_strips_overrides_written_into_nodes(tmp_path):
    """Схема v2 (0.4.3 до виправлення) записувала перевизначення назад у nodes - v3 їх прибирає."""
    path = tmp_path / "v2.db"
    with Database(path) as db:
        db.upsert_device_override(DeviceOverride(mac=MAC, custom_name="Планшет", custom_type=NodeType.TV,
                                                 notes="вітальня", trusted=True))
        db._conn.execute(
            "INSERT INTO nodes (id, node_type, ip, mac, vendor, hostname, last_seen, extra) VALUES (?,?,?,?,?,?,?,?)",
            (MAC, "tv", "192.168.0.5", MAC, "Apple", "ipad", time.time(),
             json.dumps({"model": "iPad13,1", "custom_name": "Планшет", "notes": "вітальня", "trusted": True})),
        )
        db._conn.execute("PRAGMA user_version = 2")
        db._conn.commit()

    with Database(path) as db:
        node = db.get_node(MAC)
        assert node.extra == {"model": "iPad13,1"}
        assert node.node_type == NodeType.UNKNOWN        # власний тип більше не дублюється в nodes
        ov = db.get_device_override(MAC)
        assert (ov.custom_name, ov.custom_type, ov.trusted) == ("Планшет", NodeType.TV, True)


def test_fresh_database_has_overrides_table_and_current_version(tmp_path):
    with Database(tmp_path / "fresh.db") as db:
        assert db.get_all_device_overrides() == {}
        assert db._conn.execute("PRAGMA user_version").fetchone()[0] == _SCHEMA_VERSION


def test_device_override_roundtrip_and_delete(tmp_path):
    with Database(tmp_path / "ov.db") as db:
        ov = DeviceOverride(mac=MAC, custom_name="Планшет", custom_type=NodeType.TV, notes="вітальня", trusted=True)
        db.upsert_device_override(ov)
        back = db.get_device_override(MAC)
        assert (back.custom_name, back.custom_type, back.notes, back.trusted) == ("Планшет", NodeType.TV, "вітальня", True)
        assert db.get_all_device_overrides() == {MAC: back}

        db.delete_device_override(MAC)
        assert db.get_device_override(MAC) is None
