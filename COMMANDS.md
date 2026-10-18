# Інструкція з виконання команд — Dead Zone

Короткий довідник усіх корисних команд для запуску, збирання, тестування, діагностики та роботи з проєктом на Windows.

---

## 1. Запуск графічного інтерфейсу (GUI)

### 🚀 Варіант А: Запуск автономного EXE-файлу (без потреби встановленого Python)
Файл зібрано у папці `dist`:
```powershell
.\dist\"Dead Zone.exe"
```
*(або просто подвійний клік на `dist\Dead Zone.exe` у Провіднику Windows)*

### 🐍 Варіант Б: Запуск з вихідного коду через прямий виклик інтерпретатора (.venv)
```powershell
.\.venv\Scripts\python.exe run.py
```
або через запуск модуля:
```powershell
.\.venv\Scripts\python.exe -m netops
```

### ⚡ Варіант В: Запуск через активацію віртуального середовища
> *Примітка:* Якщо PowerShell блокує виконання скриптів (`ExecutionPolicy`), виконайте спочатку `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`.
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
python run.py
```

---

## 2. Збирання проєкту в EXE (PyInstaller)

Якщо ви внесли зміни в код і хочете скомпілювати нову автономну збірку `Dead Zone.exe`:
```powershell
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean DeadZone.spec
```
Готовий виконуваний файл генерується у: `dist\Dead Zone.exe`.

---

## 3. Автоматизоване тестування (pytest)

Проєкт має **71 модульний тест у 6 тестових модулях** із 100% проходженням.

### Запуск усіх 71 тестів
```powershell
.\.venv\Scripts\pytest.exe -v
```

### Запуск окремих тестових модулів
```powershell
# 1. Тести моделей даних (Node, Link, Metric, Event, розрахунок утилізації) — 13 тестів
.\.venv\Scripts\pytest.exe tests/test_models.py -v

# 2. Тести SQLite БД (CRUD вузлів/лінків, метрики, події, індекси, очищення) — 13 тестів
.\.venv\Scripts\pytest.exe tests/test_database.py -v

# 3. Тести рушія подій (EventEngine, порогові рівні 70%/90%, дебаунс N=3) — 9 тестів
.\.venv\Scripts\pytest.exe tests/test_event_engine.py -v

# 4. Тести колектора адаптерів (фільтрація Radmin/Hyper-V/Docker, LinkSpeed, bps) — 13 тестів
.\.venv\Scripts\pytest.exe tests/test_interface_collector.py -v

# 5. Тести пінгу (парсинг UA/EN, джитер RFC 3550, мульти-цілі, детекція шлюзу) — 14 тестів
.\.venv\Scripts\pytest.exe tests/test_ping_collector.py -v

# 6. Тести UPnP роутера (SOAP XML парсинг WAN байт, розрахунок швидкості, помилки) — 9 тестів
.\.venv\Scripts\pytest.exe tests/test_upnp_collector.py -v
```

### Приклади точкового запуску тестів
```powershell
# Запуск конкретного класу тестів
.\.venv\Scripts\pytest.exe tests/test_ping_collector.py::TestJitterCalculation -v

# Запуск одного конкретного тесту
.\.venv\Scripts\pytest.exe tests/test_interface_collector.py::TestVirtualAdapterFilter::test_radmin_is_virtual -v
```

---

## 4. Діагностика мережі та колекторів без запуску GUI (CLI)

### Автовизначення фізичного шлюзу за замовчуванням (з відсіканням VPN/віртуальних карт)
```powershell
.\.venv\Scripts\python.exe -c "from netops.gui.main_window import MainWindow; print('Фізичний шлюз за замовчуванням:', MainWindow._detect_physical_gateway())"
```

### Каскадне зондування роутера (SNMP → UPnP → HTTP API)
> *Примітка:* Встановіть `$env:PYTHONIOENCODING="utf-8"` у консолі PowerShell для коректного виведення UTF-8 символів.
```powershell
$env:PYTHONIOENCODING="utf-8"
.\.venv\Scripts\python.exe -c "from netops.collectors.router.probe import RouterProbe; res = RouterProbe().run(); print('Знайдений метод:', res.method); print(res.summary)"
```

### Перевірка мульти-пінгу та затримок (Шлюз, DNS 1.1.1.1, Інтернет 8.8.8.8 + RFC 3550)
```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.ping import PingCollector; p = PingCollector(); tgts = p._auto_detect_targets(); print('Цілі:', tgts); rtt, loss, rtts = p._ping('8.8.8.8'); print(f'8.8.8.8 -> RTT: {rtt} ms, Loss: {loss}%, Виміри: {rtts}')"
```

### Перевірка активних фізичних адаптерів ПК та швидкості лінка (psutil)
```powershell
.\.venv\Scripts\python.exe -c "import psutil; from netops.collectors.interfaces import _is_virtual; print([(iface, 'Швидкість Мбіт/с:', stat.speed) for iface, stat in psutil.net_if_stats().items() if stat.isup and not _is_virtual(iface)])"
```

---

## 5. Перевірка бази даних SQLite (data/netops.db)

### Швидка статистика записів у таблицях
```powershell
.\.venv\Scripts\python.exe -c "from netops.core.database import Database; db = Database('data/netops.db'); db.open(); print('Вузлів (nodes):', len(db.get_all_nodes())); print('Зв\'язків (links):', len(db.get_all_links())); print('Метрик (metrics):', len(db.get_metrics(limit=10000))); print('Подій (events):', len(db.get_events())); db.close()"
```

### Перегляд останніх 5 збережених метрик
```powershell
.\.venv\Scripts\python.exe -c "from netops.core.database import Database; db = Database('data/netops.db'); db.open(); print('\n'.join(str(m) for m in db.get_metrics(limit=5))); db.close()"
```

### Перевірка структури таблиць та індексів БД
```powershell
.\.venv\Scripts\python.exe -c "import sqlite3; con = sqlite3.connect('data/netops.db'); cur = con.cursor(); print('Таблиці:', [r[0] for r in cur.execute(\"SELECT name FROM sqlite_master WHERE type='table';\").fetchall()]); print('Індекси:', [r[0] for r in cur.execute(\"SELECT name FROM sqlite_master WHERE type='index';\").fetchall()]); con.close()"
```

---

## 6. Керування залежностями та середовищем (.venv / uv)

У проєкті використовується швидкий менеджер пакетів `uv`.

### Перегляд встановлених пакетів
```powershell
$env:Path = "C:\Users\klesh\.local\bin;$env:Path"
uv pip list
```

### Встановлення або оновлення пакетів із requirements.txt
```powershell
$env:Path = "C:\Users\klesh\.local\bin;$env:Path"
uv pip install -r requirements.txt
```

### Повне перестворення віртуального середовища (за потреби)
```powershell
$env:Path = "C:\Users\klesh\.local\bin;$env:Path"
uv venv .venv --python 3.12 --clear
uv pip install -r requirements.txt
```
