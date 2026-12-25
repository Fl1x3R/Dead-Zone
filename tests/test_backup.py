"""Резервна копія (0.7.0): вміст без секретів, відновлення у два кроки, відмова від чужих і пошкоджених файлів."""
import json
import os
import shutil
import sqlite3
import sys
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from netops.core import backup
from netops.core.backup import BackupError, apply_pending, create_backup, pending_dir, read_manifest, stage_restore
from netops.core.database import _SCHEMA_VERSION, Database
from netops.core.models import DeviceOverride, Node, NodeType

MAC = "AA:00:00:00:00:01"


class Install:
    """Тека користувача: config/settings.json, data/netops.db, data/layouts.json."""

    def __init__(self, root: Path, name: str, settings: dict, layouts: bool = True) -> None:
        self.root = root
        self.settings_file = root / "config" / "settings.json"
        self.db = root / settings.get("db_path", "data/netops.db")
        self.layouts = root / "data" / "layouts.json"
        self.settings_file.parent.mkdir(parents=True)
        self.layouts.parent.mkdir(parents=True)
        self.settings_file.write_text(json.dumps(settings), encoding="utf-8")
        if layouts:
            self.layouts.write_text(json.dumps({"home": name}), encoding="utf-8")
        with Database(self.db) as db:
            db.upsert_node(Node(id=MAC, mac=MAC, node_type=NodeType.PC, hostname=name))
            db.upsert_device_override(DeviceOverride(mac=MAC, custom_name=name, watched=True))

    def settings(self) -> dict:
        return json.loads(self.settings_file.read_text(encoding="utf-8"))

    def device_name(self) -> str:
        return _device_name(self.db)

    def state(self) -> tuple:
        return (self.settings(), self.device_name(),
                self.layouts.read_text(encoding="utf-8") if self.layouts.exists() else None)

    def backup(self, target: Path) -> Path:
        create_backup(target, self.db, self.settings(), self.layouts, "0.7.0")
        return target

    def apply(self):
        return apply_pending(self.root, self.settings_file)


def _device_name(path: Path) -> str:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT custom_name FROM device_overrides").fetchone()[0]


@pytest.fixture
def old_pc(tmp_path):
    return Install(tmp_path / "old_pc", "старий", {"language": "de", "warn_pct": 55.0})


@pytest.fixture
def new_pc(tmp_path):
    return Install(tmp_path / "new_pc", "новий", {"language": "uk", "theme": "light"})


@pytest.fixture
def archive(old_pc, tmp_path):
    return old_pc.backup(tmp_path / "copy.dzbackup")


def _repack(source: Path, target: Path, drop=(), **members) -> Path:
    """Копія архіву зі зміненими членами (ключ - ім'я без розширення)."""
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in src.namelist():
            stem = name.split(".")[0]
            if name not in drop:
                dst.writestr(name, members.get(stem, src.read(name)))
    return target


def _break_compressed_data(path: Path, member: str) -> None:
    """Зіпсувати стиснені дані члена архіву (недопустимий тип блоку deflate); зміст архіву цілий."""
    with zipfile.ZipFile(path) as z:
        offset = z.getinfo(member).header_offset
    data = bytearray(path.read_bytes())
    name_len, extra_len = int.from_bytes(data[offset + 26:offset + 28], "little"), \
        int.from_bytes(data[offset + 28:offset + 30], "little")
    data[offset + 30 + name_len + extra_len] = 0x07
    path.write_bytes(bytes(data))


def _assert_rejected(source: Path, install: Install, message: str = backup._NOT_BACKUP) -> None:
    before = install.state()
    with pytest.raises(BackupError) as error:
        stage_restore(source, install.root)
    assert str(error.value) == message
    assert not pending_dir(install.root).exists()
    assert not (install.root / "data" / "restore_unpack").exists()
    assert install.apply() is None and install.state() == before


# --- створення ------------------------------------------------------------------------------------------------
def test_archive_has_no_secrets_and_no_local_paths(old_pc, tmp_path):
    secrets = {"router_password": "S3CRET-1", "router_username": "S3CRET-2", "snmp_community": "S3CRET-3",
               "telegram_token": "S3CRET-4", "Client_Secret": "S3CRET-5",
               "db_path": "D:/S3CRET-6/netops.db", "iperf3_path": "C:/S3CRET-7/iperf3.exe"}
    target = tmp_path / "copy.dzbackup"
    create_backup(target, old_pc.db, {**old_pc.settings(), **secrets}, old_pc.layouts, "0.7.0")
    with zipfile.ZipFile(target) as z:
        assert set(z.namelist()) == {"manifest.json", "netops.db", "settings.json", "layouts.json"}
        assert json.loads(z.read("settings.json")) == {"language": "de", "warn_pct": 55.0}
        assert all(b"S3CRET" not in z.read(name) for name in z.namelist())


def test_manifest_and_backup_without_layouts(old_pc, tmp_path):
    old_pc.layouts.unlink()
    target = old_pc.backup(tmp_path / "copy.dzbackup")
    manifest = read_manifest(target)
    assert manifest["version"] == "0.7.0" and manifest["created"] > 0
    with zipfile.ZipFile(target) as z:
        assert "layouts.json" not in z.namelist()


def test_backup_while_database_is_open_includes_fresh_rows(old_pc, tmp_path):
    with Database(old_pc.db) as db:
        db.upsert_device_override(DeviceOverride(mac=MAC, custom_name="щойно"))      # ще у файлі -wal
        target = old_pc.backup(tmp_path / "copy.dzbackup")
    with zipfile.ZipFile(target) as z:
        z.extract("netops.db", tmp_path / "out")
    assert _device_name(tmp_path / "out" / "netops.db") == "щойно"


def test_failed_backup_keeps_previous_file(old_pc, archive, monkeypatch):
    before = archive.read_bytes()

    def no_space(*_args):
        raise OSError("немає місця")

    monkeypatch.setattr(backup, "_copy_database", no_space)
    with pytest.raises(BackupError):
        old_pc.backup(archive)
    assert archive.read_bytes() == before
    assert not archive.with_name(archive.name + ".part").exists()


def test_backup_to_missing_folder_is_reported(old_pc, tmp_path):
    with pytest.raises(BackupError):
        old_pc.backup(tmp_path / "немає" / "copy.dzbackup")


# --- відновлення ----------------------------------------------------------------------------------------------
def test_round_trip(new_pc, archive):
    before = new_pc.state()
    stage_restore(archive, new_pc.root)
    assert new_pc.state() == before                          # до перезапуску нічого не змінилось
    assert new_pc.apply() is True
    assert new_pc.settings() == {"language": "de", "warn_pct": 55.0}
    assert json.loads(new_pc.layouts.read_text(encoding="utf-8")) == {"home": "старий"}
    with Database(new_pc.db) as db:
        assert db.get_node(MAC).hostname == "старий"
        assert db.get_device_override(MAC).watched is True
    assert not pending_dir(new_pc.root).exists() and new_pc.apply() is None


def test_replaced_files_are_kept(new_pc, archive):
    settings, _name, layouts = new_pc.state()
    stage_restore(archive, new_pc.root)
    assert new_pc.apply() is True
    [kept] = (new_pc.root / "data" / "before_restore").iterdir()
    assert _device_name(kept / "netops.db") == "новий"
    assert json.loads((kept / "settings.json").read_text(encoding="utf-8")) == settings
    assert (kept / "layouts.json").read_text(encoding="utf-8") == layouts


def test_stale_wal_is_not_applied_to_restored_database(new_pc, archive):
    wal = new_pc.db.with_name("netops.db-wal")
    wal.write_bytes(b"stale")
    stage_restore(archive, new_pc.root)
    assert new_pc.apply() is True
    assert not wal.exists() and new_pc.device_name() == "старий"
    [kept] = (new_pc.root / "data" / "before_restore").iterdir()
    assert (kept / "netops.db-wal").read_bytes() == b"stale"


def test_restore_into_empty_folder(tmp_path, archive):
    root = tmp_path / "fresh"
    stage_restore(archive, root)
    assert apply_pending(root, root / "config" / "settings.json") is True
    assert _device_name(root / "data" / "netops.db") == "старий"
    assert json.loads((root / "config" / "settings.json").read_text(encoding="utf-8"))["language"] == "de"


def test_nothing_pending_returns_none(new_pc):
    before = new_pc.state()
    assert new_pc.apply() is None
    pending_dir(new_pc.root).mkdir()                         # неповна тека - теж нічого
    assert new_pc.apply() is None and new_pc.state() == before


def test_second_stage_replaces_first(new_pc, archive, tmp_path):
    stage_restore(archive, new_pc.root)
    other = Install(tmp_path / "third", "третій", {"language": "pl"}, layouts=False)
    stage_restore(other.backup(tmp_path / "third.dzbackup"), new_pc.root)
    assert not (pending_dir(new_pc.root) / "layouts.json").exists()
    assert new_pc.apply() is True
    assert new_pc.device_name() == "третій" and new_pc.settings()["language"] == "pl"


def test_local_paths_stay_from_current_settings(tmp_path, archive):
    pc = Install(tmp_path / "pc", "новий", {"db_path": "data/my.db", "iperf3_path": "C:/tools/iperf3.exe"})
    foreign = _repack(archive, tmp_path / "foreign.dzbackup",
                      settings=json.dumps({"language": "fr", "db_path": "x.db", "iperf3_path": "C:/evil.exe"}))
    stage_restore(foreign, pc.root)
    assert pc.apply() is True
    assert pc.settings() == {"language": "fr", "db_path": "data/my.db", "iperf3_path": "C:/tools/iperf3.exe"}
    assert pc.device_name() == "старий" and not (pc.root / "data" / "netops.db").exists()


def test_local_paths_and_secrets_from_foreign_archive_are_ignored(new_pc, archive, tmp_path):
    foreign = _repack(archive, tmp_path / "foreign.dzbackup", settings=json.dumps(
        {"language": "fr", "db_path": "x.db", "iperf3_path": "C:/evil.exe", "router_password": "p"}))
    stage_restore(foreign, new_pc.root)
    assert new_pc.apply() is True
    assert new_pc.settings() == {"language": "fr"}


def test_settings_with_wrong_types_and_unknown_keys_are_ignored(new_pc, archive, tmp_path):
    foreign = _repack(archive, tmp_path / "foreign.dzbackup", settings=json.dumps({
        "language": 5, "warn_pct": "багато", "crit_pct": True, "close_to_tray": 1, "notifications": [],
        "theme": None, "невідомий": 1, "dashboard_sizes": 7,
        "debounce_n": 4, "interval_ping_s": 2, "dns_check_enabled": False, "dashboard_order": ["a"]}))
    stage_restore(foreign, new_pc.root)
    assert new_pc.apply() is True
    assert new_pc.settings() == {
        "debounce_n": 4, "interval_ping_s": 2, "dns_check_enabled": False, "dashboard_order": ["a"]}


# --- відмова від файлу ------------------------------------------------------------------------------------------
def test_not_a_zip_is_rejected(new_pc, tmp_path):
    source = tmp_path / "text.dzbackup"
    source.write_text("не архів", encoding="utf-8")
    _assert_rejected(source, new_pc)
    _assert_rejected(tmp_path / "немає.dzbackup", new_pc)


@pytest.mark.parametrize("member", ["manifest.json", "netops.db", "settings.json"])
def test_missing_member_is_rejected(new_pc, archive, tmp_path, member):
    _assert_rejected(_repack(archive, tmp_path / "part.dzbackup", drop=(member,)), new_pc)


@pytest.mark.parametrize("members", [
    {"manifest": "{"}, {"manifest": "[]"}, {"manifest": json.dumps({"app": "Інша", "format": 1})},
    {"settings": "{"}, {"settings": "[]"}, {"layouts": "[]"}, {"layouts": b"\xff\xfe"},
])
def test_damaged_json_is_rejected(new_pc, archive, tmp_path, members):
    _assert_rejected(_repack(archive, tmp_path / "bad.dzbackup", **members), new_pc)


def test_truncated_archive_is_rejected(new_pc, archive):
    archive.write_bytes(archive.read_bytes()[:-200])
    _assert_rejected(archive, new_pc)


@pytest.mark.parametrize("member", ["manifest.json", "netops.db", "settings.json"])
def test_damaged_compressed_data_is_rejected(new_pc, archive, member):
    _break_compressed_data(archive, member)
    _assert_rejected(archive, new_pc)


def test_corrupt_database_is_rejected(new_pc, archive, tmp_path):
    _assert_rejected(_repack(archive, tmp_path / "1.dzbackup", netops=b"not a database" * 500), new_pc)
    with zipfile.ZipFile(archive) as z:
        data = z.read("netops.db")
    damaged = data[:4096] + b"\xaa" * (len(data) - 4096)     # заголовок і схема цілі, таблиці - ні
    _assert_rejected(_repack(archive, tmp_path / "2.dzbackup", netops=damaged), new_pc)


def test_foreign_database_is_rejected(new_pc, archive, tmp_path):
    path = tmp_path / "foreign.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE notes (id INTEGER)")
        conn.commit()
    _assert_rejected(_repack(archive, tmp_path / "f.dzbackup", netops=path.read_bytes()), new_pc)


def test_newer_schema_is_rejected(new_pc, old_pc, tmp_path):
    with closing(sqlite3.connect(old_pc.db)) as conn:
        conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION + 1}")
        conn.commit()
    _assert_rejected(old_pc.backup(tmp_path / "newer.dzbackup"), new_pc, backup._TOO_NEW)


def test_newer_format_is_rejected(new_pc, archive, tmp_path):
    manifest = json.dumps({"app": "Dead Zone", "format": backup._FORMAT + 1, "version": "9.0"})
    _assert_rejected(_repack(archive, tmp_path / "newer.dzbackup", manifest=manifest), new_pc, backup._TOO_NEW)


# --- збій під час заміни ------------------------------------------------------------------------------------------
def _fail_copy_of(monkeypatch, name: str) -> None:
    """Копіювання підготовленого файлу name з restore_pending не вдається."""
    real = shutil.copy2

    def copy2(src, dst, **kwargs):
        if Path(src).name == name and Path(src).parent.name == "restore_pending":
            raise OSError("диск заповнено")
        return real(src, dst, **kwargs)

    monkeypatch.setattr(shutil, "copy2", copy2)


@pytest.mark.parametrize("name", ["netops.db", "layouts.json", "settings.json"])
def test_failure_returns_files_and_next_start_succeeds(new_pc, archive, monkeypatch, name):
    before = new_pc.state()
    stage_restore(archive, new_pc.root)
    with monkeypatch.context() as patch:
        _fail_copy_of(patch, name)
        assert new_pc.apply() is False
    assert new_pc.state() == before
    assert new_pc.apply() is True                            # копія чекала наступного запуску
    assert new_pc.device_name() == "старий"


def test_failure_leaves_no_files_from_backup(tmp_path, archive, monkeypatch):
    """Файл, якого до відновлення не було, після збою теж не має з'явитись."""
    pc = Install(tmp_path / "pc", "новий", {"language": "uk"}, layouts=False)
    before = pc.state()
    stage_restore(archive, pc.root)
    _fail_copy_of(monkeypatch, "settings.json")
    assert pc.apply() is False
    assert pc.state() == before


def test_failure_returns_database_from_another_drive(tmp_path, archive, monkeypatch):
    """База на іншому диску: os.replace між дисками не працює, але файл усе одно має повернутись."""
    drive = tmp_path / "drive_d"
    pc = Install(tmp_path / "pc", "новий", {"language": "uk", "db_path": str(drive / "netops.db")})
    before = pc.state()
    stage_restore(archive, pc.root)
    real = os.replace

    def replace(src, dst):
        if (drive in Path(src).parents) != (drive in Path(dst).parents):
            raise OSError(18, "The system cannot move the file to a different disk drive")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    _fail_copy_of(monkeypatch, "settings.json")
    assert pc.apply() is False
    assert pc.state() == before


@pytest.mark.skipif(sys.platform != "win32", reason="блокування відкритого файлу - лише Windows")
def test_database_in_use_by_another_instance(new_pc, archive):
    stage_restore(archive, new_pc.root)
    before = new_pc.state()
    with Database(new_pc.db) as db:
        assert new_pc.apply() is False
        assert db.get_node(MAC).hostname == "новий"
    assert new_pc.state() == before
    assert new_pc.apply() is True
    assert new_pc.device_name() == "старий"
