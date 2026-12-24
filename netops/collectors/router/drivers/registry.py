"""
collectors/router/drivers/registry.py
=====================================
Реєстр драйверів роутера, вибір драйвера і деградація.

Порядок перевірки: спершу офіційні API вендорів (дають найбільше), потім стандарти (TR-064, SNMP),
потім неофіційні вебінтерфейси (лише якщо користувач дозволив експериментальні драйвери).
Драйвер, що працював минулого разу, перевіряється першим.

Жоден драйвер не валить програму: кожна помилка перетворюється на ``DriverStatus`` з поясненням,
який видно в налаштуваннях.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple, Type

from PySide6.QtCore import Signal

from netops.collectors.base import BaseCollector
from netops.collectors.router.drivers.asus import AsusDriver
from netops.collectors.router.drivers.base import (
    CAPABILITY_LABELS, MOBILE_SIGNAL, DriverAuthError, DriverError, RouterDriver,
)
from netops.collectors.router.drivers.cudy import CudyDriver
from netops.collectors.router.drivers.dlink import DlinkHnapDriver
from netops.collectors.router.drivers.huawei import HuaweiHilinkDriver
from netops.collectors.router.drivers.huawei_ont import HuaweiOntDriver
from netops.collectors.router.drivers.huawei_wifi import HuaweiWifiDriver
from netops.collectors.router.drivers.keenetic import KeeneticDriver
from netops.collectors.router.drivers.mercusys import MercusysDriver
from netops.collectors.router.drivers.mikrotik import MikrotikDriver
from netops.collectors.router.drivers.netgear import NetgearDriver
from netops.collectors.router.drivers.netgear_lte import NetgearLteDriver
from netops.collectors.router.drivers.openwrt import OpenWrtDriver
from netops.collectors.router.drivers.snmp import SnmpDriver
from netops.collectors.router.drivers.tenda import TendaDriver
from netops.collectors.router.drivers.tplink import TplinkDriver
from netops.collectors.router.drivers.tr064 import Tr064Driver
from netops.collectors.router.drivers.unifi import UnifiDriver
from netops.collectors.router.drivers.xiaomi import XiaomiDriver
from netops.collectors.router.drivers.zte import ZteDriver
from netops.collectors.router.drivers.zte_ont import ZteOntDriver
from netops.i18n import N_, _

logger = logging.getLogger(__name__)

DRIVER_CLASSES: Tuple[Type[RouterDriver], ...] = (
    MikrotikDriver, OpenWrtDriver, KeeneticDriver, UnifiDriver,   # офіційні API
    Tr064Driver, SnmpDriver,                                       # стандарти
    HuaweiHilinkDriver, ZteDriver, NetgearLteDriver,               # LTE-роутери (експериментально)
    MercusysDriver, TplinkDriver, XiaomiDriver,                    # неофіційні (експериментально):
    AsusDriver, NetgearDriver, TendaDriver,                        # Mercusys - перед TP-Link (той самий протокол)
    DlinkHnapDriver, HuaweiWifiDriver, CudyDriver,                 # Cudy - після вузьких перевірок (LuCI-сторінка)
    ZteOntDriver, HuaweiOntDriver,                                 # абонентські оптичні термінали провайдерів
)
_BY_NAME: Dict[str, Type[RouterDriver]] = {cls.name: cls for cls in DRIVER_CLASSES}

# Стани драйвера
ACTIVE = "active"
NOT_DETECTED = "not_detected"
NEEDS_LOGIN = "needs_login"
LOGIN_FAILED = "login_failed"
FAILED = "failed"
DISABLED = "disabled"          # експериментальний і не дозволений

_STATE_TEXT = {
    ACTIVE: N_("works"),
    NOT_DETECTED: N_("router type not recognized"),
    NEEDS_LOGIN: N_("router login and password are required"),
    LOGIN_FAILED: N_("the router rejected the login or password"),
    FAILED: N_("stopped after an error: {detail}"),
    DISABLED: N_("experimental; allow experimental drivers to try it"),
}

# Чого бракує без драйвера - пояснення для налаштувань
NO_DRIVER_HINT = N_(
    "Without a router driver, clients come from the LAN scan, DHCP and DNS: names may be missing and "
    "ports are unknown. Enter the router login in the settings or enable SNMP on the router."
)


def driver_class(name: str) -> Optional[Type[RouterDriver]]:
    return _BY_NAME.get(name)


def capabilities_text(caps) -> str:
    """'клієнти, імена клієнтів, порти' - активною мовою, у сталому порядку."""
    return ", ".join(_(label) for key, label in CAPABILITY_LABELS.items() if key in caps)


@dataclass
class DriverStatus:
    name: str
    state: str
    detail: str = ""
    info: Dict[str, str] = field(default_factory=dict)
    detected: bool = False         # DISABLED, але роутер саме цього типу (див. _mark_detected)

    @property
    def title(self) -> str:
        cls = driver_class(self.name)
        return cls.title if cls else self.name

    @property
    def experimental(self) -> bool:
        cls = driver_class(self.name)
        return bool(cls and cls.experimental)

    def describe(self) -> str:
        """«MikroTik RouterOS (REST): працює - клієнти, імена клієнтів, порти» активною мовою."""
        text = _(_STATE_TEXT.get(self.state, self.state)).format(detail=self.detail or "?")
        name = self.title + (_(" (experimental)") if self.experimental and self.state != DISABLED else "")
        if self.state == ACTIVE:
            cls = driver_class(self.name)
            caps = capabilities_text(cls.capabilities) if cls else ""
            model = " ".join(v for v in (self.info.get("model"), self.info.get("firmware")) if v)
            return f"{name}: {text}" + (f" — {caps}" if caps else "") + (f" ({model})" if model else "")
        return f"{name}: {text}"


def select_driver(
    host: str,
    username: str = "",
    password: str = "",
    community: str = "public",
    mode: str = "auto",
    allow_experimental: bool = False,
    preferred: Optional[str] = None,
    timeout: float = 2.5,
    classes: Optional[Tuple[Type[RouterDriver], ...]] = None,
    make: Optional[Callable[..., RouterDriver]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> Tuple[Optional[RouterDriver], List[DriverStatus]]:
    """
    Знайти робочий драйвер. Повертає (драйвер або None, стани всіх перевірених драйверів).

    mode: "auto" - перебір; "off" - без драйвера; ім'я драйвера - лише він (навіть експериментальний).
    Робочим вважається драйвер, який розпізнав роутер, увійшов і прочитав список клієнтів.
    Якщо тип роутера не визначено, недозволені експериментальні драйвери лише розпізнають його -
    без входу й без пароля, - щоб налаштування могли сказати, який саме драйвер дозволити.
    """
    if mode == "off":
        return None, []
    pool = list(classes or DRIVER_CLASSES)
    if mode != "auto":
        pool = [cls for cls in pool if cls.name == mode]
    elif preferred:
        pool.sort(key=lambda cls: cls.name != preferred)      # стабільне сортування: збережений - першим
    statuses: List[DriverStatus] = []

    def build(cls: Type[RouterDriver], user: str, secret: str) -> RouterDriver:
        factory = make if make is not None else (lambda c, *a, **kw: c(*a, **kw))   # make - для тестів
        return factory(cls, host, user, secret, timeout=timeout, community=community)

    for cls in pool:
        if should_stop is not None and should_stop():     # вихід з програми під час перебору
            break
        if cls.experimental and not allow_experimental and mode != cls.name:
            statuses.append(DriverStatus(cls.name, DISABLED))
            continue
        driver = build(cls, username, password)
        status = probe_driver(driver)
        statuses.append(status)
        if status.state == ACTIVE:
            return driver, statuses
        driver.close()
    if all(s.state in (NOT_DETECTED, DISABLED) for s in statuses):
        _mark_detected(statuses, lambda cls: build(cls, "", ""), should_stop)
    return None, statuses


def _mark_detected(statuses: List[DriverStatus], build: Callable[[Type[RouterDriver]], RouterDriver],
                   should_stop: Optional[Callable[[], bool]]) -> None:
    """Позначити перший вимкнений драйвер, який упізнає роутер. Лише detect(), без входу."""
    for status in statuses:
        if should_stop is not None and should_stop():
            return
        cls = driver_class(status.name)
        if status.state != DISABLED or cls is None:
            continue
        driver = build(cls)
        try:
            status.detected = bool(driver.detect())
        except DriverError:
            pass
        except Exception:  # noqa: BLE001  (помилка в коді драйвера не має валити зонд)
            logger.exception("Driver %s crashed", status.name)
        finally:
            driver.close()
        if status.detected:
            return


def probe_driver(driver: RouterDriver) -> DriverStatus:
    """Перевірити один драйвер: розпізнати, увійти, прочитати клієнтів. Ніколи не кидає виняток."""
    try:
        if not driver.detect():
            return DriverStatus(driver.name, NOT_DETECTED)
        driver.ensure_login()
        driver.clients()
        return DriverStatus(driver.name, ACTIVE, info=dict(driver.info))
    except DriverAuthError as exc:
        if str(exc) == "no credentials":
            state = NEEDS_LOGIN
        else:
            state = LOGIN_FAILED if driver.password or not driver.requires_login else NEEDS_LOGIN
        return DriverStatus(driver.name, state, info=dict(driver.info))
    except DriverError as exc:
        return DriverStatus(driver.name, NOT_DETECTED if not driver.info else FAILED, str(exc), dict(driver.info))
    except Exception as exc:  # noqa: BLE001  (помилка в коді драйвера не має валити зонд)
        logger.exception("Driver %s crashed", driver.name)
        return DriverStatus(driver.name, FAILED, exc.__class__.__name__)


class RouterDriverCollector(BaseCollector):
    """
    Періодично читає клієнтів через обраний драйвер.

    Сигнали:
        clients_ready(dict)  {"router", "source": ім'я драйвера, "clients"?: [ClientInfo.as_dict()],
                              "mobile"?: MobileSignal.as_dict()} - див. poll_once
        driver_failed(DriverStatus)  драйвер вимкнено: експериментальний - після першої помилки,
                                      інші - після ``max_failures`` помилок поспіль.
    """

    clients_ready: Signal = Signal(object)
    driver_failed: Signal = Signal(object)

    def __init__(self, driver: RouterDriver, interval_s: float = 60.0, max_failures: int = 3,
                 signal_interval_s: float = 20.0, parent=None) -> None:
        # Сигнал мобільної мережі змінюється швидше, ніж список клієнтів: LTE-драйвер опитується
        # кожні signal_interval_s, а клієнти - як і раніше, раз на interval_s.
        has_signal = MOBILE_SIGNAL in driver.capabilities
        tick = min(interval_s, signal_interval_s) if has_signal else interval_s
        super().__init__(interval_s=tick, parent=parent)
        self.driver = driver
        self.max_failures = 1 if driver.experimental else max_failures
        self._failures = 0
        self._has_signal = has_signal
        self._clients_every = max(1, round(interval_s / tick))
        self._cycle = 0

    def poll_once(self) -> Tuple[Optional[dict], Optional[DriverStatus]]:
        """
        Один цикл без потоку: (дані або None, статус вимкнення або None).
        Дані: {"router", "source", "clients"?: [...], "mobile"?: MobileSignal.as_dict()} - «clients» є лише
        в циклах опитування клієнтів. Збій читання сигналу не вимикає драйвер (клієнти важливіші).
        """
        payload = {"router": self.driver.host, "source": self.driver.name}
        if self._cycle % self._clients_every == 0:
            try:
                payload["clients"] = [c.as_dict() for c in self.driver.clients()]
            except DriverAuthError:
                self.driver._logged_in = False      # сесія могла завершитись - наступний цикл увійде знову
                return self._fail(LOGIN_FAILED, "")
            except DriverError as exc:
                return self._fail(FAILED, str(exc))
            except Exception as exc:  # noqa: BLE001
                logger.exception("Driver %s crashed", self.driver.name)
                return self._fail(FAILED, exc.__class__.__name__)
        self._cycle += 1
        if self._has_signal:
            try:
                signal = self.driver.mobile_signal()
            except DriverAuthError:
                self.driver._logged_in = False
                signal = None
            except Exception as exc:  # noqa: BLE001
                logger.warning("Driver %s: mobile signal: %s", self.driver.name, exc)
                signal = None
            if signal is not None:
                payload["mobile"] = signal.as_dict()
        self._failures = 0
        if "clients" not in payload and "mobile" not in payload:
            return None, None
        return payload, None

    def _fail(self, state: str, detail: str):
        self._failures += 1
        logger.warning("Router driver %s: %s %s (%d/%d)", self.driver.name, state, detail,
                       self._failures, self.max_failures)
        if self._failures >= self.max_failures:
            return None, DriverStatus(self.driver.name, state, detail, dict(self.driver.info))
        return None, None

    def collect(self) -> None:
        data, failed = self.poll_once()
        if data is not None:
            self.clients_ready.emit(data)
        if failed is not None:
            self._running = False               # драйвер знижено до «недоступно»; програма працює далі
            self.driver_failed.emit(failed)
