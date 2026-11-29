"""Спільні фікстури тестів."""
import pytest

from netops.i18n import set_language


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path, monkeypatch):
    """Жоден тест не пише в config/settings.json і config/secrets.json користувача:
    файли підмінюються тимчасовими, а синглтон Settings перезавантажується."""
    import netops.config.settings as settings_module

    monkeypatch.setattr(settings_module, "_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(settings_module, "_SECRETS_FILE", tmp_path / "secrets.json")
    monkeypatch.setattr(settings_module.Settings, "_instance", None)
    yield


@pytest.fixture(autouse=True)
def _isolated_data(tmp_path, monkeypatch):
    """Жоден тест не пише в data/netops.db і data/layouts.json користувача: відносні шляхи даних
    (типовий db_path = "data/netops.db", розкладки топології) розв'язуються від тимчасової теки."""
    import netops.core.database as database_module

    root = tmp_path / "project"
    (root / "data").mkdir(parents=True)
    monkeypatch.setattr(database_module, "_PROJECT_ROOT", root)
    monkeypatch.setattr(database_module, "_DEFAULT_DB_PATH", root / "data" / "netops.db")
    yield


@pytest.fixture(autouse=True)
def _ukrainian_by_default():
    """Кожен тест стартує з українською (мовою за замовчуванням) і не лишає змін мови іншим."""
    set_language("uk")
    yield
    set_language("uk")
