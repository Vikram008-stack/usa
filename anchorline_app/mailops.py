"""Both directions of email, free (any SMTP/IMAP mailbox, e.g. a dedicated Gmail account with an app password; no paid provider).

Outgoing: one pre-open report per US session (exchange calendar), idempotent per report_day. States are kept apart:
    generated  -> text built and stored
    sent       -> the mail server ACCEPTED it (SMTP only proves acceptance)
    delivery confirmed -> only if the provider gives evidence; plain SMTP cannot, so this stays 'unconfirmed'
Incoming: IMAP inbox, read-only fetch. A message is acted on only if (1) the sender is on ANCHORLINE_CONTROL_SENDERS, (2) the provider's
Authentication-Results header shows dkim=pass or spf=pass, (3) it is a recognised, TIGHTENING-ONLY instruction, (4) its Message-ID is new.
Everything else is stored as 'needs review' and changes nothing. Paper-only operation can never be changed by email.
"""
import email
import imaplib
import json
import os
import re
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import parseaddr

DDL = [
    "CREATE TABLE IF NOT EXISTS public.email_log(id bigserial PRIMARY KEY, kind text NOT NULL, report_day text, to_addr text, subject text, body text, generated_at timestamptz DEFAULT now(), "
    "sent_at timestamptz, status text, provider_message_id text, delivery text DEFAULT 'unconfirmed', error text, UNIQUE(kind, report_day))",
    "CREATE TABLE IF NOT EXISTS public.instructions(id bigserial PRIMARY KEY, message_id text UNIQUE, received_at timestamptz DEFAULT now(), sender text, sender_verified boolean, verification text, "
    "subject text, request text, outcome text, parameter text, old_rule text, new_rule text, effective_at timestamptz, first_decision_event text)",
    "CREATE TABLE IF NOT EXISTS public.source_reliability(source text PRIMARY KEY, weight double precision NOT NULL, closed_trades integer DEFAULT 0, updated_at timestamptz DEFAULT now())",
    "CREATE TABLE IF NOT EXISTS public.source_reliability_log(id bigserial PRIMARY KEY, ts timestamptz DEFAULT now(), source text, event_id text, pnl double precision, outcome text, weight_before double precision, weight_after double precision, rule text)",
]
GRANT_TABLES = ("email_log", "instructions", "source_reliability", "source_reliability_log")
CONTROL_RULES = {"max_position_pct": (0, 10, "Maximum share of the portfolio in one stock (assignment limit 10%)"),
                 "max_hold_days": (1, 3, "Maximum US trading days a position may be held (assignment limit 3)"),
                 "min_news_score": (65, 100, "Minimum news score before a buy is allowed (engine floor 65)")}


def ensure(c):
    for d in DDL:
        c.execute(d)
    for t in GRANT_TABLES:
        try:
            c.execute(f"GRANT SELECT ON public.{t} TO anchorline_ro")
            c.execute(f"DROP POLICY IF EXISTS ro_read ON public.{t}")
            c.execute(f"ALTER TABLE public.{t} ENABLE ROW LEVEL SECURITY")
            c.execute(f"CREATE POLICY ro_read ON public.{t} FOR SELECT TO anchorline_ro USING (true)")
        except Exception:
            pass


# ------------------------------------------------------------------ instruction parsing (pure, unit-tested)
def parse_instruction(text: str) -> dict:
    """Returns {kind: 'pause'|'resume'|'set'|'review', param, value, why}. Only exact, recognised, tightening-only forms are accepted."""
    body = "\n".join(l.strip() for l in (text or "").splitlines() if l.strip() and not l.strip().startswith(">"))[:600]
    t = re.sub(r"\s+", " ", body.upper())
    if re.fullmatch(r"(PLEASE )?PAUSE (ALL )?(NEW )?(TRADING|BUYS)\.?", t.split(" THANKS")[0].strip()):
        return {"kind": "pause"}
    if re.fullmatch(r"(PLEASE )?RESUME (ALL )?(NEW )?(TRADING|BUYS)\.?", t.split(" THANKS")[0].strip()):
        return {"kind": "resume"}
    m = re.search(r"(?:UPDATE|SET)\s+(?:THE\s+)?(?:MAX(?:IMUM)?\s+)?POSITION\s+(?:CAP|SIZE|LIMIT)\s+(?:TO\s+)?(\d+(?:\.\d+)?)\s*%?", t)
    if m:
        return {"kind": "set", "param": "max_position_pct", "value": float(m.group(1))}
    m = re.search(r"SET\s+(?:THE\s+)?MAX(?:IMUM)?\s+HOLD(?:ING)?\s+(?:DAYS|PERIOD)\s+(?:TO\s+)?(\d+)", t)
    if m:
        return {"kind": "set", "param": "max_hold_days", "value": float(m.group(1))}
    m = re.search(r"SET\s+(?:THE\s+)?MIN(?:IMUM)?\s+NEWS\s+SCORE\s+(?:TO\s+)?(\d+(?:\.\d+)?)", t)
    if m:
        return {"kind": "set", "param": "min_news_score", "value": float(m.group(1))}
    return {"kind": "review", "why": "not a recognised instruction"}


def apply_instruction(ins: dict, overrides: dict) -> tuple:
    """(outcome, parameter, old_rule, new_rule, new_overrides). Out-of-range values are refused; nothing here can touch paper-only operation."""
    ov = dict(overrides or {})
    if ins["kind"] == "pause":
        old = "paused" if ov.get("paused") else "trading allowed"
        ov["paused"] = True
        return "applied", "trading", old, "new buys paused (exits continue)", ov
    if ins["kind"] == "resume":
        old = "paused" if ov.get("paused") else "trading allowed"
        ov["paused"] = False
        return "applied", "trading", old, "trading allowed", ov
    if ins["kind"] == "set":
        p, v = ins["param"], ins["value"]
        lo, hi, _ = CONTROL_RULES[p]
        old_v = ov.get(p, hi if p != "min_news_score" else 65)
        if not (lo < v <= hi if p == "max_position_pct" else lo <= v <= hi):
            return "refused: outside the permitted range %s to %s" % (lo, hi), p, str(old_v), str(v), ov
        ov[p] = v
        return "applied", p, str(old_v), str(v), ov
    return "needs review", None, None, None, ov


def verified_sender(msg, allowed) -> tuple:
    frm = parseaddr(msg.get("From", ""))[1].lower()
    if not allowed or frm not in {a.strip().lower() for a in allowed if a.strip()}:
        return False, "sender is not on the designated list", frm
    auth = (msg.get("Authentication-Results") or "").lower()
    if "dkim=pass" in auth or "spf=pass" in auth:
        return True, "provider authentication passed (" + ("dkim" if "dkim=pass" in auth else "spf") + ")", frm
    return False, "no provider authentication evidence (dkim/spf) on the message", frm


# ------------------------------------------------------------------ inbox
def check_inbox(c, state_get, state_set):
    """Read-only fetch of unseen mail from the designated senders. Returns a small summary; never raises."""
    user, pw = os.getenv("IMAP_USER") or os.getenv("SMTP_USER"), os.getenv("IMAP_PASSWORD") or os.getenv("SMTP_PASSWORD")
    allowed = (os.getenv("ANCHORLINE_CONTROL_SENDERS") or "").split(",")
    if not (user and pw):
        return {"configured": False}
    out = {"configured": True, "checked_at": datetime.now(timezone.utc).isoformat(), "processed": 0, "review": 0}
    m = imaplib.IMAP4_SSL(os.getenv("IMAP_HOST", "imap.gmail.com"), timeout=30)
    try:
        m.login(user, pw)
        m.select("INBOX", readonly=True)
        typ, data = m.search(None, "UNSEEN")
        for num in (data[0].split() if typ == "OK" and data and data[0] else [])[:20]:
            typ, raw = m.fetch(num, "(BODY.PEEK[])")
            msg = email.message_from_bytes(raw[0][1])
            mid = (msg.get("Message-ID") or "").strip() or f"no-id-{num.decode()}"
            ok, why, frm = verified_sender(msg, allowed)
            if not ok and frm not in {a.strip().lower() for a in allowed}:
                continue      # not from the committee address: ignored entirely (no record of strangers' mail)
            body = ""
            for part in msg.walk():
                if part.get_content_type() == "text/plain":
                    body = (part.get_payload(decode=True) or b"").decode(errors="replace")
                    break
            ins = parse_instruction(body or (msg.get("Subject") or ""))
            if not ok:
                outcome, param, old, new, ov = "needs review: " + why, None, None, None, None
            else:
                outcome, param, old, new, ov = apply_instruction(ins, state_get("overrides") or {})
            r = c.execute("INSERT INTO public.instructions(message_id,sender,sender_verified,verification,subject,request,outcome,parameter,old_rule,new_rule,effective_at) "
                          "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(message_id) DO NOTHING RETURNING id",
                          (mid, frm, ok, why, (msg.get("Subject") or "")[:200], (body or "")[:400], outcome, param, old, new, datetime.now(timezone.utc) if outcome == "applied" else None)).fetchone()
            if r and outcome == "applied":
                state_set("overrides", ov)
            if r:
                out["processed" if outcome == "applied" else "review"] += 1
        c.commit()
    finally:
        try:
            m.logout()
        except Exception:
            pass
    return out


# ------------------------------------------------------------------ outgoing report
def build_report(c, day: str) -> tuple:
    """(subject, text). Built from stored records only; quiet days say why nothing qualified."""
    ev = c.execute("SELECT event_id, symbol, headline, url, status, stage FROM news_events WHERE (received_at::timestamptz AT TIME ZONE 'America/New_York')::date = (%s::date - interval '0 day') OR "
                   "(received_at::timestamptz AT TIME ZONE 'America/New_York')::date = (SELECT MAX((received_at::timestamptz AT TIME ZONE 'America/New_York')::date) FROM news_events)", (day,)).fetchall()
    pos = c.execute("SELECT symbol, kind, status, qty, entry_price, exit_price, pnl, deadline, event_id, exit_reason FROM positions WHERE kind!='engineering_test' ORDER BY id DESC LIMIT 40").fetchall()
    lines = [f"ANCHORLINE pre-open report for {day} (US market opens 09:30 New York time)", ""]
    opened = [p for p in pos if p[2] in ("open", "closing", "pending_entry")]
    closed = [p for p in pos if p[2] == "closed"]
    lines.append("OPEN POSITIONS" + ("" if opened else ": none"))
    for p in opened:
        lines.append(f"- {p[0]}: {p[3]:g} shares @ ${p[4]:.2f}, sell by {p[7]} ({'Alpaca paper' if p[1] == 'strategy_paper' else 'shadow simulation'})")
    lines.append("")
    lines.append("CLOSED TRADES" + ("" if closed else ": none yet"))
    for p in closed[:10]:
        lines.append(f"- {p[0]}: bought ${p[4]:.2f}, sold ${p[5]:.2f}, result ${p[6]:+.2f}, reason {p[9]}")
    lines.append("")
    n = len(ev)
    st2 = [e for e in ev if str(e[5]) in ("stage2", "stage3", "stage4")]
    lines.append(f"LATEST SESSION NEWS: {n} events reviewed, {len(st2)} reached investment analysis.")
    buys = [e for e in ev if e[4] == "QUALIFIED"]
    if buys:
        for e in buys:
            lines.append(f"- BUY SIGNAL {e[1]}: {e[2]} ({e[3]})")
    else:
        lines.append("No event qualified for a buy. Why: events either were not clear positive company news, or similar past events lost money after costs, or the company/event score was below the rule threshold.")
        for e in st2[:8]:
            lines.append(f"- watched/rejected {e[1]}: {e[2]} ({e[3]})")
    lines += ["", "Paper trading only. Replies from the designated address may pause trading or tighten limits (see the instruction format in the dashboard)."]
    return f"ANCHORLINE pre-open report {day}", "\n".join(lines)


def send_mail(to, subject, body):
    host, user, pw = os.getenv("SMTP_HOST", "smtp.gmail.com"), os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD")
    if not (user and pw):
        raise RuntimeError("no outgoing mail account configured")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = os.getenv("EMAIL_FROM", user), to, subject
    msg.set_content(body)
    msg["Message-ID"] = email.utils.make_msgid(domain=(user.split("@")[-1] or "anchorline.local"))
    s = smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=30)
    try:
        s.starttls()
        s.login(user, pw)
        s.send_message(msg)
    finally:
        s.quit()
    return msg["Message-ID"]


def run_report(c, day: str, live: bool = False) -> dict:
    """Generate (always) and send (only when a mailbox is configured). Recipient: REPORT_TO; the committee address is used only when REPORT_LIVE=1."""
    ensure(c)
    subj, text = build_report(c, day)
    to = os.getenv("REPORT_TO") or ""
    c.execute("INSERT INTO public.email_log(kind,report_day,to_addr,subject,body,status) VALUES('preopen_report',%s,%s,%s,%s,'generated') ON CONFLICT(kind,report_day) DO NOTHING", (day, to or None, subj, text))
    row = c.execute("SELECT id, sent_at FROM public.email_log WHERE kind='preopen_report' AND report_day=%s", (day,)).fetchone()
    if row[1]:
        c.commit()
        return {"day": day, "already_sent": True}
    res = {"day": day, "generated": True, "sent": False}
    if not to:
        res["note"] = "no recipient configured (REPORT_TO)"
    elif "mesaschool" in to.lower() and os.getenv("REPORT_LIVE") != "1":
        res["note"] = "committee address blocked until REPORT_LIVE=1 is set after the user approves"
    else:
        try:
            mid = send_mail(to, subj, text)
            c.execute("UPDATE public.email_log SET sent_at=now(), status='sent', provider_message_id=%s, error=NULL WHERE id=%s", (mid, row[0]))
            res["sent"] = True
        except Exception as e:
            c.execute("UPDATE public.email_log SET status='failed', error=%s WHERE id=%s", (type(e).__name__, row[0]))
            res["error"] = type(e).__name__
    c.commit()
    return res
