# Інструкція з виконання команд — Dead Zone

Короткий довідник усіх корисних команд для тестування, запуску та роботи з проєктом на Windows.

---

## 1. Запуск графічного інтерфейсу (GUI)

### 🚀 Запуск автономного EXE-файлу (без потреби встановленого Python)
Файл зібрано у папку `dist`:
```powershell
.\dist\"Dead Zone.exe"
```
*(або просто подвійний клік на `dist\Dead Zone.exe` у Провіднику Windows)*

### Основний запуск з вихідного коду (.venv)
```powershell
.\.venv\Scripts\python.exe -m netops
```

### Запуск через активований venv
> *Примітка:* Якщо PowerShell видає помилку безпеки виконання скриптів (`ExecutionPolicy`), виконайте спочатку `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`.
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
python -m netops
```

---

## 1.1. Збирання проєкту в EXE (PyInstaller)
Якщо ви внесли зміни в код і хочете перезібрати `Dead Zone.exe`:
```powershell
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean DeadZone.spec
```
Готовий файл буде створено у: `dist\Dead Zone.exe`.

---

## 2. Тестування (pytest)

### Запуск усіх тестів (71 тест)
```powershell
.\.venv\Scripts\pytest.exe -v
```

### Запуск окремих тестових модулів
```powershell
# 1. Тести спільних моделей (Node, Link, Metric, Event)
.\.venv\Scripts\pytest.exe tests/test_models.py -v

# 2. Тести SQLite БД (CRUD, зв'язки, агрегація метрик, очищення)
.\.venv\Scripts\pytest.exe tests/test_database.py -v

# 3. Тести рушія подій (EventEngine, порогові значення, дебаунс)
.\.venv\Scripts\pytest.exe tests/test_event_engine.py -v
```

### Запуск конкретного тесту або класу
```powershell
# Запуск конкретного класу тестів
.\.venv\Scripts\pytest.exe tests/test_database.py::TestNodeCRUD -v

# Запуск одного тесту
.\.venv\Scripts\pytest.exe tests/test_models.py::TestLink::test_utilization_50pct -v
```

---

## 3. Діагностика роутера без запуску GUI (CLI)

### Повний зонд роутера (SNMP → UPnP → HTTP API)
```powershell
.\.venv\Scripts\python.exe -c "from netops.collectors.router.probe import RouterProbe; probe = RouterProbe(); res = probe.run(); print(res.summary)"
```

### Автовизначення IP шлюзу за замовчуванням
```powershell
.\.venv\Scripts\python.exe -c "from netops.gui.main_window import MainWindow; print('Знайдений шлюз:', MainWindow._detect_gateway())"
```

---

## 4. Перевірка бази даних SQLite (data/netops.db)

### Швидка перевірка кількості записів у таблицях
```powershell
.\.venv\Scripts\python.exe -c "from netops.core.database import Database; db = Database('data/netops.db'); db.open(); print('Вузлів (nodes):', len(db.get_all_nodes())); print('Зв\'язків (links):', len(db.get_all_links())); print('Подій (events):', len(db.get_events())); db.close()"
```

### Перевірка структури таблиць БД
```powershell
.\.venv\Scripts\python.exe -c "import sqlite3; con = sqlite3.connect('data/netops.db'); cur = con.cursor(); print('Таблиці:', [r[0] for r in cur.execute(\"SELECT name FROM sqlite_master WHERE type='table';\").fetchall()]); con.close()"
```

---

## 5. Керування залежностями та середовищем (.venv)

### Перегляд встановлених пакетів
```powershell
$env:Path = "C:\Users\klesh\.local\bin;$env:Path"; uv pip list
```

### Довстановлення або оновлення пакетів із requirements.txt
```powershell
$env:Path = "C:\Users\klesh\.local\bin;$env:Path"; uv pip install -r requirements.txt
```

### Повне перестворення віртуального середовища (за потреби)
```powershell
$env:Path = "C:\Users\klesh\.local\bin;$env:Path"
uv venv .venv --python 3.12 --clear
uv pip install -r requirements.txt
```
