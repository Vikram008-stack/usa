"""Dashboard v2 read APIs: overview, event list/timeline, portfolio, reports & email, system health, role access.
Every number is computed from stored records. Event counts and event lists share ONE filter + bucket function, so a clicked count and the list behind
it can never disagree. Nothing here changes trading logic, rubric weights, risk limits or the operating mode."""
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request

from . import brain, execution, safety, store

ET = ZoneInfo("America/New_York")
router = APIRouter(prefix="/api/v2")
STOPPED = ("REJECTED", "BLOCKED", "QUARANTINED")
STAGE_NAMES = {1: "News", 2: "Investment", 3: "Risk", 4: "Buy"}
PILOT_TARGET_CYCLES = 20


def rows(sql, args=()):
    return [dict(r) for r in store.q(sql, args)]


def J(o):
    from .api import J as _J
    return _J(o)


# ------------------------------------------------------------------ time helpers
def et_date(ts):
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return t.astimezone(ET).date().isoformat()
    except Exception:
        return None


def current_session(now=None):
    """The US trading session being shown by default: today (ET) on a weekday, otherwise the last weekday."""
    d = (now or datetime.now(ET)).astimezone(ET).date()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


def _scope(scope, date):
    if scope == "all":
        return None, None, "all-time"
    d = date or current_session()
    return d, d, f"session {d} (ET)"


# ------------------------------------------------------------------ events: one filter, one bucket function
EV_COLS = "event_id, symbol, headline, source, published_at, received_at, category, subcategory, stage, status, decision, config_version, news_score"


def stage_of(e):
    try:
        return int(str(e["stage"])[-1])
    except Exception:
        return 1


def in_bucket(e, at, bucket):
    """at = 1..4 (the stage), bucket in reached | passed | waited | stopped | watchlist | all."""
    s, st = stage_of(e), str(e["status"])
    if at is None or bucket in (None, "", "all"):
        return True
    if s < at:
        return False
    if bucket == "reached":
        return True
    final_here = s == at
    stopped = final_here and st.startswith(STOPPED)
    waited = final_here and st == "WAITING_CONFIRMATION"
    watch = final_here and st == "WATCHLIST"
    if bucket == "stopped":
        return stopped
    if bucket == "waited":
        return waited
    if bucket == "watchlist":
        return watch
    if bucket == "passed":
        return not (stopped or waited or watch)
    return False


def load_events(scope="session", date=None, ticker=None, category=None, stage=None, status=None, decision=None, q=None, at=None, bucket=None, limit=None):
    d0, d1, label = _scope(scope, date)
    out = []
    for e in rows(f"SELECT {EV_COLS} FROM news_events ORDER BY received_at DESC"):
        if d0 and not (d0 <= (et_date(e["received_at"]) or "") <= d1):
            continue
        if ticker and e["symbol"].upper() != ticker.upper():
            continue
        if category and category not in (e["category"], e["subcategory"]):
            continue
        if stage and str(e["stage"]) != str(stage):
            continue
        if status and e["status"] != status:
            continue
        if decision and decision.lower() not in (str(e["decision"]) + " " + str(e["status"])).lower():
            continue
        if q and q.lower() not in f"{e['symbol']} {e['headline']} {e['source']}".lower():
            continue
        if not in_bucket(e, at, bucket):
            continue
        out.append(e)
    return out, label


def stage_counts(scope="session", date=None, **flt):
    evs, label = load_events(scope, date, **flt)
    table = []
    for s in (1, 2, 3, 4):
        r = {"stage": s, "name": STAGE_NAMES[s]}
        for b in ("reached", "passed", "waited", "watchlist", "stopped"):
            r[b] = sum(1 for e in evs if in_bucket(e, s, b))
        table.append(r)
    return table, len(evs), label


# ------------------------------------------------------------------ portfolio
def _positions():
    return rows("SELECT * FROM positions WHERE kind!='engineering_test' ORDER BY entry_time DESC")


def portfolio_state(date=None, scope="session"):
    start = safety.SAFETY_LOCKED["starting_capital"]
    pos = _positions()
    closed = [p for p in pos if p["status"] == "closed"]
    opened = [p for p in pos if p["status"] == "open"]
    realised = sum(p["pnl"] or 0 for p in closed)
    unreal = sum(((p["last_price"] or p["entry_price"]) - p["entry_price"]) * p["qty"] for p in opened)
    invested = sum((p["last_price"] or p["entry_price"]) * p["qty"] for p in opened)
    equity = start + realised + unreal
    peak, run = start, start
    for p in sorted(closed, key=lambda x: x["exit_time"] or ""):
        run += p["pnl"] or 0
        peak = max(peak, run)
    drawdown = max(0.0, (max(peak, equity) - equity) / max(peak, equity))
    d = date or current_session()
    day_realised = sum(p["pnl"] or 0 for p in closed if et_date(p["exit_time"]) == d)
    day_unreal = sum(((p["last_price"] or p["entry_price"]) - p["entry_price"]) * p["qty"] for p in opened if et_date(p["entry_time"]) == d)
    return {"starting_capital": start, "value": equity, "cash": equity - invested, "invested": invested, "realised": realised, "unrealised": unreal,
            "return_pct": (equity - start) / start, "drawdown": drawdown, "peak_equity": peak, "open_count": len(opened),
            "daily_pnl": {"session": d, "realised_closed_today": day_realised, "unrealised_on_positions_opened_today": day_unreal, "total": day_realised + day_unreal,
                          "note": "No previous-day marks are stored, so daily P&L = trades closed in the session + unrealised on positions opened in it."},
            "cycles": {"completed": len(closed), "target": PILOT_TARGET_CYCLES, "kinds": _by(closed, "kind"),
                       "note": "A completed cycle is one closed position (one buy, one sell). Partial fills belong to the same position and are never counted twice."}}


def _by(items, key):
    o = {}
    for p in items:
        o[p[key]] = o.get(p[key], 0) + 1
    return o


# ------------------------------------------------------------------ worker / system
def worker_state():
    hb = rows("SELECT * FROM worker_heartbeat")
    detail = json.loads(hb[0]["detail"]) if hb and hb[0]["detail"] else {}
    owner = str(detail.get("owner") or "")
    loc = "cloud" if any(k in owner.lower() for k in ("github", "render", "supabase", "cloud")) else ("local" if owner else "unknown")
    lcr = store.state_get("last_cloud_run")
    if not isinstance(lcr, dict) and loc == "cloud" and detail.get("run_id") and detail.get("last_sync_ok") and detail.get("last_sync_at"):
        # derived from the persisted heartbeat the cloud run itself wrote (owner, GitHub run id, successful sync): a stored record, not an assumption
        lcr = {"ts": detail["last_sync_at"], "run_id": detail["run_id"], "ok": True, "derived_from": "worker heartbeat"}
    age = None
    if hb:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(hb[0]["ts"])).total_seconds()
    interval = float(detail.get("interval_s") or 30)
    alive = age is not None and age < max(120.0, 3 * interval)
    ts_ok = (detail.get("last_sync_ok") and detail.get("last_sync_at")) or None
    return {"location": loc, "owner": owner or None, "mode": execution.get_mode(), "mode_name": execution.MODES[execution.get_mode()],
            "heartbeat_ts": hb[0]["ts"] if hb else None, "heartbeat_age_s": age, "running": alive, "interval_s": interval,
            "last_poll_at": detail.get("last_poll_at"), "last_poll_ok": detail.get("last_poll_ok"),
            "last_sync_at": detail.get("last_sync_at"), "last_sync_ok": detail.get("last_sync_ok"), "last_successful_sync": ts_ok,
            "last_report_at": detail.get("last_report_at"), "next_report_ist": detail.get("next_report_ist"),
            "last_cloud_run": lcr if isinstance(lcr, dict) else None, "cloud_verified": bool(lcr), "poll": poll_status(),
            "next_scheduled_run": next_cloud_run() if loc == "cloud" or lcr else None,
            "note": "Timestamps are persisted by the worker; opening the dashboard cannot change them, so a stopped worker shows as stopped."}


def poll_status(now=None):
    """Cloud poll health from public.cloud_polls (written by the Supabase-scheduled poller itself). Never invented: with no table or no rows every field is None."""
    from . import mktcal
    now = now or datetime.now(timezone.utc)
    out = {"interval_min": mktcal.POLL_EVERY_MIN, "late_after_s": mktcal.LATE_AFTER_S, "expected": "every %d minutes from 09:00 to 16:30 New York on exchange days" % mktcal.POLL_EVERY_MIN,
           "last_successful_poll": None, "next_poll_due": None, "overdue": False, "overdue_by_s": None, "late_polls_today": 0, "recent": [], "market_open_startup": {"verified": False,
           "note": "Not verified: no unattended scheduled poll at a market open has been recorded yet."}, "readiness": None, "source": "public.cloud_polls"}
    nxt = mktcal.next_poll_slot(now)
    out["next_poll_due"] = nxt.isoformat() if nxt else None
    url = os.getenv("DATABASE_URL") or os.getenv("ANCHORLINE_PG_URL")   # the worker uses DATABASE_URL, the read-only dashboard ANCHORLINE_PG_URL
    if not url:
        return out
    try:
        import psycopg
        from . import pg
        with psycopg.connect(pg.normalize(url), connect_timeout=10, row_factory=psycopg.rows.dict_row) as c:
            rws = c.execute("SELECT id,scheduled_for,started_at,finished_at,mode,trigger,gate,ok,new_events,detail FROM public.cloud_polls ORDER BY id DESC LIMIT 60").fetchall()
            rd = c.execute("SELECT value FROM engine_state WHERE key='last_readiness'").fetchone()
    except Exception as e:
        out["error"] = type(e).__name__ + (": " + str(e)[:120] if isinstance(e, ImportError) else "")   # shown on System Health so a failing poll log is never silent
        return out
    iso = lambda d: d.isoformat() if d else None
    good = [r for r in rws if r["mode"] == "poll" and r["ok"] and str(r["gate"]).startswith("ran")]
    if good:
        out["last_successful_poll"] = {"id": good[0]["id"], "started_at": iso(good[0]["started_at"]), "finished_at": iso(good[0]["finished_at"]), "trigger": good[0]["trigger"],
                                       "new_events": good[0]["new_events"], "gate": good[0]["gate"]}
    out["recent"] = [{"id": r["id"], "mode": r["mode"], "trigger": r["trigger"], "gate": r["gate"], "ok": r["ok"], "scheduled_for": iso(r["scheduled_for"]), "started_at": iso(r["started_at"]),
                      "finished_at": iso(r["finished_at"]), "new_events": r["new_events"],
                      "late_s": round((r["started_at"] - r["scheduled_for"]).total_seconds()) if r["scheduled_for"] and r["started_at"] else None} for r in rws[:12]]
    today = now.astimezone(ET).date()
    out["late_polls_today"] = sum(1 for r in rws if r["scheduled_for"] and r["started_at"] and r["started_at"].astimezone(ET).date() == today
                                  and (r["started_at"] - r["scheduled_for"]).total_seconds() > mktcal.LATE_AFTER_S)
    prev = mktcal.previous_poll_slot(now)
    if mktcal.windows(now)["ingest"] and prev:
        age = (now - prev).total_seconds()
        covered = any(r["mode"] == "poll" and r["gate"] and str(r["gate"]).startswith(("ran", "idle")) and r["started_at"] >= prev - timedelta(seconds=30) for r in rws)
        if not covered and age > mktcal.LATE_AFTER_S:
            out["overdue"], out["overdue_by_s"] = True, round(age)
    for r in rws:   # unattended session start: a scheduled (pg_cron) poll that ran within 15 minutes of the 09:30 ET open
        if r["mode"] == "poll" and r["trigger"] == "pg_cron" and str(r["gate"]).startswith("ran") and r["ok"]:
            d = r["started_at"].astimezone(ET).date()
            o = mktcal.open_utc(d)
            if timedelta(0) <= r["started_at"] - o <= timedelta(minutes=15) and mktcal.is_session_day(d):
                out["market_open_startup"] = {"verified": True, "poll_id": r["id"], "started_at": iso(r["started_at"]), "session_date": d.isoformat(), "trigger": "pg_cron",
                                              "note": "A scheduled poll ran within 15 minutes of the open with no manual action; see the poll log below."}
                break
    if rd:
        v = rd["value"]
        v = json.loads(v) if isinstance(v, str) else v
        out["readiness"] = {"ts": v.get("ts"), "ok": v.get("ok")}
    return out


def next_cloud_run(now=None):
    """Next slot of the GitHub schedule (minute 7,17,..,57; Mon-Fri 13-21 UTC) that the market gate will accept. GitHub may delay it."""
    t = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    for _ in range(60 * 24 * 8):
        t += timedelta(minutes=1)
        if t.weekday() < 5 and 13 <= t.hour <= 21 and t.minute % 10 == 7:
            n = t.astimezone(ET)
            if (9, 0) <= (n.hour, n.minute) <= (16, 30):
                return t.isoformat()
    return None


# ------------------------------------------------------------------ overview
@router.get("/overview")
def overview(scope: str = "session", date: str = None):
    table, n, label = stage_counts(scope, date)
    p = portfolio_state(date)
    w = worker_state()
    allt, nall, _ = stage_counts("all")
    return J({"scope": scope, "scope_label": label, "date": date or current_session(), "mode": w["mode"], "mode_name": w["mode_name"],
              "portfolio": p, "worker": {k: w[k] for k in ("location", "running", "last_cloud_run", "cloud_verified", "last_successful_sync", "heartbeat_age_s", "poll")},
              "cloud_note": None if w["cloud_verified"] else "No cloud run has been verified yet.",
              "events_in_scope": n, "events_all_time": nall, "stages": table, "stages_all_time": allt,
              "labels": {"session": "Session totals follow the date filter (US/Eastern day of receipt).", "all": "All-time totals cover every stored event."}})


@router.get("/events")
def events(scope: str = "session", date: str = None, ticker: str = None, category: str = None, stage: str = None, status: str = None, decision: str = None,
           q: str = None, at: int = None, bucket: str = None, limit: int = 500):
    evs, label = load_events(scope, date, ticker, category, stage, status, decision, q, at, bucket)
    return J({"scope_label": label, "count": len(evs), "items": evs[:limit], "truncated": len(evs) > limit, "mode": execution.get_mode(),
              "mode_note": "Events are evaluated by the engine regardless of mode; the operating mode only controls whether an order or shadow position follows."})


# ------------------------------------------------------------------ event timeline
def _rules(cfgv):
    try:
        return brain.get_version(int(cfgv)) if cfgv is not None else brain.active()
    except Exception:
        return brain.active()


def _outcome_kind(status):
    s = str(status)
    if s.startswith("QUARANTINED"):
        return "quarantined"
    if s == "BLOCKED_MISSING_DATA":
        return "missing_data"
    if s == "BLOCKED_INSUFFICIENT_EVIDENCE":
        return "insufficient_evidence"
    if s.startswith("REJECTED"):
        return "failed_rule"
    if s == "WAITING_CONFIRMATION":
        return "waiting"
    if s == "WATCHLIST":
        return "watchlist"
    if s == "QUALIFIED":
        return "qualified"
    return "other"


KIND_TEXT = {"failed_rule": "A rule failed", "missing_data": "Data was missing", "insufficient_evidence": "Not enough historical evidence (this is not evidence of losses)",
             "quarantined": "The ticker match could not be verified", "waiting": "The engine is waiting for confirmation", "watchlist": "Shortlisted for research, not trade-ready",
             "qualified": "All checks passed"}


@router.get("/events/{event_id}")
def event_timeline(event_id: str):
    r = rows("SELECT * FROM news_events WHERE event_id=?", (event_id,))
    if not r:
        raise HTTPException(404, "unknown event")
    e = r[0]
    j = json.loads(e["journey"] or "{}")
    cfg = _rules(e["config_version"])
    s1, s2, s3, s4 = (j.get(k) or {} for k in ("stage1", "stage2", "stage3", "stage4"))
    final = stage_of(e)
    kind = _outcome_kind(e["status"])
    bands1 = {b["decision"]: b["min"] for b in (cfg.get("stage1") or {}).get("decision_bands", [])}
    b2 = ((cfg.get("stage2") or {}).get("bands")) or {}
    cmp_ = s2.get("comparable") or {}
    st = []

    def add(n, title, reached, verdict, score=None, threshold=None, evidence=None):
        st.append({"stage": n, "title": title, "reached": reached, "verdict": verdict if reached else "not reached", "score": score, "threshold": threshold, "evidence": evidence or [],
                   "rubric_version": e["config_version"]})

    def verdict(n):
        if n < final:
            return "passed"
        if n > final:
            return "not reached"
        return {"failed_rule": "failed", "missing_data": "blocked: data missing", "insufficient_evidence": "blocked: not enough history", "quarantined": "failed: ticker unverified",
                "waiting": "waiting", "watchlist": "stopped (watchlist)", "qualified": "passed"}.get(kind, "stopped")
    ident = s1.get("identity") or {}
    add(0, "Source", True, "recorded", evidence=[f"Source: {e['source']}", f"Published: {e['published_at']}", f"Received by ANCHORLINE: {e['received_at']}", f"URL: {e.get('url')}", f"Headline: {e['headline']}"])
    add(1, "Company and ticker match", True, "passed" if ident.get("status", "CONFIRMED") == "CONFIRMED" else "failed: ticker unverified",
        evidence=[f"Ticker: {e['symbol']}", f"Identity rule: {ident.get('rule', 'not recorded')}", f"{ident.get('reason', '')}".strip()])
    add(2, "News classification (stage 1)", True, verdict(1), s1.get("news_score"),
        f"Standard analysis at {bands1.get('Standard investment analysis', 65)}, Wait at {bands1.get('Wait for additional confirmation', 50)}, Priority at {bands1.get('Priority investment analysis', 80)}; positive sentiment required",
        [f"Category {s1.get('category')} / {s1.get('subcategory')}", f"Sentiment {s1.get('sentiment')}", f"Credibility {s1.get('credibility')}, materiality {s1.get('materiality')}, freshness {s1.get('freshness')}, confirmation {s1.get('confirmation')}"])
    ev2 = []
    if s2:
        ev2 = [f"Company score {s2.get('company_score'):.0f} ({s2.get('company_band')}), event score {s2.get('event_score'):.0f} ({s2.get('event_band')}), matrix: {s2.get('matrix_decision')}",
               f"Similar past events: {cmp_.get('n')}; expected net return {None if cmp_.get('exp_net') is None else round(cmp_['exp_net'] * 100, 3)}% (CI {None if cmp_.get('ci_low') is None else round(cmp_['ci_low'] * 100, 2)}% to {None if cmp_.get('ci_high') is None else round(cmp_['ci_high'] * 100, 2)}%)",
               f"Missing inputs: {', '.join(k for k, v in (s2.get('event_parts') or {}).items() if v is None) or 'none'}"]
    add(3, "Investment analysis (stage 2)", final >= 2, verdict(2), None if not s2 else {"company": s2.get("company_score"), "event": s2.get("event_score")},
        f"High at {b2.get('high', 80)}+, Medium at {b2.get('medium', 60)}+ for both; expected net return must be above 0 with at least {(cfg.get('stage2') or {}).get('min_comparable_events', 30)} similar events", ev2)
    risk_cuts = ((cfg.get("stage3") or {}).get("risk_bands")) or {}
    add(4, "Risk checks (stage 3)", final >= 3, verdict(3), s3.get("risk_score"), f"Elevated or High class stops the trade (cut-offs {risk_cuts})",
        [f"Class {s3.get('class')}", f"Liquidity {json.dumps(s3.get('liquidity'))}", f"Volatility {json.dumps((s3.get('volatility') or {}).get('atr_pct'))}"] if s3 else [])
    buy_cuts = ((cfg.get("stage4") or {}).get("buy_cuts")) or {}
    add(5, "Buy decision (stage 4)", final >= 4, verdict(4), s4.get("buy_score") or s4.get("score"), f"Buy cut-offs {buy_cuts}; safety limits {json.dumps(safety.SAFETY_LOCKED)}",
        [json.dumps({k: v for k, v in s4.items() if k in ("action", "allocation", "sizing", "buy_score", "entry_quality")})] if s4 else [])
    pos = rows("SELECT * FROM positions WHERE event_id=?", (event_id,))
    orders = rows("SELECT * FROM orders WHERE client_order_id IN (SELECT client_order_id FROM positions WHERE event_id=?)", (event_id,))
    gem = j.get("gemini")
    plain = (f"{e['symbol']}: {KIND_TEXT.get(kind, kind)}. {j.get('reason') or ''}"
             + (f" It never reached {', '.join(STAGE_NAMES[n] for n in range(final + 1, 5))}." if final < 4 else "")).strip()
    return J({"event": {k: e[k] for k in ("event_id", "symbol", "headline", "source", "url", "published_at", "received_at", "status", "stage", "decision", "config_version")},
              "outcome_kind": kind, "plain_english": plain, "rubric_version": e["config_version"], "timeline": st,
              "linked": {"positions": pos, "orders": orders, "note": None if pos else "No order or position was created for this event."},
              "gemini_advisory": gem, "operating_mode": execution.get_mode()})


# ------------------------------------------------------------------ portfolio tabs
@router.get("/portfolio")
def portfolio():
    p = portfolio_state()
    cap = safety.SAFETY_LOCKED["max_single_stock_pct"]
    pos = _positions()
    out_open, out_closed = [], []
    for x in pos:
        base = {"id": x["id"], "event_id": x["event_id"], "symbol": x["symbol"], "kind": x["kind"], "mode": x["mode"], "qty": x["qty"], "entry_price": x["entry_price"], "entry_time": x["entry_time"],
                "target": x["target_price"], "stop": x["stop_price"], "exit_deadline": x["deadline"], "event_link": f"#decisions/{x['event_id']}"}
        if x["status"] == "open":
            cur = x["last_price"] or x["entry_price"]
            out_open.append({**base, "current_price": cur, "unrealised_pnl": (cur - x["entry_price"]) * x["qty"], "value": cur * x["qty"], "pct_of_portfolio": cur * x["qty"] / p["value"],
                             "over_cap": cur * x["qty"] / p["value"] > cap, "deadline_note": "three trading days after entry"})
        else:
            out_closed.append({**base, "exit_price": x["exit_price"], "exit_time": x["exit_time"], "exit_reason": x["exit_reason"], "realised_pnl": x["pnl"]})
    by_sym = {}
    for o in out_open:
        by_sym[o["symbol"]] = by_sym.get(o["symbol"], 0) + o["value"]
    return J({"summary": p, "open": out_open, "closed": out_closed,
              "exposure": {"cap_single_stock_pct": cap, "cap_sector_pct": safety.SAFETY_LOCKED["max_sector_pct"], "max_positions": safety.SAFETY_LOCKED["max_positions"], "cash": p["cash"], "invested": p["invested"],
                           "invested_pct": p["invested"] / p["value"], "by_symbol": [{"symbol": k, "value": v, "pct": v / p["value"], "within_cap": v / p["value"] <= cap} for k, v in by_sym.items()]},
              "labels": {"shadow": "Live shadow: hypothetical fills at the live ask (no broker order)", "strategy_paper": "Broker paper fills (Alpaca paper account)"}})


# ------------------------------------------------------------------ reports & email
def _try(sql, args=()):
    try:
        return rows(sql, args)
    except Exception:
        return None


@router.get("/reports")
def reports(request: Request = None):
    daily = []
    for r in rows("SELECT day, generated_at, summary FROM daily_reports ORDER BY day DESC LIMIT 60"):
        s = json.loads(r["summary"])
        daily.append({"day": r["day"], "generated_at": r["generated_at"], "final": s.get("final"), "overall": s.get("overall"), "events": s.get("events"), "realised_pnl": s.get("realised_pnl"),
                      "delivery": "not sent: no email provider is configured" if not os.getenv("EMAIL_PROVIDER") else "delivery unconfirmed"})
    ins = _try("SELECT * FROM instructions ORDER BY received_at DESC LIMIT 200")
    runs = sum(1 for x in (_try("SELECT source FROM ingestion_log") or []) if str(x["source"]).startswith("alpaca"))
    gem = sum(1 for r in rows("SELECT journey FROM news_events WHERE stage!='stage1'") if '"gemini"' in (r["journey"] or ""))
    role = getattr(request.state, "role", "karthik") if request is not None else "karthik"
    return J({"daily": daily, "operating_costs": {"paid_services": 0, "currency": "INR", "note": "No paid service is provisioned. Hosting uses free tiers only.",
                                                "recorded_news_polls": runs, "gemini_advisory_calls_recorded": gem, "github_actions_minutes_estimate": "not measured; estimate about 1 minute per run on a free public-repository runner",
                                                "supabase_egress_estimate": "about 0.5 GB per month of the 5 GB free quota (estimate)"},
              "email": {"provider": os.getenv("EMAIL_PROVIDER") or None, "configured": bool(os.getenv("EMAIL_PROVIDER")),
                        "status": "Email provider configured" if os.getenv("EMAIL_PROVIDER") else "No email provider is configured: reports are generated and stored, but not emailed, and no incoming instruction can be received."},
              "instructions": None if role != "karthik" else {"table_present": ins is not None, "items": ins or [],
                                                              "note": "Instruction records appear here when an email intake is connected." if not ins else None},
              "instructions_restricted": role != "karthik"})


# ------------------------------------------------------------------ system health
@router.get("/system")
def system():
    w = worker_state()
    errs = rows("SELECT * FROM api_errors ORDER BY id DESC LIMIT 20")
    return J({"worker": w, "recent_errors": errs, "cloud_note": None if w["cloud_verified"] else "No cloud run has been verified yet: the always-on cloud worker has not completed a run recorded by this database."})


# ------------------------------------------------------------------ strategy lab: draft vs active on the same history
_compare_lock = __import__("threading").Lock()


def _summarise(c, res):
    ok = c[c.reject_reason == ""]
    tr = res["trades"]
    out = {"candidates": int(len(c)), "passed_all_gates": int(len(ok)), "trades_executed": int(len(tr)), "final_cash": float(res["final_cash"]), "halted": bool(res["halted"]),
           "rejection_reasons": {str(k): int(v) for k, v in c[c.reject_reason != ""].reject_reason.value_counts().head(8).items()}}
    if len(tr):
        out.update({"mean_net_return": float(tr.net_return.mean()), "win_rate": float((tr.net_return > 0).mean()), "total_net_return_pct_of_capital": float(res["final_cash"] / safety.SAFETY_LOCKED["starting_capital"] - 1)})
    return out


@router.get("/strategy/compare")
def strategy_compare(draft: int, base: int = None):
    """Replays the validated historical candidates under two rule versions with identical data, costs, safety limits and period.
    Needs the research files, so it runs on the machine that holds them (not on the read-only website)."""
    if os.getenv("ANCHORLINE_PG_URL") or os.getenv("ANCHORLINE_READONLY") == "1":
        return J({"available": False, "reason": "The read-only website has no research files. Run this from the local dashboard (python -m uvicorn or the app launcher)."})
    from anchorline import validate

    from . import decision
    active = brain.active()
    b = brain.get_version(base) if base else active
    d = brain.get_version(draft)
    with _compare_lock:
        try:
            feats, mat = validate.load()
            out = {}
            for name, cfg in (("base", b), ("draft", d)):
                decision.apply_config(cfg)
                c, res = validate.run_config(feats, mat, decision.engine_config(cfg))
                out[name] = {"version": cfg.get("_version"), **_summarise(c, res)}
        finally:
            decision.apply_config(active)       # never leave draft weights loaded
    span = [str(feats.event_time_utc.min()), str(feats.event_time_utc.max())]
    return J({"available": True, "period": span, "same_for_both": ["historical candidate set", "simulated trades and cost model", "hard safety limits", "portfolio walk"],
              "base": out["base"], "draft": out["draft"], "label": "HISTORICAL BACKTEST (research data). Not live shadow decisions, not broker paper fills.",
              "note": "Activation is a separate step in Version History; this test changes nothing."})


# ------------------------------------------------------------------ charts for News & Decisions (same filters as the list)
@router.get("/event-charts")
def event_charts(scope: str = "session", date: str = None, ticker: str = None, category: str = None, stage: str = None, status: str = None, decision: str = None,
                 q: str = None, at: int = None, bucket: str = None):
    import re
    from collections import Counter
    evs, label = load_events(scope, date, ticker, category, stage, status, decision, q, at, bucket)
    ids = {e["event_id"] for e in evs}
    kinds, reasons, cats, hours, symbols, scores, news = Counter(), Counter(), Counter(), Counter(), Counter(), [], []
    for r in rows("SELECT event_id, symbol, status, journey FROM news_events"):
        if r["event_id"] not in ids:
            continue
        j = json.loads(r["journey"] or "{}")
        kinds[_outcome_kind(r["status"])] += 1
        s1, s2 = j.get("stage1") or {}, j.get("stage2") or {}
        if s1.get("news_score") is not None:
            news.append(s1["news_score"])
        if s2.get("company_score") is not None and s2.get("event_score") is not None:
            scores.append({"x": s2["company_score"], "y": s2["event_score"], "symbol": r["symbol"], "status": r["status"], "id": r["event_id"]})
        if str(r["status"]).startswith(STOPPED) and j.get("reason"):
            reasons[re.sub(r"[\d.]+", "#", str(j["reason"]).split(";")[0])[:70]] += 1
    for e in evs:
        cats[e["subcategory"] or e["category"] or "unclassified"] += 1
        h = None
        try:
            t = datetime.fromisoformat(str(e["received_at"]).replace("Z", "+00:00"))
            h = (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(ET).strftime("%m-%d %H:00")
        except Exception:
            pass
        if h:
            hours[h] += 1
        symbols[e["symbol"]] += 1
    return J({"scope_label": label, "count": len(evs), "outcomes": dict(kinds), "top_reasons": reasons.most_common(6), "categories": cats.most_common(8),
              "per_hour_et": sorted(hours.items()), "top_symbols": symbols.most_common(8), "company_vs_event": scores, "news_scores": news})
