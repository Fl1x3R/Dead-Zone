"""
netops/i18n.py
==============
Переклад інтерфейсу на gettext.

Вихідна мова рядків у коді - англійська (msgid). Переклади лежать у каталогах
``netops/locale/<мова>/LC_MESSAGES/deadzone.mo`` (джерело - ``deadzone.po``). Для англійської каталог
не потрібен: рядок із коду і є англійським текстом.

    from netops.i18n import _
    label.setText(_("Settings"))
    status.setText(_("Found {n} devices").format(n=5))

Статичні рядки (константи модуля, таблиці), що перекладаються пізніше, позначаються ``N_("...")``
і перекладаються в момент показу: ``_(TEXT)``. Керування каталогами - ``python tools/i18n.py``.
"""
from __future__ import annotations

import gettext
from functools import lru_cache
from pathlib import Path

DOMAIN = "deadzone"
LANGUAGES = ("uk", "en", "zh", "hi", "es", "ar", "fr", "bn", "pt", "ur", "id", "de", "ja", "tr", "ko", "vi",
             "it", "pl")
RTL_LANGUAGES = ("ar", "ur")     # пишуться справа наліво: інтерфейс дзеркалиться
DEFAULT_LANGUAGE = "uk"
LOCALE_DIR = Path(__file__).resolve().parent / "locale"

_current = DEFAULT_LANGUAGE


@lru_cache(maxsize=None)
def _catalog(lang: str) -> gettext.NullTranslations:
    """Каталог перекладів мови (без файла - рядки лишаються англійськими)."""
    return gettext.translation(DOMAIN, localedir=str(LOCALE_DIR), languages=[lang], fallback=True)


def set_language(lang: str) -> None:
    """Задати активну мову застосунку (код із LANGUAGES)."""
    global _current
    _current = lang if lang in LANGUAGES else DEFAULT_LANGUAGE


def current_language() -> str:
    return _current


def is_rtl() -> bool:
    return _current in RTL_LANGUAGES


def _(msgid: str) -> str:
    """Переклад рядка активною мовою."""
    return _catalog(_current).gettext(msgid)


def N_(msgid: str) -> str:
    """Позначка для витягування рядка в каталог без негайного перекладу."""
    return msgid


def pgettext(context: str, msgid: str) -> str:
    """Переклад із контекстом (однакові англійські рядки з різним значенням)."""
    return _catalog(_current).pgettext(context, msgid)


def ngettext(singular: str, plural: str, n: int) -> str:
    """Переклад із формою множини (в українській три форми: 1 / 2-4 / 5+)."""
    return _catalog(_current).ngettext(singular, plural, n)
