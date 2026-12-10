"""Daily report card (IST calendar day): what ran, what was decided, what changed, how the system is graded.

Everything is computed from the local database; nothing is typed in by hand. Grades follow the fixed rules printed in the PDF.
Performance is NOT graded unless there are enough closed trades (it would be noise); P&L is still shown.
The PDF and its summary are stored in the `daily_reports` table, which cloud_sync pushes so the Action Center works on Vercel too."""
import io
import json
from xml.sax.saxutils import escape
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import execution, safety, store

IST = ZoneInfo("Asia/Kolkata")
MIN_TRADES_FOR_PERF_GRADE = 30
_last_check = [0.0]


def _bounds(day: date):
    a = datetime(day.year, day.month, day.day, tzinfo=IST)
    return a.astimezone(timezone.utc).isoformat(), (a + timedelta(days=1)).astimezone(timezone.utc).isoformat()


def grade(pct):
    return "A" if pct >= 90 else "B" if pct >= 75 else "C" if pct >= 50 else "D" if pct >= 25 else "F"


def collect(day: date) -> dict:
    lo, hi = _bounds(day)
    ev = store.q("SELECT event_id,symbol,headline,stage,status,decision,news_score,category FROM news_events WHERE received_at>=? AND received_at<?", (lo, hi))
    by_status = Counter(e["status"] for e in ev)
    stage_of = Counter(e["stage"] for e in ev)
    rejected = [e for e in ev if (e["status"] or "").startswith(("REJECTED", "BLOCKED", "QUARANTINED"))]
    reasons = Counter((e["decision"] or e["status"] or "")[:90] for e in rejected)
    passed_s1 = sum(1 for e in ev if e["stage"] != "stage1" or not (e["status"] or "").startswith(("REJECTED", "BLOCKED", "QUARANTINED")))
    opened = store.q("SELECT symbol,kind,qty,entry_price FROM positions WHERE entry_time>=? AND entry_time<?", (lo, hi))
    closed = store.q("SELECT symbol,pnl,exit_reason FROM positions WHERE status='closed' AND exit_time>=? AND exit_time<?", (lo, hi))
    openp = store.q("SELECT COUNT(*) n FROM positions WHERE status='open'")[0]["n"]
    ing = store.q("SELECT ts, ok FROM ingestion_log WHERE ts>=? AND ts<?", (lo, hi))
    errs = store.q("SELECT source, COUNT(*) n FROM api_errors WHERE ts>=? AND ts<? GROUP BY source", (lo, hi))
    changes = store.q("SELECT ts, actor, action, detail FROM change_log WHERE ts>=? AND ts<? ORDER BY ts", (lo, hi))
    hours = {datetime.fromisoformat(r["ts"]).astimezone(IST).hour for r in ing}
    now_ist = datetime.now(IST)
    hrs_total = 24 if day < now_ist.date() else (now_ist.hour + 1 if day == now_ist.date() else 0)
    ok_rate = (sum(1 for r in ing if r["ok"]) / len(ing)) if ing else None
    top = sorted(ev, key=lambda e: -(e["news_score"] or 0))[:5]
    pnl = sum((c["pnl"] or 0) for c in closed)
    ks_changes = [c for c in changes if "kill" in (c["action"] or "").lower()]
    return {"day": day.isoformat(), "events": len(ev), "by_status": dict(by_status.most_common()), "stage_counts": dict(stage_of), "passed_stage1": passed_s1,
            "rejected": len(rejected), "top_rejection_reasons": reasons.most_common(6), "opened": len(opened), "closed": len(closed), "open_now": openp,
            "realised_pnl": round(pnl, 2), "wins": sum(1 for c in closed if (c["pnl"] or 0) > 0), "ingestion_polls": len(ing), "ingestion_ok_rate": ok_rate,
            "hours_with_activity": len(hours), "hours_expected": hrs_total, "api_errors": {e["source"]: e["n"] for e in errs}, "changes": [dict(c) for c in changes][:20],
            "kill_switch_events": len(ks_changes), "kill_switch_now": execution.kill_switch_on(), "mode": execution.get_mode(),
            "top_events": [{"symbol": e["symbol"], "headline": (e["headline"] or "")[:110], "score": e["news_score"], "status": e["status"]} for e in top],
            "waiting_confirmation": by_status.get("WAITING_CONFIRMATION", 0), "decisions_with_reason": sum(1 for e in ev if e["decision"] or e["status"]),
            "limits": safety.SAFETY_LOCKED}


def grades(s: dict) -> list:
    out = []
    if s["hours_expected"]:
        pct = 100 * s["hours_with_activity"] / s["hours_expected"]
        out.append(("Collection coverage", grade(pct), f"{s['hours_with_activity']} of {s['hours_expected']} hours had a news poll", pct))
    else:
        out.append(("Collection coverage", "n/a", "day has not started", None))
    if s["ingestion_ok_rate"] is None:
        out.append(("Data reliability", "n/a", "no polls recorded", None))
    else:
        errs = sum(s["api_errors"].values())
        pct = max(0, 100 * s["ingestion_ok_rate"] - min(30, errs))
        out.append(("Data reliability", grade(pct), f"{s['ingestion_ok_rate'] * 100:.1f}% of polls succeeded, {errs} logged API errors", pct))
    unsafe = s["kill_switch_events"] > 0 or s["kill_switch_now"]
    out.append(("Safety", "F" if unsafe else "A", "kill switch tripped or active" if unsafe else f"no kill-switch event; mode {s['mode']}; locked limits unchanged", 0 if unsafe else 100))
    if s["events"]:
        pct = 100 * s["decisions_with_reason"] / s["events"]
        out.append(("Decision discipline", grade(pct), f"{s['decisions_with_reason']} of {s['events']} events carry a recorded decision and reason", pct))
    else:
        out.append(("Decision discipline", "n/a", "no events", None))
    out.append(("Performance", "not graded", f"{s['closed']} closed trades today (needs {MIN_TRADES_FOR_PERF_GRADE}+ before a grade means anything); realised P&L ${s['realised_pnl']:,.2f}", None))
    return out


def overall(gr):
    pts = [g[3] for g in gr if g[3] is not None]
    return grade(sum(pts) / len(pts)) if pts else "n/a"


def narrative(s: dict) -> tuple:
    done = [f"Processed {s['events']} news events; {s['passed_stage1']} passed the news stage and {s['rejected']} were rejected.",
            f"Opened {s['opened']} and closed {s['closed']} positions; {s['open_now']} are open now. Realised P&L ${s['realised_pnl']:,.2f}."]
    if s["waiting_confirmation"]:
        done.append(f"{s['waiting_confirmation']} event(s) are waiting for price confirmation.")
    for c in s["changes"][:5]:
        done.append(f"Change log: {c['action']} by {c['actor']}" + (f" ({(c['detail'] or '')[:80]})" if c.get("detail") else "") + ".")
    watch = []
    if s["api_errors"]:
        watch.append("API errors logged: " + ", ".join(f"{k} x{v}" for k, v in s["api_errors"].items()) + ".")
    if s["hours_expected"] and s["hours_with_activity"] < s["hours_expected"]:
        watch.append(f"The worker polled in only {s['hours_with_activity']} of {s['hours_expected']} hours; check that the worker and the computer stayed on.")
    if not s["events"]:
        watch.append("No news events were received.")
    if s["kill_switch_now"]:
        watch.append("The kill switch is active; no orders can be submitted.")
    watch.append("Shadow mode only: simulated positions, no real money.")
    return done, watch


def _bars(items, w=470, h_row=14):
    mx = max([v for _, v in items] + [1])
    d = Drawing(w, h_row * len(items) + 4)
    for i, (k, v) in enumerate(items):
        y = h_row * (len(items) - 1 - i) + 2
        d.add(String(0, y + 3, str(k)[:34], fontName="Times-Roman", fontSize=8))
        d.add(Rect(190, y, max(1.5, (w - 230) * v / mx), h_row - 4, fillColor=colors.HexColor("#3b6ea5"), strokeColor=None))
        d.add(String(194 + (w - 230) * v / mx, y + 3, str(v), fontName="Times-Roman", fontSize=8))
    return d


def render_pdf(s: dict, final: bool) -> bytes:
    gr, (done, watch) = grades(s), narrative(s)
    base = getSampleStyleSheet()
    st = {"b": ParagraphStyle("b", parent=base["BodyText"], fontName="Times-Roman", fontSize=10.5, leading=14),
          "h1": ParagraphStyle("h1", parent=base["Heading1"], fontName="Times-Bold", fontSize=19),
          "h2": ParagraphStyle("h2", parent=base["Heading2"], fontName="Times-Bold", fontSize=13, spaceBefore=10),
          "c": ParagraphStyle("c", parent=base["BodyText"], fontName="Times-Roman", fontSize=9, leading=11)}
    P = lambda t, k="b": Paragraph(t, st[k])
    E = escape
    colr = {"A": "#2e7d32", "B": "#558b2f", "C": "#f9a825", "D": "#ef6c00", "F": "#c62828"}
    rows = [["Area", "Grade", "Basis"]] + [[g[0], f"<b><font color='{colr.get(g[1], '#555555')}'>{g[1]}</font></b>", E(g[2])] for g in gr]
    t = Table([[Paragraph(str(x), st["c"]) for x in r] for r in rows], colWidths=[110, 60, 340], repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .3, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8e8e8")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    d = datetime.fromisoformat(s["day"])
    el = [P(f"ANCHORLINE Daily Report Card: {d.strftime('%A, %d %B %Y')}", "h1"),
          P(f"IST calendar day. {'Final report.' if final else 'Interim snapshot, the day is not over.'} Generated {datetime.now(IST).strftime('%d %b %Y, %I:%M %p IST')}. Paper and shadow only."),
          P(f"Overall grade (average of graded areas): <b><font color='{colr.get(overall(gr), '#555555')}'>{overall(gr)}</font></b>", "b"), Spacer(1, 4), t,
          P("Grading rules: coverage = hours with a poll / hours elapsed; reliability = poll success rate minus up to 30 points for API errors; safety = A unless the kill switch tripped; "
            "decision discipline = events with a recorded reason. A 90+, B 75+, C 50+, D 25+, F below.", "c"),
          P("What was done", "h2")] + [P("&bull; " + E(x)) for x in done] + [P("Watch list", "h2")] + [P("&bull; " + E(x)) for x in watch]
    el += [P("Opportunity flow", "h2"), _bars([(k.replace("_", " ").lower(), v) for k, v in list(s["by_status"].items())[:8]]) if s["by_status"] else P("No events."), P("Top rejection reasons", "h2")]
    el += [_bars([(k[:34], v) for k, v in s["top_rejection_reasons"]])] if s["top_rejection_reasons"] else [P("None.")]
    if s["top_events"]:
        tt = Table([["Symbol", "Score", "Status", "Headline"]] + [[Paragraph(E(str(x)), st["c"]) for x in (e["symbol"], f"{(e['score'] or 0):.0f}", (e["status"] or "").replace("_", " ").lower(), e["headline"])] for e in s["top_events"]],
                   colWidths=[50, 40, 110, 310])
        tt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .3, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8e8e8")), ("FONT", (0, 0), (-1, -1), "Times-Roman", 8.5)]))
        el += [P("Highest-scoring events", "h2"), tt]
    el.append(P("This report is generated automatically from the application's own records. It does not predict returns or recommend trades.", "c"))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40, title=f"ANCHORLINE Daily Report {s['day']}").build(el)
    return buf.getvalue()


def build(day: date, final=None) -> dict:
    """Builds and stores the report for `day`. final defaults to True for past days."""
    final = (day < datetime.now(IST).date()) if final is None else final
    s = collect(day)
    gr = grades(s)
    s["grades"] = [{"area": g[0], "grade": g[1], "basis": g[2]} for g in gr]
    s["overall"] = overall(gr)
    s["final"] = final
    pdf = render_pdf(s, final)
    store.ex("INSERT OR REPLACE INTO daily_reports(day,generated_at,summary,pdf) VALUES(?,?,?,?)", (s["day"], store.now(), json.dumps(s, default=str), pdf))
    return s


def maybe_run(force=False):
    """Worker hook (cheap, at most every 2 minutes; the 23:50-23:59 window is 10 minutes wide so it can never be skipped): create missing past-day reports (newest 7) and the final report once IST passes 23:50."""
    import time
    if not force and time.time() - _last_check[0] < 120:
        return []
    _last_check[0] = time.time()
    made = []
    try:
        first = store.q("SELECT MIN(received_at) m FROM news_events")[0]["m"]
        if not first:
            return made
        today = datetime.now(IST).date()
        d0 = datetime.fromisoformat(first).astimezone(IST).date()
        have = {r["day"]: r for r in store.q("SELECT day, summary FROM daily_reports")}
        for k in range(1, 8):
            day = today - timedelta(days=k)
            if day < d0:
                break
            cur = have.get(day.isoformat())
            if cur is None or not json.loads(cur["summary"]).get("final"):
                build(day, final=True)
                made.append(day.isoformat())
        cur = have.get(today.isoformat())
        if datetime.now(IST).hour == 23 and datetime.now(IST).minute >= 50 and (cur is None or not json.loads(cur["summary"]).get("final")):
            build(today, final=True)
            made.append(today.isoformat())
    except Exception as e:
        store.log_error("daily_report", type(e).__name__)
    return made


def next_report_time(now=None) -> datetime:
    """Next scheduled final report: 23:50 Asia/Kolkata (today if not yet reached, else tomorrow)."""
    now = (now or datetime.now(IST)).astimezone(IST)
    t = now.replace(hour=23, minute=50, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)
