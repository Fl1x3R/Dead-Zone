# Архітектура Dead Zone 0.4.0

## Призначення документа

Короткий опис фактичної реалізації версії 0.4.0. Пояснення для початківців — у [`TECHNICAL_GUIDE_UK.md`](TECHNICAL_GUIDE_UK.md), команди — у [`COMMANDS.md`](COMMANDS.md).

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
| Переклад | `netops/i18n.py`, `netops/locale/` | gettext: українська та англійська |
| Збір | `netops/collectors/` | Опитування ОС, мережі та роутера у фонових потоках |
| Контракти | `core/models.py`, `core/labels.py`, `core/messages.py` | Моделі, підписи для показу, повідомлення подій як «код + параметри» |
| Події пакетів | `core/packet_bus.py` | Потік подій «пакет» для анімації |
| Збереження | `core/database.py` | SQLite-схема, CRUD, агрегація, очищення |
| Правила | `core/event_engine.py` | Пороги навантаження та debounce |
| Аналіз | `analysis/graph.py`, `recommendations.py`, `report.py` | Граф, min-cut, рекомендації, CSV/HTML |
| Конфігурація | `config/settings.py` | Параметри та локальні секрети |

Колектори не звертаються до віджетів: результати передаються Qt-сигналами.

## Старт і життєвий цикл

1. `run.py` викликає `netops.__main__.main()`.
2. `main()` створює `QApplication`, бере мову з налаштувань і показує екран завантаження.
3. `MainWindow` відкриває `Database`, відновлює граф із БД, створює колектори, сторінки й `EventEngine`.
4. Запускаються колектори трафіку, ping, LAN scan, traceroute, за налаштуваннями — клієнтів роутера, speedtest і захоплення пакетів; зонд роутера — якщо визначено шлюз.
5. `maybe_show_setup_screen()` при першому запуску (або після скидання) кладе `SetupScreen` поверх вмісту вікна ще під екраном завантаження.
6. `closeEvent()` зупиняє потоки, закриває вікна графіків і БД, зберігає параметри.

## Колектори

| Колектор | Що дає | Примітки |
| --- | --- | --- |
| `InterfaceCollector` | rx/tx біт/с, швидкість адаптера | `(Δbytes × 8) / Δt`; віртуальні адаптери відсіюються |
| `PingCollector` | RTT, jitter (RFC 3550), втрати | шлюз, `1.1.1.1`, `8.8.8.8` |
| `LanScanCollector` | вузли LAN | SendARP, mDNS, SSDP, NetBIOS, порти, TTL, HTTP/SSH, DNS роутера |
| `TracerouteCollector` | шляхи до 2 цілей | ASN/країна хопів, подвійний NAT |
| `RouterProbe` + колектор | WAN-лічильники | SNMP → UPnP IGD → HTTP API |
| `RouterClientsCollector` | клієнти й порти | лише якщо SNMP увімкнено на роутері |
| `SpeedtestCollector` | ємність WAN | тестове завантаження раз на годину |
| `PacketCaptureCollector` | заголовки пакетів ПК | scapy + Npcap; пауза, коли топологію закрито |

## Події та сповіщення

- Результат LAN-скану створює події про новий, зниклий і повернений пристрій. Вузол стає «офлайн» після 3 пропущених сканів.
- `EventEngine.check_link()` викликається для каналу «шлюз → цей ПК» (за найзайнятішим адаптером) і для WAN (за лічильниками роутера): пороги 70/90 %, debounce `debounce_n`.
- Опис події зберігається як `msg:{код, параметри}` і перекладається під час показу; старі українські записи також розпізнаються.
- Попередження й критичні події показуються в рядку стану та системним сповіщенням Windows.

## Граф і аналіз

`NetworkGraph` тримає `networkx.DiGraph` і словники `Node`/`Link`. Вузли: MAC для LAN, `hop:<ip>`, `internet`. Зв'язки шлюз → пристрій без підтвердження роутером позначаються як припущені.

`RecommendationEngine` визначає: перевантажені канали з оцінкою паралельного каналу, вузьке місце до інтернету (max-flow/min-cut), точки відмови (articulation points), найзавантаженіші транзитні вузли; режим «Що, якби» перераховує ємність і навантаження. Функції `bridges()` та `alternative_paths()` у графі є, але в рекомендаціях ще не використовуються.

## Анімація топології

`PacketBus` приймає події пакетів (не більше 300/с) лише коли вкладка топології видима. `TopologyTab` проріджує їх за відсотком зі слайдера; режим «Авто» підбирає відсоток, щоб схема малювалась близько 45 кадрів/с.

## GUI

- `DashboardTab` — KPI, джерело ПК/WAN, період (зокрема довільний), п'ять графіків у вікнах.
- `TopologyTab` — сцена, деталі вузла, розміщення (зберігаються в `data/layouts.json`), анімація.
- `EventsTab` — журнал за 30 днів.
- `RecommendationsTab` — аналіз, «Що, якби», експорт звіту, довідкові поради.
- `SettingsTab` — сторінка налаштувань (кнопка ⚙), зберігає лише змінені значення, має скидання.
- `SetupScreen` — екран першого запуску: мова (морф-перехід), 16 мов-заглушок, пакети на топології.
- `LoadingScreen` — анімований екран завантаження.
- Навігація — виїзне меню (`SideMenu`).

## Сховище

Таблиці `nodes`, `links`, `metrics`, `events`; індекс метрик за `(id, ts)`; WAL, `synchronous=NORMAL`. Метрики зберігаються 7 діб, події — 30 діб.

## Конфігурація, пакування й версія

`Settings` поєднує значення за замовчуванням із `config/settings.json`; секрети — `config/secrets.json`. `reset_to_defaults()` повертає значення за замовчуванням і SNMP community `public`; `setup_completed` визначає, чи показувати екран першого запуску. Для EXE у `dist` корінь проєкту шукається в батьківській папці. Версія — `netops.__version__`. Збірка: `DeadZone.spec` і `dist/build_exe.bat`.

## Стек

Python 3.12+, PySide6, pyqtgraph, NumPy, psutil, requests, zeroconf, scapy, pysnmp, NetworkX, SciPy, SQLite, gettext; pytest для тестів, PyInstaller для пакування.
