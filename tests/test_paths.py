"""Тека даних: %APPDATA% для зібраної програми, портативний режим, копіювання даних старих версій."""
import json
import sqlite3
import sys
from contextlib import closing

import pytest

from netops.core import autostart, paths


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    """Зібрана програма у <tmp>/apps/Dead Zone з порожніми %APPDATA% і %LOCALAPPDATA%."""
    exe_dir = tmp_path / "apps" / "Dead Zone"
    cwd = tmp_path / "cwd"
    exe_dir.mkdir(parents=True)
    cwd.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "Dead Zone.exe"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.chdir(cwd)
    paths.user_root.cache_clear()
    yield exe_dir
    paths.user_root.cache_clear()


def _old_data(root, **settings):
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "data").mkdir(exist_ok=True)
    stored = {"setup_completed": True, "db_path": "data/netops.db", **settings}
    (root / "config" / "settings.json").write_text(json.dumps(stored), encoding="utf-8")
    (root / "data" / "layouts.json").write_text('{"a": {}}', encoding="utf-8")
    with closing(sqlite3.connect(root / "data" / "netops.db")) as db:
        db.execute("CREATE TABLE t (x)")
        db.execute("INSERT INTO t VALUES (7)")
        db.commit()


def _rows(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT x FROM t").fetchall()


def test_source_run_keeps_project_folder():
    paths.user_root.cache_clear()
    assert (paths.user_root() / "netops" / "core" / "paths.py").is_file()
    assert paths.is_portable() is False


def test_fresh_install_uses_appdata(frozen, tmp_path):
    assert paths.user_root() == tmp_path / "Roaming" / "DeadZone"
    assert paths.cache_dir() == tmp_path / "Local" / "DeadZone" / "cache"
    assert not any(frozen.iterdir())            # у теку програми нічого не пишеться


@pytest.mark.parametrize("place", ["exe", "parent", "project"])
def test_old_data_is_copied_and_original_kept(frozen, place):
    old = {"exe": frozen, "parent": frozen.parent, "project": frozen.parent.parent}[place]
    _old_data(old, language="de")
    before = {p: p.read_bytes() for p in old.rglob("*") if p.is_file()}

    new = paths.user_root()

    assert new != old
    assert json.loads((new / "config" / "settings.json").read_text(encoding="utf-8"))["language"] == "de"
    assert (new / "data" / "layouts.json").read_text(encoding="utf-8") == '{"a": {}}'
    assert _rows(new / "data" / "netops.db") == [(7,)]
    assert {p: p.read_bytes() for p in before} == before
    assert not list(new.rglob("*.part*"))


def test_unmerged_wal_is_not_lost(frozen):
    """Стара програма ще відкрита: останні записи лежать лише в журналі -wal."""
    old = frozen.parent
    _old_data(old)
    with closing(sqlite3.connect(old / "data" / "netops.db")) as live:
        live.execute("PRAGMA journal_mode = WAL")
        live.execute("PRAGMA wal_autocheckpoint = 0")
        live.execute("INSERT INTO t VALUES (8)")
        live.commit()
        assert _rows(paths.user_root() / "data" / "netops.db") == [(7,), (8,)]


def test_old_place_is_found_from_autostart(frozen, tmp_path):
    old = tmp_path / "elsewhere"
    _old_data(old)
    autostart._registry.set(autostart.VALUE_NAME, f'"{old / "dist" / "Dead Zone.exe"}" --minimized')
    assert _rows(paths.user_root() / "data" / "netops.db") == [(7,)]
    assert autostart.is_enabled()               # тепер з Windows запускається нова програма, а не стара


def test_autostart_is_not_enabled_without_consent(frozen):
    _old_data(frozen.parent)
    paths.user_root()
    assert autostart._registry.get(autostart.VALUE_NAME) is None


def test_existing_new_data_is_never_overwritten(frozen, tmp_path):
    new = tmp_path / "Roaming" / "DeadZone"
    _old_data(new, language="pl")
    _old_data(frozen.parent, language="de")
    assert paths.user_root() == new
    assert json.loads((new / "config" / "settings.json").read_text(encoding="utf-8"))["language"] == "pl"


def test_foreign_settings_json_is_ignored(frozen, tmp_path):
    (frozen.parent / "config").mkdir()
    (frozen.parent / "config" / "settings.json").write_text('{"theme": "x"}', encoding="utf-8")
    new = paths.user_root()
    assert new == tmp_path / "Roaming" / "DeadZone"
    assert not new.exists()


def test_failed_copy_keeps_using_old_data_and_retries(frozen, tmp_path, monkeypatch):
    old = frozen.parent
    _old_data(old)
    new = tmp_path / "Roaming" / "DeadZone"

    def fail(src, dst):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(paths, "_copy_database", fail)
        assert paths.user_root() == old
        assert not (new / "config" / "settings.json").exists()

    paths.user_root.cache_clear()               # наступний запуск
    assert paths.user_root() == new
    assert _rows(new / "data" / "netops.db") == [(7,)]


def test_absolute_db_path_stays_where_it_is(frozen, tmp_path):
    db = tmp_path / "my.db"
    _old_data(frozen.parent, db_path=str(db))
    assert not (paths.user_root() / "data" / "netops.db").exists()


def test_portable_marker_keeps_everything_beside_exe(frozen, tmp_path):
    (frozen / paths.PORTABLE_MARKER).touch()
    _old_data(frozen.parent)
    assert paths.user_root() == frozen
    assert paths.cache_dir() == frozen / "cache"
    assert not (tmp_path / "Roaming").exists() and not (tmp_path / "Local").exists()


def test_old_oui_cache_is_reused(frozen, tmp_path):
    old = tmp_path / "Roaming" / "NetOpsDashboard" / "oui.csv"
    old.parent.mkdir(parents=True)
    old.write_text("csv", encoding="utf-8")
    assert paths.oui_path().read_text(encoding="utf-8") == "csv"
    assert old.exists()
