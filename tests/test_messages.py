"""Повідомлення подій: код + параметри, переклад під час показу, старі українські записи."""
import re

from netops.core.messages import encode_msg, render_msg
from netops.i18n import set_language

_CYR = re.compile(r"[А-Яа-яІіЇїЄєҐґ]")


def test_encoded_message_renders_in_both_languages():
    text = encode_msg("ev_device_lost", name="phone")
    assert render_msg(text) == "Пристрій не відповідає: phone"
    set_language("en")
    assert render_msg(text) == "Device not responding: phone"


def test_legacy_ukrainian_records_are_translated():
    set_language("en")
    assert render_msg("Пристрій знову в мережі: tv") == "Device is back online: tv"
    assert render_msg("Виявлено новий пристрій: pc (Невідомий виробник)") == \
        "New device detected: pc (Unknown vendor)"
    assert render_msg("Канал wan: КРИТИЧНО завантаження 95.0% > 90.0%") == \
        "Link wan: CRITICAL utilization 95.0% > 90.0%"
    assert render_msg("Вузол ПК недоступний") == "Node ПК is unreachable"
    set_language("uk")
    # Українською текст лишається таким самим
    assert render_msg("Канал wan: відсутній зв'язок") == "Канал wan: відсутній зв'язок"


def test_unknown_plain_text_is_returned_unchanged():
    set_language("en")
    assert render_msg("щось інше") == "щось інше"
    assert render_msg("") == ""


def test_event_engine_descriptions_are_encoded():
    from netops.core.event_engine import EventEngine
    from netops.core.models import Link, LinkType

    events = []
    engine = EventEngine(on_event=events.append, warn_pct=70, crit_pct=90, debounce_n=1)
    link = Link(id="wan", src_id="a", dst_id="b", link_type=LinkType.WAN, capacity_bps=100e6)
    link.current_tx_bps = 95e6
    engine.check_link(link)
    assert events, "очікувалась подія"
    assert events[0].description.startswith("msg:")
    set_language("en")
    assert "CRITICAL" in render_msg(events[0].description)
    assert not _CYR.search(render_msg(events[0].description))
