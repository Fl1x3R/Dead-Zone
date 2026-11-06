# Команди для Dead Zone 0.3.3

Команди нижче розраховані на PowerShell, запущений у корені репозиторію.

## Створення середовища

Створити віртуальне середовище, встановити проєктні залежності та запустити програму:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

Якщо `python` не знайдено, встановіть Python і додайте його до `PATH`. У Windows launcher `py` може бути доступним замість команди `python`:

```powershell
py -3.12 -m venv .venv
```

Запуск як Python-модуля:

```powershell
.\.venv\Scripts\python.exe -m netops
```

Активувати середовище в поточному PowerShell-сеансі (необов’язково):

```powershell
.\.venv\Scripts\Activate.ps1
python run.py
```

## Запуск готового EXE

Якщо EXE уже створений:

```powershell
& ".\dist\Dead Zone.exe"
```

## Збирання EXE

Скрипт потребує `.venv` з установленими залежностями та PyInstaller:

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\dist\build_exe.bat
```

Збірка використовує `DeadZone.spec`, складає результат у тимчасовий staging-каталог і підміняє `dist\Dead Zone.exe` лише після успіху. Закрийте запущений EXE перед збіркою. Якщо потрібна діагностика з консоллю, змініть параметр `console` у spec локально; звичайна збірка запускається як GUI.

## Тести

Запустити весь набір:

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Запустити файл або один тест:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_graph.py -v
.\.venv\Scripts\python.exe -m pytest tests/test_graph.py::TestSetGateway -v
```

Тестові модулі:

| Файл | Що перевіряє |
| --- | --- |
| `tests/test_models.py` | Типи сутностей і розрахунок утилізації каналу |
| `tests/test_database.py` | SQLite, збереження та читання вузлів/метрик/подій |
| `tests/test_event_engine.py` | Пороги та debounce рушія подій |
| `tests/test_interface_collector.py` | Метрики мережевих адаптерів |
| `tests/test_ping_collector.py` | Парсинг ping, jitter, цілі та шлюз |
| `tests/test_upnp_collector.py` | SOAP/UPnP WAN-лічильники |
| `tests/test_lan_scan.py` | Виявлення вузлів LAN, ARP, OUI |
| `tests/test_traceroute.py` | Windows traceroute та вузли маршруту |
| `tests/test_graph.py` | Граф мережі та його алгоритми |
| `tests/test_gui_tabs.py` | Ініціалізація та поведінка GUI-вкладок |

## Діагностика окремих компонентів

> Команди запускають реальні мережеві запити або читають локальні таблиці ОС. Їхній результат залежить від доступності мережі та налаштувань брандмауера.

### Визначити типовий шлюз

```powershell
.\.venv\Scripts\python.exe -c "from netops.gui.main_window import MainWindow; print(MainWindow._detect_physical_gateway())"
```

### Перевірити ping до зовнішнього вузла

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.ping import PingCollector; print(PingCollector()._ping('8.8.8.8'))"
```

Результат — кортеж `(середній RTT у мс або None, втрати у відсотках, список отриманих RTT)`. Це внутрішній метод колектора, корисний для локальної діагностики.

### Зондувати роутер

Підставте адресу шлюзу своєї мережі замість `192.168.1.1`:

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.router.probe import RouterProbe; r=RouterProbe('192.168.1.1').run(); print(r.summary)"
```

Зонд послідовно перевіряє SNMP, UPnP IGD і HTTP API та повертає перший підтриманий спосіб. Облікові дані зберігайте локально в `config/secrets.json`.

### Подивитися інформацію про LAN-сканування

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.lan_scan import _get_local_network, _get_arp_table; print('Підмережа:', _get_local_network()); print('ARP-записів:', len(_get_arp_table()))"
```

Повний ping-sweep генерує запити до адрес підмережі; використовуйте його лише у власній або дозволеній мережі.

### Запустити traceroute-функцію

```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.traceroute import run_traceroute; print([(n.ip, n.extra.get('hop'), n.extra.get('rtt_ms')) for n in run_traceroute('8.8.8.8', max_hops=10)])"
```

## База даних

Швидко порахувати записи в локальній БД:

```powershell
.\.venv\Scripts\python.exe -c "from netops.core.database import Database; d=Database('data/netops.db'); d.open(); print('nodes',len(d.get_all_nodes())); print('links',len(d.get_all_links())); print('events',len(d.get_events())); d.close()"
```

Схема створюється автоматично під час `Database.open()`. SQLite-файли БД та WAL локальні — не додавайте їх у Git. Для ізольованих тестів передавайте тимчасовий шлях:

```python
db = Database(tmp_path / "test.db")
```

## Конфігурація

- Редагуйте звичайні параметри в `config/settings.json` або в діалозі застосунку.
- Секрети (логін/пароль роутера, SNMP community) задавайте в `config/secrets.json`.
- Після зміни інтервалу вже запущеного колектора може знадобитися перезапуск застосунку.
- Не вставляйте справжні паролі у PowerShell-команди, які можуть залишитися в історії термінала.

## Залежності та діагностика середовища

Переглянути встановлені пакети:

```powershell
.\.venv\Scripts\python.exe -m pip list
```

Перевстановити за списком залежностей:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Перевірити версії Python та застосунку:

```powershell
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe -c "import netops; print(netops.__version__)"
```
