"""API connection checks: one row per capability, computed from real calls, never from assumptions.

Safe by construction: only GET / list / login calls. A check never places an order, never sends an email, never prints a key (errors are reduced to
an HTTP code or exception name). Results are stored in engine_state.connection_checks together with the LAST SUCCESS of each capability, which only
a successful check can move: opening the dashboard just reads the stored record.

Statuses: Connected | Not configured | Check failed | Rate limited | Unverified
"""
import json
import os
from datetime import datetime, timezone

import requests

NEWS_URL = "https://data.alpaca.markets/v1beta1/news"
SNAP_URL = "https://data.alpaca.markets/v2/stocks/AAPL/snapshot"
PAPER = "https://paper-api.alpaca.markets"
KEY = "connection_checks"

# capability -> (service, used for, impact if unavailable (only what the engine really does), optional)
CAPS = {
    "alpaca_news": ("Alpaca News", "Reads public US equity headlines", "No new events are read; existing holdings are still monitored and sold on time", False),
    "alpaca_data": ("Alpaca Market Data", "Live price, bid/ask and spread for sizing and exits", "Buys are blocked (a missing quote is never treated as a price); an exit due at the sell-by time is still sent", False),
    "alpaca_paper": ("Alpaca Paper Trading", "Buy and sell orders, fills, account balance and holdings", "New paper orders are paused and fills cannot be confirmed", False),
    "supabase_db": ("Supabase Database", "Stores the checkpoint, decisions, orders and positions", "The worker cannot resume from its checkpoint, so it stops without trading; the dashboard shows the last saved data", False),
    "supabase_scheduler": ("Supabase Scheduler", "Starts a poll every 10 minutes while the market is open", "Nothing runs unattended until it is restored; a manual run in GitHub Actions can recover", False),
    "email_out": ("Outgoing Email", "Pre-market report to the committee", "Reports are generated and stored but not delivered", False),
    "email_in": ("Incoming Email", "Rule changes from the designated committee address", "Rule changes sent by email are not received; the current rules stay in force", False),
    "gemini": ("Gemini", "Advisory second opinion on a decision (never decides or blocks)", "Decisions are unchanged; only the advisory note is missing", True),
    "edgar": ("SEC EDGAR", "Filing history used when the research pack is rebuilt", "Not used by the live engine: company scores use the saved research pack (older data)", True),
    "alphavantage": ("Alpha Vantage", "Earnings history used when the research pack is rebuilt", "Not used by the live engine: company scores use the saved research pack (older data)", True),
    "fred": ("FRED / ALFRED", "Macro series used when the research pack is rebuilt", "Not used by the live engine: macro inputs use the saved research pack (older data)", True),
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _hdr():
    return {"APCA-API-KEY-ID": os.getenv("ALPACA_API_KEY", ""), "APCA-API-SECRET-KEY": os.getenv("ALPACA_SECRET_KEY", "")}


def _http(r) -> tuple:
    """(status, reason) from a response; never includes the body (it may echo credentials)."""
    if r.status_code == 429:
        return "Rate limited", "HTTP 429"
    if 200 <= r.status_code < 300:
        return "Connected", "HTTP %d" % r.status_code
    return "Check failed", "HTTP %d%s" % (r.status_code, " (authentication rejected)" if r.status_code in (401, 403) else "")


def _guard(fn):
    try:
        return fn()
    except requests.Timeout:
        return {"status": "Check failed", "reason": "timed out"}
    except Exception as e:
        return {"status": "Check failed", "reason": type(e).__name__}


def check_alpaca_news():
    if not os.getenv("ALPACA_API_KEY"):
        return {"status": "Not configured", "reason": "no Alpaca key in this environment"}
    r = requests.get(NEWS_URL, params={"symbols": "AAPL", "limit": 1}, headers=_hdr(), timeout=15)
    st, why = _http(r)
    out = {"status": st, "reason": why}
    if st == "Connected":
        out["detail"] = "authenticated request succeeded (zero new articles would also be a success)"
    return out


def check_alpaca_data():
    if not os.getenv("ALPACA_API_KEY"):
        return {"status": "Not configured", "reason": "no Alpaca key in this environment"}
    r = requests.get(SNAP_URL, params={"feed": os.getenv("ALPACA_DATA_FEED", "iex")}, headers=_hdr(), timeout=15)
    st, why = _http(r)
    out = {"status": st, "reason": why}
    if st == "Connected":
        t = ((r.json() or {}).get("latestTrade") or {})
        out["price_timestamp"] = t.get("t")
        out["detail"] = "AAPL price timestamp %s (shown separately from the check time)" % (t.get("t") or "unavailable")
    return out


def check_alpaca_paper(db_rows=None):
    """Reads account, positions and orders. A read check cannot prove execution, so buy and sell execution come only from fills we recorded."""
    if not (os.getenv("ALPACA_API_KEY") and os.getenv("ALPACA_SECRET_KEY")):
        return {"status": "Not configured", "reason": "no Alpaca key in this environment"}
    res = {}
    for name, path, params in (("account", "/v2/account", None), ("positions", "/v2/positions", None), ("orders", "/v2/orders", {"status": "all", "limit": 5})):
        r = requests.get(PAPER + path, params=params, headers=_hdr(), timeout=15)
        res[name] = _http(r)
        if name == "account" and r.status_code == 200:
            a = r.json()
            res["account_info"] = {"status": a.get("status"), "equity": a.get("equity"), "cash": a.get("cash"), "suffix": str(a.get("account_number", ""))[-4:]}
    bad = [k for k in ("account", "positions", "orders") if res[k][0] != "Connected"]
    if bad:
        why = ", ".join("%s: %s" % (k, res[k][1]) for k in bad)
        st = "Rate limited" if any(res[k][0] == "Rate limited" for k in bad) else "Check failed"
        return {"status": st, "reason": why}
    out = {"status": "Connected", "reason": "account, orders and positions readable", "account": res["account_info"]}
    return out


def check_supabase_db(connect):
    ts = _now()
    with connect() as c:
        c.execute("INSERT INTO engine_state(key,value,updated_at) VALUES('healthcheck',%s,%s) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at",
                  (json.dumps(ts), ts))
        c.commit()
        back = c.execute("SELECT value FROM engine_state WHERE key='healthcheck'").fetchone()
    ok = bool(back) and json.loads(back[0]) == ts
    return {"status": "Connected" if ok else "Check failed", "reason": "checkpoint written and read back" if ok else "read-back did not match"}


def check_gemini():
    if not os.getenv("GEMINI_API_KEY"):
        return {"status": "Not configured", "reason": "no Gemini key"}
    r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": os.getenv("GEMINI_API_KEY"), "pageSize": 1}, timeout=15)
    st, why = _http(r)
    return {"status": st, "reason": why}


def check_email_out():
    host, user, pw = os.getenv("SMTP_HOST", "smtp.gmail.com"), os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD")
    if not (user and pw):
        return {"status": "Not configured", "reason": "no outgoing mail account is set up"}
    import smtplib
    s = smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=20)
    try:
        s.starttls()
        s.login(user, pw)     # login only: no message is sent
        s.noop()
    finally:
        s.quit()
    return {"status": "Connected", "reason": "provider login accepted (no message sent)"}


def check_email_in():
    user, pw = os.getenv("IMAP_USER") or os.getenv("SMTP_USER"), os.getenv("IMAP_PASSWORD") or os.getenv("SMTP_PASSWORD")
    if not (user and pw):
        return {"status": "Not configured", "reason": "no inbox account is set up"}
    import imaplib
    m = imaplib.IMAP4_SSL(os.getenv("IMAP_HOST", "imap.gmail.com"), timeout=20)
    try:
        m.login(user, pw)
        typ, _ = m.select("INBOX", readonly=True)     # read-only: nothing is marked as read
    finally:
        try:
            m.logout()
        except Exception:
            pass
    return {"status": "Connected" if typ == "OK" else "Check failed", "reason": "inbox opened read-only (an empty inbox is still connected)"}


def _get(url, params=None, headers=None):
    import requests
    try:
        r = requests.get(url, params=params, headers=headers, timeout=20)
    except Exception as e:
        return None, type(e).__name__
    return r, None


def _verdict(r, err, ok_when):
    if err:
        return {"status": "Check failed", "reason": f"could not reach the service ({err})"}
    if r.status_code == 429:
        return {"status": "Rate limited", "reason": "HTTP 429"}
    if r.status_code in (401, 403):
        return {"status": "Check failed", "reason": f"HTTP {r.status_code} (key or identity rejected)"}
    try:
        good = r.status_code == 200 and ok_when(r)
    except Exception:
        good = False
    return {"status": "Connected" if good else "Check failed", "reason": f"HTTP {r.status_code}" + ("" if good else " (unexpected reply)")}


def check_edgar():
    ua = os.getenv("SEC_USER_AGENT")
    if not ua:
        return {"status": "Not configured", "reason": "no SEC_USER_AGENT set (optional)"}
    r, e = _get("https://data.sec.gov/submissions/CIK0000320193.json", headers={"User-Agent": ua})
    return _verdict(r, e, lambda r: bool(r.json().get("filings")))


def check_alphavantage():
    k = os.getenv("ALPHAVANTAGE_API_KEY")
    if not k:
        return {"status": "Not configured", "reason": "no key set (optional)"}
    r, e = _get("https://www.alphavantage.co/query", {"function": "EARNINGS", "symbol": "IBM", "apikey": k})
    if r is not None and r.status_code == 200:
        j = r.json()
        if "Note" in j or "Information" in j:
            return {"status": "Rate limited", "reason": "free-tier daily limit reached or key restricted"}
    return _verdict(r, e, lambda r: "quarterlyEarnings" in r.json())


def check_fred():
    k = os.getenv("FRED_API_KEY")
    if not k:
        return {"status": "Not configured", "reason": "no key set (optional)"}
    r, e = _get("https://api.stlouisfed.org/fred/series", {"series_id": "DGS10", "api_key": k, "file_type": "json"})
    return _verdict(r, e, lambda r: bool(r.json().get("seriess")))


def optional_key(env_names, note):
    if any(os.getenv(n) for n in env_names):
        return {"status": "Unverified", "reason": note}
    return {"status": "Not configured", "reason": "no key set (optional)"}


def run_checks(connect=None, only=None, previous=None) -> dict:
    """Runs the safe checks and merges with `previous` so last_success_at only moves on success. `only` limits which capabilities are called."""
    prev = previous or {}
    now = _now()
    fns = {
        "alpaca_news": check_alpaca_news, "alpaca_data": check_alpaca_data, "alpaca_paper": check_alpaca_paper,
        "supabase_db": (lambda: check_supabase_db(connect)) if connect else None,
        "email_out": check_email_out, "email_in": check_email_in, "gemini": check_gemini,
        "edgar": check_edgar,
        "alphavantage": check_alphavantage,
        "fred": check_fred,
    }
    out = dict(prev)
    for cap, fn in fns.items():
        if fn is None or (only and cap not in only):
            continue
        r = _guard(fn)
        old = prev.get(cap) or {}
        r["checked_at"] = now
        r["last_success_at"] = now if r["status"] == "Connected" else old.get("last_success_at")
        for k in ("price_timestamp",):
            if k not in r and old.get(k) and r["status"] != "Connected":
                r[k] = old[k]
        out[cap] = r
    return out


def load(connect):
    with connect() as c:
        r = c.execute("SELECT value FROM engine_state WHERE key=%s", (KEY,)).fetchone()
    if not r:
        return {}
    v = r[0]
    return json.loads(v) if isinstance(v, str) else v


def save(connect, results: dict):
    with connect() as c:
        c.execute("INSERT INTO engine_state(key,value,updated_at) VALUES(%s,%s,%s) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at",
                  (KEY, json.dumps(results), _now()))
        c.commit()
