# 🌐 Dead Zone — Десктопна система моніторингу та аналізу комп'ютерної мережі

> **Dead Zone** *(первинна робоча назва в ТЗ: NetOps Dashboard)* — це десктопний програмний комплекс реального часу для безперервного моніторингу, діагностики, візуалізації топології та інтелектуального аналізу комп'ютерної мережі (домашньої або SOHO).

---

## 📌 Паспорт проєкту

| Параметр | Значення |
| :--- | :--- |
| **Назва проєкту** | **Dead Zone** |
| **Цільова ОС** | Windows 10 / 11 (x64) |
| **Стек технологій** | Python 3.12+, PySide6 (Qt for Python), pyqtgraph, SQLite (WAL), psutil, pysnmp, networkx |
| **Поточна версія** | `0.3.0` (Повний стан після завершення завдань Тижня 3) |
| **Статус тестування** | ✅ **169 із 169 тестів пройдено (100 %)** у 10 тестових модулях |
| **Автономний дистрибутив** | `dist/Dead Zone.exe` (PyInstaller, працює без встановленого Python) |
| **База даних** | `data/netops.db` (SQLite у режимі WAL із зовнішніми ключами та авто-ротацією) |

---

## 🎯 Мета та розв'язувані проблеми

У типовій домашній мережі користувач має доступ лише до власного комп'ютера та вебінтерфейсу роутера, але позбавлений доступу до обладнання провайдера (ISP) чи керованих комутаторів. Коли виникають затримки в онлайн-іграх, зависання робочих відеоконференцій або падіння швидкості, виявити першопричину вкрай важко:
- Чи це перевантажений локальний Wi-Fi / Ethernet канал?
- Чи локальний ПК завантажує фонові оновлення?
- Чи це вузьке місце або перевантаження WAN-порту роутера?
- Чи це проблема на боці провайдера (високий RTT або втрата пакетів на магістральних серверах)?

**Dead Zone** усуває цю невизначеність:
1. Збирає телеметрію в реальному часі без блокування UI.
2. Проводить мульти-моніторинг затримок та розраховує джитер (RFC 3550).
3. Знімає апаратні показники трафіку роутера через UPnP IGD SOAP або каскад SNMP / HTTP API.
4. Автоматично виявляє всі пристрої в локальній мережі (ARP + ping-sweep + OUI).
5. Будує інтерактивну візуальну схему топології мережі та ланцюжок інтернет-хопів (tracert).
6. Фіксує аномалії рушієм подій із захистом від брязкоту (дебаунсинг $N=3$).
7. Формує обґрунтовані рекомендації щодо ліквідації вузьких місць і резервування лінків.

---

## 📊 Поточний статус реалізації за планом ТЗ

| Етап / Тиждень | Опис етапу за ТЗ | Статус | Реалізований функціонал |
| :--- | :--- | :---: | :--- |
| **Тиждень 1** | Аналіз роутера (SNMP/UPnP/API), схема БД, каркас застосунку | ✅ **ВИКОНАНО** | • Зонд роутера `RouterProbe` (SNMP v2c $\to$ UPnP IGD $\to$ HTTP API)<br>• База даних SQLite з WAL, індексами й авто-очищенням<br>• Доменні датакласи: `Node`, `Link`, `Metric`, `Event`<br>• Каркас GUI PySide6 (4 вкладки, темна тема, статусний рядок)<br>• Рушій подій `EventEngine` (пороги 70%/90%, дебаунс $N=3$) |
| **Тиждень 2** | Колектори трафіку та затримок, запис у БД, живі графіки | ✅ **ВИКОНАНО** | • Відновлено середовище: Python 3.12.15 + швидкий менеджер `uv`<br>• `InterfaceCollector`: відсікання віртуальних адаптерів (VPN, Hyper-V, VMware, Docker) + LinkSpeed<br>• `PingCollector`: мульти-пінг (Шлюз + DNS 1.1.1.1 + Інтернет 8.8.8.8), джитер RFC 3550, двомовний парсер UA/EN<br>• Точне визначення фізичного шлюзу `_detect_physical_gateway()`<br>• `UpnpCollector`: збір лічильників WAN роутера (SOAP `WANCommonInterfaceConfig:1`)<br>• Динамічні графіки `pyqtgraph` (трафік Rx/Tx, затримка RTT, втрати Loss %)<br>• Перемикач джерела трафіку («🖥 Локальний ПК» vs «🌐 WAN роутера»)<br>• 6 KPI-карток з відображенням avg/max за період<br>• Автоматичний запис метрик і подій у SQLite БД |
| **Тиждень 3** | Виявлення пристроїв LAN, побудова графа мережі, старт тест-плану | ✅ **ВИКОНАНО** | • `LanScanCollector`: паралельний ping-sweep у 64 потоках по `/24`, зчитування системної ARP-таблиці, вбудована OUI-таблиця вендорів (Apple, Samsung, TP-Link тощо), зворотній DNS-резолв<br>• `TracerouteCollector`: фоновий запуск `tracert -d`, парсинг номерів хопів, IP, RTT та DNS-імен<br>• `NetworkGraph`: побудова топології з виявлених пристроїв (`build_topology_from_lan`) та інтернет-хопів (`build_topology_from_hops`), виявлення `NODE_DISCOVERED` та `NODE_OFFLINE`<br>• `TopologyTab`: інтерактивна `QGraphicsScene` з вузлами `NodeItem` (градієнт, hover 1.15x, drag&drop), ребрами `EdgeItem`, 4-ярусним авто-розміщенням та бічною панеллю деталей `NodeDetailPanel`<br>• Покриття тестами: **169 із 169 тестів пройдено успішно (100 %)** |
| **Тиждень 4–5** | Аналіз метрик, матриця затримок, візуалізація проблем на графі | ⏳ *На черзі* | • Повноцінний дашборд затримок та матриця затримок між вузлами<br>• Візуалізація утилізації лінків кольором на графі (зелений / жовтий / червоний)<br>• Інтеграція сповіщень про стан каналів на топологічній схемі |
| **Тиждень 6** | Speedtest, пошук вузьких місць, система рекомендацій | ⏳ *Заплановано* | • Колектор реальної ємності `speedtest.py`<br>• Алгоритми пошуку вузьких місць, точок зчленування та мостів (networkx)<br>• Повний генератор рекомендацій `recommendations.py` |

---

## 🏗 Архітектура та структура репозиторію

Проєкт побудовано за принципом **чистої модульної архітектури** (Separation of Concerns). Модулі ядра, збору даних та аналітики повністю ізольовані від графічного інтерфейсу PySide6, що забезпечує бездоганну тестованість та можливість виконання через CLI.

```
Dead Zone/
├── run.py                          # Точка швидкого запуску застосунку
├── DeadZone.spec                   # Конфігурація збирання PyInstaller у бінарний EXE
├── COMMANDS.md                     # Повний довідник команд (запуск, тести, CLI-діагностика)
├── README.md                       # Головна документація проєкту
├── SYSTEM_ARCHITECTURE_REPORT.md   # Деталізований архітектурний звіт
├── requirements.txt                # Залежності Python
├── ТЗ_ NetOps Dashboard.md         # Вихідне технічне завдання
│
├── netops/                         # [ОСНОВНИЙ ПАКЕТ ЗАСТОСУНКУ]
│   ├── __main__.py                 # Точка входу: ініціалізація QApplication("Dead Zone")
│   ├── core/                       # [ЯДРО] Моделі даних, SQLite БД, бізнес-правила
│   │   ├── models.py               # Датакласи: Node, Link, Metric, Event + Enums
│   │   ├── database.py             # SQLite DDL, WAL-режим, CRUD, агрегація, індекси
│   │   └── event_engine.py         # Аналіз порогів 70%/90%, дебаунсинг N=3
│   ├── collectors/                 # [ДЖЕРЕЛА ТЕЛЕМЕТРІЇ] Асинхронні QThread-робітники
│   │   ├── base.py                 # Базовий абстрактний клас BaseCollector (QThread)
│   │   ├── interfaces.py           # Збір rx/tx адаптерів ПК, фільтр віртуальних карт
│   │   ├── ping.py                 # Мульти-пінг: Шлюз, DNS, 8.8.8.8 + RFC 3550 джитер
│   │   ├── lan_scan.py             # ARP-сканування мережі, ping-sweep, OUI та DNS (Тиждень 3)
│   │   ├── traceroute.py           # Traceroute парсер хопів та затримок (Тиждень 3)
│   │   ├── speedtest.py            # Каркас Speedtest (Тиждень 6)
│   │   └── router/                 # Підсистема взаємодії з маршрутизатором
│   │       ├── probe.py            # Каскадний авто-зонд роутера (RouterProbe)
│   │       ├── snmp.py             # Колектор SNMP v2c (pysnmp)
│   │       ├── upnp.py             # Колектор UPnP IGD SOAP (лічильники WAN)
│   │       └── http_api.py         # Колектор HTTP REST / Web-парсинг
│   ├── analysis/                   # [АНАЛІТИКА ТА ГРАФИ]
│   │   ├── graph.py                # NetworkGraph (networkx.DiGraph, топологія LAN + хопи)
│   │   └── recommendations.py      # Генератор рекомендацій оптимізації
│   ├── config/                     # [КОНФІГУРАЦІЯ ТА СЕКРЕТИ]
│   │   ├── settings.py             # Синглтон налаштувань Settings.instance()
│   │   ├── settings.json           # Загальні конфігураційні параметри
│   │   └── secrets.json            # Облікові дані роутера (у .gitignore)
│   └── gui/                        # [ГРАФІЧНИЙ ІНТЕРФЕЙС PySide6]
│       ├── main_window.py          # Головне вікно, потік зондування, статусний рядок
│       ├── dashboard.py            # Вкладка Дашборд: 6 KPI + динамічні графіки pyqtgraph
│       ├── topology.py             # Вкладка інтерактивної топології (QGraphicsScene)
│       ├── events.py               # Вкладка таблиці журналу подій
│       └── recommendations.py      # Вкладка відображення рекомендацій
│
├── tests/                          # [НАБІР АВТОМАТИЗОВАНИХ ТЕСТІВ — 169 ТЕСТІВ]
│   ├── test_models.py              # 13 тестів моделей даних та утилізації лінків
│   ├── test_database.py            # 13 тестів SQLite CRUD, WAL та очищення
│   ├── test_event_engine.py        #  9 тестів дебаунсингу N=3 та порогів
│   ├── test_interface_collector.py # 13 тестів фільтрації віртуальних карт та LinkSpeed
│   ├── test_ping_collector.py      # 15 тестів парсеру UA/EN, RFC 3550 джитеру та цілей
│   ├── test_upnp_collector.py      #  8 тестів SOAP XML WAN лічильників та дельти швидкості
│   ├── test_lan_scan.py            # 30 тестів ARP-сканування, OUI вендорів, DNS-резолву
│   ├── test_traceroute.py          # 23 тести парсингу хопів tracert та вузлів
│   ├── test_graph.py               # 39 тестів графової моделі NetworkGraph та топології
│   └── test_gui_tabs.py            #  6 тестів ініціалізації та взаємодії вкладок GUI
│
├── dist/
│   └── Dead Zone.exe               # Готовий скомпільований автономний EXE-файл
└── data/
    └── netops.db                   # Персистентна база даних SQLite (WAL)
```

---

## 🧪 Автоматизоване тестування

У проєкті реалізовано суворе покриття модульними тестами на базі фреймворку `pytest`. Усі 169 тестів виконуються ізольовано та стабільно приблизно за 3 секунди:

| Файл тесту | Класи тестування | К-сть тестів | Опис перевірок | Статус |
| :--- | :--- | :---: | :--- | :---: |
| `tests/test_models.py` | `TestNode`, `TestLink`, `TestMetric`, `TestEvent` | 13 | Валідація моделей, розрахунок утилізації лінка (max Rx/Tx, обмеження 100%), fallback імен | ✅ PASSED |
| `tests/test_database.py` | `TestNodeCRUD`, `TestLinkCRUD`, `TestMetrics`, `TestEvents` | 13 | CRUD операції, зовнішні ключі, агрегація метрик, ротація застарілих даних (7/30 днів) | ✅ PASSED |
| `tests/test_event_engine.py` | `TestDebounce`, `TestThresholds`, `TestNodeCheck`, `TestUpdateThresholds` | 9 | Захист від брязкоту ($N=3$), генерація подій при перевищенні порогів 70%/90% | ✅ PASSED |
| `tests/test_interface_collector.py` | `TestVirtualAdapterFilter`, `TestLinkSpeed`, `TestInterfaceCollector` | 13 | Фільтрація адаптерів Radmin/Hyper-V/VMware/Docker, швидкість лінка, розрахунок біт/с | ✅ PASSED |
| `tests/test_ping_collector.py` | `TestPingParsing`, `TestJitterCalculation`, `TestMultiTarget`, `TestGatewayDetection` | 15 | Парсер виводу ping (UA/EN), розрахунок джитеру RFC 3550, мульти-цілі, детекція шлюзу | ✅ PASSED |
| `tests/test_upnp_collector.py` | `TestSoapParsing`, `TestUpnpCollector` | 8 | Парсинг SOAP XML відповідей роутера, обчислення дельти WAN швидкості, обробка помилок | ✅ PASSED |
| `tests/test_lan_scan.py` | `TestLookupVendor`, `TestGuessNodeType`, `TestGetArpTable`, `TestLanScanCollector` | 30 | OUI-визначення виробника, детекція типів пристроїв, ARP-таблиця, ping-sweep у потоках | ✅ PASSED |
| `tests/test_traceroute.py` | `TestParseTracertLine`, `TestRunTraceroute`, `TestTracerouteCollector` | 23 | Парсер виводу `tracert`, виділення RTT та IP хопів, DNS-резолв, порядок хопів | ✅ PASSED |
| `tests/test_graph.py` | `TestNetworkGraphBasics`, `TestTopologyBuilding`, `TestTopologyHops`, `TestAnalysis` | 39 | Побудова зіркової топології LAN, ланцюга хопів, генерація подій появи/зникнення вузлів | ✅ PASSED |
| `tests/test_gui_tabs.py` | `TestGuiTabs` | 6 | Коректна ініціалізація вкладок Дашборд, Топологія, Події, Рекомендації та оновлення сцени | ✅ PASSED |
| **РАЗОМ** | **10 тестових модулів** | **169** | **Повне покриття ключової бізнес-логіки, колекторів телеметрії та GUI** | **✅ 100 %** |

Команда для запуску всіх тестів:
```powershell
.\.venv\Scripts\pytest.exe -v
```

---

## 🚀 Швидкий запуск

### Варіант 1: Запуск готового EXE (рекомендовано для звичайного користувача)
Застосунок скомпільовано в один автономний файл:
```powershell
.\dist\"Dead Zone.exe"
```
*(або двічі клікніть на `dist\Dead Zone.exe` у Провіднику Windows)*

### Варіант 2: Запуск із вихідного коду (для розробників)
```powershell
# Запуск через кореневий скрипт:
.\.venv\Scripts\python.exe run.py

# Або як модуль Python:
.\.venv\Scripts\python.exe -m netops
```

### Варіант 3: Перезбирання бінарного EXE (PyInstaller)
Якщо ви внесли зміни в код застосунку і хочете створити свіжий EXE-файл:
```powershell
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean DeadZone.spec
```
Новий файл буде збережено за шляхом `dist/Dead Zone.exe`.

---

## 🛠 Ключові діагностичні CLI-команди

Для швидкої перевірки роботи мережевих компонентів без відкриття вікна інтерфейсу:

```powershell
# 1. Визначення реального фізичного шлюзу (ігноруючи віртуальні адаптери):
.\.venv\Scripts\python.exe -c "from netops.gui.main_window import MainWindow; print('Фізичний шлюз:', MainWindow._detect_physical_gateway())"

# 2. Зондування роутера (SNMP → UPnP → HTTP API):
$env:PYTHONIOENCODING="utf-8"
.\.venv\Scripts\python.exe -c "from netops.collectors.router.probe import RouterProbe; res = RouterProbe().run(); print('Знайдений метод:', res.method); print(res.summary)"

# 3. Перевірка мульти-пінгу (Шлюз, DNS 1.1.1.1, Інтернет 8.8.8.8 + RFC 3550 джитер):
.\.venv\Scripts\python.exe -c "from netops.collectors.ping import PingCollector; p = PingCollector(); print('Цілі:', p._auto_detect_targets()); rtt, loss, rtts = p._ping('8.8.8.8'); print(f'8.8.8.8 -> RTT: {rtt} ms, Loss: {loss}%, Виміри: {rtts}')"

# 4. Швидкий скан пристроїв локальної мережі (LanScanCollector):
.\.venv\Scripts\python.exe -c "from netops.collectors.lan_scan import _get_local_network, _ping_sweep, _get_arp_table; net = _get_local_network(); print('Підмережа:', net); ips = _ping_sweep(net); arp = _get_arp_table(); print(f'Знайдено активних хостів ({len(ips)}):', ips); print('Приклад ARP:', dict(list(arp.items())[:5]))"

# 5. Перевірка побудови шляху до інтернету (TracerouteCollector):
.\.venv\Scripts\python.exe -c "from netops.collectors.traceroute import _run_tracert; nodes = _run_tracert('8.8.8.8', max_hops=10, timeout_per_hop=2); print('Хопи до 8.8.8.8:'); print('\n'.join(f'  Хоп {n.extra.get(\"hop\")}: {n.ip} ({n.hostname or \"noname\"}) RTT: {n.extra.get(\"rtt_ms\")} ms' for n in nodes))"

# 6. Перевірка кількості записів у базі даних SQLite:
.\.venv\Scripts\python.exe -c "from netops.core.database import Database; db = Database('data/netops.db'); db.open(); print('Вузлів:', len(db.get_all_nodes()), '| Метрик:', len(db.get_metrics(limit=10000)), '| Подій:', len(db.get_events())); db.close()"
```

> 📖 **Повний перелік команд:** Детальні інструкції для кожного сценарію дивіться у файлі [COMMANDS.md](file:///e:/project/Dead%20Zone/COMMANDS.md).

---

## ⚙️ Вимоги та залежності

* **Операційна система:** Windows 10 / 11 (64-bit)
* **Python:** 3.11+ (рекомендовано 3.12.15)
* **Основні пакети:**
  * `PySide6` — сучасний десктопний GUI фреймворк
  * `pyqtgraph` та `numpy` — апаратно прискорена динамічна візуалізація графіків
  * `psutil` — апаратні лічильники інтерфейсів ПК
  * `requests` та `pysnmp` — мережева взаємодія та опитування роутера
  * `networkx` — топологічний аналіз графа мережі
  * `pytest` — набір автоматизованих тестів
  * `pyinstaller` — компіляція автономного EXE-дистрибутива

Керування залежностями здійснюється через менеджер пакетів `uv` або стандартний `pip`:
```powershell
uv pip install -r requirements.txt
```
незначні зміни в програмі

1. змінюємо увесь шрифт на "Montserrat (Максимально акцентний)"
2. на скріншоті видно полоски різного кольору з ліва блоку, треба додати індентичну з права теж. 
3. у вкладці топології робимо зєднання між всіма вузлами, якщо такі зєднання є присутні
4. робимо перемикач на мову: англійська, українська. Позначення буде скороченій формі анлійською мовою, знаходження з ліва зверху зразу після "UPNP" (в моєму випадку)
5. назву програми яка знаходиться з ліва з верху ми збільшуємо до максимального розміру всіх вкладок таких як (Дашборд, топологія, події, рекомендації), та забираємо темний квадрат
6. Непоказує трафік в реальному часі, на роутері, при підключенні через вайфай адаптор.
7. Не відображають назви пристроїв, відображення йде лише при підключені через Вайфай.
8. Топологія автоматично розтавляє назви пристроїв по своїх місцях, не даючи користувачеві само розставити в довільному положені.
9. Є підозра що вкладка з подіями не працює (також зїхав інтерфейс)