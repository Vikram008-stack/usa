from datetime import date, datetime, timezone

from anchorline_app import mktcal as m


def utc(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


def test_winter_session_windows():
    assert m.windows(utc(2026, 12, 11, 14, 29))["trading"] is False      # 09:29 ET
    assert m.windows(utc(2026, 12, 11, 14, 30))["trading"] is True       # 09:30 ET open
    assert m.windows(utc(2026, 12, 11, 14, 5))["ingest"] is True         # 09:05 ET, ingest starts 09:00 but trading not yet
    assert m.windows(utc(2026, 12, 11, 14, 5))["trading"] is False
    assert m.windows(utc(2026, 12, 11, 21, 0))["trading"] is False       # 16:00 ET close
    assert m.windows(utc(2026, 12, 11, 21, 30))["ingest"] is True        # 16:30 ET last ingest minute
    assert m.windows(utc(2026, 12, 11, 21, 31))["ingest"] is False
    assert m.windows(utc(2026, 12, 11, 13, 50))["readiness"] is True     # 08:50 ET


def test_summer_open_uses_dst():
    assert m.windows(utc(2027, 7, 8, 13, 30))["trading"] is True         # EDT: 09:30 ET = 13:30 UTC
    assert m.windows(utc(2027, 7, 8, 13, 29))["trading"] is False


def test_weekend_holiday_and_early_close():
    assert m.windows(utc(2026, 12, 12, 15, 0))["ingest"] is False        # Saturday
    assert m.windows(utc(2026, 12, 25, 15, 0))["ingest"] is False        # Christmas
    w = m.windows(utc(2026, 12, 24, 18, 5))                              # 13:05 ET on the early-close day
    assert w["trading"] is False and w["ingest"] is True and w["close"] == "13:00"
    assert m.windows(utc(2026, 12, 24, 18, 35))["ingest"] is False       # 13:35 ET, past close + 30 min


def test_slots_and_next_poll():
    s = m.slots(date(2026, 12, 11))
    assert s[0] == utc(2026, 12, 11, 14, 0) and s[-1] == utc(2026, 12, 11, 21, 30) and len(s) == 46
    assert utc(2026, 12, 11, 14, 30) in s                                 # the 09:30 ET open slot exists
    assert m.next_poll_slot(utc(2026, 12, 11, 15, 1)) == utc(2026, 12, 11, 15, 10)
    assert m.next_poll_slot(utc(2026, 12, 11, 21, 31)) == utc(2026, 12, 14, 14, 0)   # Friday evening -> Monday 09:00 ET
    assert m.previous_poll_slot(utc(2026, 12, 11, 15, 24)) == utc(2026, 12, 11, 15, 20)
