"""
tools/i18n.py
=============
Керування каталогами перекладів Dead Zone (формат gettext: .pot / .po / .mo, без зовнішніх залежностей).

    python tools/i18n.py update    # витягти рядки з коду, оновити deadzone.pot і всі .po
    python tools/i18n.py compile   # зібрати .mo з .po (потрібно після кожної зміни перекладів)
    python tools/i18n.py check     # усі рядки перекладені, {плейсхолдери} збігаються, немає зайвих

Файли .po/.pot стандартні: їх можна відкривати в Poedit, Weblate тощо. Рядки в коді позначаються
``_("...")``, ``N_("...")``, ``pgettext("контекст", "...")``, ``ngettext("one", "many", n)``.
"""
from __future__ import annotations

import array
import ast
import re
import struct
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "netops"
LOCALE = PACKAGE / "locale"
DOMAIN = "deadzone"
# мови з каталогом (англійська - вихідна, каталог не потрібен)
LANGUAGES = ("uk", "zh", "hi", "es", "ar", "fr", "bn", "pt", "ur", "id", "de", "ja", "tr", "ko", "vi", "it", "pl")

_ONE = "nplurals=1; plural=0;"
_TWO = "nplurals=2; plural=(n != 1);"
_TWO_ZERO = "nplurals=2; plural=(n > 1);"

PLURAL_FORMS = {
    "uk": "nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);",
    "pl": "nplurals=3; plural=(n==1 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);",
    "ar": "nplurals=6; plural=(n==0 ? 0 : n==1 ? 1 : n==2 ? 2 : n%100>=3 && n%100<=10 ? 3 : n%100>=11 ? 4 : 5);",
    "zh": _ONE, "ja": _ONE, "ko": _ONE, "vi": _ONE, "id": _ONE,
    "fr": _TWO_ZERO, "pt": _TWO_ZERO, "hi": _TWO_ZERO, "bn": _TWO_ZERO,
    "es": _TWO, "de": _TWO, "it": _TWO, "tr": _TWO, "ur": _TWO,
}

Key = Tuple[str, str]   # (контекст, msgid)


class Entry:
    def __init__(self, ctx: str, msgid: str, plural: Optional[str] = None) -> None:
        self.ctx = ctx
        self.msgid = msgid
        self.plural = plural
        self.msgstr: List[str] = []
        self.refs: List[str] = []
        self.fuzzy = False


# ---------------------------------------------------------------------------
# Витягування рядків з коду
# ---------------------------------------------------------------------------

def _literal(node: ast.AST) -> Optional[str]:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def extract() -> Dict[Key, Entry]:
    entries: Dict[Key, Entry] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        if path.name == "i18n.py" and path.parent == PACKAGE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else None
            args = node.args
            key: Optional[Key] = None
            plural: Optional[str] = None
            if name in ("_", "N_") and args and _literal(args[0]) is not None:
                key = ("", _literal(args[0]))
            elif name == "pgettext" and len(args) >= 2 and _literal(args[0]) is not None and _literal(args[1]) is not None:
                key = (_literal(args[0]), _literal(args[1]))
            elif name == "ngettext" and len(args) >= 2 and _literal(args[0]) is not None and _literal(args[1]) is not None:
                key, plural = ("", _literal(args[0])), _literal(args[1])
            if key is None or not key[1]:
                continue
            entry = entries.setdefault(key, Entry(key[0], key[1], plural))
            if plural:
                entry.plural = plural
            entry.refs.append(f"{rel}:{node.lineno}")
    return entries


# ---------------------------------------------------------------------------
# Формат .po
# ---------------------------------------------------------------------------

_ESC = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\t": "\\t"}
_UNESC = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}


def _quote(text: str) -> str:
    return '"' + "".join(_ESC.get(ch, ch) for ch in text) + '"'


def _unquote(token: str) -> str:
    body = token.strip()[1:-1]
    return re.sub(r"\\(.)", lambda m: _UNESC.get(m.group(1), m.group(1)), body)


def read_po(path: Path) -> Tuple[Dict[Key, Entry], str]:
    """Прочитати .po: (записи, заголовок)."""
    entries: Dict[Key, Entry] = {}
    header = ""
    field: Optional[str] = None
    ctx = msgid = ""
    plural: Optional[str] = None
    msgstr: List[str] = []
    fuzzy = False
    pending_fuzzy = False

    def flush() -> None:
        nonlocal header, ctx, msgid, plural, msgstr, fuzzy
        if field is None and not msgid and not msgstr:
            return
        if msgid == "" and not ctx:
            header = msgstr[0] if msgstr else ""
        else:
            entry = Entry(ctx, msgid, plural)
            entry.msgstr = msgstr
            entry.fuzzy = fuzzy
            entries[(ctx, msgid)] = entry
        ctx, msgid, plural, msgstr, fuzzy = "", "", None, [], False

    if not path.exists():
        return entries, header
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            flush()
            field = None
            continue
        if line.startswith("#"):
            if line.startswith("#,") and "fuzzy" in line:
                pending_fuzzy = True
            continue
        if line.startswith('"'):
            text = _unquote(line)
            if field == "msgctxt":
                ctx += text
            elif field == "msgid":
                msgid += text
            elif field == "msgid_plural":
                plural = (plural or "") + text
            elif field and field.startswith("msgstr") and msgstr:
                msgstr[-1] += text
            continue
        m = re.match(r"(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?)\s+(\".*\")$", line)
        if not m:
            continue
        kw, token = m.group(1), m.group(2)
        if kw in ("msgctxt", "msgid") and field and field.startswith("msgstr"):
            flush()
        if field is None and kw in ("msgctxt", "msgid"):
            fuzzy = pending_fuzzy
            pending_fuzzy = False
        field = kw
        text = _unquote(token)
        if kw == "msgctxt":
            ctx = text
        elif kw == "msgid":
            msgid = text
        elif kw == "msgid_plural":
            plural = text
        else:
            msgstr.append(text)
    flush()
    return entries, header


def write_po(path: Path, entries: List[Entry], header: str) -> None:
    out: List[str] = ['msgid ""', 'msgstr ""']
    for line in header.rstrip("\n").split("\n"):
        out.append(_quote(line + "\n"))
    out.append("")
    for e in entries:
        for ref in e.refs[:3]:
            out.append(f"#: {ref}")
        if e.fuzzy:
            out.append("#, fuzzy")
        if e.ctx:
            out.append("msgctxt " + _quote(e.ctx))
        out.append("msgid " + _quote(e.msgid))
        if e.plural is not None:
            out.append("msgid_plural " + _quote(e.plural))
            forms = e.msgstr or ["", ""]
            for i, text in enumerate(forms):
                out.append(f"msgstr[{i}] " + _quote(text))
        else:
            out.append("msgstr " + _quote(e.msgstr[0] if e.msgstr else ""))
        out.append("")
    path.write_text("\n".join(out), encoding="utf-8")


def _header(lang: str) -> str:
    lines = [
        "Project-Id-Version: Dead Zone",
        f"Language: {lang}" if lang else "Language:",
        "MIME-Version: 1.0",
        "Content-Type: text/plain; charset=UTF-8",
        "Content-Transfer-Encoding: 8bit",
    ]
    if lang in PLURAL_FORMS:
        lines.append("Plural-Forms: " + PLURAL_FORMS[lang])
    else:
        lines.append("Plural-Forms: nplurals=2; plural=(n != 1);")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Команди
# ---------------------------------------------------------------------------

def po_path(lang: str) -> Path:
    return LOCALE / lang / "LC_MESSAGES" / f"{DOMAIN}.po"


def mo_path(lang: str) -> Path:
    return po_path(lang).with_suffix(".mo")


def sorted_entries(found: Dict[Key, Entry]) -> List[Entry]:
    return sorted(found.values(), key=lambda e: (e.refs[0] if e.refs else "", e.ctx, e.msgid))


def cmd_update() -> int:
    found = extract()
    LOCALE.mkdir(parents=True, exist_ok=True)
    entries = sorted_entries(found)
    write_po(LOCALE / f"{DOMAIN}.pot", entries, _header(""))
    for lang in LANGUAGES:
        old, _hdr = read_po(po_path(lang))
        merged: List[Entry] = []
        for entry in entries:
            new = Entry(entry.ctx, entry.msgid, entry.plural)
            new.refs = entry.refs
            prev = old.get((entry.ctx, entry.msgid))
            if prev is not None:
                new.msgstr, new.fuzzy = prev.msgstr, prev.fuzzy
            merged.append(new)
        po_path(lang).parent.mkdir(parents=True, exist_ok=True)
        write_po(po_path(lang), merged, _header(lang))
        missing = sum(1 for e in merged if not any(e.msgstr))
        gone = len(set(old) - set(found))
        print(f"{lang}: {len(merged)} рядків, без перекладу: {missing}, прибрано застарілих: {gone}")
    return 0


def cmd_compile() -> int:
    for lang in LANGUAGES:
        entries, header = read_po(po_path(lang))
        messages: Dict[bytes, bytes] = {b"": header.encode("utf-8")}
        for e in entries.values():
            if e.fuzzy or not any(e.msgstr):
                continue
            key = e.msgid if not e.ctx else f"{e.ctx}\x04{e.msgid}"
            if e.plural is not None:
                key = key + "\0" + e.plural
                value = "\0".join(e.msgstr)
            else:
                value = e.msgstr[0]
            messages[key.encode("utf-8")] = value.encode("utf-8")
        keys = sorted(messages)
        ids = strs = b""
        offsets = []
        for k in keys:
            offsets.append((len(ids), len(k), len(strs), len(messages[k])))
            ids += k + b"\0"
            strs += messages[k] + b"\0"
        keystart = 7 * 4 + 16 * len(keys)
        valuestart = keystart + len(ids)
        koffsets, voffsets = [], []
        for o1, l1, o2, l2 in offsets:
            koffsets += [l1, o1 + keystart]
            voffsets += [l2, o2 + valuestart]
        blob = struct.pack("Iiiiiii", 0x950412DE, 0, len(keys), 7 * 4, 7 * 4 + len(keys) * 8, 0, 0)
        blob += array.array("i", koffsets + voffsets).tobytes() + ids + strs
        mo_path(lang).write_bytes(blob)
        print(f"{lang}: {mo_path(lang).relative_to(ROOT)} ({len(keys) - 1} рядків)")
    return 0


_PLACEHOLDER = re.compile(r"\{(\w*)\}")


def check_problems() -> List[str]:
    """Список проблем каталогів (порожній, якщо все гаразд)."""
    problems: List[str] = []
    found = extract()
    for lang in LANGUAGES:
        entries, _hdr = read_po(po_path(lang))
        for key, src in found.items():
            e = entries.get(key)
            label = f"{lang}: {src.refs[0]} {src.msgid[:50]!r}"
            if e is None or not any(e.msgstr):
                problems.append(f"немає перекладу - {label}")
                continue
            if e.fuzzy:
                problems.append(f"fuzzy - {label}")
            forms = [src.msgid] + ([src.plural] if src.plural else [])
            wanted = {p for text in forms for p in _PLACEHOLDER.findall(text)}
            for text in e.msgstr:
                if not text:
                    problems.append(f"порожня форма - {label}")
                elif {p for p in _PLACEHOLDER.findall(text)} != wanted:
                    problems.append(f"плейсхолдери не збігаються - {label}")
        for key in set(entries) - set(found):
            problems.append(f"{lang}: застарілий запис {key[1][:50]!r}")
        if not mo_path(lang).exists():
            problems.append(f"{lang}: немає {mo_path(lang).name} (python tools/i18n.py compile)")
    return problems


def cmd_check() -> int:
    problems = check_problems()
    for line in problems:
        print(line)
    print("OK" if not problems else f"Проблем: {len(problems)}")
    return 1 if problems else 0


def main(argv: List[str]) -> int:
    commands = {"update": cmd_update, "compile": cmd_compile, "check": cmd_check}
    if len(argv) != 2 or argv[1] not in commands:
        print(__doc__)
        return 2
    return commands[argv[1]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
