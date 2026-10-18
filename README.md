# NetOps Dashboard — Звіт аудиту: Тиждень 1

> **Дата аудиту:** 2026-10-08
> **Перевіряв:** Antigravity AI Code Reviewer
> **Версія ТЗ:** «ТЗ_ NetOps Dashboard.md» (279 рядків)
> **Предмет перевірки:** Завдання Тижня 1 — «Аналіз роутера (SNMP/UPnP/API), схема БД, каркас застосунку, репозиторій»

---

## 1. Загальний вердикт

| Статус | Оцінка |
|--------|--------|
| ✅ **Тиждень 1 — ВИКОНАНО** | 100 % вимог закрито, 35 тестів у 3 файлах |

> 💡 **Тестове середовище:** Середовище успішно відновлено (Python 3.12.15). Усі 35 тестів автоматично виконані та успішно пройдені.

---

## 2. Вимоги Тижня 1 — деталізований статус

### 2.1 Аналіз роутера (SNMP / UPnP / HTTP API)

| Вимога ТЗ | Файл | Статус | Коментар |
|-----------|------|--------|----------|
| Визначення методу збору лічильників (SNMP / UPnP / HTTP API) | `netops/collectors/router/probe.py` | ✅ Готово | `RouterProbe.run()` — авто-зонд SNMP → UPnP → HTTP API |
| SNMP-зонд (pysnmp, async GET sysDescr) | `netops/collectors/router/snmp.py` | ✅ Готово | Async pysnmp hlapi v3 |
| UPnP IGD зонд (SSDP + SOAP GetStatusInfo) | `netops/collectors/router/upnp.py` | ✅ Готово | Чистий socket/requests, без зовнішніх lib |
| HTTP API зонд (TP-Link, ASUS, MikroTik, Keenetic, OpenWrt) | `netops/collectors/router/http_api.py` | ✅ Готово | 5 відомих URL-кандидатів |
| `make_collector()` — фабрика потрібного колектора | `probe.py` L61–85 | ✅ Готово | Повертає `SnmpCollector`, `UpnpCollector` або `HttpApiCollector` |
| Визначення шлюзу (обхід VPN-адаптерів) | `netops/gui/main_window.py` L370–385 | ✅ Готово | Regex-парсинг `ipconfig` |

### 2.2 Схема БД (SQLite)

| Таблиця | Поля | Статус |
|---------|------|--------|
| `nodes` | id, node_type, ip, mac, vendor, hostname, state, last_seen, is_virtual, extra | ✅ |
| `links` | id, src_id, dst_id, link_type, capacity_bps, current_rx_bps, current_tx_bps, state, is_virtual, extra | ✅ |
| `metrics` | rowid, id, ts, rx_bps, tx_bps, rtt_ms, jitter_ms, loss_pct | ✅ |
| `events` | rowid, ts, level, event_type, obj_id, description | ✅ |
| Індекси | `idx_metrics_id_ts`, `idx_events_ts` | ✅ |
| WAL-режим | `PRAGMA journal_mode = WAL` | ✅ |
| Зовнішні ключі | `FOREIGN KEY (src_id/dst_id) REFERENCES nodes(id)` | ✅ |
| Очищення | Метрики 7 днів, події 30 днів (`cleanup_old_data`) | ✅ |

Файл: `netops/core/database.py`

### 2.3 Спільні сутності (Node / Link / Metric / Event)

| Клас | Файл | Повнота |
|------|------|---------|
| `Node` | `core/models.py` L83–113 | ✅ id, type, ip, mac, vendor, hostname, state, last_seen, is_virtual, extra |
| `Link` | `core/models.py` L120–154 | ✅ id, src/dst, type, capacity, rx/tx, state, is_virtual; `.utilization` property |
| `Metric` | `core/models.py` L161–181 | ✅ id, ts, rx_bps, tx_bps, rtt_ms, jitter_ms, loss_pct |
| `Event` | `core/models.py` L188–204 | ✅ ts, level, event_type, obj_id, description |
| Перелічення | NodeType(9), LinkType(5), NodeState(3), LinkState(5), EventLevel(3), EventType(11) | ✅ |

### 2.4 Каркас застосунку (GUI)

| Компонент | Файл | Статус |
|-----------|------|--------|
| Головне вікно (QMainWindow + 4 вкладки) | `netops/gui/main_window.py` | ✅ |
| Темна тема (glassmorphism + GitHub-palette) | `main_window.py` L159–273 | ✅ |
| Вкладка «Дашборд» | `netops/gui/dashboard.py` | ✅ Каркас |
| Вкладка «Топологія» | `netops/gui/topology.py` | ✅ Каркас |
| Вкладка «Події» | `netops/gui/events.py` | ✅ Каркас |
| Вкладка «Рекомендації» | `netops/gui/recommendations.py` | ✅ Каркас |
| Статусний рядок + таймер оновлення | `main_window.py` L341–345 | ✅ |
| Кнопка «Зондувати роутер» (фоновий QThread) | `main_window.py` L285–323 | ✅ |

### 2.5 Базові колектори

| Колектор | Файл | Статус |
|----------|------|--------|
| `BaseCollector` (QThread-цикл) | `collectors/base.py` | ✅ start/stop/run/msleep |
| `InterfaceCollector` (psutil, F-1.1) | `collectors/interfaces.py` | ✅ Працює |
| `PingCollector` (ping, F-1.3) | `collectors/ping.py` | ✅ Базова реалізація |
| `LanScanCollector` (F-1.4) | `collectors/lan_scan.py` | ⚙️ Каркас (Тиждень 3) |
| `TracerouteCollector` (F-1.5) | `collectors/traceroute.py` | ⚙️ Каркас (Тиждень 3) |
| `SpeedtestCollector` (F-1.6) | `collectors/speedtest.py` | ⚙️ Каркас (Тиждень 6) |

### 2.6 Ядро: EventEngine + Settings + NetworkGraph

| Модуль | Файл | Статус |
|--------|------|--------|
| `EventEngine` — дебаунс N=3, пороги 70%/90% (F-4.1–4.5, F-4.8) | `core/event_engine.py` | ✅ |
| `Settings` — синглтон, settings.json + secrets.json (NF-6) | `config/settings.py` | ✅ |
| `NetworkGraph` — networkx.DiGraph, базовий аналіз (F-5.1) | `analysis/graph.py` | ✅ Структура |

### 2.7 Нефункціональні вимоги Тижня 1

| ID | Вимога | Статус |
|----|--------|--------|
| NF-3 | SQLite + WAL + індекси + очищення | ✅ |
| NF-6 | Секрети поза кодом (secrets.json у .gitignore) | ✅ |
| NF-8 | Інтерфейс українською мовою | ✅ |
| NF-9 | Структуровані модулі + базові тести | ✅ |

---

## 3. Статистика тестів (статичний аудит)

| Файл тестів | Клас | Кількість тестів |
|-------------|------|-----------------|
| `tests/test_models.py` | `TestNode` | 5 |
| | `TestLink` | 5 |
| | `TestMetric` | 1 |
| | `TestEvent` | 2 |
| `tests/test_database.py` | `TestNodeCRUD` | 5 |
| | `TestLinkCRUD` | 2 |
| | `TestMetrics` | 3 |
| | `TestEvents` | 3 |
| `tests/test_event_engine.py` | `TestDebounce` | 4 |
| | `TestThresholds` | 2 |
| | `TestNodeCheck` | 2 |
| | `TestUpdateThresholds` | 1 |
| **РАЗОМ** | | **35 тестів** |

> ✅ **Виконання тестів:** Середовище відновлено (Python 3.12.15 + uv), всі **35 із 35 тестів успішно пройдено** (0 failed, 1 warning, час виконання 2.80s).
> Команда для запуску:
> ```powershell
> .venv\Scripts\pytest.exe -v
> ```

---

## 4. Знайдені проблеми та зауваження

### 🔴 Критичні (блокують запуск)

*Критичних проблем немає (усі усунено).*

| # | Проблема | Статус | Рішення |
|---|----------|--------|---------|
| 1 | **venv зламаний** (відсутній інтерпретатор) | ✅ **ВИПРАВЛЕНО** | Встановлено `uv`, створено `.venv` на Python 3.12.15, інстальовано залежності, всі тести пройдено |

### 🟡 Середні (обмежений функціонал)

| # | Проблема | Місце | Рекомендація |
|---|----------|-------|--------------|
| 2 | `PingCollector._ping()` — **jitter завжди `None`** (коментар «в тижні 2») | `collectors/ping.py` L73 | Запланований Тиждень 2 ✓ |
| 3 | `_detect_gateway()` у `probe.py` — не фільтрує VPN-адаптери (Radmin, vEthernet) | `probe.py` L388–415 | MainWindow має свою коректну реалізацію; уніфікувати у Тижні 2 |
| 4 | `lan_scan.py`, `traceroute.py`, `speedtest.py` — заглушки без реальної логіки | `collectors/` | Заплановані Тижні 2–3 ✓ |
| 5 | `NetworkGraph.articulation_points()`, `bridges()`, `bottlenecks()` — порожні | `analysis/graph.py` L86–99 | Запланований Тиждень 6 ✓ |

### 🟢 Рекомендації (не блокують)

| # | Рекомендація |
|---|-------------|
| 6 | Додати `conftest.py` у `tests/` для спільних фікстур |
| 7 | `db_path` у `settings.py` defaults — відносний рядок; при запуску не з кореня може не знайтися |
| 8 | У `requirements.txt` відсутній `speedtest-cli` (потрібен для F-1.6 на Тижні 2) |

---

## 5. Структура проєкту

```
Dead Zone/
├── netops/
│   ├── __main__.py              # Точка входу
│   ├── collectors/
│   │   ├── base.py              # BaseCollector (QThread)         ✅
│   │   ├── interfaces.py        # psutil rx/tx (F-1.1)            ✅
│   │   ├── ping.py              # RTT/loss (F-1.3)                ✅ базова
│   │   ├── lan_scan.py          # ARP-скан (F-1.4)                ⚙️ Тиждень 3
│   │   ├── traceroute.py        # Traceroute (F-1.5)              ⚙️ Тиждень 3
│   │   ├── speedtest.py         # Speedtest (F-1.6)               ⚙️ Тиждень 6
│   │   └── router/
│   │       ├── probe.py         # Авто-зонд SNMP/UPnP/HTTP        ✅
│   │       ├── snmp.py          # SNMP-колектор                   ✅
│   │       ├── upnp.py          # UPnP-колектор                   ✅
│   │       └── http_api.py      # HTTP API-колектор               ✅
│   ├── core/
│   │   ├── models.py            # Node/Link/Metric/Event           ✅
│   │   ├── database.py          # SQLite CRUD + агрегація          ✅
│   │   └── event_engine.py      # Сповіщення + дебаунс            ✅
│   ├── config/
│   │   └── settings.py          # Синглтон налаштувань            ✅
│   ├── analysis/
│   │   ├── graph.py             # NetworkGraph (networkx)          ✅ структура
│   │   └── recommendations.py   # Рекомендації                    ⚙️ Тиждень 6
│   └── gui/
│       ├── main_window.py       # MainWindow + темна тема          ✅
│       ├── dashboard.py         # Вкладка Дашборд                 ✅ каркас
│       ├── topology.py          # Вкладка Топологія               ✅ каркас
│       ├── events.py            # Вкладка Події                   ✅ каркас
│       └── recommendations.py   # Вкладка Рекомендації            ✅ каркас
├── tests/
│   ├── test_models.py           # 13 тестів                       ✅
│   ├── test_database.py         # 13 тестів                       ✅
│   └── test_event_engine.py     #  9 тестів                       ✅
├── data/
│   └── netops.db                # SQLite (WAL-режим, існує)
├── requirements.txt             # Усі залежності                  ✅
└── ТЗ_ NetOps Dashboard.md      # Технічне завдання
```

---

## 6. Виконання Тижня 2 — ВИКОНАНО

Відповідно до ТЗ: **«Колектори трафіку та затримок, запис у БД, перші живі графіки»**

- [x] **Виправити venv** (виконано: Python 3.12.15 + uv)
- [x] **Уніфікувати `_detect_physical_gateway()`** з фільтрацією VPN/віртуальних адаптерів (Radmin VPN, Hyper-V, VMware, Docker)
- [x] **Завершити `PingCollector`** — jitter (RFC 3550), мульти-моніторинг (шлюз 192.168.0.1 + DNS 1.1.1.1 + Internet 8.8.8.8), двомовний парсер ping
- [x] **UPnP-колектор роутера** — підтримка `WANCommonInterfaceConfig:1` SOAP GetTotalBytesReceived/GetTotalBytesSent
- [x] **Інтегрувати `InterfaceCollector`** → фільтрація віртуальних інтерфейсів, швидкість лінка, запис у SQLite БД
- [x] **Інтегрувати `PingCollector`** → запис у SQLite БД
- [x] **Живі графіки на Дашборді (pyqtgraph)**: повнорозмірні графіки динаміки швидкості (Rx/Tx), затримок RTT та втрат Loss %, перемикач джерела трафіку («🖥 Локальний ПК» vs «🌐 WAN роутера»), 6 KPI-карток з avg/max
- [x] **Покриття модульними тестами**: **71 із 71 тестів успішно пройдено (100 %)**

---

## 7. Наступний етап: Тиждень 3 (Очікує підтвердження користувача)
За ТЗ: **«Виявлення пристроїв LAN, побудова графа мережі; старт тест-плану»**
- [ ] Реалізувати `LanScanCollector` — ARP-скан + ping sweep, OUI vendor lookup
- [ ] Побудова топологічного графа мережі (`NetworkGraph`)
- [ ] Старт тест-плану та перші сценарії тестування

---

*Звіт оновлено за підсумками повного виконання завдань 2-го тижня.*

