"""Драйвери роутерів: спільний інтерфейс (base), реєстр і вибір (registry), модулі вендорів."""

import warnings

try:  # локальні роутери мають самопідписані сертифікати; попередження urllib3 лише засмічують журнал
    from urllib3.exceptions import InsecureRequestWarning

    warnings.filterwarnings("ignore", category=InsecureRequestWarning)
except ImportError:  # pragma: no cover
    pass
