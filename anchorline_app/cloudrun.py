"""Run-once worker for a free scheduler (GitHub Actions). One invocation = one pass of the same engine the always-on worker runs:

  1. take the single-worker lease (15 min TTL, so a laptop worker stays idle between runs) and mark this runner primary
  2. hydrate a fresh SQLite from Supabase (checkpoint = engine_state.news_cursor)
  3. poll news once -> five-stage decisions -> manage simulated exits -> kill switch -> daily report (incl. recovery of missed days)
  4. push ONLY rows created/changed in this run to Supabase in one transaction (all-or-nothing: a crashed run leaves no half state;
     the next run re-reads the same checkpoint and reprocesses the same articles, never creating duplicates)
Live Shadow (mode B) only: the scheduled runner never talks to the broker.  Exit codes: 0 ok / idle, 1 push failed, 2 config error, 3 unsupported mode.

Modes (python -m anchorline_app.cloudrun --mode poll|ready):
  poll   the pass above, only inside the ingest window (09:00-16:30 New York on exchange days); simulated entries only inside the trading window
  ready  read-only pre-session check (database, lease, research pack, broker clock, keys, last poll age); no news, no decisions
Every call is logged in public.cloud_polls (scheduled slot, started, finished, gate decision, result) so late or missed polls are visible."""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

INTERVAL_S = 600
POLLS_DDL = ["CREATE TABLE IF NOT EXISTS public.cloud_polls(id bigserial PRIMARY KEY, scheduled_for timestamptz, started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz, "
             "mode text NOT NULL, trigger text, gate text, ok boolean, new_events integer, detail jsonb, host text)",
             "ALTER TABLE public.cloud_polls ENABLE ROW LEVEL SECURITY"]


def _log_start(mode, sched):
    """Record the call first (so a crash still leaves a trace). Returns the row id, or None if the log could not be written."""
    from . import pg
    try:
        with pg.connect() as c:
            for d in POLLS_DDL:
                c.execute(d)
            rid = c.execute("INSERT INTO public.cloud_polls(scheduled_for,mode,trigger,host) VALUES(%s,%s,%s,%s) RETURNING id",
                            (sched, mode, os.getenv("POLL_TRIGGER", "manual"), os.getenv("WORKER_ID"))).fetchone()[0]
            c.commit()
            return rid
    except Exception as e:
        print(f"poll log unavailable: {type(e).__name__}", flush=True)
        return None


def _log_end(rid, gate, ok, new_events=None, detail=None):
    if rid is None:
        return
    from . import pg
    try:
        with pg.connect() as c:
            c.execute("UPDATE public.cloud_polls SET finished_at=now(), gate=%s, ok=%s, new_events=%s, detail=%s WHERE id=%s",
                      (gate, ok, new_events, json.dumps(detail or {}), rid))
            c.commit()
    except Exception as e:
        print(f"poll log update failed: {type(e).__name__}", flush=True)


def readiness() -> tuple[bool, dict]:
    """Read-only pre-session checks. Writes nothing except engine_state.last_readiness (a status note)."""
    import requests
    from . import mktcal, pack, pg
    chk, ok = {}, True
    w = mktcal.windows()
    chk["calendar"] = {"session_day": w["session_day"], "close_et": w["close"], "next_poll_slot": (mktcal.next_poll_slot() or None) and mktcal.next_poll_slot().isoformat()}
    try:
        with pg.connect() as c:
            c.execute("SELECT 1").fetchone()
            lease_row = c.execute("SELECT owner, expires_at > now() FROM worker_lease WHERE id=1").fetchone()
            hb = c.execute("SELECT ts FROM worker_heartbeat WHERE id=1").fetchone()
            cur = c.execute("SELECT value FROM engine_state WHERE key='news_cursor'").fetchone()
            chk["database"] = {"ok": True, "lease_owner": lease_row[0] if lease_row else None, "lease_live": bool(lease_row and lease_row[1]), "news_cursor": cur[0] if cur else None,
                               "last_heartbeat": hb[0] if hb else None}
    except Exception as e:
        chk["database"] = {"ok": False, "error": type(e).__name__}
        ok = False
    chk["research_pack"] = {"ok": pack.present(pack.ROOT / "data")}
    ok &= chk["research_pack"]["ok"]
    chk["keys"] = {"alpaca": bool(os.getenv("ALPACA_API_KEY") and os.getenv("ALPACA_SECRET_KEY")), "gemini": bool(os.getenv("GEMINI_API_KEY"))}
    ok &= chk["keys"]["alpaca"]
    try:   # read-only broker call: the market clock; no orders are ever placed by this runner
        r = requests.get("https://paper-api.alpaca.markets/v2/clock", headers={"APCA-API-KEY-ID": os.getenv("ALPACA_API_KEY", ""), "APCA-API-SECRET-KEY": os.getenv("ALPACA_SECRET_KEY", "")}, timeout=15)
        chk["broker_clock"] = {"ok": r.status_code == 200, "is_open": (r.json() or {}).get("is_open") if r.status_code == 200 else None, "http": r.status_code}
    except Exception as e:
        chk["broker_clock"] = {"ok": False, "error": type(e).__name__}
    ok &= chk["broker_clock"]["ok"]
    return bool(ok), chk


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["poll", "ready", "checks", "report", "inbox"], default="poll")
    ap.add_argument("--scheduled-for", default=None, help="ISO time of the scheduled slot this call belongs to (for late-run flagging)")
    ap.add_argument("--force", action="store_true", help="manual recovery: skip the ingest-window gate")
    a = ap.parse_args(argv or [])
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    os.environ.setdefault("WORKER_ID", "github-actions")
    os.environ.setdefault("ANCHORLINE_INTERVAL_S", str(INTERVAL_S))
    if not os.getenv("DATABASE_URL"):
        print("DATABASE_URL secret is missing", flush=True)
        return 2
    if a.mode == "poll" and (not os.getenv("ANCHORLINE_DB") or (Path(os.environ["ANCHORLINE_DB"]).exists() and Path(os.environ["ANCHORLINE_DB"]).stat().st_size > 0)):
        print("refusing to run: ANCHORLINE_DB must point to a NEW empty file (the runner never reuses a local database)", flush=True)
        return 2
    from . import mktcal
    rid = _log_start(a.mode, a.scheduled_for)
    w = mktcal.windows()
    def _pg_state():
        from . import pg as _pg
        def get(k):
            with _pg.connect() as cc:
                r = cc.execute("SELECT value FROM engine_state WHERE key=%s", (k,)).fetchone()
            return (json.loads(r[0]) if isinstance(r[0], str) else r[0]) if r else None

        def put(k, v):
            with _pg.connect() as cc:
                cc.execute("INSERT INTO engine_state(key,value,updated_at) VALUES(%s,%s,%s) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at",
                           (k, json.dumps(v), datetime.now(timezone.utc).isoformat()))
                cc.commit()
        return get, put

    if a.mode == "report":
        from . import mailops, pg
        t = mktcal._et()
        if not ((w["session_day"] and (8, 0) <= (t.hour, t.minute) < (9, 25)) or a.force):
            _log_end(rid, "skipped_outside_preopen_window", True, None, {"et": w["et"]})
            print(json.dumps({"skipped": True, "reason": "outside 08:00-09:25 New York on an exchange day"}), flush=True)
            return 0
        with pg.connect() as cc:
            res = mailops.run_report(cc, t.date().isoformat())
        _log_end(rid, "report", bool(res.get("generated") or res.get("already_sent")), None, res)
        print(json.dumps(res), flush=True)
        return 0
    if a.mode == "inbox" or (a.mode == "poll" and (os.getenv("IMAP_USER") or os.getenv("SMTP_USER"))):
        from . import mailops, pg
        try:
            g, pu = _pg_state()
            with pg.connect() as cc:
                mailops.ensure(cc)
                cc.commit()
                summ = mailops.check_inbox(cc, g, pu)
            pu("inbox_check", {"ts": datetime.now(timezone.utc).isoformat(), **summ})
        except Exception as e:
            summ = {"error": type(e).__name__}
        if a.mode == "inbox":
            _log_end(rid, "inbox", "error" not in summ, None, summ)
            print(json.dumps(summ), flush=True)
            return 0
    if a.mode == "checks":
        from . import connections, pg
        res = connections.run_checks(pg.connect, previous=connections.load(pg.connect))
        connections.save(pg.connect, res)
        _log_end(rid, "checks", True, None, {k: v.get("status") for k, v in res.items()})
        print(json.dumps({"mode": "checks", "statuses": {k: v.get("status") for k, v in res.items()}}), flush=True)
        return 0
    if a.mode == "ready" and not (w["readiness"] or a.force):
        _log_end(rid, "skipped_outside_readiness_window", True, None, {"et": w["et"], "session_day": w["session_day"]})
        print(json.dumps({"skipped": True, "reason": "outside the 08:30-09:30 New York readiness window", "et": w["et"]}), flush=True)
        return 0
    if a.mode == "ready":
        ok, chk = readiness()
        from . import pg
        try:
            with pg.connect() as c:
                c.execute("INSERT INTO engine_state(key,value,updated_at) VALUES('last_readiness',%s,%s) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at",
                          (json.dumps({"ts": datetime.now(timezone.utc).isoformat(), "ok": ok, "checks": chk}), datetime.now(timezone.utc).isoformat()))
                c.commit()
        except Exception as e:
            print(f"readiness note not saved: {type(e).__name__}", flush=True)
        _log_end(rid, "ready", ok, None, chk)
        print(json.dumps({"mode": "ready", "ok": ok, "checks": chk}), flush=True)
        return 0 if ok else 1
    if not (w["ingest"] or a.force):
        _log_end(rid, "skipped_outside_ingest_window", True, 0, {"et": w["et"], "session_day": w["session_day"]})
        print(json.dumps({"skipped": True, "reason": "outside the ingest window (exchange calendar)", "et": w["et"], "session_day": w["session_day"]}), flush=True)
        return 0
    try:
        return _poll(rid, w)
    except SystemExit:
        raise
    except Exception as e:
        _log_end(rid, "error", False, None, {"error": type(e).__name__})
        print(f"poll failed: {type(e).__name__}", flush=True)
        return 1



def broker_checks(broker, wk):
    """Paper-account checks before trading: endpoint, account status, balance vs the assigned $100,000 ledger, positions/orders vs our records."""
    from . import safety, store
    acct = broker.verify_account()
    start = safety.SAFETY_LOCKED["starting_capital"]
    realised = sum(r["pnl"] or 0 for r in store.q("SELECT pnl FROM positions WHERE status='closed' AND kind!='engineering_test'"))
    ledger = start + realised
    store.state_set("account_reconcile", {"ts": store.now(), "broker_equity": acct["equity"], "broker_cash": acct["cash"], "ledger_equity": ledger, "assigned_start": start,
                                          "difference": round(acct["equity"] - ledger, 2), "flag": abs(acct["equity"] - ledger) > max(1.0, 0.001 * start),
                                          "account_suffix": acct["account_suffix"], "paper_endpoint": acct["paper_endpoint"], "status": acct["status"]})
    live = [dict(r) for r in store.q("SELECT * FROM positions WHERE kind!='shadow' AND status IN ('open','closing')")]
    bp = {p["symbol"]: float(p["qty"]) for p in broker.positions()}
    ours = {p["symbol"]: float(p["qty"]) for p in live}
    diffs = [{"symbol": sy, "broker_qty": bp.get(sy, 0), "local_qty": ours.get(sy, 0)} for sy in sorted(ours) if abs(bp.get(sy, 0) - ours[sy]) > 1e-9]
    foreign = sorted(sy for sy in bp if sy not in ours)
    unknown = [r["client_order_id"] for r in store.q("SELECT client_order_id FROM orders WHERE status IN ('UNKNOWN','PENDING_SUBMIT')")]
    ok = acct["ok"] and not diffs and not unknown
    store.state_set("broker_reconcile", {"ts": store.now(), "ok": ok, "position_differences": diffs, "foreign_positions": foreign, "unknown_orders": unknown})
    wk.state_verified = ok          # a mismatch blocks NEW buys (exits still run)
    return ok


def readonly_account_sync():
    """Shadow mode: READ the Alpaca paper account (account + positions only, never an order) so the dashboard shows real broker cash/equity and a sync time.
    A failure leaves the previous record untouched and shows as stale; it never becomes zero."""
    from . import safety, store
    from .broker import AlpacaPaperBroker
    try:
        b = AlpacaPaperBroker()
        a = b.verify_account()
        n = len(b.positions())
        store.state_set("account_reconcile", {"ts": store.now(), "broker_equity": a["equity"], "broker_cash": a["cash"], "ledger_equity": None, "assigned_start": safety.SAFETY_LOCKED["starting_capital"],
                                              "difference": None, "flag": False, "account_suffix": a["account_suffix"], "paper_endpoint": a["paper_endpoint"], "status": a["status"],
                                              "broker_positions": n, "read_only": True})
        return True
    except Exception as e:
        print(f"read-only account sync failed: {type(e).__name__}", flush=True)
        return False


def _poll(rid, w) -> int:
    from . import store
    t0, run_start = time.time(), store.now()
    from . import brain, cloud_sync, daily_report, decision, execution, hydrate, lease, mktcal, pack, pg, worker

    pack.ensure()
    L = lease.Lease(ttl=900, kind=os.getenv("RUNNER_KIND", "github-actions"), owner=os.environ["WORKER_ID"])
    if not L.acquire():
        print(json.dumps({"idle": True, "reason": "another worker holds the lease", "lease_error": L.last_error}), flush=True)
        _log_end(rid, "idle_lease_held", True, 0, {"lease_error": L.last_error})
        return 0
    with pg.connect() as pgc:
        pgc.execute("INSERT INTO engine_state(key,value,updated_at) VALUES('primary_runner',%s,%s) "
                    "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at", (json.dumps(os.environ["WORKER_ID"]), run_start))
        pgc.commit()
        base = hydrate.hydrate(pgc)
        t_h = round(time.time() - t0, 1)
        # days (last 7) whose final report is missing need that day's events too: recovery after downtime
        ist = daily_report.IST
        today = datetime.now(ist).date()
        have = {r["day"]: json.loads(r["summary"]).get("final") for r in store.q("SELECT day, summary FROM daily_reports")}
        first = pgc.execute("SELECT MIN(received_at) FROM news_events").fetchone()[0]
        if first:
            d0 = datetime.fromisoformat(first).astimezone(ist).date()
            for k in range(1, 8):
                d = today - timedelta(days=k)
                if d < d0:
                    break
                if not have.get(d.isoformat()):
                    a = datetime(d.year, d.month, d.day, tzinfo=ist)
                    hydrate.hydrate_events_for_day(pgc, a.astimezone(timezone.utc).isoformat(), (a + timedelta(days=1)).astimezone(timezone.utc).isoformat())
    mode = execution.get_mode()
    if mode not in ("B", "P"):
        print("scheduled runner supports Live Shadow (B) and Pilot paper trading (P) only", flush=True)
        return 3
    brain.ensure_initialised()
    uni = list(decision.DATA.universe().symbol)
    from . import gemini_advisor
    broker, push_orders = None, None
    if mode == "P":
        from .broker import AlpacaPaperBroker
        broker = AlpacaPaperBroker()        # refuses any host except the Alpaca PAPER endpoint

        def push_orders():                  # checkpoint: orders + positions reach Supabase immediately after any broker call
            cloud_sync.push_all(connect=pg.connect, delta={t: None for t in cloud_sync.TABLES if t not in ("orders", "positions")})
    wk = worker.Worker(uni, advisor=gemini_advisor.advise if gemini_advisor.enabled() else None, trading_open=lambda: mktcal.windows()["trading"],
                       broker=broker, after_broker=push_orders)
    if broker is not None:
        broker_checks(broker, wk)
    else:
        readonly_account_sync()
    c = wk.manage_exits()                   # exits and fills first: a slow news batch can never delay a sell
    n = wk.poll_news()
    try:
        store.state_set("last_watch_recheck", {"ts": store.now(), **wk.recheck_watchlist()})     # runs every poll, with or without new articles
    except Exception as e:
        store.log_error("watch_recheck", type(e).__name__)
    t_p = round(time.time() - t0, 1)
    c += wk.manage_exits()
    why = wk.check_kill_switch()
    made = daily_report.maybe_run(force=True)
    try:
        res = cloud_sync.push_all(connect=pg.connect, delta=hydrate.delta(run_start, base))
        store.state_set("last_sync", {"ts": store.now(), "ok": True, "rows": sum(res.values())})
        store.state_set("last_cloud_run", {"ts": store.now(), "run_id": os.getenv("POLL_ID") or os.getenv("GITHUB_RUN_ID"), "ok": True, "new_events": n, "mode": mode})
        wk.write_heartbeat(n, c, why)
        res2 = cloud_sync.push_all(connect=pg.connect, delta={t: None for t in cloud_sync.TABLES if t not in ("engine_state", "worker_heartbeat")})
    except Exception as e:
        print(f"push to Supabase failed: {type(e).__name__}", flush=True)   # never print provider text (may contain the connection string)
        _log_end(rid, "push_failed", False, n, {"error": type(e).__name__})
        return 1
    try:     # source reliability from newly closed pilot paper trades (audit trail in public.source_reliability_log)
        from . import mailops, reliability
        with pg.connect() as cc:
            mailops.ensure(cc)
            reliability.apply_closed(cc)
            cc.commit()
    except Exception as e:
        print(f"reliability update skipped: {type(e).__name__}", flush=True)
    try:     # record what this poll proved (read-only checks; a failure is itself a stored result)
        from . import connections
        connections.save(pg.connect, connections.run_checks(pg.connect, only={"alpaca_news", "alpaca_data", "alpaca_paper", "supabase_db"}, previous=connections.load(pg.connect)))
    except Exception as e:
        print(f"connection record not saved: {type(e).__name__}", flush=True)
    lp = store.state_get("last_poll") or {}
    _log_end(rid, "ran_trading" if w["trading"] else "ran_ingest_only", bool(lp.get("ok")), n, {"articles": lp.get("articles"), "closed": c, "trading_window": w["trading"], "deferred_articles": lp.get("deferred_articles"), "seconds": round(time.time() - t0, 1), "hydrated_at_s": t_h, "polled_at_s": t_p})
    print(json.dumps({"ok": True, "new_events": n, "closed": c, "poll_ok": lp.get("ok"), "articles": lp.get("articles"), "reports_made": made, "pushed": res,
                      "kill_switch": bool(why), "seconds": round(time.time() - t0, 1), "run_start": run_start}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
