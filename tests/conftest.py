"""Спільні фікстури тестів."""
import tempfile
from pathlib import Path

import pytest

import netops.config.settings as _settings_module
import netops.core.database as _database_module
from netops.i18n import set_language

# Запасний захист: фікстури нижче дають кожному тесту власні файли, а після їх зняття (monkeypatch.undo(),
# запізнілий запис вікна чи потоку) шляхи повертаються сюди, а не до справжніх config/ і data/ користувача.
_SPARE = tempfile.TemporaryDirectory(prefix="deadzone_tests_", ignore_cleanup_errors=True)
_spare_root = Path(_SPARE.name)
_settings_module._PROJECT_ROOT = _database_module._PROJECT_ROOT = _spare_root
_settings_module._SETTINGS_FILE = _spare_root / "config" / "settings.json"
_settings_module._SECRETS_FILE = _spare_root / "config" / "secrets.json"
_database_module._DEFAULT_DB_PATH = _spare_root / "data" / "netops.db"


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path, monkeypatch):
    """Жоден тест не пише в config/settings.json і config/secrets.json користувача:
    файли підмінюються тимчасовими, а синглтон Settings перезавантажується."""
    import netops.config.settings as settings_module

    monkeypatch.setattr(settings_module, "_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(settings_module, "_SECRETS_FILE", tmp_path / "secrets.json")
    monkeypatch.setattr(settings_module.Settings, "_instance", None)
    # Секрети - у пам'яті, а не в Windows Credential Manager користувача
    from netops.config.secret_store import MemoryStore
    store = MemoryStore()
    monkeypatch.setattr(settings_module.Settings, "_store_factory", lambda: store)
    yield


@pytest.fixture(autouse=True)
def _isolated_autostart(monkeypatch):
    """Жоден тест не пише в HKCU\\...\\Run: реєстр підмінено словником."""
    import netops.core.autostart as autostart_module

    monkeypatch.setattr(autostart_module, "_registry", autostart_module.MemoryRegistry())
    yield


@pytest.fixture(autouse=True)
def _silent_alerts(monkeypatch):
    """Жоден тест не грає звук і не показує справжнє сповіщення Windows; зіграні файли - у списку."""
    import netops.core.sounds as sounds_module
    import netops.gui.tray_notify as tray_notify_module

    played = []
    monkeypatch.setattr(sounds_module, "_play_file", played.append)
    monkeypatch.setattr(sounds_module, "_user_state", lambda: 5)
    monkeypatch.setattr(tray_notify_module, "_tray_windows", lambda: [])
    yield played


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
def _no_real_router_or_dhcp(monkeypatch):
    """Головне вікно в тестах не входить у справжній роутер і не слухає DHCP у мережі користувача:
    вибір драйвера одразу повертає «немає драйвера», прослуховування DHCP не запускається.
    Самі драйвери перевіряються на фікстурах (tests/test_router_drivers.py)."""
    import netops.collectors.dhcp_sniff as dhcp_module
    import netops.collectors.lan_scan as lan_scan_module
    import netops.gui.main_window as main_window_module

    # Без справжніх ARP-запитів (SendARP) до мережі користувача: кожне головне вікно в тестах запускало
    # 254 запити, потоки яких переживали вікно; за сотню таких потоків набір падав з access violation.
    monkeypatch.setattr(lan_scan_module, "_SEND_ARP", None)

    # Головне вікно не запускає справжні колектори (ping, traceroute, speedtest-завантаження з інтернету,
    # LAN-скан): їхні QThread переживали вікно, а знищення вікна з робочими потоками валило процес
    # (access violation наприкінці повного прогону). Тести колекторів перевіряють їх окремо.
    monkeypatch.setattr(main_window_module.MainWindow, "_start_collectors",
                        lambda self: self._lbl_status.setText(main_window_module._("Collectors running")))
    # Без справжнього зонду роутера: він стартував колектор UPnP поза _start_collectors, потік якого
    # переживав вікно (access violation у processEvents наступного тесту). Зонд перевіряє test_router_probe.
    monkeypatch.setattr(main_window_module.MainWindow, "_auto_probe_router",
                        lambda self: self._on_probe_finished(None))
    monkeypatch.setattr(main_window_module._DriverThread, "run",
                        lambda self: self.driver_selected.emit(None, []))
    # Speedtest (тестове завантаження 10 МБ з інтернету) вмикається політикою лімітного з'єднання поза
    # _start_collectors: у тестах лише позначка «працює», без потоку й мережі.
    import netops.collectors.speedtest as speedtest_module
    # Перевірка оновлень не звертається до GitHub; самі запити перевіряє test_updates.py
    monkeypatch.setattr(main_window_module.UpdateChecker, "start", lambda self: None)
    # Огляд Wi-Fi і DNS (netsh, запити в інтернет) з головного вікна в тестах не стартують
    import netops.collectors.dns_check as dns_module
    import netops.collectors.wifi as wifi_module
    for cls in (dns_module.DnsCollector, wifi_module.WifiCollector):
        monkeypatch.setattr(cls, "start_collecting", lambda self: None)
    monkeypatch.setattr(speedtest_module.SpeedtestCollector, "start_collecting",
                        lambda self: setattr(self, "_running", True))
    monkeypatch.setattr(dhcp_module.DhcpSnifferCollector, "start_sniffing", lambda self: None)
    monkeypatch.setattr(dhcp_module.DhcpSnifferCollector, "stop_sniffing", lambda self: None)
    yield


@pytest.fixture(autouse=True)
def _ukrainian_by_default():
    """Кожен тест стартує з українською (мовою за замовчуванням) і не лишає змін мови іншим."""
    set_language("uk")
    yield
    set_language("uk")
