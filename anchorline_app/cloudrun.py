"""Run-once worker for a free scheduler (GitHub Actions). One invocation = one pass of the same engine the always-on worker runs:

  1. take the single-worker lease (15 min TTL, so a laptop worker stays idle between runs) and mark this runner primary
  2. hydrate a fresh SQLite from Supabase (checkpoint = engine_state.news_cursor)
  3. poll news once -> five-stage decisions -> manage simulated exits -> kill switch -> daily report (incl. recovery of missed days)
  4. push ONLY rows created/changed in this run to Supabase in one transaction (all-or-nothing: a crashed run leaves no half state;
     the next run re-reads the same checkpoint and reprocesses the same articles, never creating duplicates)
Live Shadow (mode B) only: the scheduled runner never talks to the broker.  Exit codes: 0 ok / idle, 1 push failed, 2 config error, 3 unsupported mode."""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

INTERVAL_S = 600


def main() -> int:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    os.environ.setdefault("WORKER_ID", "github-actions")
    os.environ.setdefault("ANCHORLINE_INTERVAL_S", str(INTERVAL_S))
    if not os.getenv("DATABASE_URL"):
        print("DATABASE_URL secret is missing", flush=True)
        return 2
    from . import store
    if not os.getenv("ANCHORLINE_DB") or (Path(os.environ["ANCHORLINE_DB"]).exists() and Path(os.environ["ANCHORLINE_DB"]).stat().st_size > 0):
        print("refusing to run: ANCHORLINE_DB must point to a NEW empty file (the runner never reuses a local database)", flush=True)
        return 2
    t0, run_start = time.time(), store.now()
    from . import brain, cloud_sync, daily_report, decision, execution, hydrate, lease, pack, pg, worker

    pack.ensure()
    L = lease.Lease(ttl=900, kind="github-actions", owner=os.environ["WORKER_ID"])
    if not L.acquire():
        print(json.dumps({"idle": True, "reason": "another worker holds the lease", "lease_error": L.last_error}), flush=True)
        return 0
    with pg.connect() as pgc:
        pgc.execute("INSERT INTO engine_state(key,value,updated_at) VALUES('primary_runner','\"github-actions\"',%s) "
                    "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at", (run_start,))
        pgc.commit()
        base = hydrate.hydrate(pgc)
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
    if execution.get_mode() != "B":
        print("scheduled runner supports Live Shadow (mode B) only", flush=True)
        return 3
    brain.ensure_initialised()
    uni = list(decision.DATA.universe().symbol)
    from . import gemini_advisor
    w = worker.Worker(uni, advisor=gemini_advisor.advise if gemini_advisor.enabled() else None)
    n = w.poll_news()
    c = w.manage_exits()
    why = w.check_kill_switch()
    made = daily_report.maybe_run(force=True)
    try:
        res = cloud_sync.push_all(connect=pg.connect, delta=hydrate.delta(run_start, base))
        store.state_set("last_sync", {"ts": store.now(), "ok": True, "rows": sum(res.values())})
        store.state_set("last_cloud_run", {"ts": store.now(), "run_id": os.getenv("GITHUB_RUN_ID"), "ok": True, "new_events": n, "mode": "B"})
        w.write_heartbeat(n, c, why)
        res2 = cloud_sync.push_all(connect=pg.connect, delta={t: None for t in cloud_sync.TABLES if t not in ("engine_state", "worker_heartbeat")})
    except Exception as e:
        print(f"push to Supabase failed: {type(e).__name__}", flush=True)   # never print provider text (may contain the connection string)
        return 1
    lp = store.state_get("last_poll") or {}
    print(json.dumps({"ok": True, "new_events": n, "closed": c, "poll_ok": lp.get("ok"), "articles": lp.get("articles"), "reports_made": made, "pushed": res,
                      "kill_switch": bool(why), "seconds": round(time.time() - t0, 1), "run_start": run_start}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
