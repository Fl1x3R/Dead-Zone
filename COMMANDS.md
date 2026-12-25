# Команди для Dead Zone 0.7.0 beta 2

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
& ".\dist\Dead Zone\Dead Zone.exe"
```

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\dist\build_exe.bat
```

Збірка використовує `DeadZone.spec`, складає результат у тимчасовий каталог і замінює теку `dist\Dead Zone` лише після успіху. Закрийте запущений EXE перед збіркою. Версія у властивостях exe береться з `netops/__init__.py`. Якщо в теці збірки лежить `portable.txt`, скрипт зупиниться, щоб не стерти дані портативної копії.

Інсталятор (після збірки програми; потрібен Inno Setup 6 або 7):

```powershell
.\installer\build_installer.bat
```

Скрипт бере готову теку `dist\Dead Zone` і створює `dist\DeadZone-Setup-<версія>.exe`; версія — з властивостей `Dead Zone.exe`. Тихе встановлення: `/VERYSILENT /SUPPRESSMSGBOXES`; тихе видалення дані користувача не чіпає.

Що програма побачить під час перевірки оновлень (`None` — новішої версії немає; помилка 404 — репозиторій приватний):

```powershell
.\.venv\Scripts\python.exe -c "import netops; from netops.core import updates; print(updates.fetch_update(netops.__version__))"
``` Якщо змінювали переклади, спершу виконайте `python tools\i18n.py compile`. Для діагностики з консоллю тимчасово змініть `console` у spec.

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

Тести ізольовані від ваших даних: фікстури в `tests/conftest.py` підмінюють `config/settings.json`, `config/secrets.json`, `data/netops.db` і `data/layouts.json` тимчасовими файлами, диспетчер облікових даних — сховищем у пам'яті, а `HKCU\...\Run` — словником (перевіряє `test_main_window_uses_isolated_database`). Головне вікно в тестах не звертається до мережі: не запускає колектори (ping, traceroute, speedtest, LAN-скан), не зондує роутер, не підбирає драйвер і не слухає DHCP, а `SendARP` вимкнено. Колектори й драйвери перевіряються окремими тестами (драйвери — на локальному тестовому HTTP-сервері).

| Файл | Що перевіряє |
| --- | --- |
| `tests/test_models.py` | Моделі та розрахунок утилізації каналу |
| `tests/test_database.py` | SQLite: вузли, метрики, події |
| `tests/test_event_engine.py` | Пороги та debounce |
| `tests/test_interface_collector.py` | Метрики адаптерів |
| `tests/test_motion.py` | Рух: пружини без стрибків і зміна напрямку посеред руху, переходи сторінок, перемикач мов, прокрутка, меню, перемикачі, кнопки |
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
| `tests/test_watch.py` | Стеження: ping і ARP, пристрій, що мовчить на ping, власні пороги, межа 10 пристроїв; уявні вузли після перезапуску, зміна шлюзу |
| `tests/test_watch_window.py` | Головне вікно: зникнення й повернення пристрою, події про нові пристрої, нова адреса роутера без перезапуску, резервна копія |
| `tests/test_router_change.py` | Зміна адреси роутера: колектор, чий запит ще триває, застарілі ping і клієнти, лічильники трафіку |
| `tests/test_backup.py` | Резервна копія: без паролів, створення й відновлення, пошкоджені й новіші копії, повернення файлів після збою |
| `tests/test_device_stats.py` | Показники пристрою за період, доступність, оновлення збережених режимів сповіщень |
| `tests/test_device_page.py` | Сторінка пристрою, список незнайомих, поля стеження в діалозі редагування |
| `tests/test_device_source.py` | Пристрій як джерело дашборду |
| `tests/test_notifications_filter.py` | Сповіщення в головному вікні: режими, вимкнені типи, затримка, закриття в трей, пауза; ізоляція БД у тестах |
| `tests/test_paths.py` | Тека даних: `%APPDATA%`, портативний режим, копіювання старих даних (зокрема незлитого WAL), збій копіювання |
| `tests/test_wheel_guard.py` | Коліщатко не змінює жодного поля програми; масштаб і клавіша F на топології без тремтіння |
| `tests/test_dark_windows.py` | Діалоги, меню й заголовок вікна — кольору програми |
| `tests/test_probe_address.py` | «Зондувати зараз»: вписана адреса, черга зондів, без запису налаштувань |
| `tests/test_memory_start.py` | Запуск без зайвого: scapy без усіх протоколів, рушій FreeType, розбір DHCP |
| `tests/test_updates.py` | Оновлення: порівняння версій, вибір релізу, перевірка під час запуску й раз на добу, SHA256, скасування, вікно вибору, пропущена версія, вікно в треї |
| `tests/test_secret_store.py` | Секрети в диспетчері облікових даних: перенесення зі `secrets.json`, запис, запасний файл |
| `tests/test_autostart.py` | Автозапуск: запис і видалення значення в `HKCU\...\Run`, лише для exe; вимкнений у «Диспетчері завдань» |
| `tests/test_sounds.py` | Звуки сповіщень і меню: файли, прослуховування вибраного, один сигнал на серію подій, вибір звуку, тихі години, повний екран, запасний варіант зі звуком Windows |
| `tests/test_notify_policy.py` | Режими типів подій, тихі години, «лише незнайомі», сумісність і скидання |
| `tests/test_presence.py` | Історія доступності: інтервали, час онлайн, очищення, аварійне завершення |
| `tests/test_period_report.py` | Звіт за тиждень / місяць (HTML з SVG, CSV), колонка «Онлайн за 7 днів», пороги RTT і втрат |
| `tests/test_router_drivers.py` | Драйвери роутерів на фікстурах (по дві версії прошивки), вибір драйвера, пояснення, вимкнення після помилок |
| `tests/test_ui_stage1.py` | Смуги прокрутки, бейдж підключення, пояснювальні підказки лише з лівим Ctrl, бічне меню |
| `tests/test_ui_stage2.py` | «Рекомендації» (порядок блоків, «Тест»), «Події» (рівні, календар, переставлені дати, порожній діапазон) |
| `tests/test_ui_stage3.py` | «Пристрої» (пошук, списки, стрілки, ширина стовпців), «Топологія» (полотно, F, деталі вузла, чому не редагується) |
| `tests/test_feedback.py` | Зв'язок з розробником: тема й текст листа, ліміт довжини, кодування mailto / Gmail, технічні відомості без IP і MAC, вікно й кнопка в налаштуваннях |
| `tests/test_new_routers.py` | Бета 0.6.0: драйвери Xiaomi, Mercusys, D-Link (HNAP), Cudy, Huawei WiFi AX, ZTE F670L і Huawei HG8245 на імітаторах з перевіркою криптографії входу, невірні паролі, не більше двох спроб входу |
| `tests/test_v050.py` | Погодинні підсумки, базова лінія й аномалії, прогноз заповнення каналу, розбір `netsh wlan` (англійська й українська), DNS на локальному сервері, новий пристрій уночі, місячний звіт із прогнозом |
| `tests/test_v046.py` | Трафік клієнтів у драйверах (MikroTik, OpenWrt, Keenetic, UniFi, ASUS), трекер і погодинна таблиця, «Топ пристроїв», колонка «Трафік, 24 год», трафік за протоколами, звіт з трафіком і PDF, драйвер TP-Link Archer на імітаторі з RSA + AES |
| `tests/test_v045.py` | Відмова й відновлення каналу, журнал з фільтрами й пошуком, панель стану, альтернативні маршрути, «що, якби» з вузлами, інтервали, iperf3, підсумок soak |
| `tests/test_loading_welcome.py` | «Ласкаво просимо» вміщується в картку, не показується перед вибором мови |
| `tests/test_mobile_networks.py` | LTE-драйвери (Huawei HiLink, ZTE, Nighthawk M) на фікстурах, `netsh mbn` англійською й українською, лімітне з'єднання, хотспот телефону, IPv6-only і 464XLAT, лічильник мобільних даних |
| `tests/test_mobile_window.py` | Головне вікно: speedtest на лімітному з'єднанні, хотспот без зонда роутера, ping/traceroute через IPv6, ліміт мобільних даних, сигнал у бічній панелі |
| `tests/test_dhcp_and_router_names.py` | Розбір DHCP-пакетів, підказка про ОС, імена з DHCP і роутера в графі, підтверджені зв'язки лише з портом |
| `tests/test_recommendations_layout.py` | Сторінка «Рекомендації» вміщується у вузьке вікно, позначки не обрізаються |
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
| `tests/test_settings_page.py` | Вигляд налаштувань: меню розділів, перемикачі, одиниці виміру, тексти вміщаються 18 мовами |
| `tests/test_recommendations_page.py` | Сторінка рекомендацій: показники, картки порад, «що, якби», розкладка, тексти вміщаються 18 мовами |
| `tests/test_settings_tab.py` | Сторінка налаштувань: збереження лише кнопкою, попередження про незбережене, пульсація, коліщатко; кнопка ⚙ |
| `tests/test_setup_screen.py` | Екран першого запуску: мови, напрямок письма, збереження вибору |
| `tests/test_setup_overlay.py` | Екран усередині головного вікна та `auto` замість числа |
| `tests/test_settings_reset.py` | Скидання налаштувань |
| `tests/test_messages.py` | Повідомлення подій двома мовами |
| `tests/test_i18n.py` | Повнота каталогу перекладів і відсутність українських літералів у коді |

## Переклади

```powershell
.\.venv\Scripts\python.exe tools\i18n.py update
.\.venv\Scripts\python.exe tools\i18n.py compile
.\.venv\Scripts\python.exe tools\i18n.py check
```

`update` витягує рядки з коду в `netops/locale/deadzone.pot` і `.po`; нові переклади дописуються в `netops/locale/<мова>/LC_MESSAGES/deadzone.po` кожної мови; `compile` збирає `.mo`; `check` показує проблеми.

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

Підібрати драйвер роутера (клієнти, імена, порти) з логіном і паролем із налаштувань. Показує стан кожного перевіреного драйвера; на роутері нічого не змінюється:

```powershell
.\.venv\Scripts\python.exe -c "from netops.config.settings import Settings; from netops.collectors.router.drivers import registry; s=Settings.instance(); d, st = registry.select_driver(s.get('router_ip') or '192.168.0.1', s.get_secret('router_username',''), s.get_secret('router_password',''), s.get_secret('snmp_community','public'), allow_experimental=True); print(*[x.describe() for x in st], sep='\n'); print(len(d.clients()) if d else 'no driver')"
```

Послухати DHCP 60 секунд (потрібен Npcap; перепідключіть телефон до Wi-Fi, щоб побачити його запит):

```powershell
.\.venv\Scripts\python.exe -c "from scapy.all import sniff; from netops.collectors.dhcp_sniff import BPF_FILTER, parse_dhcp; sniff(filter=BPF_FILTER, timeout=60, prn=lambda p: print(parse_dhcp(p)), store=False)"
```

Поточне підключення: тип, лімітне за Windows, IPv4/IPv6, NAT64 (нічого не надсилається, крім DNS-запиту `ipv4only.arpa`):

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors import connection as c; print(c.connection_profile()); print(c.ip_families()); print('NAT64:', c.detect_nat64())"
```

Модем, вбудований у ПК (WWAN): оператор і сигнал так, як їх бачить Dead Zone:

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.connection import wwan_interfaces; print(wwan_interfaces())"
```

Сигнал LTE-роутера (Huawei / ZTE / Nighthawk M; підставте адресу й пароль):

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.router.drivers.huawei import HuaweiHilinkDriver as D; d=D('192.168.8.1', 'admin', ''); print(d.detect(), d.mobile_signal())"
```

Тривалий прогін (сценарій T-9 ТЗ, CPU < 10 %, RAM < 300 МБ): запускає програму й раз на хвилину пише CPU і пам'ять у `logs\soak_*.csv`; `--pid <PID>` — стежити за вже запущеною, `--exe "dist\Dead Zone\Dead Zone.exe"` — за зібраною:

```powershell
.\.venv\Scripts\python.exe tools\soak.py --hours 8
```

Приріст пам'яті (межа 10 %) рахується за виділеною пам'яттю (`private_mb`): порівнюються медіани першої й останньої десятини вимірів. Оперативна (`rss_mb`) для цього не годиться, бо Windows сама вивантажує й повертає сторінки; за нею перевіряється лише межа 300 МБ. Якщо вимогу не виконано, скрипт називає причину.

Вимір ємності через iperf3 (якщо `iperf3.exe` у `PATH`; підставте свій сервер):

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.speedtest import find_iperf3, run_iperf3; e=find_iperf3(); print(e, run_iperf3(e, 'iperf.example.net', reverse=True)/1e6 if e else '')"
```

Трафік пристроїв за добу з бази (лічильники роутера, найбільші споживачі першими):

```powershell
.\.venv\Scripts\python.exe -c "import time; from netops.core.database import Database; from netops.core.client_traffic import ClientTrafficTracker; db=Database(); db.open(); print(*ClientTrafficTracker(db).top(time.time()-86400), sep='\n')"
```

Огляд Wi-Fi так, як його бачить Dead Zone (власне з'єднання й сусіди):

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors import wifi; c=wifi.WifiCollector(); print(c.poll_once())"
```

Час відповіді DNS роутера й публічних серверів (підставте адресу роутера):

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.dns_check import measure; print(measure('192.168.0.1'))"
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
- Команди цього файлу працюють з даними в корені проєкту. Зібрана програма тримає свої в `%APPDATA%\DeadZone` (або поруч з exe, якщо там є `portable.txt`), тож це дві окремі бази.
- Секрети (SNMP community, логін і пароль роутера) — у диспетчері облікових даних Windows (Панель керування → Диспетчер облікових даних → Облікові дані Windows, записи `DeadZone`). `config/secrets.json` — лише якщо диспетчер недоступний.

Де зберігаються секрети зараз (значення не друкуються):

```powershell
.\.venv\Scripts\python.exe -c "from netops.config.settings import Settings; s=Settings.instance(); print('Credential Manager' if s.secrets_in_credential_manager else 'config/secrets.json'); print({k: bool(s.get_secret(k)) for k in ('snmp_community','router_username','router_password')})"
```

Чи увімкнено автозапуск з Windows:

```powershell
.\.venv\Scripts\python.exe -c "from netops.core import autostart; print('supported', autostart.is_supported(), 'enabled', autostart.is_enabled())"
```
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
