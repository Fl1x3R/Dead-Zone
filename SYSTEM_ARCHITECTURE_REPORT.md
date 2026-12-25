# Архітектура Dead Zone 0.7.0 beta 2

## Призначення документа

Короткий опис фактичної реалізації версії 0.6.0 beta 6. Пояснення для початківців — у [`TECHNICAL_GUIDE_UK.md`](TECHNICAL_GUIDE_UK.md), команди — у [`COMMANDS.md`](COMMANDS.md).

## Системний контекст

Dead Zone — локальний Windows-застосунок. Він опитує ОС, мережу та служби роутера, показує дані й зберігає історію в локальній SQLite-базі. Чужий трафік не перехоплюється: захоплення (за бажанням) читає лише заголовки пакетів цього ПК.

```mermaid
flowchart LR
  subgraph Sources[Джерела]
    PS[psutil: лічильники та швидкість адаптерів]
    ICMP[ping]
    LAN[ARP, ping-sweep, mDNS, SSDP, NetBIOS, порти]
    ROUTE[tracert]
    GW[SNMP, UPnP, HTTP API роутера]
    ST[Speedtest]
    CAP[Npcap/scapy]
  end
  subgraph App[Dead Zone]
    COL[Фонові колектори QThread]
    BUS[PacketBus]
    MW[MainWindow]
    EE[EventEngine]
    GRAPH[NetworkGraph]
    AN[Analysis: рекомендації, звіт]
    UI[Дашборд, топологія, події, рекомендації, налаштування]
  end
  DB[(SQLite)]
  Sources --> COL --> MW
  COL --> BUS --> UI
  MW --> UI
  MW --> GRAPH --> UI
  GRAPH --> AN --> UI
  MW --> EE --> DB
  MW --> DB
```

## Шари

| Шар | Модулі | Відповідальність |
| --- | --- | --- |
| Запуск | `run.py`, `netops/__main__.py` | QApplication, шрифти, іконка, мова, екран завантаження, MainWindow |
| Представлення | `netops/gui/` | Сторінки, графіки, сцена топології, меню, тема |
| Переклад | `netops/i18n.py`, `netops/locale/` | gettext: 18 мов, арабська та урду — справа наліво |
| Збір | `netops/collectors/` | Опитування ОС, мережі та роутера у фонових потоках |
| Контракти | `core/models.py`, `core/labels.py`, `core/messages.py` | Моделі, підписи для показу, повідомлення подій як «код + параметри» |
| Події пакетів | `core/packet_bus.py` | Потік подій «пакет» для анімації |
| Збереження | `core/database.py` | SQLite-схема, CRUD, агрегація, очищення |
| Правила | `core/event_engine.py` | Пороги навантаження та debounce |
| Аналіз | `analysis/graph.py`, `recommendations.py`, `report.py` | Граф, min-cut, рекомендації, CSV/HTML |
| Конфігурація | `config/settings.py` | Параметри та локальні секрети |
| Звуки сповіщень | `core/sounds.py`, `gui/tray_notify.py` | Власні звуки попередження й критичної події, сповіщення без звуку Windows |
| Оновлення | `core/updates.py`, `gui/update_dialog.py` | Перевірка GitHub Releases під час запуску й раз на добу, завантаження інсталятора з SHA256, запуск за згодою |
| Резервна копія | `core/backup.py` | Один файл без паролів; відновлення новим процесом, який програма запускає сама, до відкриття бази |
| Тека даних | `core/paths.py` | `%APPDATA%\DeadZone`, портативний режим, копіювання даних старих версій, кеш |

Колектори не звертаються до віджетів: результати передаються Qt-сигналами.

## Старт і життєвий цикл

1. `run.py` викликає `netops.__main__.main()`.
2. `main()` створює `QApplication`, бере мову з налаштувань і показує екран завантаження.
3. `MainWindow` відкриває `Database`, відновлює граф із БД, створює колектори, сторінки й `EventEngine`.
4. Запускаються колектори трафіку, ping, LAN scan, traceroute, за налаштуваннями — клієнтів роутера, speedtest і захоплення пакетів; зонд роутера — якщо визначено шлюз.
5. `maybe_show_setup_screen()` при першому запуску (або після скидання) кладе `SetupScreen` поверх вмісту вікна ще під екраном завантаження.
6. `closeEvent()` зупиняє потоки, закриває вікна графіків і БД, зберігає параметри.

### Анімації

Спільні примітиви анімацій (`tween`, пружини `SqueezeSpan`, перехід `squeeze_change`, `SqueezeTabs`, `MorphText`, `LiquidToggle`, криві) винесені в `netops/gui/animations.py`. Стиль спільний: стискання й розтискання; перехід малюється зі знімків, тому важкі сторінки його не гальмують. Екрани завантаження, першого запуску й бокове меню використовують цей модуль і не містять власних копій аніматорів.

## Колектори

| Колектор | Що дає | Примітки |
| --- | --- | --- |
| `InterfaceCollector` | rx/tx біт/с, швидкість адаптера | `(Δbytes × 8) / Δt`; віртуальні адаптери відсіюються |
| `PingCollector` | RTT, jitter (RFC 3550), втрати | шлюз, `1.1.1.1`, `8.8.8.8` |
| `WatchCollector` | затримка, втрати й наявність вибраних пристроїв (0.7.0) | паралельний ping раз на 10 с, для тих, хто мовчить, — ARP; до 10 пристроїв під наглядом |
| `LanScanCollector` | вузли LAN | SendARP, mDNS, SSDP, NetBIOS, порти, TTL, HTTP/SSH, DNS роутера; виробник за OUI (IEEE `oui.csv` + база `scapy`), модель із mDNS TXT / UPnP `modelName` |
| `TracerouteCollector` | шляхи до 2 цілей | ASN/країна хопів, подвійний NAT |
| `RouterProbe` + колектор | WAN-лічильники | збережений метод → UPnP IGD → SNMP → HTTP API (див. «Зонд роутера») |
| `RouterDriverCollector` | клієнти, імена, порти, сигнал Wi-Fi | драйвер обирає `drivers/registry.select_driver` у фоні (див. «Драйвери роутерів») |
| `DhcpSnifferCollector` | ім'я хоста, клас вендора, підказка про ОС | пасивне прослуховування DHCP (scapy + Npcap), нічого не надсилає |
| `ConnectionMonitor` | тип підключення, лімітне, IPv4/IPv6, 464XLAT, модем у ПК | WinRT `GetConnectionCost`, маршрути UDP-сокета, `ipv4only.arpa`, `netsh mbn` (див. «Мобільні мережі») |
| `PacketCaptureCollector` + `ProtocolStats` | трафік цього ПК за протоколами (0.4.6) | категорія за портами заголовка; захоплення, поки відкрита топологія або вікно «Трафік за протоколами» |
| `WifiCollector` | сигнал власного Wi-Fi, сусідні мережі й канали (0.5.0) | `netsh wlan show interfaces` / `networks mode=bssid` (англійська, українська, російська) |
| `DnsCollector` | час відповіді DNS роутера, 1.1.1.1, 8.8.8.8 (0.5.0) | власний UDP-запит A через `socket`, раз на годину |
| `SpeedtestCollector` | ємність WAN | тестове завантаження раз на годину; лише на безлімітному з'єднанні |
| `PacketCaptureCollector` | заголовки пакетів ПК | scapy + Npcap; пауза, коли топологію закрито |

### Зонд роутера (версія 0.4.1, баг №3)

Порядок під час запуску:

1. **Збережений метод** (`router_method` з налаштувань, що працював минулого разу) перевіряється першим. Якщо він досі працює, повний зонд не запускається (типово 0,1 с).
2. **Повний зонд у порядку:** UPnP → SNMP → HTTP API. UPnP першим, бо він перевірений на роутері Tenda і відповідає за секунду. SNMP після нього, бо тайм-аут SNMP на роутері без SNMP займає кілька секунд. HTTP API — останнім.
3. Метод приймається лише тоді, коли він **реально віддає дані**:
   - UPnP — unicast-запит M-SEARCH на шлюз (мультикаст роутер часто ігнорує), відповідь приймається лише з IP шлюзу, опис `rootDesc.xml` і SOAP `GetTotalBytesReceived` мають відповісти;
   - HTTP API — `HttpApiCollector.read_once()` має прочитати `rx`/`tx` WAN. Сторінка адмінки з кодом 200 не вважається API (раніше так обирався `http_api` на Tenda, який лічильників не віддає);
   - SNMP — перевірка через `get_cmd` (pysnmp 7); тайм-аут 1,5 с без повторів.
4. Запис `router_method` робить **головний потік** (у слоті після завершення). Робочий потік зонду лише читає налаштування.
5. Колектор лічильників опитується з періодом `interval_traffic_s` (1 с). Перший графік з'являється після двох вимірів, тобто ~1,4 с після старту (вимір на Tenda, 5 з 5 запусків).

**Розгляд варіантів.** Обрано послідовний зонд зі збереженим методом першим, а не паралельні фонові зонди. Причини: зонд і так займає менше секунди, паралельні запити до мережі (SSDP-мультикаст, SNMP, HTTP) дають шум і складніші помилки, а збережений метод вже прискорює старт до 0,1 с. Паралельний варіант варто розглянути, якщо з'являться роутери, де кожен метод відповідає повільно.

### Драйвери роутерів (0.4.4)

Зонд вище відповідає лише за лічильники WAN. Клієнтів, імена й порти дають **драйвери** в `netops/collectors/router/drivers/`:

- `base.py` — `RouterDriver` (`detect`, `login`, `clients`, `wan_counters`), можливості (`wan_counters`, `clients`, `client_names`, `ports`, `mobile_signal`), `ClientInfo`, `DriverError` / `DriverAuthError`. Драйвери лише читають; HTTP-клієнти власні, через `requests`.
- Модулі: `mikrotik` (REST RouterOS 7), `openwrt` (ubus JSON-RPC), `keenetic` (RCI, challenge-response), `unifi` (класичний контролер і UniFi OS), `tr064` (SOAP + Digest, FRITZ!Box), `snmp` (ARP + BRIDGE-MIB); експериментальні `tplink` (LuCI Archer, RSA + AES через `cryptography`, 0.4.6), `mercusys` (той самий протокол, розпізнає бренд), `xiaomi` (MiWiFi: SHA-1/SHA-256 з nonce), `dlink` (HNAP, HMAC-MD5), `cudy` (LuCI: RSA-OAEP / salt+token / пароль), `huawei_wifi` (nonce + PBKDF2-SHA256-доказ, CSRF), оптичні термінали `zte_ont` і `huawei_ont`, `asus`, `netgear`, `tenda` і LTE `huawei`, `zte`, `netgear_lte` (0.6.0 beta).
- Трафік клієнтів (0.4.6): можливість `CLIENT_TRAFFIC`, поля `ClientInfo.rx_bytes` / `tx_bytes` (з погляду клієнта) — MikroTik, OpenWrt, Keenetic, UniFi, ASUS. Нові прошивки Tenda дають лише швидкість зараз (`rx_bps` / `tx_bps`), і обсяг оцінюється як швидкість на час між опитуваннями. `core/client_traffic.ClientTrafficTracker` рахує прирости й пише погодинно в `client_traffic`; дані — у вікні дашборду «Топ пристроїв», колонці «Трафік, 24 год» і звіті за період.
- `registry.py` — порядок перевірки (офіційні API → стандарти → експериментальні), `select_driver` (збережений `router_driver` першим; `router_driver_mode` = `auto` / `off` / ім'я драйвера; експериментальні — лише з `router_drivers_experimental`), `probe_driver` (ніколи не кидає виняток, повертає `DriverStatus`), `RouterDriverCollector` (експериментальний вимикається після першої помилки, інші — після трьох поспіль; сигнал `driver_failed`).
- `MainWindow._DriverThread` перебирає драйвери у фоні після старту, після ручного зонду й після зміни логіну/драйвера в налаштуваннях. Стан кожного драйвера з поясненням видно на сторінці налаштувань.
- `NetworkGraph.apply_router_clients` бере імена з роутера, а підтверджений канал `fdb:` створює лише для клієнтів з відомим портом або Wi-Fi-інтерфейсом. `NetworkGraph.apply_dhcp_hint` додає ім'я й ОС з DHCP і пам'ятає їх для MAC, якого ще немає в графі. Дані роутера й DHCP у `extra` не стираються наступним LAN-скануванням.

**Розгляд варіантів.** Обрано послідовний перебір з першим робочим драйвером, а не опитування всіх драйверів разом: один роутер має одну адмінку, а кілька паралельних входів виглядали б як підбір паролів. Фікстури відповідей складено за публічною документацією API (по дві версії прошивки), тому реальні моделі можуть відрізнятися; для цього є стан драйвера з поясненням і вимкнення після помилок.

### Мобільні мережі (0.4.4)

- `collectors/connection.py` — `ConnectionInfo` і `ConnectionMonitor` (раз на `interval_connection_s`, лише зміни). `is_metered(metered_mode)`: Windows має пріоритет; якщо Windows не знає, телефон-точка доступу й WWAN — лімітні.
- Політика в `MainWindow._apply_metered_policy`: на лімітному (і з `metered_save_traffic`) speedtest зупиняється через `BaseCollector.request_stop` (без блокування GUI), traceroute — у `metered_traceroute_factor` разів рідше. Speedtest стартує лише після першого стану підключення.
- `core/data_usage.py` — `DataUsageMeter`: байти за добу в таблиці `data_usage` (схема v4, без міграції даних), календарний місяць, ліміт `mobile_data_limit_mb` з порогом `mobile_data_warn_pct`; події `EventType.DATA_LIMIT` (категорія `data_usage`, типово «сповіщення») і `EventType.CONNECTION` (категорія `system`).
- IPv6-only: `PingCollector.set_targets` / `TracerouteCollector.set_targets` → `IPV6_TARGETS`; мітки цілей не змінюються. 464XLAT (CLAT `192.0.0.0/29`) працює як IPv4.
- Хотспот телефону: зонд роутера й перебір драйверів пропускаються, статус «Точка доступу телефону».
- LTE-драйвери (`huawei`, `zte`, `netgear_lte`, експериментальні) мають `MOBILE_SIGNAL` і `mobile_signal() -> MobileSignal`. `RouterDriverCollector` опитує сигнал кожні 20 с, клієнтів — раз на `interval_router_clients_s`; дані йдуть одним сигналом `clients_ready` (ключі `clients` і/або `mobile`). Сигнал модему в ПК (`netsh mbn`) показується, лише поки немає сигналу від LTE-драйвера.

**Розгляд варіантів.** Для LTE обрано власні клієнти на `requests`, а не `huawei-lte-api` чи подібні бібліотеки: так у списку залежностей лишається лише WinRT-пакет, а формат кожного API покрито фікстурами. Лімітність визначається через WinRT, а не через `netsh wlan show interfaces` (там немає вартості для Ethernet і WWAN, а вивід локалізований).

## Події та сповіщення

- Стеження (0.7.0): `MainWindow._on_watch_result()` → `check_reachability()` і `check_metric()` з власними порогами; події `WATCH`, категорія `device_watch`. Поки мовчить шлюз, пристрої не оцінюються.
- Результат LAN-скану створює події про новий, зниклий і повернений пристрій (`_announce_devices()`; знайдені швидким сканом чекають на повний). Вузол стає «офлайн» після 3 пропущених сканів.
- `EventEngine.check_link()` викликається для каналу «шлюз → цей ПК» (за найзайнятішим адаптером) і для WAN (за лічильниками роутера): пороги 70/90 %, debounce `debounce_n`.
- Відмова каналу (0.4.5): `MainWindow._check_link_failures()` за ping → `EventEngine.check_reachability()` (дебаунсинг, тиха початкова норма) → `NetworkGraph.set_link_down()` (`LinkState.DOWN`, `extra["down"]`). Канал «шлюз → ПК» — за шлюзом; WAN — лише коли шлюз відповідає, а DNS і зовнішній вузол ні. Події `LINK_DOWN` / `LINK_UP`; `check_link()` канал у відмові пропускає.
- Журнал (0.4.5): `EventsTab` фільтрує події з БД за рівнем, категорією, періодом і текстом; видалення — `Database.delete_events()` після підтвердження.
- Опис події зберігається як `msg:{код, параметри}` і перекладається під час показу; старі українські записи також розпізнаються.
- Попередження й критичні події показуються в журналі «Події» та системним сповіщенням Windows (рядка стану з 0.4.5 немає).
- `EventEngine.check_metric()` (сигнал `PingCollector.data_ready`) оцінює RTT і втрати кожної цілі ping окремими станами дебаунсингу; типи подій `LATENCY` і `LOSS`, перший стабільний стан «норма» без події.
- Кожна подія проходить через `MainWindow._on_event()` → `_notify_tray()`. Рішення ухвалює `NotificationPolicy` (`core/notify_policy.py`) за блоком `notifications`: режим категорії (`popup` / `log` / `off`), тихі години, `notify_only_unknown_devices` для подій про пристрої. Ключ `sound` вибирає звук: `deadzone` / `windows` / `off`. `off` — подія не пишеться навіть у журнал.
- Трей: меню «Відкрити / Пауза / Вихід» (`show_from_tray`, `toggle_pause`, `quit_app`); `close_to_tray` перетворює закриття вікна на приховування. Автозапуск — `core/autostart.py` (`HKCU\...\Run`, `--minimized`, лише для exe; враховує вимкнення у Windows — `StartupApproved`).
- Для нового пристрою з приватною MAC `NetworkGraph.possible_match()` шукає офлайн-вузол з тим самим ім'ям і типом; збіг потрапляє в опис події (`ev_device_new_hint`), без злиття вузлів.

## Граф і аналіз

`NetworkGraph` тримає `networkx.DiGraph` і словники `Node`/`Link`. Вузли: MAC для LAN, `hop:<ip>`, `internet`. Зв'язки шлюз → пристрій без підтвердження роутером позначаються як припущені.

Перевизначення користувача (`DeviceOverride`: назва, тип, нотатки, довіра) зберігаються в таблиці `device_overrides` за MAC. Граф тримає два набори вузлів: «сирі» (`_raw_nodes`, дані сканера) і показані (`_nodes`, з накладеним `_apply_override`). У таблицю `nodes` пишеться лише сирий вузол (`get_node_for_storage()`), тому скасування перевизначення повертає виявлені тип і назву і після перезапуску. Пріоритет: користувач → mDNS/UPnP → `classify_node` → OUI. API: `set_overrides`, `set_custom_name`, `set_custom_type`, `set_notes`, `set_trusted`, `mark_all_known_as_trusted`, `is_trusted`, `possible_match`.

`RecommendationEngine` визначає: перевантажені канали з оцінкою паралельного каналу, вузьке місце до інтернету (max-flow/min-cut), точки відмови (articulation points), найзавантаженіші транзитні вузли; режим «Що, якби» (кнопка «Тест») перераховує ємність і навантаження. `alternative_paths()` (0.4.5) — у панелі деталей вузла й у пораді про резервний канал, коли маршрут від шлюзу до інтернету один. «Що, якби» з вузлами (0.4.5): `add_virtual_node()` / `clear_virtual()` — уявні вузли `whatif:N` і канали `is_virtual`, збережені в таблиці `virtual_nodes` (у таблиці пристроїв і звітах їх немає), порівняння `network_summary()` до / після. Функція `bridges()` у графі є, але в рекомендаціях ще не використовується.

## Анімація топології

`PacketBus` приймає події пакетів (не більше 300/с) лише коли вкладка топології видима. `TopologyTab` проріджує їх за відсотком зі слайдера; режим «Авто» підбирає відсоток, щоб схема малювалась близько 45 кадрів/с.

## GUI

- `gui/cards.py` — спільні картка й перемикач сторінок «Налаштування» та «Рекомендації» (0.7.0).
- `DashboardTab` — KPI, джерело ПК / WAN / окремий пристрій (0.7.0), період (зокрема довільний), п'ять графіків у вікнах.
- `TopologyTab` — сцена, деталі вузла, розміщення (зберігаються в `data/layouts.json`), анімація.
- `DevicesTab` — таблиця пристроїв LAN (`QAbstractTableModel` + `QSortFilterProxyModel`), пошук, фільтри, редагування (`DeviceEditDialog`), масове «Позначити всі як свої» з підтвердженням; оновлюється лише поки видима. Список незнайомих (`UnknownList`) і сторінка пристрою (`gui/device_page.py`, дані — `analysis/device_stats.py`) показуються замість таблиці (0.7.0).
- `EventsTab` — журнал за 30 днів.
- `RecommendationsTab` — аналіз, «Що, якби» (канал на вузькому місці, уявний вузол через `gui/what_if_dialog.py`, прибрати уявні вузли; сигнал `graph_changed` перемальовує топологію), експорт звіту, довідкові поради.
- `DashboardTab` — вікна графіків «Топ пристроїв за трафіком» (`_TopDevicesChart`) і «Трафік за протоколами» (`_ProtocolChart`) (0.4.6, типово приховані); вікно «Сигнал Wi-Fi цього ПК» (0.5.0).
- Підказки (0.5.0): `gui/hints.py` — звичайні спливаючі підказки вимкнено, пояснення значень і кнопок показуються лише з затиснутим лівим Ctrl; `gui/scrollbars.py` — єдиний вигляд смуг прокрутки; `gui/titlebar.py` — колір заголовка вікон; `gui/wheel_guard.py` — коліщатко не змінює полів у всій програмі.
- Рядка стану внизу вікна немає (0.4.5): `MainWindow._lbl_status` (`_StatusLog`) пише повідомлення програми в журнал як системні події.
- `SettingsTab` — сторінка налаштувань (кнопка ⚙), зберігає лише змінені значення, має скидання; блок «Зв'язатися з розробником» відкриває `gui/feedback_dialog.py` (0.6.0 beta): лист на `core/feedback.SUPPORT_EMAIL` через mailto: або Gmail, технічні відомості (`Diagnostics`) за згодою і без IP / MAC (`scrub`), програма сама нічого не надсилає.
- `SetupScreen` — екран першого запуску: мова (перемикач із повзунком), 16 мов-заглушок, пакети на топології.
- `LoadingScreen` — анімований екран завантаження.
- Навігація — виїзне меню (`SideMenu`).

## Розумний аналіз (0.5.0)

- `Database.aggregate_hours()` (через 10 с після старту й раз на годину) згортає повні години метрик у `metric_hourly`; сирі метрики зберігаються 7 діб.
- `core/baseline.py`: `Baseline.usual()` — медіана й верхня межа для години доби (день тижня, якщо є 3+ зразки) за 28 діб, `max(p95, медіана + поріг, 1.5·медіана)`; `AnomalyDetector` — `anomaly_samples` вимірів поспіль, подія `ANOMALY` (категорія сповіщень `anomaly`), повтор лише після повернення в норму.
- `analysis/forecast.py`: `numpy.polyfit` по добових максимумах завантаження WAN (7+ діб, прогноз до 2 років).
- `RecommendationEngine.insight_providers` — поради про Wi-Fi (`collectors/wifi.recommend`), DNS (`collectors/dns_check.recommend`) і прогноз; потрапляють і в експортовані звіти, місячний звіт містить розділ прогнозу.
- Новий пристрій у нічні години (23:00–07:00 або тихі) — подія WARNING `ev_device_new_night`.

## Сховище

Таблиці `nodes`, `links`, `metrics`, `events`, `device_overrides`, `presence`, `data_usage` (байти мобільних даних за добу на лімітному з'єднанні), `client_traffic` (байти кожного клієнта роутера за годину, 0.4.6), `metric_hourly` (погодинні медіана / p95 / максимум метрик для базової лінії, 90 діб, 0.5.0), `virtual_nodes` (уявні вузли «Що, якби», 0.7.0); індекси метрик `(id, ts)` і presence `(node_id, start_ts)`, `(end_ts)`; WAL, `synchronous=NORMAL`. Метрики зберігаються 7 діб, події — 30 діб, закриті інтервали presence — `presence_retention_days` (90).

Схема версіонується через `PRAGMA user_version` (`_SCHEMA_VERSION = 5`); `Database._migrate()` послідовно викликає `_migrate_to_v2()` (власна назва з `nodes.extra` → `device_overrides`) і `_migrate_to_v3()` (прибирає з `nodes` перевизначення, записані туди до виправлення 0.4.3); v4 — таблиці `presence` і `data_usage` із DDL; v5 — `_migrate_to_v5()`, стовпці стеження в `device_overrides`, і таблиця `virtual_nodes` із DDL. Журнал подій: `get_events`, `count_events(since, until)` (кількість за рівнями — підказки дашборду), `delete_events()` (кнопка з підтвердженням); `metric_summary` повертає й середні rx/tx.

`presence` — інтервали онлайн: `update_presence(online_ids)` після кожного LAN-скану, `close_presence()` на паузі й виході, `close_dangling_presence()` при відкритті (кінець — `nodes.last_seen`). `presence_seconds(since, until)` обрізає інтервали межами проміжку; на ньому побудовані колонка «Онлайн за 7 днів» (`DevicesTab`) і звіт за період (`build_period_report`, `export_period_html` з вбудованим SVG, `export_period_csv`).

Офлайн-дані: `netops/assets/data/apple_models.json` — торгові назви моделей Apple (`core/model_names.py`), входять у збірку. Звуки сповіщень — `netops/assets/sounds/*.wav` (синтезовані для проєкту), теж у збірці.

Збірка: `DeadZone.spec` (PyInstaller, onedir) → `dist/Dead Zone/` з `Dead Zone.exe` і `_internal`; версія у властивостях exe — з `netops.__version__`. Інсталятор — `installer/DeadZone.iss` (Inno Setup, для поточного користувача).

## Конфігурація, пакування й версія

`Settings` поєднує значення за замовчуванням із `config/settings.json`; секрети — Windows Credential Manager через `config/secret_store.py` (`KeyringStore`, служба `DeadZone`), запасний варіант — `config/secrets.json`, який при першому запуску переноситься в диспетчер і видаляється. `reset_to_defaults()` повертає значення за замовчуванням і SNMP community `public`; `setup_completed` визначає, чи показувати екран першого запуску. Для EXE у `dist` корінь проєкту шукається в батьківській папці. Версія — `netops.__version__`. Збірка: `DeadZone.spec` і `dist/build_exe.bat`.

## Стек

Python 3.12+, PySide6, pyqtgraph, NumPy, psutil, requests, zeroconf, scapy, pysnmp, NetworkX, SciPy, SQLite, gettext, keyring (секрети), cryptography (вхід TP-Link), winrt-Windows.Networking.Connectivity (лімітне з'єднання); iperf3 — необов'язкова зовнішня програма; pytest і pytest-httpserver для тестів, PyInstaller для пакування.
