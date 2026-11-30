"""
config/secret_store.py
======================
Сховище секретів (SNMP community, логін і пароль роутера, токени драйверів) - версія 0.4.4.

Основне сховище - Windows Credential Manager через `keyring` (бекенд WinVaultKeyring): значення
шифрує система, у відкритому JSON їх більше немає. Якщо keyring недоступний (інша ОС, пакет не
встановлено, бекенд fail.Keyring), Settings повертається до старого файлу config/secrets.json.

Тести підмінюють сховище на MemoryStore (tests/conftest.py), тому справжній Credential Manager
користувача вони не чіпають.
"""
from __future__ import annotations

import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)

SERVICE = "DeadZone"   # назва в Credential Manager: «DeadZone» / ключ (snmp_community, router_password, ...)


class SecretStore:
    """Інтерфейс сховища: рядкові значення за ключем."""

    available: bool = False

    def get(self, key: str) -> Optional[str]:
        raise NotImplementedError

    def set(self, key: str, value: str) -> None:
        raise NotImplementedError

    def delete(self, key: str) -> None:
        raise NotImplementedError


class MemoryStore(SecretStore):
    """Сховище в пам'яті - для тестів і як заглушка."""

    available = True

    def __init__(self) -> None:
        self.data: Dict[str, str] = {}

    def get(self, key: str) -> Optional[str]:
        return self.data.get(key)

    def set(self, key: str, value: str) -> None:
        self.data[key] = value

    def delete(self, key: str) -> None:
        self.data.pop(key, None)


class KeyringStore(SecretStore):
    """Windows Credential Manager через keyring. Помилки бекенда не валять програму - лише лог."""

    def __init__(self, service: str = SERVICE) -> None:
        self._service = service
        self._keyring = None
        try:
            import keyring
            from keyring.backends import fail

            backend = keyring.get_keyring()
            if isinstance(backend, fail.Keyring):
                logger.warning("secret_store: keyring без робочого бекенда, секрети - у secrets.json")
            else:
                self._keyring = keyring
        except Exception as exc:   # noqa: BLE001 - пакет відсутній або бекенд не завантажився
            logger.warning("secret_store: keyring недоступний (%s), секрети - у secrets.json", exc)
        self.available = self._keyring is not None

    def get(self, key: str) -> Optional[str]:
        if not self._keyring:
            return None
        try:
            return self._keyring.get_password(self._service, key)
        except Exception as exc:   # noqa: BLE001
            logger.warning("secret_store: не вдалося прочитати %s: %s", key, exc)
            return None

    def set(self, key: str, value: str) -> None:
        if not self._keyring:
            raise RuntimeError("keyring unavailable")
        self._keyring.set_password(self._service, key, value)

    def delete(self, key: str) -> None:
        if not self._keyring:
            return
        try:
            self._keyring.delete_password(self._service, key)
        except Exception:   # noqa: BLE001 - запису й так немає
            pass


def default_store() -> SecretStore:
    return KeyringStore()
