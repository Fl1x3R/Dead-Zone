"""Секрети в Credential Manager (тут - MemoryStore): перенесення зі secrets.json, запис, запасний файл."""
import json

import netops.config.settings as settings_module
from netops.config.secret_store import MemoryStore, SecretStore
from netops.config.settings import Settings


def _store() -> MemoryStore:
    return Settings._store_factory()


def test_legacy_secrets_file_moves_to_store_and_is_deleted():
    settings_module._SECRETS_FILE.write_text(
        json.dumps({"snmp_community": "home", "router_password": "s3cret"}), encoding="utf-8")

    s = Settings.instance()
    assert s.get_secret("router_password") == "s3cret"
    assert _store().data == {"snmp_community": "home", "router_password": "s3cret"}
    assert not settings_module._SECRETS_FILE.exists()          # паролів у відкритому JSON більше немає


def test_set_secret_written_to_store_on_save_not_to_file():
    s = Settings.instance()
    s.set_secret("router_password", "new")
    assert "router_password" not in _store().data              # до save() - лише в пам'яті
    s.save()
    assert _store().data["router_password"] == "new"
    assert not settings_module._SECRETS_FILE.exists()


def test_secret_read_lazily_from_store_after_restart():
    _store().data["router_username"] = "root"
    assert Settings.instance().get_secret("router_username", "admin") == "root"
    assert Settings.instance().get_secret("missing", "dflt") == "dflt"


class _BrokenStore(SecretStore):
    available = False


def test_fallback_to_secrets_file_when_store_unavailable(monkeypatch):
    monkeypatch.setattr(Settings, "_store_factory", lambda: _BrokenStore())
    s = Settings.instance()
    assert s.secrets_in_credential_manager is False
    s.set_secret("router_password", "x")
    s.save()
    assert json.loads(settings_module._SECRETS_FILE.read_text(encoding="utf-8")) == {"router_password": "x"}


class _PartlyFailingStore(MemoryStore):
    def set(self, key, value):
        if key == "bad":
            raise RuntimeError("denied")
        super().set(key, value)


def test_partial_migration_keeps_unmoved_values_in_file(monkeypatch):
    store = _PartlyFailingStore()
    monkeypatch.setattr(Settings, "_store_factory", lambda: store)
    settings_module._SECRETS_FILE.write_text(json.dumps({"good": "1", "bad": "2"}), encoding="utf-8")
    Settings.instance()
    assert store.data == {"good": "1"}
    assert json.loads(settings_module._SECRETS_FILE.read_text(encoding="utf-8")) == {"bad": "2"}
