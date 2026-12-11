"""Watchlist conversion rule:  WATCH -> RECHECK -> RISK -> BUY or SKIP (or EXPIRED).

An entry is opened for a news event that reached Stage 2 and cleared the research-shortlist floors but was not trade-ready. It records ONE sentence a person
can read: what we are waiting for, when it was last checked, what happens if that clears, and when it expires. Entries are rechecked on every market-hours poll
(including polls with zero new articles) under the SAME event id. The original decision row is never rewritten.

Promotion rule (TRIAL, v1 kept as the comparison): company >= 50 and event >= 60, verified company-specific event, only the matrix blocks it. Positive expected
net return after costs, >= 30 comparable past events, Risk and execution checks are all still required.
"""
import hashlib
import json
from datetime import datetime, time, timedelta, timezone

from . import mktcal

PROMOTION = {"min_company": 50.0, "min_event": 60.0}          # TRIAL, unvalidated; applies only to rechecks, never to first-time decisions
STATE_KEY = "watchlist"
OPEN_STATES = ("WATCH", "RECHECK")
ENTRY_OPPORTUNITY_DAYS = 2        # strategy choice: the news edge is assumed gone after the second counted session (the 3-day hold needs the rest)


def expiry_for(received: datetime, pilot_last=mktcal.PILOT_LAST_DAY) -> datetime:
    """UTC instant. Tied to the remaining entry opportunity: 15:00 ET (the last entry time) on the 2nd counted session day of the event, never after the
    pilot's last entry day. Day 1 is the received day if it was received before that day's close, else the next session."""
    days = mktcal.counted_days(received, ENTRY_OPPORTUNITY_DAYS, None)
    d = days[-1]
    if pilot_last and d > pilot_last:
        d = pilot_last
    return datetime.combine(d, mktcal.NO_NEW_ENTRY_AFTER, tzinfo=mktcal.ET).astimezone(timezone.utc)


def _pct(x):
    return None if x is None else round(float(x) * 100, 3)


def blockers(j: dict, cuts=None) -> list:
    """Every Stage 2 rule that stopped the event, with the actual value, the required value and what would have to change."""
    s2 = j.get("stage2") or {}
    cs = s2.get("comparable") or {}
    out = []
    comp, ev = float(s2.get("company_score", 0)), float(s2.get("event_score", 0))
    med = 60.0
    if s2.get("matrix_decision") not in ("Priority candidate", "Standard candidate", "Candidate with additional checks"):
        out.append({"rule": "investment matrix", "actual": f"company {comp:.0f} ({s2.get('company_band')}), event {ev:.0f} ({s2.get('event_band')}) -> {s2.get('matrix_decision')}",
                    "required": f"High band (80+) on company or event, or Medium/Medium with additional checks; Medium starts at {med:.0f}",
                    "change": ("; ".join(x for x in (f"event score {ev:.0f} -> {med:.0f} (+{med - ev:.0f})" if ev < med else "", f"company score {comp:.0f} -> {med:.0f} (+{med - comp:.0f})" if comp < med else "") if x)
                               + " just to reach Medium/Medium, which is still only Wait (a High band is needed to pass)")})
    if cs.get("exp_net") is not None:
        if cs["exp_net"] <= 0:
            out.append({"rule": "positive expected net return after costs", "actual": f"{_pct(cs['exp_net'])}% from {cs['n']} past events ({cs.get('group')})", "required": "above 0% and at least 30 comparable events",
                        "change": "similar past events would have to have made money after costs; history cannot change, so only a different comparison group (a pending fact) or new data could"})
    else:
        out.append({"rule": "enough comparable history", "actual": f"{cs.get('n')} comparable events", "required": "at least 30", "change": "more comparable past events"})
    return out


def waiting_text(e: dict) -> str:
    """The acceptance sentence."""
    if e.get("state") in ("SKIP", "EXPIRED", "BUY"):
        return e.get("resolution") or ""
    x = e["waiting_for"][0]["text"] if e.get("waiting_for") else "a change in the unresolved condition"
    last = e.get("last_check") or "not yet rechecked"
    return f"We are waiting for {x}. It was last checked at {last}. If that clears, it goes to Risk; otherwise it expires at {e['expiry']}."


def make_entry(j: dict, a: dict, received_iso: str) -> dict:
    s2 = j.get("stage2") or {}
    cs = s2.get("comparable") or {}
    received = datetime.fromisoformat(received_iso.replace("Z", "+00:00"))
    bl = blockers(j)
    ev, comp = float(s2.get("event_score", 0)), float(s2.get("company_score", 0))
    if ev < PROMOTION["min_event"]:
        wait = f"the event score to reach {PROMOTION['min_event']:.0f} (now {ev:.0f}), through new confirming information about this event"
    elif comp < PROMOTION["min_company"]:
        wait = f"the company score to reach {PROMOTION['min_company']:.0f} (now {comp:.0f})"
    else:
        wait = "a positive expected net return after costs for this kind of event (now " + str(_pct(cs.get("exp_net"))) + "%)"
    return {"event_id": j["event_id"], "symbol": j["symbol"], "article": {k: a.get(k) for k in ("id", "headline", "summary", "source", "url", "created_at", "symbol")},
            "state": "WATCH", "opened": received_iso, "expiry": expiry_for(received).isoformat(),
            "waiting_for": [{"text": wait, "blockers": bl}], "blockers": bl, "last_check": None, "next_check": "next 10-minute market-hours poll",
            "original": {"status": j["status"], "reason": j["reason"], "company_score": comp, "event_score": ev, "exp_net": cs.get("exp_net"), "n": cs.get("n"), "group": cs.get("group"),
                         "matrix": s2.get("matrix_decision"), "news_score": (j.get("stage1") or {}).get("news_score")},
            "checks": [], "resolution": None}


def fingerprint(j: dict) -> str:
    """Hash of the inputs that formed the decision. Identical fingerprint = nothing new, so nothing is re-counted."""
    s2 = j.get("stage2") or {}
    cs = s2.get("comparable") or {}
    key = [round(float(s2.get("company_score", 0)), 1), round(float(s2.get("event_score", 0)), 1), cs.get("n"), cs.get("group"), None if cs.get("exp_net") is None else round(cs["exp_net"], 6),
           (j.get("stage1") or {}).get("identity", {}).get("status"), (j.get("stage1") or {}).get("category")]
    return hashlib.sha1(json.dumps(key).encode()).hexdigest()[:12]


def load(store) -> dict:
    return store.state_get(STATE_KEY) or {}


def save(store, wl: dict):
    store.state_set(STATE_KEY, wl)


def register(store, j: dict, a: dict, received_iso: str):
    if j.get("status") != "WATCHLIST":
        return
    wl = load(store)
    if j["event_id"] not in wl:                 # same event id is never opened twice
        wl[j["event_id"]] = make_entry(j, a, received_iso)
        save(store, wl)


def conclude(e: dict, state: str, text: str, now_iso: str):
    e["state"], e["resolution"], e["closed"] = state, text, now_iso
    return e


def pending_fact(j: dict):
    """A specific fact that, if it arrived, could change the comparison group or the story (so a negative estimate is not yet final)."""
    s1 = j.get("stage1") or {}
    if (s1.get("identity") or {}).get("status") != "CONFIRMED":
        return "confirmation that the ticker is the company the news is about"
    if s1.get("category") in ("Other event", "Unclassified"):
        return "a clearer description of what happened (the event is not yet classified into a category with history)"
    return None
