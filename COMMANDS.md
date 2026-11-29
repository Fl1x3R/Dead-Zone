# Команди для Dead Zone 0.4.3

Команди розраховані на PowerShell, запущений у корені репозиторію.

## Створення середовища

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

Якщо `python` не знайдено, встановіть Python і додайте його до `PATH` або скористайтеся Windows launcher:

```powershell
py -3.12 -m venv .venv
```

Якщо `.venv` створено через `uv`, у ньому немає `pip`. Тоді залежності встановлюються так:

```powershell
uv pip install -r requirements.txt --python .\.venv\Scripts\python.exe
```

Запуск як Python-модуля:

```powershell
.\.venv\Scripts\python.exe -m netops
```

Активувати середовище в поточному сеансі (необов'язково):

```powershell
.\.venv\Scripts\Activate.ps1
```

## Запуск і збірка EXE

```powershell
& ".\dist\Dead Zone.exe"
```

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\dist\build_exe.bat
```

Збірка використовує `DeadZone.spec`, складає результат у тимчасовий каталог і замінює `dist\Dead Zone.exe` лише після успіху. Закрийте запущений EXE перед збіркою. Якщо змінювали переклади, спершу виконайте `python tools\i18n.py compile`. Для діагностики з консоллю тимчасово змініть `console` у spec.

## Тести

Увесь набір:

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Окремий файл або тест:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_graph.py -v
.\.venv\Scripts\python.exe -m pytest tests/test_graph.py::TestSetGateway -v
```

Тести GUI можна запускати без видимих вікон:

```powershell
$env:QT_QPA_PLATFORM = "offscreen"; .\.venv\Scripts\python.exe -m pytest -v
```

Тести ізольовані від ваших даних: фікстури в `tests/conftest.py` підмінюють `config/settings.json`, `config/secrets.json`, `data/netops.db` і `data/layouts.json` тимчасовими файлами (перевіряє `test_main_window_uses_isolated_database`).

| Файл | Що перевіряє |
| --- | --- |
| `tests/test_models.py` | Моделі та розрахунок утилізації каналу |
| `tests/test_database.py` | SQLite: вузли, метрики, події |
| `tests/test_event_engine.py` | Пороги та debounce |
| `tests/test_interface_collector.py` | Метрики адаптерів |
| `tests/test_ping_collector.py` | Парсинг ping, jitter, шлюз |
| `tests/test_upnp_collector.py` | UPnP WAN-лічильники |
| `tests/test_dashboard_legend.py` | Легенди графіків під графіком і вісь часу без SI-префікса |
| `tests/test_dashboard_hover.py` | Вікно зі значенням осі Y біля мишки на всіх графіках |
| `tests/test_dashboard_legend_values.py` | Актуальні значення в легенді та вимкнення каналів натисканням |
| `tests/test_router_probe.py` | Зонд роутера: unicast UPnP, HTTP API лише з лічильниками, збережений метод, SNMP, запис налаштувань |
| `tests/test_animations.py` | Спільний модуль анімацій: криві, `tween`, перемикач мов (рівно два варіанти), розмиття у спокої |
| `tests/test_language_screens.py` | Привітання після «Продовжити» мовою вибору, затухання після нього, перемикач мов у налаштуваннях |
| `tests/test_lan_scan.py` | Виявлення пристроїв LAN |
| `tests/test_device_identity.py` | Виробник за MAC, модель із mDNS / UPnP, підписи й підказки вузлів топології |
| `tests/test_device_rename.py` | Власні назви пристроїв: збереження за MAC, перейменування з панелі топології |
| `tests/test_devices_tab.py` | Сторінка «Пристрої»: пошук, фільтри, лічильник, подвійний клік, «Позначити всі як свої» з підтвердженням, редагування |
| `tests/test_device_overrides.py` | Пріоритет перевизначень, збереження після перезапуску, вузол для БД без перевизначень, «схожий пристрій» |
| `tests/test_db_migration.py` | Міграції схеми `PRAGMA user_version`: v2 (назва → `device_overrides`), v3 (очищення `nodes`) |
| `tests/test_notifications_filter.py` | Сповіщення лише про незнайомі пристрої через справжній `_on_event`; ізоляція БД у тестах |
| `tests/test_model_names.py` | Торгові назви моделей Apple з офлайн-таблиці |
| `tests/test_reports_and_downloads.py` | Модель у звітах CSV і HTML, відмова завантажувача без SHA256 |
| `tests/test_optimizer.py` | Кнопка Optimizer, завантаження з перевіркою SHA256, запуск від адміністратора (без справжнього UAC) |
| `tests/test_traceroute.py` | Traceroute та вузли маршруту |
| `tests/test_graph.py` | Граф мережі та алгоритми |
| `tests/test_analysis.py` | Навантаження, min-cut, «Що, якби», рекомендації |
| `tests/test_packets.py` | Шина пакетів, захоплення, анімація |
| `tests/test_topology_auto.py` | Слайдер пакетів у % і режим «Авто» |
| `tests/test_topology_positions.py` | Перетягнуті вузли не повертаються |
| `tests/test_gui_tabs.py` | Сторінки GUI та перемикання мови |
| `tests/test_settings_tab.py` | Сторінка налаштувань і кнопка ⚙ |
| `tests/test_setup_screen.py` | Екран першого запуску: мови, заглушки, збереження вибору |
| `tests/test_setup_overlay.py` | Екран усередині головного вікна та `auto` замість числа |
| `tests/test_settings_reset.py` | Скидання налаштувань і краплі переходу |
| `tests/test_messages.py` | Повідомлення подій двома мовами |
| `tests/test_i18n.py` | Повнота каталогу перекладів і відсутність українських літералів у коді |

## Переклади

```powershell
.\.venv\Scripts\python.exe tools\i18n.py update
.\.venv\Scripts\python.exe tools\i18n.py compile
.\.venv\Scripts\python.exe tools\i18n.py check
```

`update` витягує рядки з коду в `netops/locale/deadzone.pot` і `.po`; нові переклади дописуються в `netops/locale/uk/LC_MESSAGES/deadzone.po`; `compile` збирає `.mo`; `check` показує проблеми.

## Діагностика окремих компонентів

> Команди виконують реальні мережеві запити або читають таблиці ОС. Результат залежить від мережі та брандмауера. Скануйте лише власну або дозволену мережу.

Визначити шлюз фізичного адаптера:

```powershell
.\.venv\Scripts\python.exe -c "from netops.core.netutil import detect_physical_gateway; print(detect_physical_gateway())"
```

Активний інтерфейс і підмережа для LAN-сканування:

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.lan_scan import detect_active_interface; print(detect_active_interface())"
```

Перевірити ping (повертає середній RTT, втрати у % та список RTT):

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.ping import PingCollector; print(PingCollector()._ping('8.8.8.8'))"
```

Зондувати роутер (підставте адресу свого шлюзу). Повний зонд без збереженого методу:

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.router.probe import RouterProbe; print(RouterProbe('192.168.0.1').run().summary)"
```

Перевірка швидкого шляху, як при запуску застосунку (збережений метод першим):

```powershell
.\.venv\Scripts\python.exe -c "from netops.config.settings import Settings; from netops.collectors.router.probe import RouterProbe; s=Settings.instance(); print(RouterProbe(s.get('router_ip') or '192.168.0.1').run(saved_method=s.get('router_method')).summary)"
```

Чи віддає UPnP-роутер відповідь на unicast M-SEARCH (мультикаст може бути заблокований):

```powershell
.\.venv\Scripts\python.exe -c "import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(2); s.sendto(b'M-SEARCH * HTTP/1.1\r\nHOST: 192.168.0.1:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\nST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n', ('192.168.0.1', 1900)); print(s.recvfrom(4096)[0].decode(errors='ignore'))"
```

Traceroute:

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.traceroute import run_traceroute; print([(n.ip, n.extra.get('hop'), n.extra.get('rtt_ms')) for n in run_traceroute('8.8.8.8', max_hops=10)])"
```

Чи доступне захоплення пакетів (scapy і Npcap):

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.capture import capture_available; print(capture_available())"
```

## База даних

Порахувати записи (увага: відкриття БД видаляє метрики старші 7 діб і події старші 30 діб):

```powershell
.\.venv\Scripts\python.exe -c "from netops.core.database import Database; d=Database('data/netops.db'); d.open(); print('nodes',len(d.get_all_nodes())); print('links',len(d.get_all_links())); print('events',len(d.get_events(0))); d.close()"
```

Власні налаштування пристроїв (назва, тип, «свій») і версія схеми — лише читання, без очищення старих записів:

```powershell
.\.venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('file:data/netops.db?mode=ro', uri=True); print('schema', c.execute('PRAGMA user_version').fetchone()[0]); [print(r) for r in c.execute('SELECT mac, custom_name, custom_type, trusted FROM device_overrides')]"
```

Схема створюється й мігрується (`PRAGMA user_version`) під час `Database.open()`. Файли БД і WAL не додавайте в Git. Для ізольованих тестів передавайте тимчасовий шлях: `Database(tmp_path / "test.db")`.

## Конфігурація

- Параметри змінюються на сторінці налаштувань (⚙) або в `config/settings.json`. Цей файл, `config/secrets.json`, `data/netops.db` і `data/layouts.json` створюються програмою на першому запуску і не зберігаються в Git (див. `.gitignore`).
- Секрети (SNMP community, логін і пароль роутера) — у `config/secrets.json`.
- Адреса роутера, інтервали опитування, speedtest і SNMP community діють після перезапуску.
- Повне скидання — кнопка «× Скинути налаштування» на сторінці ⚙.

Показати екран першого запуску при наступному старті, не скидаючи інші налаштування (закрийте застосунок перед командою):

```powershell
.\.venv\Scripts\python.exe -c "from netops.config.settings import Settings; s=Settings.instance(); s.set('setup_completed', False); s.save()"
```
- Не вставляйте справжні паролі в команди, які залишаються в історії термінала.

## Середовище

```powershell
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe -c "import netops; print(netops.__version__)"
```
