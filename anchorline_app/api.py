"""FastAPI backend. Every figure the UI shows comes from here; nothing is hard-coded or simulated.
Local-only (bind 127.0.0.1). State-changing calls require a custom header (blocks cross-site form posts) and a same-origin check.
No endpoint returns credentials; the health page reports only whether each credential is PRESENT.
"""
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from anchorline.common import OUT

from . import brain, execution, fin_matrix, safety, store

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
READONLY = os.getenv("ANCHORLINE_READONLY") == "1" or bool(os.getenv("ANCHORLINE_PG_URL"))
app = FastAPI(title="ANCHORLINE", docs_url=None if READONLY else "/api/docs", redoc_url=None)


@app.on_event("startup")
def _init():
    if READONLY:
        return  # cloud deployment: never writes, never loads a .env
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except Exception:
        pass
    brain.ensure_initialised()


def guard(request: Request, x_anchorline: str = Header(default="")):
    if x_anchorline != "1":
        raise HTTPException(403, "missing X-Anchorline header")
    origin = request.headers.get("origin")
    if origin and not origin.startswith(("http://127.0.0.1", "http://localhost")):
        raise HTTPException(403, "cross-origin request refused")


def clean(o):
    """JSON-safe: NaN/inf -> null (missing is shown as missing, never as 0)."""
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (float, np.floating)):
        return None if not np.isfinite(o) else float(o)
    if isinstance(o, np.integer):
        return int(o)
    return o


def J(o):
    return JSONResponse(clean(o))


def rows(sql, args=()):
    return [dict(r) for r in store.q(sql, args)]


def _csv(name, **kw):
    p = OUT / name
    return pd.read_csv(p, **kw) if p.exists() else None


# ------------------------------------------------------------------ pages
def _alive_limit(hb) -> float:
    """Seconds without a heartbeat before the worker counts as stopped: 120 s for the always-on loop, 3 x the schedule for the scheduled runner."""
    try:
        iv = float(json.loads(hb[0]["detail"] or "{}").get("interval_s") or 30)
    except Exception:
        iv = 30.0
    return max(120.0, 3 * iv)


from . import access, views, views2  # noqa: E402

app.middleware("http")(access.middleware)
app.include_router(views.router)
app.include_router(views2.router)


@app.get("/api/v2/me")
def me(request: Request):
    w = request.state.who
    return J({"role": w["role"], "name": w.get("name"), "open_mode": bool(w.get("open")), "family": w.get("family") if w["role"] == "family" else None})


@app.get("/api/v2/shell")
def v2_shell():
    w = views.worker_state()
    return J({"readonly": READONLY, "clock": _market_clock(), "mode": execution.get_mode(), "kill_switch": execution.kill_switch_on(), "limits": safety.SAFETY_LOCKED,
              "worker": {"alive": w["running"], "cloud_verified": w["cloud_verified"], "location": w["location"], "poll": w["poll"]}})


@app.get("/api/v2/my-portfolio")
def my_portfolio(request: Request):
    return J(access.family_view(request.state.who, views.portfolio_state()))


@app.get("/api/overview")
def overview():
    hb = rows("SELECT * FROM worker_heartbeat")
    age = None
    if hb:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(hb[0]["ts"])).total_seconds()
    by_status = rows("SELECT status, COUNT(*) n FROM news_events GROUP BY status ORDER BY n DESC")
    pos = rows("SELECT kind, status, COUNT(*) n, SUM(COALESCE(pnl,0)) pnl FROM positions GROUP BY kind, status")
    for p in pos:
        p["pnl"] = round(p["pnl"] or 0, 2)
    funnel = json.loads((OUT / "zero_trade_funnel.json").read_text()) if (OUT / "zero_trade_funnel.json").exists() else None
    return J({"mode": execution.get_mode(), "mode_name": execution.MODES[execution.get_mode()], "kill_switch": execution.kill_switch_on(),
              "worker": {"alive": age is not None and age < _alive_limit(hb), "heartbeat_age_s": age, "detail": json.loads(hb[0]["detail"]) if hb else None},
              "config_version": brain.active().get("_version"), "events_by_status": by_status, "positions": pos,
              "approved_strategy": store.state_get("strategy_approval"), "validated_strategy": execution.validated_strategy_available(),
              "safety_limits": safety.SAFETY_LOCKED, "historical_funnel": funnel})


def _market_clock():
    from zoneinfo import ZoneInfo
    et = datetime.now(ZoneInfo("America/New_York"))
    open_ = et.weekday() < 5 and (9, 30) <= (et.hour, et.minute) < (16, 0)
    return {"et_time": et.strftime("%b %d, %Y  %H:%M:%S ET"), "open": open_, "note": "regular hours by clock; exchange holidays are not checked here"}


@app.get("/api/dashboard")
def dashboard():
    start = safety.SAFETY_LOCKED["starting_capital"]
    closed = rows("SELECT symbol, pnl, exit_time FROM positions WHERE status='closed' AND kind!='engineering_test' ORDER BY exit_time")
    openp = rows("SELECT * FROM positions WHERE status='open' ORDER BY entry_time DESC")
    realised = sum(p["pnl"] or 0 for p in closed)
    invested = sum((p["last_price"] or p["entry_price"]) * p["qty"] for p in openp)
    unreal = sum(((p["last_price"] or p["entry_price"]) - p["entry_price"]) * p["qty"] for p in openp)
    equity = start + realised + unreal
    curve, run = [], 0.0
    for p in closed:
        run += p["pnl"] or 0
        curve.append({"t": p["exit_time"], "equity": start + run})
    st = {r["stage"]: r["n"] for r in rows("SELECT stage, COUNT(*) n FROM news_events GROUP BY stage")}
    bad = {(r["stage"], r["status"]): r["n"] for r in rows("SELECT stage, status, COUNT(*) n FROM news_events GROUP BY stage, status")}
    order = ["stage1", "stage2", "stage3", "stage4"]
    pipe = []
    for i, s in enumerate(order):
        received = sum(st.get(x, 0) for x in order[i:])
        rej = sum(n for (stg, sts), n in bad.items() if stg == s and sts.startswith(("REJECTED", "BLOCKED", "QUARANTINED")))
        pend = sum(n for (stg, sts), n in bad.items() if stg == s and sts in ("WAITING_CONFIRMATION", "WATCHLIST"))
        pipe.append({"stage": s, "received": received, "rejected": rej, "pending": pend, "approved": received - rej - pend})
    pipe.append({"stage": "stage5", "received": len(openp) + len(closed), "rejected": 0, "pending": len(openp), "approved": len(closed)})
    hb = rows("SELECT * FROM worker_heartbeat")
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(hb[0]["ts"])).total_seconds() if hb else None
    last_ing = rows("SELECT source, MAX(ts) ts, MIN(ok) all_ok FROM (SELECT * FROM ingestion_log ORDER BY id DESC LIMIT 40) AS recent GROUP BY source")
    activity = rows("SELECT received_at, symbol, status, headline FROM news_events ORDER BY received_at DESC LIMIT 8")
    return J({"readonly": READONLY, "clock": _market_clock(), "mode": execution.get_mode(), "mode_name": execution.MODES[execution.get_mode()], "kill_switch": execution.kill_switch_on(),
              "portfolio": {"start": start, "equity": equity, "cash": equity - invested, "invested": invested, "realised": realised, "unrealised": unreal,
                            "open_count": len(openp), "drawdown": max(0.0, (start - equity) / start), "exposure": invested / equity if equity else None},
              "equity_curve": curve, "pipeline": pipe, "open_positions": openp[:8], "activity": activity,
              "worker": {"alive": age is not None and age < _alive_limit(hb), "heartbeat_age_s": age, "detail": json.loads(hb[0]["detail"]) if hb and hb[0]["detail"] else None}, "sources": last_ing, "limits": safety.SAFETY_LOCKED,
              "unread_waiting": sum(n for (stg, sts), n in bad.items() if sts == "WAITING_CONFIRMATION")})


@app.get("/api/shortlist")
def shortlist():
    """What the engine is following right now: events that cleared the (lenient) research floors or are waiting for confirmation, newest first."""
    out = []
    for r in rows("SELECT event_id, symbol, headline, received_at, status, journey FROM news_events WHERE status IN ('WATCHLIST','WAITING_CONFIRMATION','QUALIFIED') ORDER BY received_at DESC LIMIT 40"):
        j = json.loads(r["journey"] or "{}")
        s1, s2 = j.get("stage1") or {}, j.get("stage2") or {}
        cmp_ = s2.get("comparable") or {}
        out.append({"event_id": r["event_id"], "symbol": r["symbol"], "headline": r["headline"], "received_at": r["received_at"], "status": r["status"],
                    "category": s1.get("subcategory"), "news_score": s1.get("news_score"), "company_score": s2.get("company_score"), "event_score": s2.get("event_score"),
                    "exp_net_pct": None if cmp_.get("exp_net") is None else round(cmp_["exp_net"] * 100, 3), "comparable_n": cmp_.get("n"), "reason": j.get("reason")})
    try:
        last = rows("SELECT MAX(d) AS d FROM price_daily")
    except Exception:
        last = []   # the local database has no price_daily (it lives in the research files)
    funnel = {}
    for r in rows("SELECT status, COUNT(*) AS n FROM news_events GROUP BY status"):
        funnel[r["status"]] = r["n"]
    return J({"items": out, "funnel": funnel, "prices_asof": str(last[0]["d"]) if last and last[0]["d"] else None})


@app.get("/api/scan-timeline")
def scan_timeline():
    """Hour-by-hour map (IST) from the first scan to now: polls made, articles scanned, events created. Hours with no poll = worker not running."""
    from datetime import datetime, timedelta, timezone
    ist = timezone(timedelta(hours=5, minutes=30))
    start = datetime.fromisoformat(os.getenv("ANCHORLINE_SCAN_FROM", "2026-12-11T08:00:00+05:30")).astimezone(timezone.utc)   # the map begins here (earlier days are hidden, not deleted)
    inside = lambda t: datetime.fromisoformat(t).astimezone(timezone.utc) >= start
    ing = [dict(r, n=r["rows"]) for r in rows("SELECT ts, ok, rows, source FROM ingestion_log ORDER BY ts") if str(r["source"]).startswith("alpaca") and inside(r["ts"])]
    ev = [r for r in rows("SELECT received_at FROM news_events") if inside(r["received_at"])]
    if not ing:
        return J({"hours": [], "summary": {}})
    key = lambda t: datetime.fromisoformat(t).astimezone(ist).replace(minute=0, second=0, microsecond=0)
    H = {}
    for r in ing:
        h = H.setdefault(key(r["ts"]), {"polls": 0, "failed": 0, "scanned": 0, "events": 0})
        h["polls"] += 1
        h["scanned"] += r["n"] or 0
        h["failed"] += 0 if r["ok"] else 1
    for r in ev:
        h = H.get(key(r["received_at"]))
        if h:
            h["events"] += 1
    a, b = min(H), key(datetime.now(timezone.utc).isoformat())
    out, t = [], a
    while t <= b:
        v = H.get(t, {"polls": 0, "failed": 0, "scanned": 0, "events": 0})
        out.append({"hour": t.strftime("%Y-%m-%d %H:00"), **v})
        t += timedelta(hours=1)
    live = [x for x in out if x["polls"]]
    peak = max(out, key=lambda x: x["scanned"])
    return J({"hours": out, "summary": {"from": out[0]["hour"], "to": out[-1]["hour"], "hours_total": len(out), "hours_with_scans": len(live), "hours_dark": len(out) - len(live),
              "scanned": sum(x["scanned"] for x in out), "events": sum(x["events"] for x in out), "polls": sum(x["polls"] for x in out),
              "peak_hour": peak["hour"], "peak_scanned": peak["scanned"]}})


@app.get("/api/daily-reports")
def daily_reports():
    out = []
    for r in rows("SELECT day, generated_at, summary FROM daily_reports ORDER BY day DESC LIMIT 60"):
        s = json.loads(r["summary"])
        out.append({"day": r["day"], "generated_at": r["generated_at"], "final": s.get("final"), "overall": s.get("overall"), "events": s.get("events"), "rejected": s.get("rejected"),
                    "opened": s.get("opened"), "closed": s.get("closed"), "realised_pnl": s.get("realised_pnl"), "grades": s.get("grades"), "hours": [s.get("hours_with_activity"), s.get("hours_expected")]})
    return J(out)


@app.get("/api/daily-reports/{day}.pdf")
def daily_report_pdf(day: str):
    import re
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise HTTPException(400, "bad date")
    r = rows("SELECT pdf FROM daily_reports WHERE day=?", (day,))
    if not r:
        raise HTTPException(404, "no report for that day")
    b = bytes(r[0]["pdf"])
    return Response(b, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="ANCHORLINE_Daily_{day}.pdf"'})


@app.post("/api/daily-reports/generate", dependencies=[Depends(guard)])
def daily_report_generate(body: dict = Body(default={})):
    from datetime import date as _d
    from . import daily_report
    day = _d.fromisoformat(body["day"]) if body.get("day") else datetime.now(daily_report.IST).date()
    s = daily_report.build(day)
    return J({"day": s["day"], "overall": s["overall"], "final": s["final"]})


@app.get("/api/news")
def news(status: str = "", category: str = "", limit: int = 200):
    sql, a = "SELECT event_id,symbol,headline,source,published_at,received_at,category,subcategory,sentiment,credibility,materiality,confidence,news_score,stage,status,decision,config_version FROM news_events WHERE 1=1", []
    if status:
        sql += " AND status=?"; a.append(status)
    if category:
        sql += " AND category=?"; a.append(category)
    return J(rows(sql + " ORDER BY received_at DESC LIMIT ?", (*a, min(limit, 1000))))


@app.get("/api/news/{event_id}")
def news_one(event_id: str):
    r = rows("SELECT * FROM news_events WHERE event_id=?", (event_id,))
    if not r:
        raise HTTPException(404, "unknown event")
    r = r[0]
    r["journey"] = json.loads(r["journey"] or "{}")
    return J(r)


@app.post("/api/news/{event_id}/explain", dependencies=[Depends(guard)])
def explain(event_id: str):
    """Gemini advisory second opinion for one event. Stored under journey.gemini; never alters status or any order path."""
    from . import gemini_advisor
    r = rows("SELECT journey FROM news_events WHERE event_id=?", (event_id,))
    if not r:
        raise HTTPException(404, "unknown event")
    j = json.loads(r[0]["journey"] or "{}")
    g = gemini_advisor.advise(j)
    if g.get("available"):
        j["gemini"] = g
        store.ex("UPDATE news_events SET journey=? WHERE event_id=?", (json.dumps(j, default=str), event_id))
    return J(g)


@app.get("/api/stage/{stage}")
def stage_view(stage: str, limit: int = 200):
    """stage in investment|risk|buy: events that reached at least that stage, with that stage's parts."""
    key = {"investment": "stage2", "risk": "stage3", "buy": "stage4"}.get(stage)
    if not key:
        raise HTTPException(404, "stage must be investment, risk or buy")
    out = []
    for r in rows("SELECT event_id,symbol,headline,status,stage,journey,received_at FROM news_events ORDER BY received_at DESC LIMIT 1000"):
        j = json.loads(r["journey"] or "{}")
        if key in j:
            out.append({"event_id": r["event_id"], "symbol": r["symbol"], "headline": r["headline"], "status": r["status"], "final_stage": r["stage"],
                        "received_at": r["received_at"], key: j[key], "reason": j.get("reason"), "gemini": j.get("gemini"),
                        **{k: j[k] for k in ("stage2", "stage3", "stage4") if k in j and k != key}})
        if len(out) >= limit:
            break
    return J(out)


@app.get("/api/prices/{symbol}")
def prices_route(symbol: str):
    from . import prices
    sym = symbol.upper()
    if not prices.SYMBOL_RE.match(sym):
        raise HTTPException(400, "invalid symbol")
    p = prices.payload(sym)
    if p is None:
        raise HTTPException(404, "no price history for this symbol")
    return J(p)


@app.get("/api/positions")
def positions():
    return J({"open": rows("SELECT * FROM positions WHERE status='open' ORDER BY entry_time DESC"),
              "closed": rows("SELECT * FROM positions WHERE status='closed' ORDER BY exit_time DESC LIMIT 200"),
              "orders": rows("SELECT * FROM orders ORDER BY submitted_at DESC LIMIT 100"),
              "note": "engineering_test positions are excluded from strategy performance; shadow = hypothetical fills at the live ask."})


@app.get("/api/backtest")
def backtest():
    def tab(name, n=60):
        d = _csv(name)
        return None if d is None else d.head(n).to_dict("records")
    funnel = json.loads((OUT / "zero_trade_funnel.json").read_text()) if (OUT / "zero_trade_funnel.json").exists() else None
    meta = json.loads((OUT / "_run_meta.json").read_text()) if (OUT / "_run_meta.json").exists() else None
    return J({"funnel": funnel, "run_meta": meta, "strategy_comparison": tab("16_strategy_comparison.csv"), "rubric_validation": tab("17_rubric_validation.csv"),
              "split_performance": tab("_split_performance.csv"), "weight_search": tab("_weight_search.csv", 30),
              "caveats": ["Realised-only equity curve (no mark-to-market).", "Spreads assumed (2-8 bps by liquidity tier); no historical quotes.",
                          "News history ~7 months from one publisher; earnings history is daily-bar based.",
                          "No profitable configuration was validated; the zero-trade result is reported as found."]})


@app.get("/api/fin-matrix")
def fin():
    if READONLY:  # precomputed from the research data (large parquet files are not deployed)
        d = _csv("A_financial_results_256_matrix.csv")
        return J([] if d is None else d.to_dict("records"))
    return J(fin_matrix.build().to_dict("records"))


@app.get("/api/health")
def health():
    cred = {k: bool(os.getenv(k)) for k in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY", "ALPHAVANTAGE_API_KEY", "FRED_API_KEY", "SEC_USER_AGENT", "GEMINI_API_KEY")}
    cov = _csv("20_data_availability_report.csv")
    return J({"credentials_present": cred, "heartbeat": rows("SELECT * FROM worker_heartbeat"),
              "ingestion": rows("SELECT * FROM ingestion_log ORDER BY id DESC LIMIT 50"), "api_errors": rows("SELECT * FROM api_errors ORDER BY id DESC LIMIT 50"),
              "data_coverage": None if cov is None else cov.to_dict("records"), "db_path_name": store.DB_PATH.name,
              "known_limits": ["Alpha Vantage free tier: 25 of 98 symbols have earnings estimates.", "Local worker stops if the host sleeps.",
                               "Daily-bar/macro refresh for live features is not automated yet."]})


@app.get("/api/audit")
def audit(limit: int = 300):
    return J({"change_log": brain.change_log(limit), "decisions": rows("SELECT event_id,symbol,status,stage,config_version,received_at FROM news_events ORDER BY received_at DESC LIMIT ?", (limit,))})


# ------------------------------------------------------------------ master brain
@app.get("/api/brain")
def brain_active():
    return J({"active": brain.active(), "locked_safety_rules": safety.SAFETY_LOCKED, "versions": brain.versions()})


@app.get("/api/brain/versions/{v}")
def brain_version(v: int):
    try:
        return J(brain.get_version(v))
    except Exception:
        raise HTTPException(404, "unknown version")


@app.get("/api/brain/diff")
def brain_diff(a: int, b: int):
    return J(brain.diff(a, b))


@app.get("/api/brain/changelog")
def brain_log():
    return J(brain.change_log())


@app.post("/api/brain/draft", dependencies=[Depends(guard)])
def brain_draft(body: dict = Body(...)):
    cfg, note = body.get("config"), body.get("note", "")
    errs = brain.validate(cfg or {})
    if errs:
        raise HTTPException(422, {"validation_errors": errs})
    return J({"version": brain.save_draft(cfg, author="user", note=note)})


@app.post("/api/brain/activate/{v}", dependencies=[Depends(guard)])
def brain_activate(v: int):
    try:
        return J(brain.activate(v, author="user"))
    except Exception as e:
        raise HTTPException(422, str(e))


@app.post("/api/brain/rollback/{v}", dependencies=[Depends(guard)])
def brain_rollback(v: int):
    try:
        return J({"new_version": brain.rollback(v, author="user")})
    except Exception as e:
        raise HTTPException(422, str(e))


@app.get("/api/brain/export.xlsx")
def brain_export():
    p = Path(tempfile.gettempdir()) / "anchorline_master_brain.xlsx"
    brain.export_xlsx(brain.active(), p)
    return FileResponse(p, filename="ANCHORLINE_Master_Brain_active.xlsx")


# ------------------------------------------------------------------ controls (all pass through execution.py rules)
@app.post("/api/mode", dependencies=[Depends(guard)])
def mode(body: dict = Body(...)):
    try:
        return J(execution.set_mode(body["mode"], actor="user", confirm=body.get("confirm", "")))
    except (PermissionError, ValueError, KeyError) as e:
        raise HTTPException(422, str(e))


@app.post("/api/kill-switch", dependencies=[Depends(guard)])
def kill(body: dict = Body(...)):
    on = bool(body.get("on"))
    if not on and body.get("confirm") != "RELEASE KILL SWITCH":
        raise HTTPException(422, "releasing the kill switch requires confirm = 'RELEASE KILL SWITCH'")
    execution.set_kill_switch(on, body.get("reason", "manual"), actor="user")
    return J({"kill_switch": execution.kill_switch_on()})


@app.post("/api/approve-strategy", dependencies=[Depends(guard)])
def approve(body: dict = Body(...)):
    try:
        return J(execution.approve_strategy(int(body["config_version"]), body.get("evidence", ""), actor="user"))
    except PermissionError as e:
        raise HTTPException(422, str(e))


# ------------------------------------------------------------------ read-only deployment: remove EVERY mutating route
if READONLY:
    app.router.routes = [r for r in app.router.routes if "POST" not in (getattr(r, "methods", None) or ()) and not str(getattr(r, "path", "")).endswith("export.xlsx")]

# ------------------------------------------------------------------ help chatbot (text only: no tools, no state changes; allowed on the read-only deployment)
def chat_guard(request: Request, x_anchorline: str = Header(default="")):
    if x_anchorline != "1":
        raise HTTPException(403, "missing X-Anchorline header")
    origin = request.headers.get("origin")
    host = request.headers.get("host", "")
    if origin and origin.split("://", 1)[-1].split("/")[0] != host:
        raise HTTPException(403, "cross-origin request refused")


@app.post("/api/chat", dependencies=[Depends(chat_guard)])
def chat_endpoint(request: Request, body: dict = Body(...)):
    from . import chat
    fwd = request.headers.get("x-forwarded-for", "")
    client = (fwd.split(",")[0].strip() or (request.client.host if request.client else "?"))
    why = chat.allow(client)
    if why:
        return JSONResponse({"ok": False, "reason": why}, status_code=429)
    r = chat.ask(str(body.get("question", "")), body.get("history"), body.get("event_id"))
    return JSONResponse(r, status_code=200 if r.get("ok") else 503)


# ------------------------------------------------------------------ frontend
if STATIC.exists():
    app.mount("/assets", StaticFiles(directory=STATIC), name="assets")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})
