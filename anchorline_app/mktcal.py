"""US exchange calendar (NYSE) used by the cloud poller. Stdlib only so the cheap gate path never imports pandas.

Three separate windows (health and news ingestion are gated apart from trading decisions):
  readiness   08:30-09:25 New York   read-only pre-session check
  ingest      09:00-16:30 New York   news polling, classification, position monitoring, heartbeat (30 min margin around the session)
  trading     09:30-close            simulated entries only (close 16:00, or 13:00 on early-close days)
"""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
# NYSE full-day closures 2026-2027 and early (13:00) closes. Source: NYSE holiday calendar; extend each December.
HOLIDAYS = {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"}
EARLY_CLOSE = {"2026-12-24": time(13, 0), "2027-11-26": time(13, 0)}
POLL_EVERY_MIN = 10          # pg_cron: */10 -> minute 0,10,..,50 (UTC), so the 09:30 ET open slot is hit in both winter (14:30 UTC) and summer (13:30 UTC)
LATE_AFTER_S = 180           # a poll that starts later than this after its scheduled slot is flagged late
OVERDUE_AFTER_S = POLL_EVERY_MIN * 60 + LATE_AFTER_S


def _et(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(ET)


def is_session_day(d) -> bool:
    return d.weekday() < 5 and d.strftime("%Y-%m-%d") not in HOLIDAYS


def close_time(d) -> time:
    return EARLY_CLOSE.get(d.strftime("%Y-%m-%d"), time(16, 0))


def windows(now=None) -> dict:
    t = _et(now)
    day = is_session_day(t)
    c = close_time(t)
    cur = t.time().replace(second=0, microsecond=0)
    ingest_end = (datetime.combine(t.date(), c) + timedelta(minutes=30)).time()
    return {"session_day": day, "et": t.isoformat(),
            "readiness": day and time(8, 30) <= cur < time(9, 30),
            "ingest": day and time(9, 0) <= cur <= ingest_end,
            "trading": day and time(9, 30) <= cur < c,
            "close": c.strftime("%H:%M")}


def open_utc(d) -> datetime:
    return datetime.combine(d, time(9, 30), tzinfo=ET).astimezone(timezone.utc)


def slots(day, every=POLL_EVERY_MIN):
    """Every scheduled poll slot (UTC) of a New York session day that falls in the ingest window."""
    out = []
    t = datetime.combine(day, time(9, 0), tzinfo=ET).astimezone(timezone.utc)
    end = datetime.combine(day, time(16, 30), tzinfo=ET).astimezone(timezone.utc)
    while t <= end:
        if t.minute % every == 0 and windows(t)["ingest"]:
            out.append(t)
        t += timedelta(minutes=1)
    return out


def next_poll_slot(now=None):
    """Next scheduled slot (UTC) after `now` that the gate will accept."""
    t = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    for _ in range(60 * 24 * 10):
        t += timedelta(minutes=1)
        if t.minute % POLL_EVERY_MIN == 0 and windows(t)["ingest"]:
            return t
    return None


def previous_poll_slot(now=None):
    t = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    for _ in range(60 * 24 * 10):
        if t.minute % POLL_EVERY_MIN == 0 and windows(t)["ingest"]:
            return t
        t -= timedelta(minutes=1)
    return None
