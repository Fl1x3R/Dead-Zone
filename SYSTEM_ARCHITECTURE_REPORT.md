# 📑 Звіт: Архітектура, функціональні можливості та реалізація програмного комплексу «Dead Zone»

> **Проєкт:** Dead Zone *(у вихідному ТЗ використовувалася первинна робоча назва «NetOps Dashboard»)*  
> **Цільова платформа:** Windows 10/11 (Python 3.11+, PySide6)  
> **Тип системи:** Десктопний програмний комплекс моніторингу та аналізу комп'ютерної мережі в реальному часі  
> **Версія системи:** 0.3.4 beta (Тиждень 3: реалізація потребує польового проходження тест-плану)
> **Виконуваний файл:** `dist/Dead Zone.exe` (автономна збірка PyInstaller)

---

## 1. Загальний огляд та мета системи

**Dead Zone** — це локальний десктопний програмний комплекс, призначений для безперервного моніторингу, діагностики, візуалізації топології та інтелектуального аналізу домашньої або малої офісної мережі (SOHO).

### Для кого і для чого створена система:
У типовому домашньому середовищі користувач має доступ лише до власного комп'ютера та вебінтерфейсу роутера, але не має доступу до обладнання інтернет-провайдера (ISP) чи керованих комутаторів рівня L2/L3. Коли виникають затримки в іграх, зависання відеоконференцій або просідання швидкості, звичайному користувачеві важко зрозуміти першопричину:
- Чи це перевантажений Wi-Fi канал у квартирі?
- Чи це локальний комп'ютер завантажує оновлення?
- Чи проблема на боці роутера (вузьке місце або перевантаження WAN)?
- Чи це провайдер має високий RTT або втрати пакетів на зовнішніх вузлах?

**Dead Zone** покликаний усунути цю невизначеність: у реальному часі збирати телеметрію, будувати граф з'єднань, фіксувати аномалії та пропонувати користувачеві обґрунтовані рекомендації щодо оптимізації мережі.

---

## 2. Як зараз працює програма (End-to-End життєвий цикл)

### 2.1 Точка входу та запуск застосунку
1. Запуск починається з файлу [run.py](file:///e:/project/Dead%20Zone/run.py) (або через модуль `python -m netops`), який викликає функцію `main()` у [netops/__main__.py](file:///e:/project/Dead%20Zone/netops/__main__.py).
2. Ініціалізується екземпляр `QApplication`, налаштовуються метадані застосунку.
3. Створюється екземпляр головного вікна [MainWindow](file:///e:/project/Dead%20Zone/netops/gui/main_window.py).

### 2.2 Ініціалізація внутрішніх підсистем
Під час створення [MainWindow](file:///e:/project/Dead%20Zone/netops/gui/main_window.py):
1. **Конфігурація ([Settings](file:///e:/project/Dead%20Zone/netops/config/settings.py)):** Зчитуються загальні параметри з `config/settings.json` та конфіденційні облікові дані з `config/secrets.json`.
2. **База даних ([Database](file:///e:/project/Dead%20Zone/netops/core/database.py)):** Відкривається файл SQLite-бази `data/netops.db`. Автоматично перевіряється та застосовується DDL-схема з режимом `PRAGMA journal_mode = WAL;` та створюються необхідні індекси.
3. **Графова модель ([NetworkGraph](file:///e:/project/Dead%20Zone/netops/analysis/graph.py)):** Ініціалізується структура спрямованого графа на базі бібліотеки `networkx.DiGraph`.
4. **Движок подій ([EventEngine](file:///e:/project/Dead%20Zone/netops/core/event_engine.py)):** Підключається callback для збереження згенерованих подій у БД та передачі їх у графічний інтерфейс.
5. **Колектори телеметрії ([InterfaceCollector](file:///e:/project/Dead%20Zone/netops/collectors/interfaces.py), [PingCollector](file:///e:/project/Dead%20Zone/netops/collectors/ping.py)):** Створюються незалежні фонові потоки збору даних.

### 2.3 Конвеєр даних у реальному часі (Data Pipeline)

```mermaid
flowchart TD
    subgraph Background_Threads ["Фонові потоки (QThread)"]
        IC["InterfaceCollector\n(psutil лічильники фізичних адаптерів ПК)"]
        PC["PingCollector\n(мульти-пінг: Шлюз, DNS, 8.8.8.8 + RFC 3550 Jitter)"]
        RP["RouterProbe / UpnpCollector\n(SOAP / WAN лічильники роутера)"]
        LS["LanScanCollector\n(ping-sweep + ARP + OUI + DNS, кожні 60 с)"]
        TR["TracerouteCollector\n(tracert -d, кожні 5 хв)"]
    end

    subgraph Qt_Bus ["Шина повідомлень (Qt Signals / Slots)"]
        sig1["data_ready(metrics_dict)"]
        sig2["data_ready(Metric)"]
        sig3["devices_found(list[Node])"]
        sig4["hops_ready(list[Node])"]
    end

    subgraph UI_Layer ["Головний потік GUI (PySide6)"]
        MW["MainWindow"]
        DT["DashboardTab\n(6 KPI карток avg/max + повнорозмірні графіки pyqtgraph)"]
        TT["TopologyTab\n(QGraphicsScene + NodeItem/EdgeItem + NodeDetailPanel)"]
        ET["EventsTab\n(Журнал подій)"]
    end

    subgraph Core_Services ["Ядро та аналітика"]
        EE["EventEngine\n(Дебаунсинг N=3, пороги 70%/90%)"]
        NG["NetworkGraph\n(networkx.DiGraph + build_topology_from_lan/hops)"]
    end

    subgraph Storage ["Сховище даних"]
        DB[("SQLite (netops.db)\nPRAGMA journal_mode=WAL")]
    end

    IC -->|сигнал| sig1
    PC -->|сигнал| sig2
    RP -->|сигнал| sig2
    LS -->|сигнал| sig3
    TR -->|сигнал| sig4

    sig1 --> DT
    sig2 --> DT
    sig3 --> MW
    sig4 --> MW

    MW -->|build_topology_from_lan| NG
    MW -->|build_topology_from_hops| NG
    MW -->|on_devices_found| TT
    MW -->|on_hops_found| TT

    DT --> DB
    DT --> EE
    EE -->|настала подія| ET
    EE -->|настала подія| DB
```

1. **Збір (Кожні 1.0 с):** Кожен колектор працює у власному циклі `QThread.run()`. Він спить через `self.msleep()`, робить періодичний замір, обчислює похідні величини (швидкість у бітах/с або затримку в мс) і емітує Qt-сигнал `data_ready`.
2. **Передача без блокування:** Сигнали переходять між потоками потокобезпечно (механізм `QueuedConnection` у Qt).
3. **Обробка в GUI:** Слот [DashboardTab.on_iface_metrics](file:///e:/project/Dead%20Zone/netops/gui/dashboard.py) підсумовує загальний трафік, конвертує його в зрозумілі одиниці (біт/с, Кбіт/с, Мбіт/с, Гбіт/с), оновлює цифри на 6 KPI-картках та додає точку у кільцевий буфер `deque(maxlen=120)` динамічних графіків `pyqtgraph`.
4. **Асинхронний запис у БД:** Зібрані метрики та події персистентно зберігаються в таблицях `metrics` та `events`.

---

## 3. Що програма вміє та яким чином це реалізовано

Нижче наведено детальний огляд діючого функціоналу системи та механізмів його реалізації.

### 3.1. Збір метрик локального ПК ([InterfaceCollector](file:///e:/project/Dead%20Zone/netops/collectors/interfaces.py))
* **Що робить:** Вимірює швидкість прийому (Rx) та передавання (Tx) даних для фізичних мережевих адаптерів (Ethernet, Wi-Fi) окремо та в сумі, ігноруючи віртуальні та тунельні інтерфейси.
* **Яким чином:**
  * Використовує бібліотеку `psutil.net_io_counters(pernic=True)`.
  * **Фільтрація віртуальних адаптерів:** Відсікає віртуальні карти (Radmin VPN, Hyper-V vEthernet, VMware, VirtualBox, Docker, WSL, Bluetooth) за ключовими словами та типами інтерфейсів.
  * **Визначення швидкості з'єднання (Link Speed):** Зчитує `psutil.net_if_stats()` для встановлення апаратної пропускної здатності лінка (100 Мбіт/с, 1 Гбіт/с тощо).
  * При кожному циклі порівнює поточні байти `bytes_recv` / `bytes_sent` із показниками попередньої ітерації:
    $$\text{Rate (bps)} = \frac{(\text{bytes}_{\text{current}} - \text{bytes}_{\text{prev}}) \times 8}{\Delta t}$$
  * Генерує словник строго типізованих об'єктів [Metric](file:///e:/project/Dead%20Zone/netops/core/models.py).

### 3.2. Вимірювання затримок та стабільності каналу ([PingCollector](file:///e:/project/Dead%20Zone/netops/collectors/ping.py))
* **Що робить:** Здійснює паралельний періодичний моніторинг трьох ключових опорних точок мережі:
  1. **Шлюз за замовчуванням (Default Gateway, наприклад `192.168.0.1`):** Фіксує якість локального лінка (кабель / Wi-Fi у квартирі).
  2. **DNS-сервер (Cloudflare `1.1.1.1`):** Фіксує стабільність вузла резолвінгу імен.
  3. **Зовнішній вузол Інтернету (Google DNS `8.8.8.8`):** Фіксує загальний стан магістрального каналу провайдера.
* **Яким чином:**
  * **Точна детекція шлюзу:** Метод `_detect_physical_gateway()` знаходить реальний фізичний IP шлюзу, ігноруючи сторонні VPN-адаптери (наприклад, Radmin `26.x.x.x`).
  * **Розрахунок джитеру (RFC 3550):** Обчислює статистичну варіацію затримок між пакетами за стандартом RFC 3550:
    $$J(i) = J(i-1) + \frac{|D(i-1, i)| - J(i-1)}{16}$$
  * **Двомовний regex-парсер:** Надійно зчитує вивід системної утиліти `ping` для Windows як з англійською локаллю ("Average = Xms", "loss"), так і з українською ("Середнє = Xмс", "втрат").
  * Вікна консолі приховані завдяки прапорцю `creationflags = subprocess.CREATE_NO_WINDOW`.

### 3.3. Інтелектуальний зонд роутера ([RouterProbe](file:///e:/project/Dead%20Zone/netops/collectors/router/probe.py))
* **Що робить:** Автоматично і без втручання користувача визначає, який саме протокол підтримує домашній роутер для віддачі лічильників WAN-трафіку (SNMP, UPnP IGD або HTTP API).
* **Яким чином (Каскадний підхід):**
  1. **Крок 1: SNMP-зонд ([SnmpCollector](file:///e:/project/Dead%20Zone/netops/collectors/router/snmp.py)):** Робить асинхронний запит `pysnmp` v3 hlapi до OID `sysDescr` (`1.3.6.1.2.1.1.1.0`) за вказаним community (за замовчуванням `public`).
  2. **Крок 2: UPnP IGD зонд ([UpnpCollector](file:///e:/project/Dead%20Zone/netops/collectors/router/upnp.py)):** Надсилає UDP Multicast M-SEARCH запит на `239.255.255.250:1900` з пошуком сервісу `InternetGatewayDevice`. Отримавши XML-опис, знаходить URL сервісу `WANCommonInterfaceConfig:1` та надсилає SOAP-запити дій `GetTotalBytesReceived` і `GetTotalBytesSent`.
  3. **Крок 3: HTTP API зонд ([HttpApiCollector](file:///e:/project/Dead%20Zone/netops/collectors/router/http_api.py)):** Перевіряє типові сигнатури та endpoints відомих роутерів (Keenetic OS `/rci/`, ASUS Merlin `/appGet.cgi`, OpenWrt LuCI JSON-RPC, веб-сесії TP-Link).
  4. Метод `make_collector()` автоматично інстанціює відповідний колектор на основі знайденого протоколу.

### 3.4. Рушій подій та захист від брязкоту ([EventEngine](file:///e:/project/Dead%20Zone/netops/core/event_engine.py))
* **Що робить:** Аналізує завантаженість каналів зв'язку та стани вузлів мережі. Генерує події рівнів `INFO`, `WARNING`, `CRITICAL`.
* **Яким чином:**
  * Порівнює утилізацію каналу з налаштованими порогами: поріг попередження `warn_pct = 70.0%`, критичний поріг `crit_pct = 90.0%`.
  * **Захист від брязкоту (Debounce Algorithm):** Мережевий трафік має імпульсний характер (bursts). Щоб не спамити сповіщеннями при кожному короткочасному стрибку швидкості, подія генерується лише тоді, коли перевищення фіксується $N$ разів поспіль (за замовчуванням $N = 3$). Повторне сповіщення формується тільки у разі зміни рівня стану (наприклад, з WARNING на CRITICAL або при поверненні в OK).

### 3.5. Сховище телеметрії на SQLite ([Database](file:///e:/project/Dead%20Zone/netops/core/database.py))
* **Що робить:** Зберігає вузли, канали, історичні метрики та журнал подій.
* **Яким чином:**
  * Працює в режимі високої продуктивності: `PRAGMA journal_mode = WAL` (Write-Ahead Logging) і `PRAGMA foreign_keys = ON`.
  * Складається з 4-х нормалізованих таблиць:
    * `nodes` — пристрої мережі (тип, IP, MAC, vendor, hostname, статус).
    * `links` — канали з'єднання (джерело, призначення, тип, ємність, поточні швидкості).
    * `metrics` — часовий ряд вимірів (id, timestamp, rx_bps, tx_bps, rtt_ms, jitter_ms, loss_pct).
    * `events` — системні та користувацькі сповіщення.
  * Має композитні індекси `idx_metrics_id_ts` та `idx_events_ts` для швидких вибірок графіків.
  * Вбудована політика ротації даних: автоматичне видалення метрик, старіших за 7 діб, та подій, старіших за 30 діб (`cleanup_old_data`).

### 3.6. Сучасний десктопний GUI ([PySide6 GUI](file:///e:/project/Dead%20Zone/netops/gui/))
* **Що робить:** Забезпечує інтерактивну візуалізацію даних у темній колірній гамі з високою частотою кадрів.
* **Складові інтерфейсу:**
  * **Головна панель:** Відображення статусу роутера, кнопка запуску асинхронного фонового зондування `_ProbeThread`, системний годинник та статусний рядок.
  * **Вкладка «Дашборд» ([DashboardTab](file:///e:/project/Dead%20Zone/netops/gui/dashboard.py)):**
    * **6 ключових KPI-карток:** Швидкість завантаження (Прийом), Швидкість відвантаження (Передача), Затримка (RTT), Варіація затримки (Джитер), Відсоток втрат (Packet Loss) та Кількість пристроїв. Картки підтримують динамічне відображення поточного, середнього (avg) та максимального (max) значень.
    * **Повнорозмірні графіки на базі `pyqtgraph`:**
      1. Графік динаміки трафіку (Rx/Tx) з автоматичним масштабуванням одиниць (біт/с, Кбіт/с, Мбіт/с, Гбіт/с).
      2. Графік затримок (RTT) з роздільними кривими для шлюзу, DNS та зовнішнього інтернету.
      3. Графік втрат пакетів (Loss %).
    * **Перемикач джерела трафіку:** Дозволяє вибирати між лічильниками локального адаптера ПК («🖥 Локальний ПК») та лічильниками загального WAN-каналу роутера («🌐 WAN роутера»).
  * **Вкладка «Топологія» ([TopologyTab](file:///e:/project/Dead%20Zone/netops/gui/topology.py)):** Повноцінна інтерактивна схема мережі на `QGraphicsScene` (реалізовано на Тижні 3):
    - **Вузли (`NodeItem`):** Кольоровий кружок з градієнтом + іконка типу вузла + підпис (IP / hostname). Підтримка перетягування, hover-ефект (масштаб 1.15x), кліку для відображення деталей.
    - **Ребра (`EdgeItem`):** Лінія між вузлами з підписом пропускної здатності та % навантаження, кольорова індикація (зелений/жовтий/червоний).
    - **Автоматичне ієрархічне розміщення:** Інтернет → Хопи → Роутер → LAN-пристрої (4 яруси зверху-вниз).
    - **Бічна панель деталей (`NodeDetailPanel`):** При кліку на вузол відображає тип, стан, IP, MAC, виробника, hostname, RTT хопу та час останньої активності.
    - **Масштабування коліщатком** та панорамування (ScrollHandDrag).
    - **Кнопки тулбара:** «⊡ Вписати», «≡ Розмістити», «↺ Оновити».
  * **Вкладка «Події» ([EventsTab](file:///e:/project/Dead%20Zone/netops/gui/events.py)):** Таблиця журналу подій з кольоровим виділенням рівнів тривоги та можливістю фільтрації.
  * **Вкладка «Рекомендації» ([RecommendationsTab](file:///e:/project/Dead%20Zone/netops/gui/recommendations.py)):** Інтерфейс інтелектуальних рекомендацій щодо оптимізації мережі та виявлення вузьких місць.

---

## 4. Чому саме таким чином? (Архітектурні та інженерні рішення)

При проектуванні системи кожне технічне рішення приймалося на основі конкретних вимог, обмежень платформи та інженерних компромісів.

| Рішення | Обраний підхід | Альтернатива (чому відхилено) | Технічне та практичне обґрунтування |
|---|---|---|---|
| **Форм-фактор застосунку** | Десктоп (PySide6 / Qt) | Веб-застосунок (React + Node / Django) | Десктоп має прямий доступ до системних сокетів ОС Windows, ICMP-пінгу, `psutil`, UPnP SSDP multicast та локальної SQLite без потреби налаштування вебсерверів, відкриття портів чи передачі паролів роутера у хмару/браузер. |
| **Багатопотоковість** | `QThread` + Qt Сигнали/Слоти | Асинхронний `asyncio` у головному потоці або `threading` без сигналів | Мережеві запити (`subprocess.run`, очікування сокетів UPnP/SNMP) мають блокуючий характер I/O. Виконання їх у головному потоці призвело б до «зависання» GUI. Сигнали/слоти Qt гарантують потокобезпечну передачу даних без складних блокувань `threading.Lock` на рівні UI. |
| **Спосіб моніторингу трафіку** | Ненав'язливий опис (Polling лічильників) | Перехоплення чужого трафіку (ARP Spoofing / Scapy sniffing) | ARP Spoofing — агресивна атака типу Man-in-the-Middle, яка вимагає прав адміністратора (Npcap), дестабілізує домашню мережу, ріже пропускну здатність роутера і блокується антивірусами. Зчитування лічильників роутера є 100% легальним, безпечним і не навантажує мережу. |
| **Каскад зондування роутера** | SNMP $\to$ UPnP $\to$ HTTP API | Жорстко заданий один протокол | Більшість домашніх роутерів (D-Link, TP-Link, Tenda) мають вимкнений SNMP з коробки. Проте в 95% випадків увімкнений UPnP IGD. Каскад дозволяє застосунку самостійно адаптуватися до моделі роутера користувача без ручного налаштування конфігів. |
| **Режим SQLite WAL** | `PRAGMA journal_mode = WAL` | Стандартний режим відкатного журналу (DELETE/TRUNCATE) | У класичному режимі SQLite блокує весь файл на читання під час запису. Оскільки колектори щосекунди записують пачки метрик, а інтерфейс одночасно зчитує історію подій, виникала б помилка `sqlite3.OperationalError: database is locked`. Режим WAL забезпечує одночасну роботу читачів і письменників. |
| **Дебаунсинг $N=3$ у подіях** | Лічильник станів `_ObjectState` | Миттєве сповіщення при кожному вимірі | Мережа за своєю природою пульсує. Відкриття однієї важкої веб-сторінки завантажує канал на 100% на 0.5 секунди. Без дебаунсингу користувач отримував би безперервний потік фальшивих тривог (alarm fatigue). |
| **Управління секретами** | Розділення `settings.json` та `secrets.json` | Збереження паролів у коді або єдиному файлі | Файл `secrets.json` внесено у `.gitignore`. Це гарантує, що при публікації репозиторію на GitHub паролі від адмінки роутера користувача випадково не потраплять у відкритий доступ. |

---

## 5. Як реалізовано код: модульна архітектура та її переваги

Проєкт побудовано за принципами **чистої модульної архітектури** з чітким розділенням зон відповідальності (Separation of Concerns).

```
Dead Zone/
├── run.py                 # Альтернативна точка швидкого запуску
├── DeadZone.spec          # Специфікація автономної збірки PyInstaller
├── COMMANDS.md            # Довідник усіх команд запуску, збирання, тестування
├── requirements.txt       # Залежності Python
├── netops/                # [ОСНОВНИЙ ПАКЕТ ЗАСТОСУНКУ]
│   ├── __main__.py        # Точка входу: QApplication("Dead Zone")
│   ├── core/              # [ЯДРО] Моделі даних, БД, бізнес-правила (без UI)
│   │   ├── models.py      # Доменні датакласи: Node, Link, Metric, Event
│   │   ├── database.py    # SQLite DDL, CRUD, агрегація, індекси, WAL
│   │   └── event_engine.py# Аналіз порогів 70%/90%, дебаунсинг N=3
│   ├── collectors/        # [ДЖЕРЕЛА ТЕЛЕМЕТРІЇ] Незалежні фонові QThread-робітники
│   │   ├── base.py        # Базовий клас BaseCollector (QThread)
│   │   ├── interfaces.py  # Фізичні адаптери ПК (psutil, фільтрація віртуальних)
│   │   ├── ping.py        # Мульти-пінг: шлюз, DNS, інтернет + RFC 3550 джитер
│   │   ├── lan_scan.py    # ⭐ НОВИЙ: ARP-скан + ping-sweep + OUI-таблиця + DNS-резолв
│   │   ├── traceroute.py  # ⭐ НОВИЙ: tracert-парсер, побудова ланцюжка хопів
│   │   ├── speedtest.py   # Каркас Speedtest (Тиждень 6)
│   │   └── router/        # Підсистема взаємодії з роутером
│   │       ├── probe.py   # Авто-зонд (RouterProbe, ProbeResult)
│   │       ├── snmp.py    # Колектор SNMP v2c (pysnmp)
│   │       ├── upnp.py    # Колектор UPnP IGD SOAP (лічильники WAN)
│   │       └── http_api.py# Колектор HTTP REST / Web-парсинг
│   ├── analysis/          # [АНАЛІТИКА ТА ГРАФИ]
│   │   ├── graph.py       # ⭐ РОЗШИРЕНО: build_topology_from_lan/hops, аналіз AP/bridges
│   │   └── recommendations.py # Генератор рекомендацій
│   ├── config/            # [КОНФІГУРАЦІЯ]
│   │   └── settings.py    # Синглтон налаштувань (settings.json + secrets.json)
│   └── gui/               # [ПРЕДСТАВЛЕННЯ] Графічний інтерфейс PySide6
│       ├── main_window.py # ⭐ РОЗШИРЕНО: LanScanCollector + TracerouteCollector + події
│       ├── dashboard.py   # Вкладка Дашборд: 6 KPI + графіки pyqtgraph
│       ├── topology.py    # ⭐ РОЗШИРЕНО: повна QGraphicsScene (NodeItem, EdgeItem, панель)
│       ├── events.py      # Вкладка таблиці журналу подій
│       └── recommendations.py # Вкладка відображення рекомендацій
├── tests/                 # [НАБІР АВТОМАТИЗОВАНИХ ТЕСТІВ — 169 ТЕСТІВ]
│   ├── test_models.py              # 13 тестів моделей даних та утилізації лінків
│   ├── test_database.py            # 13 тестів SQLite CRUD, WAL та очищення
│   ├── test_event_engine.py        #  9 тестів дебаунсингу N=3 та порогів
│   ├── test_interface_collector.py # 13 тестів фільтрації віртуальних карт та LinkSpeed
│   ├── test_ping_collector.py      # 15 тестів парсеру UA/EN, RFC 3550 джитеру та цілей
│   ├── test_upnp_collector.py      #  8 тестів SOAP XML WAN лічильників та дельти швидкості
│   ├── test_lan_scan.py            # ⭐ НОВИЙ: 30 тестів ARP-скану, OUI, DNS, ping-sweep
│   ├── test_traceroute.py          # ⭐ НОВИЙ: 23 тести парсеру tracert та Node-хопів
│   ├── test_graph.py               # ⭐ НОВИЙ: 39 тестів NetworkGraph (топологія, аналітика)
│   └── test_gui_tabs.py            # ⭐ НОВИЙ: 6 тестів ініціалізації вкладок GUI та топології
├── dist/
│   └── Dead Zone.exe      # Скомпільований автономний EXE-файл для Windows
└── data/
    └── netops.db          # База даних SQLite (WAL-режим)
```

### Застосовані патерни проєктування:

1. **Шаблонний метод (Template Method) у [BaseCollector](file:///e:/project/Dead%20Zone/netops/collectors/base.py):**
   * Базовий клас інкапсулює життєвий цикл фонового потоку `QThread` (запуск `start_collecting()`, коректне зупинення `stop_collecting()` з таймаутом `wait(5000)`, цикл з інтервалом `msleep()`, логування помилок та емітування `error_occurred`).
   * Дочірні класи (`InterfaceCollector`, `PingCollector`, `UpnpCollector`) реалізують виключно єдиний цільовий метод `collect()`.

2. **Фабричний метод (Factory Method) у [ProbeResult.make_collector()](file:///e:/project/Dead%20Zone/netops/collectors/router/probe.py):**
   * Код верхнього рівня (GUI) не повинен знати тонкощі підключення до роутера. Він отримує результат зондування `ProbeResult` і викликає `.make_collector()`, який повертає готовий до роботи об'єкт відповідного класу (`SnmpCollector`, `UpnpCollector` чи `HttpApiCollector`).

3. **Синглтон (Singleton) у [Settings](file:///e:/project/Dead%20Zone/netops/config/settings.py):**
   * Забезпечує єдину глобальну точку доступу до налаштувань через `Settings.instance()`, запобігаючи неузгодженості конфігурації між різними потоками.

4. **Спостерігач / Шина подій (Observer Pattern via Qt Signals/Slots):**
   * Повне розв'язання (decoupling) джерел даних від їхніх споживачів. Колектори нічого не знають про графіки та таблиці інтерфейсу — вони лише випускають сигнал `data_ready`.

### Чому саме така модульність є критично важливою:
* **Повна ізоляція ядра від UI:** Модулі `netops.core`, `netops.collectors` та `netops.analysis` не імпортують жодного віджета PySide6. Це дозволяє запускати їх у headless-середовищі, писати консольні утиліти або запускати юніт-тести за мілісекунди без створення графічних вікон.
* **100% тестованість (Testability):** Усі 71 юніт-тест проєкту ([tests/test_models.py](file:///e:/project/Dead%20Zone/tests/test_models.py), [tests/test_database.py](file:///e:/project/Dead%20Zone/tests/test_database.py), [tests/test_event_engine.py](file:///e:/project/Dead%20Zone/tests/test_event_engine.py), [tests/test_interface_collector.py](file:///e:/project/Dead%20Zone/tests/test_interface_collector.py), [tests/test_ping_collector.py](file:///e:/project/Dead%20Zone/tests/test_ping_collector.py), [tests/test_upnp_collector.py](file:///e:/project/Dead%20Zone/tests/test_upnp_collector.py)) виконуються ізольовано, швидко і стабільно.
* **Командна розробка без конфліктів:** Згідно з технічним завданням (ТЗ, розділ 10), Розробник А працює над колекторами та БД, Розробник B — над інтерфейсом та алгоритмами графів. Завдяки спільним датакласам [models.py](file:///e:/project/Dead%20Zone/netops/core/models.py) кожен член команди працює у власному модулі без злиття конфліктів у Git.
* **Відповідність принципу відкритості/закритості (Open-Closed Principle):** Додавання нового типу роутера (наприклад, MikroTik RouterOS API) потребує лише створення нового файлу в папці `collectors/router/` без зміни структури БД або вікон інтерфейсу.

---

## 6. Поточний стан (Status Quo) та підсумки Тижня 3

### Що повністю виконано на Етапі Тижня 1:
* ✅ Повна схема бази даних SQLite з WAL-режимом, очищенням даних та індексами.
* ✅ Датакласи та моделі взаємодії між модулями ([Node](file:///e:/project/Dead%20Zone/netops/core/models.py#L84), [Link](file:///e:/project/Dead%20Zone/netops/core/models.py#L121), [Metric](file:///e:/project/Dead%20Zone/netops/core/models.py#L162), [Event](file:///e:/project/Dead%20Zone/netops/core/models.py#L189)).
* ✅ Повноцінний каскадний авто-зонд роутера ([RouterProbe](file:///e:/project/Dead%20Zone/netops/collectors/router/probe.py)) з підтримкою SNMP, UPnP IGD та HTTP API.
* ✅ Движок подій з захистом від брязкоту ([EventEngine](file:///e:/project/Dead%20Zone/netops/core/event_engine.py)).
* ✅ Початковий десктопний GUI ([PySide6 GUI](file:///e:/project/Dead%20Zone/netops/gui/)).

### Що повністю виконано на Етапі Тижня 2 («Колектори трафіку та затримок, запис у БД, перші живі графіки»):
1. **Фільтрація віртуальних адаптерів та коректне визначення шлюзу ([InterfaceCollector](file:///e:/project/Dead%20Zone/netops/collectors/interfaces.py)):**
   * Ігнорування Radmin VPN, Hyper-V, VMware, Docker, WSL, Bluetooth.
   * Визначення пропускної здатності лінка (Link Speed) та розрахунок точних біт/с.
2. **Мульти-моніторинг затримок ([PingCollector](file:///e:/project/Dead%20Zone/netops/collectors/ping.py)):** RTT, Loss %, джитер RFC 3550, двомовний парсинг.
3. **Колектор WAN-трафіку роутера ([UpnpCollector](file:///e:/project/Dead%20Zone/netops/collectors/router/upnp.py)):** SOAP лічильники `GetTotalBytesReceived`/`GetTotalBytesSent`.
4. **Динамічні графіки на Дашборді ([DashboardTab](file:///e:/project/Dead%20Zone/netops/gui/dashboard.py)):** Трафік, RTT, Loss %, перемикач ПК/WAN, 6 KPI-карток.
5. **71 модульний тест** (тижні 1–2, 100% успішність).

### Що повністю виконано на Етапі Тижня 3 («Виявлення пристроїв LAN, побудова графа мережі»):
1. **Виявлення пристроїв LAN ([LanScanCollector](file:///e:/project/Dead%20Zone/netops/collectors/lan_scan.py)):**
   * Паралельний `ping-sweep` у пулі 64 потоків по всьому `/24` підмережі.
   * Зчитування ARP-таблиці ОС (`arp -a`) для визначення MAC-адрес.
   * Вбудована OUI-таблиця 20+ виробників (Apple, Samsung, TP-Link, ASUS, Xiaomi, Huawei, Raspberry Pi тощо) для визначення виробника.
   * Зворотній DNS-резолв (`socket.getfqdn`) з таймаутом 0.5 с у фоновому потоці.
   * Логічне визначення типу вузла (`NodeType`) за виробником та hostname (ПК, Роутер, Телефон, ТВ, IoT).
   * Автоматичне визначення підмережі локального адаптера через `psutil.net_if_addrs()`.
   * **Сигнал:** `devices_found(list[Node])` кожні 60 с.
2. **Побудова шляху до інтернету ([TracerouteCollector](file:///e:/project/Dead%20Zone/netops/collectors/traceroute.py)):**
   * Запуск `tracert -d` (без DNS-резолву для швидкості) з обмеженням хопів та таймаутом.
   * Повний regex-парсер рядків tracert: витягує номер хопу, IP та три виміри RTT (в т.ч. `*`).
   * DNS-резолв кожного хопу з таймаутом 1 с.
   * Перший хоп → `NodeType.ROUTER`, всі інші → `NodeType.HOP`.
   * **Сигнал:** `hops_ready(list[Node])` кожні 5 хвилин.
3. **Побудова топологічного графа ([NetworkGraph](file:///e:/project/Dead%20Zone/netops/analysis/graph.py)):**
   * `build_topology_from_lan()`: зіркова топологія «шлюз → пристрої». Повертає `(new_ids, offline_ids)` для генерації подій.
   * `build_topology_from_hops()`: лінійний ланцюжок хопів «шлюз → хоп₁ → … → Інтернет».
   * Автоматичне виявлення нових вузлів (генерація `NODE_DISCOVERED`) та зниклих (генерація `NODE_OFFLINE`).
   * Початкові алгоритми аналізу: `overloaded_links()`, `articulation_points()`, `bridges()`, `alternative_paths()`.
4. **Інтерактивна вкладка топології ([TopologyTab](file:///e:/project/Dead%20Zone/netops/gui/topology.py)):**
   * Повноцінна `QGraphicsScene` з анімованими вузлами `NodeItem` (радіальний градієнт, hover 1.15x) та ребрами `EdgeItem`.
   * Ієрархічне розміщення у 4 яруси: Інтернет → Хопи traceroute → Роутер → LAN-пристрої.
   * `NodeDetailPanel`: при кліку на вузол — IP, MAC, виробник, hostname, RTT хопу, час активності.
   * Масштабування коліщатком (10× діапазон), панорамування (`ScrollHandDrag`).
   * Кольорова індикація вузлів: 🟢 Онлайн / 🔴 Офлайн / 🔵 Хоп / 🟣 Інтернет.
   * Автоматичне оновлення від `NetworkGraph` кожні 5 с (`QTimer`).
5. **Інтеграція з MainWindow та подіями ([MainWindow](file:///e:/project/Dead%20Zone/netops/gui/main_window.py)):**
   * `_on_devices_found()`: підключення `LanScanCollector → NetworkGraph → TopologyTab → EventEngine → DB`.
   * `_on_hops_found()`: підключення `TracerouteCollector → NetworkGraph → TopologyTab`.
   * Генерація подій `NODE_DISCOVERED` (INFO) для нових пристроїв та `NODE_OFFLINE` (WARNING) для зниклих.
   * Лічильник «Пристроїв» у KPI-картці на Дашборді оновлюється після кожного сканування.
6. **Покриття модульними тестами (Тиждень 3):**
   * **169 із 169 тестів пройдено успішно** (100% успішність):
     - `tests/test_lan_scan.py` (30 тестів: OUI, ARP, DNS, ping-sweep, LanScanCollector)
     - `tests/test_traceroute.py` (23 тести: парсер, run_traceroute, TracerouteCollector)
     - `tests/test_graph.py` (39 тестів: базові операції, set_gateway, build_topology_from_lan/hops, аналітика)
     - `tests/test_gui_tabs.py` (6 тестів: ініціалізація та реакція на сигнали вкладок DashboardTab, TopologyTab, EventsTab, RecommendationsTab)
     - Плюс всі 71 тест тижнів 1–2 залишаються зеленими.

---
*Звіт актуалізовано за підсумками виконання робіт 3-го тижня. Роботи Тижня 4 ще НЕ розпочато (очікується вказівка користувача).*

