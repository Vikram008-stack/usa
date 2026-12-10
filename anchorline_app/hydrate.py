"""Scheduled-runner state: Supabase (source of truth) -> a fresh local SQLite file for the duration of one run.

Only what one run needs is copied, keeping egress small (about 0.2 MB per run):
  full:     engine_state (checkpoint, mode, kill switch), config_versions, positions, orders, worker_heartbeat
  windowed: news_events WITHOUT the large journey (dedupe + the report's day counts), ingestion_log, api_errors, change_log (recent), daily_reports summaries
Rows copied as stand-ins are never pushed back (cloud_sync.push_all(delta=...) pushes only rows changed in the run).
AUTOINCREMENT counters are moved to Supabase's current maximum so a new row can never reuse (and overwrite) an old id."""
import json
from datetime import datetime, timedelta, timezone

from . import store

FULL = {"engine_state": ["key", "value", "updated_at"],
        "config_versions": ["id", "version", "status", "created_at", "author", "note", "body"],
        "positions": ["id", "event_id", "symbol", "mode", "kind", "status", "qty", "entry_price", "entry_time", "target_price", "stop_price", "deadline", "exit_price",
                      "exit_time", "exit_reason", "pnl", "last_price", "last_price_time", "exit_score", "broker_order_id", "client_order_id"],
        "orders": ["client_order_id", "broker_order_id", "symbol", "side", "qty", "kind", "status", "submitted_at", "updated_at", "filled_qty", "filled_avg_price", "detail"],
        "worker_heartbeat": ["id", "ts", "detail"]}
WINDOWED = {  # table: (columns, time column, filter extra)
    "news_events": (["event_id", "article_id", "symbol", "headline", "source", "url", "published_at", "received_at", "category", "subcategory", "sentiment", "credibility",
                     "materiality", "confidence", "news_score", "stage", "status", "decision", "config_version"], "received_at"),
    "ingestion_log": (["id", "ts", "source", "ok", "rows", "detail"], "ts"),
    "api_errors": (["id", "ts", "source", "message"], "ts"),
    "change_log": (["id", "ts", "actor", "action", "version", "detail"], "ts"),
}
AUTOINC = ["config_versions", "positions", "ingestion_log", "api_errors", "change_log"]


def _val(v):
    return json.dumps(v) if isinstance(v, (dict, list)) else v


def _insert(table, cols, rows):
    if not rows:
        return
    ph = ",".join("?" * len(cols))
    with store._lock:
        c = store.db()
        c.execute("BEGIN")
        c.executemany(f"INSERT OR REPLACE INTO {table}({','.join(cols)}) VALUES({ph})", [tuple(_val(x) for x in r) for r in rows])
        c.execute("COMMIT")


def hydrate(pg, now=None, window_days=2) -> dict:
    """Fills the (empty) local SQLite from Supabase. Returns baselines {table: max id in Supabase} used to push only new rows."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=window_days)).astimezone(timezone.utc).isoformat()
    out = {"cutoff": cutoff}
    for t, cols in FULL.items():
        _insert(t, cols, pg.execute(f"SELECT {','.join(cols)} FROM {t}").fetchall())
    for t, (cols, tc) in WINDOWED.items():
        lim = " ORDER BY id DESC LIMIT 100" if t == "change_log" else ""
        w = "" if t == "change_log" else f" WHERE {tc} >= %s"
        _insert(t, cols, pg.execute(f"SELECT {','.join(cols)} FROM {t}{w}{lim}", () if t == "change_log" else (cutoff,)).fetchall())
    # report summaries (not the PDFs): enough to know which days already have a final report
    rows = pg.execute("SELECT day, generated_at, summary FROM daily_reports ORDER BY day DESC LIMIT 14").fetchall()
    _insert("daily_reports", ["day", "generated_at", "summary", "pdf"], [(d, g, s, b"") for d, g, s in rows])
    for t in AUTOINC:
        mx = pg.execute(f"SELECT COALESCE(MAX(id),0) FROM {t}").fetchone()[0]
        out[t] = mx
        if mx:
            with store._lock:
                c = store.db()
                c.execute("DELETE FROM sqlite_sequence WHERE name=?", (t,))
                c.execute("INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)", (t, mx))
    return out


def hydrate_events_for_day(pg, day_start_utc: str, day_end_utc: str):
    """A past day whose final report is missing needs that day's events (recovery after downtime)."""
    cols = WINDOWED["news_events"][0]
    _insert("news_events", cols, pg.execute(f"SELECT {','.join(cols)} FROM news_events WHERE received_at>=%s AND received_at<%s", (day_start_utc, day_end_utc)).fetchall())
    cols = WINDOWED["ingestion_log"][0]
    _insert("ingestion_log", cols, pg.execute(f"SELECT {','.join(cols)} FROM ingestion_log WHERE ts>=%s AND ts<%s", (day_start_utc, day_end_utc)).fetchall())


def delta(run_start_iso: str, base: dict) -> dict:
    """What to push: rows created or changed in this run."""
    return {"news_events": ("received_at >= ?", (run_start_iso,)), "daily_reports": ("generated_at >= ?", (run_start_iso,)),
            "ingestion_log": ("id > ?", (base["ingestion_log"],)), "api_errors": ("id > ?", (base["api_errors"],)), "change_log": ("id > ?", (base["change_log"],))}
