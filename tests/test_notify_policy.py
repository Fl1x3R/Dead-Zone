"""Політика сповіщень: режими типів подій, тихі години, «лише незнайомі», сумісність зі старим прапорцем."""
import json
from datetime import datetime

import netops.config.settings as settings_module
from netops.config.settings import Settings
from netops.core.models import Event, EventLevel, EventType
from netops.core.notify_policy import DEFAULT_NOTIFICATIONS, NotificationPolicy, in_quiet_hours, merged_config

NOON = datetime(2026, 11, 30, 12, 0)


def _ev(ev_type, level=EventLevel.WARNING):
    return Event(level=level, event_type=ev_type, obj_id="x", description="d")


def test_defaults_keep_previous_behaviour():
    p = NotificationPolicy(None)
    assert p.should_popup(_ev(EventType.NODE_OFFLINE), now=NOON)                         # зник пристрій
    assert p.should_popup(_ev(EventType.LINK_CRITICAL, EventLevel.CRITICAL), now=NOON)
    assert not p.should_popup(_ev(EventType.NODE_DISCOVERED, EventLevel.INFO), now=NOON)  # новий - лише журнал
    assert p.should_log(_ev(EventType.NODE_DISCOVERED, EventLevel.INFO))
    assert not p.should_popup(_ev(EventType.LINK_NORMAL, EventLevel.INFO), now=NOON)      # норма - лише журнал


def test_modes_popup_log_off():
    p = NotificationPolicy({"modes": {"latency": "off", "loss": "log", "device_new": "popup"}})
    assert not p.should_log(_ev(EventType.LATENCY)) and not p.should_popup(_ev(EventType.LATENCY), now=NOON)
    assert p.should_log(_ev(EventType.LOSS)) and not p.should_popup(_ev(EventType.LOSS), now=NOON)
    assert p.should_popup(_ev(EventType.NODE_DISCOVERED, EventLevel.INFO), now=NOON)


def test_only_unknown_devices_narrows_device_popups():
    p = NotificationPolicy({"modes": {"device_new": "popup"}}, only_unknown_devices=True)
    ev = _ev(EventType.NODE_DISCOVERED, EventLevel.INFO)
    assert p.should_popup(ev, trusted=False, now=NOON)
    assert not p.should_popup(ev, trusted=True, now=NOON)


def test_quiet_hours_across_midnight_mute_popups_but_not_log():
    cfg = {"quiet_hours": {"enabled": True, "start": "23:00", "end": "07:00"}}
    p = NotificationPolicy(cfg)
    ev = _ev(EventType.NODE_OFFLINE)
    assert not p.should_popup(ev, now=datetime(2026, 11, 30, 23, 30))
    assert not p.should_popup(ev, now=datetime(2026, 12, 1, 6, 59))
    assert p.should_popup(ev, now=datetime(2026, 12, 1, 7, 0))
    assert p.should_log(ev)


def test_quiet_hours_same_day_and_disabled():
    cfg = merged_config({"quiet_hours": {"enabled": True, "start": "13:00", "end": "15:00"}})
    assert in_quiet_hours(cfg, datetime(2026, 1, 1, 14, 0))
    assert not in_quiet_hours(cfg, datetime(2026, 1, 1, 12, 0))
    assert not in_quiet_hours(merged_config(None), datetime(2026, 1, 1, 0, 0))


def test_broken_values_fall_back_to_defaults():
    cfg = merged_config({"modes": {"latency": "loud", "nope": "popup"}, "rtt_warn_ms": "abc",
                         "quiet_hours": {"enabled": True, "start": "25:99"}})
    assert cfg["modes"]["latency"] == DEFAULT_NOTIFICATIONS["modes"]["latency"]
    assert "nope" not in cfg["modes"]
    assert cfg["rtt_warn_ms"] == DEFAULT_NOTIFICATIONS["rtt_warn_ms"]
    assert cfg["quiet_hours"]["start"] == "23:00"


def test_old_only_unknown_flag_turns_device_popups_on():
    settings_module._SETTINGS_FILE.write_text(json.dumps({"notify_only_unknown_devices": True}), encoding="utf-8")
    modes = Settings.instance().get("notifications")["modes"]
    assert modes["device_new"] == "popup" and modes["device_online"] == "popup"


def test_reset_restores_notification_defaults():
    s = Settings.instance()
    s.get("notifications")["modes"]["latency"] = "off"
    s.set("close_to_tray", True)
    s.reset_to_defaults()
    assert s.get("notifications") == DEFAULT_NOTIFICATIONS
    assert s.get("close_to_tray") is False
    assert DEFAULT_NOTIFICATIONS["modes"]["latency"] == "popup"   # типові значення не зіпсовані
