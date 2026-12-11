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


# ------------------------------------------------------------------ position clock (3 US trading days)
from datetime import date  # noqa: E402

PILOT_FIRST_DAY = date(2026, 12, 14)     # Mesa pilot: Mon 14 - Fri 18 December 2026
PILOT_LAST_DAY = date(2026, 12, 18)
EXIT_MARGIN_MIN = 10                      # exits are submitted this many minutes before the close so a market order can fill inside the session
NO_NEW_ENTRY_AFTER = time(15, 0)          # on any day: no new simulated/paper buy after 15:00 ET (a position needs room to be monitored and sold)


def counted_days(entry, n: int = 3, pilot_last=PILOT_LAST_DAY):
    """The session dates a position held from `entry` (aware datetime) may occupy. Rule: the entry day counts as day 1 when the entry happens
    on an exchange day before that day's close; otherwise day 1 is the next exchange day. The position must be sold on or before day n,
    and (strategy choice, so completed trades can be judged by Friday) never later than the pilot's last day."""
    t = _et(entry)
    d = t.date()
    if not (is_session_day(d) and t.time() < close_time(d)):
        d = d + timedelta(days=1)
        while not is_session_day(d):
            d += timedelta(days=1)
    days = []
    while len(days) < n:
        if is_session_day(d):
            days.append(d)
        d = d + timedelta(days=1)
    if pilot_last and t.date() >= PILOT_FIRST_DAY:   # the Friday cap applies to pilot-week entries only
        capped = [x for x in days if x <= pilot_last]
        days = capped or days[:1]
    return days


def sell_by(entry, n: int = 3, pilot_last=PILOT_LAST_DAY) -> datetime:
    """UTC instant at which the exit must be SUBMITTED: EXIT_MARGIN_MIN before the close of the last counted day."""
    last = counted_days(entry, n, pilot_last)[-1]
    c = datetime.combine(last, close_time(last), tzinfo=ET) - timedelta(minutes=EXIT_MARGIN_MIN)
    return c.astimezone(timezone.utc)


def entry_allowed(now=None, first=PILOT_FIRST_DAY, last=PILOT_LAST_DAY) -> tuple:
    """(ok, reason) for opening a NEW paper position: inside the pilot week, inside the trading window, not in the final minutes of a day."""
    t = _et(now)
    w = windows(now)
    if not (first <= t.date() <= last):
        return False, f"outside the pilot window {first} to {last}"
    if not w["trading"]:
        return False, "regular session closed"
    if t.time() >= NO_NEW_ENTRY_AFTER:
        return False, "no new entries after 15:00 New York time"
    return True, "ok"
