"""One-way sync: local SQLite -> Supabase Postgres (read-model for the Vercel dashboard).
Needs DATABASE_URL (Supabase session-pooler string) in the worker's .env. Never called with user input; failures are logged without payload.
engine_state is synced WITHOUT secrets (it only holds mode / kill switch / approval records)."""
import json
import os

from . import store

TABLES = {
    "news_events": ("event_id", ["event_id", "article_id", "symbol", "headline", "source", "url", "published_at", "received_at", "category", "subcategory", "sentiment",
                                 "credibility", "materiality", "confidence", "news_score", "stage", "status", "decision", "config_version", "journey"]),
    "positions": ("id", ["id", "event_id", "symbol", "mode", "kind", "status", "qty", "entry_price", "entry_time", "target_price", "stop_price", "deadline", "exit_price",
                         "exit_time", "exit_reason", "pnl", "last_price", "last_price_time", "exit_score", "broker_order_id", "client_order_id"]),
    "orders": ("client_order_id", ["client_order_id", "broker_order_id", "symbol", "side", "qty", "kind", "status", "submitted_at", "updated_at", "filled_qty", "filled_avg_price", "detail"]),
    "change_log": ("id", ["id", "ts", "actor", "action", "version", "detail"]),
    "config_versions": ("id", ["id", "version", "status", "created_at", "author", "note", "body"]),
    "ingestion_log": ("id", ["id", "ts", "source", "ok", "rows", "detail"]),
    "api_errors": ("id", ["id", "ts", "source", "message"]),
    "engine_state": ("key", ["key", "value", "updated_at"]),
    "worker_heartbeat": ("id", ["id", "ts", "detail"]),
    "daily_reports": ("day", ["day", "generated_at", "summary", "pdf"]),
}
RECENT_DAILY = 60
DDL = ["CREATE TABLE IF NOT EXISTS daily_reports(day text PRIMARY KEY, generated_at text NOT NULL, summary text NOT NULL, pdf bytea NOT NULL)",
       "ALTER TABLE daily_reports ENABLE ROW LEVEL SECURITY",
       "DROP POLICY IF EXISTS ro_select ON daily_reports",
       "CREATE POLICY ro_select ON daily_reports FOR SELECT TO anchorline_ro USING (true)",
       "GRANT SELECT ON daily_reports TO anchorline_ro"]
JSONB = {"journey", "body"}
RECENT = {"daily_reports": 60, "news_events": 2000, "ingestion_log": 300, "api_errors": 300, "change_log": 1000}


def enabled() -> bool:
    return bool(os.getenv("DATABASE_URL"))


def push_all(connect=None, delta=None) -> dict:
    """Upsert local rows into Postgres. `connect` is injectable for tests. Returns {table: rows_pushed}.
    delta: {table: (where_sql, args)} limits that table to rows changed in this run (the scheduled runner hydrates only part of each table, so it
    must never push hydrated stand-in rows back). Tables absent from delta are pushed as before."""
    from . import pg as _pg
    out = {}
    with (connect or _pg.connect)() as pg:
        if connect is None:
            with pg.cursor() as cur:
                for stmt in DDL:
                    cur.execute(stmt)
            pg.commit()
        for t, (pk, cols) in TABLES.items():
            lim = RECENT.get(t)
            order = {"news_events": "received_at", "ingestion_log": "id", "api_errors": "id", "change_log": "id", "daily_reports": "day"}.get(t)
            args = ()
            if delta and t in delta and delta[t] is None:
                out[t] = 0   # explicitly skipped in this push
                continue
            if delta and t in delta:
                w, args = delta[t]
                sql = f"SELECT {','.join(cols)} FROM {t} WHERE {w}"
            else:
                sql = f"SELECT {','.join(cols)} FROM {t}" + (f" ORDER BY {order} DESC LIMIT {lim}" if lim else "")
            rows = [tuple(r[c] for c in cols) for r in store.q(sql, args)]
            if not rows:
                out[t] = 0
                continue
            ph = ",".join("%s::jsonb" if c in JSONB else "%s" for c in cols)
            upd = ",".join(f"{c}=EXCLUDED.{c}" for c in cols if c != pk)
            stmt = f"INSERT INTO {t}({','.join(cols)}) VALUES({ph}) ON CONFLICT({pk}) DO UPDATE SET {upd}"
            data = [tuple((x if x is None or c not in JSONB else (x if isinstance(x, str) else json.dumps(x))) for x, c in zip(r, cols)) for r in rows]
            with pg.cursor() as cur:
                cur.executemany(stmt, data)
            out[t] = len(rows)
        pg.commit()
    return out


def try_push():
    """Worker hook: never raises, never logs provider/DB text (connection strings can appear in errors)."""
    if not enabled():
        return None
    try:
        return push_all()
    except Exception as e:
        store.log_error("cloud_sync", type(e).__name__)
        return None
