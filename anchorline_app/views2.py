"""Four-screen product API: Today, News & Orders, Portfolio & Exits, Reports & Rules (+ API connections). Plain English first, calculations under detail.

Every field says where it comes from: news record, our decision log, Alpaca paper (orders/fills we recorded from the broker), or the email provider.
Shadow simulation, controlled test and pilot paper trades are always kept apart: kind shadow / engineering_test / strategy_paper.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request

from . import access, execution, mktcal, safety, store, views, watch
from .views import ET, J, STAGE_NAMES, et_date, rows

IST = ZoneInfo("Asia/Kolkata")
router = APIRouter(prefix="/api/v2")
LABEL = {"shadow": "Shadow simulation", "engineering_test": "Controlled test (excluded)", "strategy_paper": "Alpaca paper trading"}
TARGET = 20


def _t(ts):
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def both(ts):
    """{ist, et, utc}: how a time is shown everywhere (IST first, ET available)."""
    t = _t(ts)
    if not t:
        return None
    return {"utc": t.astimezone(timezone.utc).isoformat(), "ist": t.astimezone(IST).strftime("%d %b %Y %I:%M %p IST"), "et": t.astimezone(ET).strftime("%d %b %Y %I:%M %p ET")}


def _try(sql, args=()):
    try:
        return rows(sql, args)
    except Exception:
        return None


# ------------------------------------------------------------------ order / position helpers
def _all_positions(kinds=("shadow", "strategy_paper")):
    ph = ",".join("?" * len(kinds))
    return rows(f"SELECT * FROM positions WHERE kind IN ({ph}) ORDER BY id DESC", kinds)


def _orders_for(p):
    """Entry order and every exit attempt of one position (exit ids are '<entry id>-S<k>')."""
    coid = p.get("client_order_id") or ""
    return rows("SELECT * FROM orders WHERE client_order_id=? OR client_order_id LIKE ? ORDER BY submitted_at", (coid, coid + "-S%")) if coid and not coid.startswith("shadow-") else []


def _fill_time(o):
    try:
        return json.loads(o.get("detail") or "{}").get("filled_at")
    except Exception:
        return None


def redact(x):
    return (x[:8] + "…" + x[-4:]) if isinstance(x, str) and len(x) > 14 else x


def order_view(o):
    st = str(o["status"] or "").lower()
    side = o["side"]
    filled = float(o.get("filled_qty") or 0)
    qty = float(o["qty"] or 0)
    if st == "filled":
        stage = "filled"
    elif filled > 0:
        stage = "partially filled"
    elif st in ("rejected", "canceled", "cancelled", "expired"):
        stage = st
    elif st in ("unknown", "pending_submit"):
        stage = "state unknown (being reconciled, never re-sent)"
    else:
        stage = "submitted"
    return {"side": side, "stage": stage, "status": o["status"], "qty": qty, "filled_qty": filled, "price": o.get("filled_avg_price"), "filled_at": both(_fill_time(o)),
            "submitted_at": both(o.get("submitted_at")), "broker_order_id": redact(o.get("broker_order_id")), "client_order_id": o["client_order_id"], "kind": o.get("kind"),
            "label": ("Fixture: mock broker, not Alpaca · " if str(o.get("broker_order_id") or "").startswith("mock-") else "") + LABEL.get(o.get("kind"), "Alpaca paper"),
            "mock": str(o.get("broker_order_id") or "").startswith("mock-"), "confirmed_by_broker": bool(o.get("broker_order_id")) and filled > 0 and not str(o.get("broker_order_id")).startswith("mock-")}


def exit_status(p, now=None):
    """Monitoring / Sell due / Sell submitted / Partially sold / Sold / Overdue / Buy submitted."""
    now = now or datetime.now(timezone.utc)
    s = p["status"]
    if s == "closed":
        return "Sold"
    if s == "pending_entry":
        return "Buy submitted"
    if s == "cancelled":
        return "Order failed"
    dl = _t(p.get("deadline"))
    if s == "closing":
        sells = [o for o in _orders_for(p) if o["side"] == "sell"]
        if any((o.get("filled_qty") or 0) > 0 for o in sells):
            return "Partially sold"
        if dl and now > dl + timedelta(minutes=15):
            return "Overdue"
        return "Sell submitted"
    if dl and now > dl + timedelta(minutes=15):
        return "Overdue"
    if dl and now >= dl:
        return "Sell due"
    return "Monitoring"


# ------------------------------------------------------------------ plain-English reasons
def decisive_reason(e, j):
    """One sentence naming the rule or evidence that decided the event (scores stay under 'See calculation')."""
    kind = views._outcome_kind(e["status"])
    s1, s2, s3, s4 = (j.get(k) or {} for k in ("stage1", "stage2", "stage3", "stage4"))
    if j.get("final_stage") == "stage1" or views.stage_of(e) == 1:
        mr = s1.get("mandatory_rejections") or []
        if mr:
            if str(mr[0]).startswith("Skipped."):
                return str(mr[0])                       # the specific missing fact, already in plain English
            return "Not a tradable company event: " + str(mr[0]).replace("_", " ")
        if str(s1.get("sentiment")) not in ("positive",):
            return f"The news was {s1.get('sentiment') or 'not clearly positive'}, and the engine only buys on positive company news"
        return f"News score {s1.get('news_score')} is below the 65 needed for investment analysis"
    c = s2.get("comparable") or {}
    if kind == "missing_data":
        return "Required data was missing, so the engine did not guess: " + str(j.get("reason") or "")[:120]
    if kind == "insufficient_evidence":
        return f"Too few similar past events ({c.get('n')}) to judge this one"
    if kind == "watchlist" or kind == "failed_rule":
        if c.get("exp_net") is not None and c["exp_net"] <= 0:
            return f"Similar past events lost money after costs (average {c['exp_net'] * 100:+.2f}% over {c.get('n')} cases)"
        if s2.get("event_band") == "Low":
            return "The news event was too small or routine to expect a price move (event score below the 60 needed)"
        if s2.get("company_band") == "Low":
            return "The company's own strength score is below the level the rules require"
        return str(j.get("reason") or "A rule stopped this event")[:160]
    if kind == "qualified":
        return "It passed the news, investment and risk checks"
    return str(j.get("reason") or kind)[:160]


def _watch_reason(e, fallback):
    if e["status"] != "WATCHLIST":
        return fallback
    we = (store.state_get("watchlist") or {}).get(e["event_id"])
    return watch.waiting_text(we) if we else fallback


ASSIGN, STRAT = "Assignment requirement (as stated in your brief)", "Strategy choice (ours, unvalidated)"


def deciding_rule(e, j):
    """(stage, rule, origin) for the single rule that decided the event. Origin is taken from the requirements you stated (10% single-stock cap, 3 trading days,
    $100k, news-linked written reason, paper only, 20 trades); everything else is our design. The assignment PDF itself was not available to check."""
    st = e["status"]
    s1 = j.get("stage1") or {}
    mr = " ".join(s1.get("mandatory_rejections") or [])
    r = str(j.get("reason") or "")
    if st in ("QUALIFIED",):
        return "Buy", "Passed every stage; size limited by the 10% single-stock cap and cash after pending orders", ASSIGN
    if j.get("final_stage") == "stage1" or st == "QUARANTINED_ENTITY":
        if "rumor" in mr:
            return "1 News", "Unsupported rumour is rejected", STRAT
        if "ticker" in mr or "entity" in mr or st == "QUARANTINED_ENTITY":
            return "1 News", "The ticker must be the company the news is about (wrong-company check)", STRAT
        if "insufficient evidence" in mr:
            return "1 News", "Analyst opinion alone is not evidence to trade (no separate company fact)", STRAT
        if "scheduled notice" in mr or "reports who holds" in mr or "could not determine" in mr:
            return "1 News", "Need a specific change in the company's circumstances to investigate", STRAT
        if "long-only" in r:
            return "1 News", "Long-only: clearly negative news is skipped", STRAT
        if "score below" in r:
            return "1 News", "News score must be at least 50 to advance (v1 gate)", STRAT
        return "1 News", "News stage rule: " + (mr or r)[:90], STRAT
    if st == "BLOCKED_MISSING_DATA":
        return "2 Investment", "Needs research-set history for the company (Insufficient historical data)", STRAT
    if st == "BLOCKED_INSUFFICIENT_EVIDENCE":
        return "2 Investment", "Needs at least 30 similar past events (insufficient evidence, not a loss finding)", STRAT
    if st in ("WATCHLIST", "REJECTED_NEGATIVE_EXPECTANCY", "WAITING_CONFIRMATION") and j.get("final_stage") == "stage2":
        if "expected net return" in r:
            return "2 Investment", "Similar past events must make money after costs (expected net return above 0)", STRAT
        return "2 Investment", "Investment matrix: company strength x event strength must make it a candidate", STRAT
    if j.get("final_stage") == "stage2":
        return "2 Investment", "Investment matrix or expected-return rule", STRAT
    if st == "REJECTED_RISK":
        if "allocation limit" in r or "single-stock" in r:
            return "3-4 Risk and size", "No more than 10% of the portfolio in one company", ASSIGN
        return "3-4 Risk and size", "Risk class / safety limits", STRAT
    return "", "", ""


def broker_status(e, pos_by_event, order_failed):
    """(group, text) for the feed: group is one of Bought, Sold, Watching, Skipped, Order failed."""
    ps = pos_by_event.get(e["event_id"]) or []
    for p in ps:
        lab = LABEL.get(p["kind"], p["kind"])
        if p["kind"] == "engineering_test":
            return "Test", ("Test round trip complete" if p["status"] == "closed" else "Test in progress") + " · controlled test, excluded from pilot results"
        if p["status"] == "closed":
            return "Sold", f"Sold · {lab}" + (" · Alpaca filled" if p["kind"] == "strategy_paper" else "")
        if p["status"] == "cancelled":
            return "Order failed", "Buy order failed: no fill"
        if p["status"] == "pending_entry":
            return "Bought", "Buy submitted, waiting for fill · " + lab
        return "Bought", ("Alpaca filled (buy)" if p["kind"] == "strategy_paper" else "Simulated buy") + " · " + lab
    if e["event_id"] in order_failed:
        return "Order failed", "Order rejected or unknown"
    st = str(e["status"])
    if st == "WATCHLIST":
        return "Watching", "No order: on the watchlist"
    if st == "QUALIFIED":
        return "Skipped", "Buy signal, but no order was placed (see the record)"
    return "Skipped", "No order"


# ------------------------------------------------------------------ portfolio numbers
def account():
    ar = store.state_get("account_reconcile")
    return ar if isinstance(ar, dict) else None


def portfolio_numbers():
    start = safety.SAFETY_LOCKED["starting_capital"]
    mode = execution.get_mode()
    pos = _all_positions()
    paper = [p for p in pos if p["kind"] == "strategy_paper"]
    shadow = [p for p in pos if p["kind"] == "shadow"]
    use = paper if (mode == "P" or paper) else shadow
    basis = "Alpaca paper trading" if use is paper and (mode == "P" or paper) else "Shadow simulation (no broker orders)"
    open_ = [p for p in use if p["status"] in ("open", "closing")]
    pending = [p for p in use if p["status"] == "pending_entry"]
    closed = [p for p in use if p["status"] == "closed"]
    realised = sum(p["pnl"] or 0 for p in closed)
    unreal = sum(((p["last_price"] or p["entry_price"]) - p["entry_price"]) * p["qty"] for p in open_)
    invested = sum((p["last_price"] or p["entry_price"]) * p["qty"] for p in open_)
    pend_val = sum(p["entry_price"] * p["qty"] for p in pending)
    value = start + realised + unreal
    ar = account()
    broker = None
    if ar:
        t = _t(ar.get("ts"))
        broker = {"equity": ar.get("broker_equity"), "cash": ar.get("broker_cash"), "difference_vs_ledger": ar.get("difference"), "flag": ar.get("flag"), "last_sync": both(ar.get("ts")),
                  "stale": bool(t and (datetime.now(timezone.utc) - t).total_seconds() > 3600)}
    return {"basis": basis, "mode": mode, "mode_name": execution.MODES[mode], "start": start, "value": value, "gain": value - start, "gain_pct": (value - start) / start,
            "cash": value - invested, "cash_after_pending": value - invested - pend_val, "invested": invested, "pending_value": pend_val, "open": open_, "pending": pending, "closed": closed,
            "completed": len(closed) if use is paper else 0, "shadow_completed": len([p for p in shadow if p["status"] == "closed"]), "target": TARGET, "broker": broker,
            "unrealised": unreal, "realised": realised,
            "note": "Completed = bought and fully sold. Shadow simulation and controlled tests are never counted toward the 20 pilot trades."}


# ------------------------------------------------------------------ TODAY
def _poll():
    return views.poll_status()


def attention(conn=None):
    c = conn if conn is not None else connections_state()
    bad = [r["service"] for r in c["rows"] if r["status"] in ("Check failed", "Rate limited") or (r["status"] == "Not configured" and not r["optional"]) or r.get("stale")]
    return {"count": len(bad), "services": bad}


@router.get("/today")
def today(request: Request, date: str = None):
    who = getattr(request.state, "who", {"role": "karthik"})
    role = who.get("role")
    d = date or views.current_session()
    evs, _ = views.load_events("session", d)
    table, n, _ = views.stage_counts("session", d)
    s2 = table[1]
    reached_analysis, watch, stopped2 = s2["reached"], s2["watchlist"], s2["stopped"]
    pn = portfolio_numbers()
    paper_orders = rows("SELECT * FROM orders WHERE side='buy' AND kind!='engineering_test'")
    buys_today = [o for o in paper_orders if et_date(o["submitted_at"]) == d]
    pos_today = [p for p in _all_positions() if et_date(p["entry_time"]) == d and p["status"] != "cancelled"]
    bought = len(pos_today)
    closed_today = len([p for p in _all_positions() if p["status"] == "closed" and et_date(p["exit_time"]) == d])
    # main reason: the most common decisive reason among events that stopped at investment analysis, else at news stage
    reasons = {}
    jrs = {r["event_id"]: r["journey"] for r in rows("SELECT event_id, journey FROM news_events")}
    for e in evs:
        if views.stage_of(e) >= 2 and str(e["status"]) != "QUALIFIED":
            r = decisive_reason(e, json.loads(jrs.get(e["event_id"]) or "{}")).split(" (")[0]
            reasons[r] = reasons.get(r, 0) + 1
    main = max(reasons, key=reasons.get) if reasons else None
    sentence = f"Today we reviewed {n} news events, bought {bought} stocks and closed {closed_today} trades." + (f" {main}." if main and not bought else "")
    funnel = (f"{n} events reviewed. {reached_analysis} reached investment analysis. {watch} went on the watchlist. {stopped2} were rejected there. "
              + ("No buy orders followed." if not bought else f"{bought} buy order{'s' if bought != 1 else ''} followed."))
    ps = _poll()
    lp = store.state_get("last_poll") or {}
    ms = ps.get("market_open_startup") or {}
    out = {"session": d, "sentence": sentence, "funnel_sentence": funnel, "mode": pn["mode_name"], "basis": pn["basis"],
           "portfolio": {k: pn[k] for k in ("value", "gain", "gain_pct", "cash", "cash_after_pending", "start", "basis", "broker")},
           "completed": {"pilot": pn["completed"], "target": TARGET, "shadow": pn["shadow_completed"], "note": pn["note"]},
           "status": {"last_news_check": both(lp.get("ts")) if lp.get("ok") else None, "last_news_check_ok": lp.get("ok"),
                      "last_broker_sync": (pn["broker"] or {}).get("last_sync"), "broker_note": None if pn["broker"] else "No broker sync recorded (paper trading is not enabled yet)",
                      "startup": {"verified": bool(ms.get("verified")), "label": "Automatic market-open startup: " + ("VERIFIED" if ms.get("verified") else "UNVERIFIED"),
                                  "detail": ms.get("note"), "poll_id": ms.get("poll_id"), "started_at": both(ms.get("started_at")) if ms.get("started_at") else None},
                      "next_poll": both(ps.get("next_poll_due")), "overdue": ps.get("overdue")},
           "needs_attention": attention()}
    if role == "anand":      # the owner sees the summary only: enforced here, not in the page
        out["owner_sentence"] = (f"The portfolio is worth ${pn['value']:,.0f}, {'up' if pn['gain'] >= 0 else 'down'} ${abs(pn['gain']):,.0f} ({pn['gain_pct'] * 100:+.2f}%) since the $100,000 start; "
                                 f"{closed_today} trade{'s' if closed_today != 1 else ''} closed and {bought} stock{'s' if bought != 1 else ''} bought today.")
        return J({k: out[k] for k in ("session", "mode", "portfolio", "completed", "owner_sentence", "sentence")})
    feed = []
    for e in evs[:400]:
        if views.stage_of(e) >= 2 or str(e["status"]) == "QUALIFIED":
            feed.append({"ts": both(e["received_at"]), "kind": "decision", "text": f"{e['symbol']}: {e['headline']}", "outcome": e["status"], "link": f"#news/{e['event_id']}"})
    for o in rows("SELECT * FROM orders WHERE kind!='engineering_test' ORDER BY submitted_at DESC LIMIT 60"):
        ov = order_view(o)
        if et_date(o["submitted_at"]) == d:
            feed.append({"ts": ov["submitted_at"], "kind": "order", "text": f"{o['symbol']} {o['side']} {ov['stage']}" + (f" · {ov['filled_qty']:g} × ${ov['price']:.2f}" if ov["price"] else ""), "outcome": ov["stage"],
                         "link": "#portfolio"})
    feed.sort(key=lambda x: (x["ts"] or {}).get("utc", ""))
    out["feed"] = feed[-80:]
    out["chart"] = value_series(pn)
    out["audit"] = {"stage_table": table, "reasons": reasons}
    return J(out)


def value_series(pn):
    """Portfolio value over time with the $100,000 line. Points exist only where something changed (a closed trade, today's mark); no invented history."""
    pts = [{"t": None, "v": pn["start"], "label": "start"}]
    run = pn["start"]
    for p in sorted([p for p in pn["closed"] if p["exit_time"]], key=lambda x: x["exit_time"]):
        run += p["pnl"] or 0
        pts.append({"t": p["exit_time"], "v": run, "label": f"{p['symbol']} closed"})
    pts.append({"t": datetime.now(timezone.utc).isoformat(), "v": pn["value"], "label": "now"})
    return {"start_line": pn["start"], "points": pts, "note": "Flat until a trade closes: there is no fabricated history."}


# ------------------------------------------------------------------ NEWS & ORDERS
@router.get("/feed")
def feed(request: Request, scope: str = "session", date: str = None, group: str = None, at: int = None, bucket: str = None, q: str = None, limit: int = 300):
    evs, label = views.load_events(scope, date, q=q, at=at, bucket=bucket)
    pos = {}
    for p in _all_positions(("shadow", "strategy_paper", "engineering_test")):
        pos.setdefault(p["event_id"], []).append(p)
    failed = {r["client_order_id"] for r in rows("SELECT client_order_id FROM orders WHERE status IN ('REJECTED','UNKNOWN','canceled','expired')")}
    failed_ev = set()
    for p in rows("SELECT event_id, client_order_id FROM positions WHERE status='cancelled'"):
        failed_ev.add(p["event_id"])
    items, counts = [], {"Bought": 0, "Sold": 0, "Watching": 0, "Skipped": 0, "Order failed": 0, "Test": 0}
    jr = {r["event_id"]: r["journey"] for r in rows("SELECT event_id, journey FROM news_events")}
    for e in evs:
        g, txt = broker_status(e, pos, failed_ev)
        counts[g] += 1
        if group and g != group:
            continue
        j = json.loads(jr.get(e["event_id"]) or "{}")
        items.append({"event_id": e["event_id"], "time": both(e["received_at"]), "symbol": e["symbol"], "headline": e["headline"], "decision": {"Bought": "Bought", "Sold": "Bought and sold", "Watching": "Watching", "Skipped": "Skipped", "Order failed": "Order failed", "Test": "Controlled test"}[g],
                      "group": g, "reason": _watch_reason(e, decisive_reason(e, j)), "broker": txt, "source": e["source"], "url": None,
                      "score": (j.get("stage1") or {}).get("news_score"), "category": (j.get("stage1") or {}).get("subcategory") or (j.get("stage1") or {}).get("category"),
                      "stage": str(e.get("stage") or ""), "status": e.get("status"), "rule": deciding_rule(e, j)[1], "origin": deciding_rule(e, j)[2]})
    return J({"scope_label": label, "counts": counts, "items": items[:limit], "truncated": len(items) > limit,
              "funnel": views.stage_counts(scope, date)[0], "sources": "news record (headline, source, time) · decision log (decision, reason) · Alpaca paper (broker status)"})


@router.get("/trade/{event_id}")
def trade(event_id: str):
    base = json.loads(views.event_timeline(event_id).body)
    e = rows("SELECT journey FROM news_events WHERE event_id=?", (event_id,))[0]
    j = json.loads(e["journey"] or "{}")
    ev = base["event"]
    ps = rows("SELECT * FROM positions WHERE event_id=?", (event_id,))
    orders = []
    for p in ps:
        orders += [order_view(o) for o in _orders_for(p)]
    p0 = ps[0] if ps else None
    signal = j.get("status") == "QUALIFIED" or bool(ps)
    submitted = any(o["side"] == "buy" for o in orders)
    mock = any(o["mock"] for o in orders)
    where = "mock broker (local fixture, NOT Alpaca)" if mock else "Alpaca paper"
    filled = any(o["side"] == "buy" and (o["confirmed_by_broker"] or (o["mock"] and o["filled_qty"] > 0)) for o in orders)
    sold = p0 and p0["status"] == "closed"
    steps = [{"step": "Buy signal", "done": signal, "detail": "The engine approved a buy" if signal else decisive_reason(rows("SELECT * FROM news_events WHERE event_id=?", (event_id,))[0], j)},
             {"step": "Buy submitted", "done": submitted, "detail": ("Order sent to " + where) if submitted else ("Shadow simulation: no broker order is ever sent in this mode" if ps and ps[0]["kind"] == "shadow" else "No order was sent")},
             {"step": "Buy filled", "done": filled, "detail": ("Filled in the " + where if mock else "Confirmed by Alpaca") if filled else "No broker-confirmed fill"},
             {"step": "Sell submitted", "done": any(o["side"] == "sell" for o in orders), "detail": ""},
             {"step": "Sell filled", "done": bool(sold and any(o["side"] == "sell" and (o["confirmed_by_broker"] or (o["mock"] and o["filled_qty"] > 0)) for o in orders)), "detail": ("Filled in the " + where if mock else "Confirmed by Alpaca") if sold else ""}]
    el = (j.get("stage1") or {}).get("eligibility")
    idn = (j.get("stage1") or {}).get("identity") or {}
    fields = j.get("eligibility_fields") or {"company_eligibility": {"status": "eligible" if idn.get("status") == "CONFIRMED" else "not confirmed", "rule": "ticker confirmed as the company in the news by the identity check"},
                                              "research_coverage": {"status": "not reached", "rule": "checked at the investment stage"},
                                              "news_classification": {"category": (j.get("stage1") or {}).get("category"), "subcategory": (j.get("stage1") or {}).get("subcategory")}}
    fq = None
    if el:
        q4 = el.get("q4") or {}
        fq = [{"q": "What specifically happened, when, and according to which source?", "a": f"{el.get('q1')} · {el.get('source') or 'source unknown'} · {el.get('when') or 'time unknown'}"},
              {"q": "Which US stock is affected, and what is the evidence?", "a": f"{(j.get('symbol') or '')}: {(el.get('q2') or {}).get('evidence')}"},
              {"q": "What changed that could matter over the next three trading days?", "a": el.get("q3") or "Nothing specific was identified"},
              {"q": "Is there enough credible evidence to send it to investment analysis?", "a": ("Yes. " + str(q4.get("decisive_evidence"))) if q4.get("enough") else ("No. " + str(q4.get("missing_fact")))}]
    _ev = rows("SELECT * FROM news_events WHERE event_id=?", (event_id,))[0]
    _st, _rule, _origin = deciding_rule(_ev, j)
    _we = (store.state_get("watchlist") or {}).get(event_id)
    return J({**base, "watch": ({**{k: _we[k] for k in ("state", "opened", "expiry", "last_check", "next_check", "original", "blockers", "checks", "resolution")}, "sentence": watch.waiting_text(_we), "trial_rule": watch.PROMOTION} if _we else None), "deciding_rule": {"stage": _st, "rule": _rule, "origin": _origin}, "four_questions": fq, "eligibility_fields": fields, "reason": decisive_reason(rows("SELECT * FROM news_events WHERE event_id=?", (event_id,))[0], j), "lifecycle": steps, "orders": orders,
              "positions": [{"kind": LABEL.get(p["kind"], p["kind"]), "status": p["status"], "qty": p["qty"], "entry_price": p["entry_price"], "exit_price": p["exit_price"], "pnl": p["pnl"],
                             "sell_by": both(p["deadline"]), "exit_reason": p["exit_reason"]} for p in ps],
              "news": {"url": ev.get("url"), "published": both(ev.get("published_at")), "source": ev.get("source")},
              "sections": ["news record", "decision log", "Alpaca paper (orders)"]})


# ------------------------------------------------------------------ PORTFOLIO & EXITS
@router.get("/holdings")
def holdings():
    pn = portfolio_numbers()
    now = datetime.now(timezone.utc)
    held = []
    for p in pn["open"] + pn["pending"]:
        price = p["last_price"] or p["entry_price"]
        val = price * p["qty"]
        held.append({"symbol": p["symbol"], "label": LABEL.get(p["kind"]), "kind": p["kind"], "qty": p["qty"], "buy_price": p["entry_price"], "price": price, "price_time": both(p["last_price_time"]),
                     "invested": p["entry_price"] * p["qty"], "share": val / pn["value"] if pn["value"] else None, "gain": (price - p["entry_price"]) * p["qty"],
                     "sell_by": both(p["deadline"]), "exit_status": exit_status(p, now), "event_id": p["event_id"]})
    nxt = min([h for h in held if h["sell_by"]], key=lambda h: h["sell_by"]["utc"], default=None)
    largest = max([h["share"] for h in held if h["share"] is not None], default=0.0)
    closed = []
    for p in pn["closed"][:100]:
        e = (rows("SELECT headline, url, source FROM news_events WHERE event_id=?", (p["event_id"],)) or [{}])[0]
        a, b = _t(p["entry_time"]), _t(p["exit_time"])
        closed.append({"symbol": p["symbol"], "label": LABEL.get(p["kind"]), "headline": e.get("headline"), "url": e.get("url"), "event_id": p["event_id"], "buy": {"qty": p["qty"], "price": p["entry_price"], "time": both(p["entry_time"])},
                       "sell": {"price": p["exit_price"], "time": both(p["exit_time"])}, "held_hours": round((b - a).total_seconds() / 3600, 1) if a and b else None, "exit_reason": p["exit_reason"], "pnl": p["pnl"]})
    why = None
    if not held:
        ev, _ = views.load_events("all")
        why = {"text": "Nothing is held: no event has passed the investment and risk checks yet, so no buy was placed.", "link": "#news?group=Watching", "events_reviewed": len(ev)}
    br = pn["broker"]
    return J({"basis": pn["basis"], "mode": pn["mode_name"], "holdings": held, "closed": closed, "why_empty": why, "next_exit": nxt,
              "safeguards": {"max_single_stock": {"limit_pct": safety.SAFETY_LOCKED["max_single_stock_pct"] * 100, "largest_now_pct": largest * 100, "ok": largest <= safety.SAFETY_LOCKED["max_single_stock_pct"] + 1e-9},
                             "cash_after_pending": {"value": pn["cash_after_pending"], "pending_orders_value": pn["pending_value"], "ok": pn["cash_after_pending"] >= 0},
                             "sell_within": {"rule": "Within 3 US trading days. The entry day counts as day 1 when the buy fills before that day's close; the sell order is sent 10 minutes before the close of day 3, or by Friday 18 Dec if earlier (so every pilot trade completes inside the pilot week).",
                                             "next_sell_by": nxt["sell_by"] if nxt else None}},
              "broker": br, "broker_note": None if br else "Broker data unavailable: no paper-account sync has been recorded", "cycles": {"completed": pn["completed"], "target": TARGET, "open": len(held)},
              "sources": "Alpaca paper (fills, prices) · decision log (reason, sell-by) · news record (headline, link)"})


# ------------------------------------------------------------------ REPORTS & RULES
@router.get("/reports-rules")
def reports_rules(request: Request):
    emails = _try("SELECT * FROM email_log ORDER BY id DESC LIMIT 40") or []
    instr = _try("SELECT * FROM instructions ORDER BY id DESC LIMIT 40") or []
    rel = _try("SELECT * FROM source_reliability_log ORDER BY id DESC LIMIT 40") or []
    now_et = datetime.now(ET)
    due = []
    for k in range(0, 7):
        d = (now_et + timedelta(days=k)).date()
        if mktcal.is_session_day(d):
            due.append({"day": d.isoformat(), "due": both(datetime.combine(d, __import__('datetime').time(8, 30), tzinfo=ET)), "to": os.getenv("REPORT_TO", "squad_1@pg27.mesaschool.co")})
            if len(due) == 3:
                break
    got = {e.get("report_day"): e for e in emails if e.get("kind") == "preopen_report"}
    for r in due:
        e = got.get(r["day"])
        r["status"] = ("Delivery confirmed" if e and e.get("delivery") == "confirmed" else "Sent" if e and e.get("sent_at") else "Failed" if e and e.get("status") == "failed" else "Generated" if e else "Not generated yet")
        r["evidence"] = None if not e else {"generated_at": both(e.get("generated_at")), "sent_at": both(e.get("sent_at")), "provider_message_id": redact(e.get("provider_message_id")), "error": e.get("error")}
    cost = {"as_of": both(datetime.now(timezone.utc).isoformat()), "paid_services": 0, "currency": "INR", "note": "Free tiers only: Supabase Free, Vercel Hobby, Alpaca paper, Gemini free quota; no card on file.",
            "polls_today": len([r for r in (_poll().get("recent") or []) if r.get("mode") == "poll"])}
    return J({"reports": due, "email_log": emails, "instructions": instr, "instruction_note": None if instr else "No instruction from the designated address has been received.",
              "reliability": rel, "reliability_note": None if rel else "No paper trade has closed, so no source reliability weight has changed.", "operating_cost": cost,
              "connections": attention(), "secondary": ["rubrics", "backtests", "diagnostics"],
              "sources": "email provider (sent / delivery) · decision log (rule changes) · Alpaca paper (closed trades behind reliability)"})


# ------------------------------------------------------------------ API CONNECTIONS
def stored_checks():
    v = store.state_get("connection_checks")
    return v if isinstance(v, dict) else {}


def connections_state():
    from . import connections as C
    chk = stored_checks()
    ps = _poll()
    now = datetime.now(timezone.utc)
    rws = []
    ex = {"buy": None, "sell": None}
    for o in rows("SELECT * FROM orders WHERE filled_qty>0 ORDER BY submitted_at DESC"):
        if ex.get(o["side"]) is None:
            ex[o["side"]] = {"time": both(_fill_time(o) or o["updated_at"]), "price": o["filled_avg_price"], "qty": o["filled_qty"], "controlled_test": o["kind"] == "engineering_test"}
    for cap, (svc, used, impact, optional) in C.CAPS.items():
        r = dict(chk.get(cap) or {})
        status = r.get("status") or "Unverified"
        reason = r.get("reason") or "No check has run yet"
        last_ok, checked = r.get("last_success_at"), r.get("checked_at")
        extra = None
        if cap == "supabase_scheduler":
            ls = ps.get("last_successful_poll")
            last_ok = (ls or {}).get("finished_at") or (ls or {}).get("started_at")
            checked = (ps.get("recent") or [{}])[0].get("started_at") or checked
            status = "Connected" if ls and not ps.get("overdue") else ("Check failed" if ps.get("overdue") else "Unverified")
            reason = "Overdue by %d min" % round((ps.get("overdue_by_s") or 0) / 60) if ps.get("overdue") else ("last scheduled poll ran" if ls else "no scheduled poll recorded")
            ms = ps.get("market_open_startup") or {}
            extra = {"next_due": both(ps.get("next_poll_due")), "market_open_startup": "VERIFIED" if ms.get("verified") else "UNVERIFIED"}
        if cap == "alpaca_paper":
            extra = {"paper_account": status, "buy_execution": ("Verified" + (" (controlled test)" if (ex["buy"] or {}).get("controlled_test") else "")) if ex["buy"] else "Unverified",
                     "sell_execution": ("Verified" + (" (controlled test)" if (ex["sell"] or {}).get("controlled_test") else "")) if ex["sell"] else "Unverified", "last_buy_fill": ex["buy"], "last_sell_fill": ex["sell"]}
        if cap == "alpaca_data":
            extra = {"price_timestamp": both(r.get("price_timestamp"))}
        if cap == "email_out":
            e = (_try("SELECT * FROM email_log WHERE sent_at IS NOT NULL ORDER BY id DESC LIMIT 1") or [None])[0]
            d = (_try("SELECT * FROM email_log WHERE delivery='confirmed' ORDER BY id DESC LIMIT 1") or [None])[0]
            extra = {"provider_connection": status, "last_accepted_send": both((e or {}).get("sent_at")), "last_confirmed_delivery": both((d or {}).get("sent_at")) if d else "none confirmed (SMTP only reports acceptance)"}
        if cap == "email_in":
            i = (_try("SELECT * FROM instructions ORDER BY id DESC LIMIT 1") or [None])[0]
            extra = {"last_inbox_check": both(checked), "last_authorized_instruction": both((i or {}).get("received_at")) if i else "none yet"}
        win = 1800 if mktcal.windows(now)["ingest"] else 86400
        lo = _t(last_ok)
        stale = bool(lo and (now - lo).total_seconds() > win)
        rws.append({"cap": cap, "service": svc, "used_for": used, "status": status, "reason": reason, "last_checked": both(checked),
                    "last_success": both(last_ok), "last_worked_note": ("Last worked at " + both(last_ok)["ist"]) if (last_ok and status != "Connected") or stale else None, "stale": stale,
                    "impact": impact if status in ("Check failed", "Rate limited", "Not configured", "Unverified") or stale else None, "impact_if_unavailable": impact, "optional": optional, "extra": extra})
    return {"rows": rws, "checked": bool(chk)}


@router.get("/connections")
def connections():
    s = connections_state()
    return J({**s, "attention": attention(s), "note": "Opening this page only reads stored results; only a successful check moves 'Last success'."})


@router.post("/connections/check")
def connections_check(request: Request):
    who = getattr(request.state, "who", {"role": "karthik"})
    if who.get("role") != "karthik":
        raise HTTPException(403, "only the manager can run checks")
    s = store.state_get("connection_checks") or {}
    ts = _t((s.get("alpaca_news") or {}).get("checked_at"))
    if ts and (datetime.now(timezone.utc) - ts).total_seconds() < 300:
        return J({"reused": True, "note": "Results from the last 5 minutes were reused to save free quota.", **connections_state()})
    url, secret = os.getenv("POLL_URL"), os.getenv("POLL_SECRET")
    if not (url and secret):
        return J({"reused": False, "note": "Checks run on the worker side; this deployment cannot reach it (POLL_URL / POLL_SECRET not set).", **connections_state()})
    import requests
    try:
        r = requests.post(url, json={"mode": "checks"}, headers={"Authorization": "Bearer " + secret, "x-trigger": "manual"}, timeout=60)
        note = "Checks ran on the worker (HTTP %d)." % r.status_code
    except Exception as e:
        note = "Could not reach the worker: " + type(e).__name__
    return J({"reused": False, "note": note, **connections_state()})


# ---------------------------------------------------------------- spotlight: top news with a photo
_IMG_CACHE: dict = {}


def _og_image(url):
    """The article's own preview picture (og:image / twitter:image). Read-only fetch, short timeout, cached; None when the page has none."""
    import re
    import urllib.request
    if not url or not url.startswith("http"):
        return None
    if url in _IMG_CACHE:
        return _IMG_CACHE[url]
    img = None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; AnchorlinePreview/1.0)"})
        html = urllib.request.urlopen(req, timeout=3).read(250000).decode("utf-8", "ignore")
        for pat in (r'property=["\']og:image["\'][^>]*content=["\']([^"\']+)', r'content=["\']([^"\']+)["\'][^>]*property=["\']og:image', r'name=["\']twitter:image["\'][^>]*content=["\']([^"\']+)'):
            m = re.search(pat, html, re.I)
            if m and m.group(1).startswith("http"):
                img = m.group(1).replace("&amp;", "&")
                break
    except Exception:
        img = None
    _IMG_CACHE[url] = img
    return img


@router.get("/spotlight")
def spotlight(request: Request):
    from concurrent.futures import ThreadPoolExecutor
    evs, label = views.load_events("session", None)
    pos = {}
    for p in _all_positions(("shadow", "strategy_paper", "engineering_test")):
        pos.setdefault(p["event_id"], []).append(p)
    jr = {r["event_id"]: r for r in rows("SELECT event_id, journey, url, news_score FROM news_events")}
    ranked = sorted(evs, key=lambda e: (-(1 if e["status"] in ("QUALIFIED", "WATCHLIST") else 0), -(jr.get(e["event_id"], {}).get("news_score") or 0)))
    pick, seen = [], set()
    for e in ranked:
        if e["symbol"] in seen:
            continue
        seen.add(e["symbol"])
        pick.append(e)
        if len(pick) == 5:
            break
    def one(e):
        r = jr.get(e["event_id"], {})
        j = json.loads(r.get("journey") or "{}")
        g, txt = broker_status(e, pos, set())
        st1 = j.get("stage1") or {}
        return {"event_id": e["event_id"], "symbol": e["symbol"], "headline": e["headline"], "source": e["source"], "time": both(e["received_at"]),
                "score": r.get("news_score"), "category": st1.get("subcategory") or st1.get("category"), "decision": g, "reason": decisive_reason(e, j),
                "url": r.get("url"), "image": _og_image(r.get("url"))}
    with ThreadPoolExecutor(5) as ex:
        items = list(ex.map(one, pick))
    return J({"label": label, "items": items, "note": "Pictures are each article's own preview image where the publisher provides one; otherwise a ticker card. Ranking: shortlisted first, then highest news score, one per company."})


# ---------------------------------------------------------------- eligible stocks + rubric replay (read stored records)
@router.get("/eligibility")
def eligibility_view(request: Request):
    es = store.state_get("eligible_stocks")
    rp = store.state_get("eligibility_replay")
    ss = store.state_get("stage2_sensitivity")
    wd = store.state_get("watchlist_diagnosis")
    wl = store.state_get("watchlist") or {}
    return J({"watchlist_diagnosis": wd, "watch_states": {k: {"state": v["state"], "last_check": v["last_check"], "expiry": v["expiry"], "sentence": watch.waiting_text(v)} for k, v in wl.items()},
              "last_recheck": store.state_get("last_watch_recheck"), "eligible_stocks": es, "replay": rp, "stage2": ss,
              "note": "Replay and sensitivity results are separate from the live decisions, which are preserved unchanged. Every alternative cut-off shown is UNVALIDATED."})
