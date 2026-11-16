"""
collectors/base.py
==================
Базовий клас для всіх колекторів.

Кожен колектор — це QThread, що виконує збір даних у фоні
без блокування GUI (F-1.8).

Колектор виконує такий цикл:
    while not stop_event:
        data = collect()
        emit signal
        sleep(interval)
"""

from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QThread, Signal

logger = logging.getLogger(__name__)


class BaseCollector(QThread):
    """
    Абстрактний колектор даних.

    Підкласи повинні реалізувати метод :meth:`collect`.

    Сигнали:
        error_occurred: str — рядок з описом помилки
    """

    error_occurred: Signal = Signal(str)
    initial_cycle_finished: Signal = Signal()

    def __init__(
        self,
        interval_s: float = 1.0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.interval_s = interval_s
        self._running   = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start_collecting(self) -> None:
        """Запустити колектор у фоновому потоці."""
        self._running = True
        self._initial_cycle_emitted = False
        self.start()

    def stop_collecting(self) -> None:
        """Зупинити колектор і дочекатися завершення потоку."""
        self._running = False
        self.wait(5000)  # чекати не довше 5 с

    # ------------------------------------------------------------------
    # QThread entry
    # ------------------------------------------------------------------

    def run(self) -> None:
        logger.debug("%s started (interval=%.1fs)", self.__class__.__name__, self.interval_s)
        while self._running:
            try:
                self.collect()
            except Exception as exc:  # noqa: BLE001
                logger.error("%s error: %s", self.__class__.__name__, exc)
                self.error_occurred.emit(str(exc))
            finally:
                if not self._initial_cycle_emitted:
                    self._initial_cycle_emitted = True
                    self.initial_cycle_finished.emit()
            # Використовуємо msleep замість time.sleep — дозволяє Qt
            # обробляти події і коректно завершувати потік
            self.msleep(int(self.interval_s * 1000))
        logger.debug("%s stopped", self.__class__.__name__)

    # ------------------------------------------------------------------
    # Overridable
    # ------------------------------------------------------------------

    def collect(self) -> None:
        """
        Виконати один цикл збору даних.
        Підкласи мають перевизначити цей метод.
        """
        raise NotImplementedError
