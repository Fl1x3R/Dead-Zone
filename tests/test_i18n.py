"""
Тести перекладу (gettext): каталог повний і зібраний, множина, а в коді немає залишків старого підходу.
"""
import ast
import importlib.util
import re
from pathlib import Path

import pytest

from netops.i18n import N_, _, ngettext, pgettext, set_language

ROOT = Path(__file__).resolve().parent.parent
_CYR = re.compile(r"[А-Яа-яІіЇїЄєҐґ]")


def _tool():
    spec = importlib.util.spec_from_file_location("i18n_tool", ROOT / "tools" / "i18n.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_catalog_is_complete_and_compiled():
    """Усі рядки з коду є в каталозі uk, плейсхолдери збігаються, .mo зібрано (python tools/i18n.py compile)."""
    problems = _tool().check_problems()
    assert problems == [], "\n".join(problems)


def test_compiled_catalog_is_up_to_date():
    """.mo відповідає .po: після зміни перекладів його треба перезібрати."""
    tool = _tool()
    entries, _hdr = tool.read_po(tool.po_path("uk"))
    set_language("uk")
    for (ctx, msgid), entry in entries.items():
        if entry.plural is not None or not any(entry.msgstr):
            continue
        translated = pgettext(ctx, msgid) if ctx else _(msgid)
        assert translated == entry.msgstr[0], f"застарілий .mo для {msgid!r}"


def test_english_is_the_source_language():
    set_language("en")
    assert _("Settings") == "Settings"
    assert pgettext("button", "Layout") == "Layout"
    set_language("uk")
    assert _("Settings") == "Налаштування"
    assert pgettext("button", "Layout") == "Розмістити"
    assert pgettext("chart windows menu", "Layout") == "Layout"   # немає перекладу - лишається msgid


def test_unknown_and_empty_strings_are_safe():
    set_language("uk")
    assert _("this text is not in the catalog") == "this text is not in the catalog"
    assert N_("marker only") == "marker only"


@pytest.mark.parametrize("n, expected", [
    (1, "вузол"), (2, "вузли"), (5, "вузлів"), (11, "вузлів"), (21, "вузол"), (22, "вузли"),
])
def test_ukrainian_plural_forms(n, expected):
    set_language("uk")
    text = ngettext(
        "Single point of failure: {name}. Its failure cuts {lost} node off from the gateway. "
        "A backup link or a separate router would help this segment.",
        "Single point of failure: {name}. Its failure cuts {lost} nodes off from the gateway. "
        "A backup link or a separate router would help this segment.",
        n,
    ).format(name="x", lost=n)
    assert f"{n} {expected}." in text


def test_english_plural_forms():
    set_language("en")
    one = ngettext("{n} node", "{n} nodes", 1)
    many = ngettext("{n} node", "{n} nodes", 5)
    assert (one, many) == ("{n} node", "{n} nodes")


def _ui_python_files():
    skip = {ROOT / "netops" / "i18n.py"}
    return [p for p in sorted((ROOT / "netops").rglob("*.py")) if p not in skip]


def test_no_old_translation_api_left():
    """Старий словниковий переклад (tr/tr_enum, gui/i18n) прибрано повністю."""
    assert not (ROOT / "netops" / "gui" / "i18n.py").exists()
    for path in _ui_python_files() + sorted((ROOT / "tests").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert node.module != "netops.gui.i18n", f"{path.name}:{node.lineno}"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in {"tr", "tr_enum", "set_i18n_language"}, f"{path.name}:{node.lineno}"


# Файли, де кирилиця у літералах призначена не для інтерфейсу:
#   labels.py, messages.py - розпізнавання старих українських записів у базі;
#   ping.py, netutil.py, connection.py - розбір локалізованого виводу ping/ipconfig/netsh Windows.
_CYRILLIC_ALLOWED = {"labels.py", "messages.py", "ping.py", "netutil.py", "connection.py", "wifi.py"}
_LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical"}


# Назви мов пишуться рідною мовою (так прийнято в перемикачах мови)
_LANGUAGE_NAMES = {"Українська (UK)"}   # settings_tab.py та setup_screen.py


def _cyrillic_ui_strings(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    skip = set()
    for node in ast.walk(tree):
        # docstring
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                skip.add(id(body[0].value))
        # повідомлення журналу розробника: logger.warning("...")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _LOG_METHODS:
            skip.update(id(c) for c in ast.walk(node) if isinstance(c, ast.Constant))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip \
                and _CYR.search(node.value):
            # таблиці стилів Qt (/* коментарі */) і схема SQL (-- коментарі) - не інтерфейс
            if "/*" in node.value or "CREATE TABLE" in node.value or "PRAGMA" in node.value:
                continue
            if node.value in _LANGUAGE_NAMES:
                continue
            yield node.lineno, node.value[:60]


def test_no_hardcoded_ukrainian_in_interface_code():
    """Усі видимі рядки йдуть через _() / N_(), а не українським літералом у коді."""
    found = []
    for path in _ui_python_files():
        if path.name in _CYRILLIC_ALLOWED:
            continue
        for lineno, text in _cyrillic_ui_strings(path):
            found.append(f"{path.relative_to(ROOT)}:{lineno}: {text!r}")
    assert found == [], "\n".join(found)


def test_underscore_is_not_shadowed_where_translation_is_used():
    """`_` - функція перекладу; у функції, що її викликає, `_` не може бути змінною чи параметром."""
    found = []
    for path in _ui_python_files():
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            nodes = list(ast.walk(fn))
            shadows = any(isinstance(x, ast.Name) and x.id == "_" and isinstance(x.ctx, ast.Store) for x in nodes) \
                or any(isinstance(a, ast.arg) and a.arg == "_" for a in ast.walk(fn.args))
            calls = any(isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id == "_" for x in nodes)
            if shadows and calls:
                found.append(f"{path.relative_to(ROOT)}:{fn.lineno}")
    assert found == [], "\n".join(found)
