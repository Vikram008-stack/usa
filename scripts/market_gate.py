"""Prints open=true/false for the scheduled worker: US market days only (Mon-Fri, not an NYSE holiday), from 09:00 to 16:30 New York time
(regular session 09:30-16:00 plus 30 min margin either side so the open and close reactions are caught). Stdlib only, so skipped runs cost seconds."""
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

HOLIDAYS = {"2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"}


def is_open(now=None) -> bool:
    t = (now or datetime.now(ZoneInfo("America/New_York"))).astimezone(ZoneInfo("America/New_York"))
    if t.weekday() >= 5 or t.strftime("%Y-%m-%d") in HOLIDAYS:
        return False
    return (9, 0) <= (t.hour, t.minute) <= (16, 30)


if __name__ == "__main__":
    print(f"open={'true' if is_open() else 'false'}")
    sys.exit(0)
