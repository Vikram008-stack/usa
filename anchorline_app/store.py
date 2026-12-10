"""SQLite persistence (local operation; schema is plain SQL so it migrates to PostgreSQL)."""
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(os.getenv("ANCHORLINE_DB", Path(__file__).resolve().parent.parent / "data" / "app.db"))
_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS config_versions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, version INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('draft','active','archived')),
  created_at TEXT NOT NULL, author TEXT NOT NULL, note TEXT, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS change_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, version INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS engine_state(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS news_events(
  event_id TEXT PRIMARY KEY, article_id TEXT, symbol TEXT, headline TEXT, source TEXT, url TEXT, published_at TEXT, received_at TEXT,
  category TEXT, subcategory TEXT, sentiment TEXT, credibility REAL, materiality REAL, confidence REAL, news_score REAL,
  stage TEXT, status TEXT, decision TEXT, config_version INTEGER, journey TEXT);
CREATE INDEX IF NOT EXISTS ix_news_pub ON news_events(published_at);
CREATE TABLE IF NOT EXISTS positions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT, symbol TEXT, mode TEXT, kind TEXT NOT NULL CHECK(kind IN ('shadow','engineering_test','strategy_paper')),
  status TEXT NOT NULL, qty REAL, entry_price REAL, entry_time TEXT, target_price REAL, stop_price REAL, deadline TEXT,
  exit_price REAL, exit_time TEXT, exit_reason TEXT, pnl REAL, last_price REAL, last_price_time TEXT, exit_score REAL, broker_order_id TEXT, client_order_id TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS orders(
  client_order_id TEXT PRIMARY KEY, broker_order_id TEXT, symbol TEXT, side TEXT, qty REAL, kind TEXT, status TEXT, submitted_at TEXT,
  updated_at TEXT, filled_qty REAL, filled_avg_price REAL, detail TEXT);
CREATE TABLE IF NOT EXISTS ingestion_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, source TEXT NOT NULL, ok INTEGER NOT NULL, rows INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS api_errors(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, source TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS worker_heartbeat(id INTEGER PRIMARY KEY CHECK(id=1), ts TEXT NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS daily_reports(day TEXT PRIMARY KEY, generated_at TEXT NOT NULL, summary TEXT NOT NULL, pdf BLOB NOT NULL);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


_c = None


def db() -> sqlite3.Connection:
    global _c
    with _lock:
        if _c is None:
            _c = conn()
            _c.executescript(SCHEMA)
        return _c


def reset(path=None):
    """Test helper: point at another DB file and rebuild the connection."""
    global _c, DB_PATH
    with _lock:
        if _c is not None:
            _c.close()
        _c = None
        if path:
            DB_PATH = Path(path)


@contextmanager
def tx():
    with _lock:
        c = db()
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise


PG_URL_ENV = "ANCHORLINE_PG_URL"   # set ONLY on the read-only cloud deployment (never the worker's DATABASE_URL)


_pg_conn = None
_pg_lock = threading.Lock()


def _pg_connect():
    import psycopg
    from psycopg.rows import dict_row
    c = psycopg.connect(os.environ[PG_URL_ENV], connect_timeout=10, row_factory=dict_row, autocommit=True)
    c.read_only = True  # every statement runs READ ONLY; the deployment also uses a SELECT-only database role (defence in depth)
    return c


def _pg_rows(sql, args):
    """Read-only Postgres path for the Vercel deployment. The connection is reused across queries and warm invocations
    (opening one per query cost ~2 s of round trips each); it reconnects once if the pooler dropped it.
    jsonb columns are returned as JSON strings so callers behave as with SQLite."""
    global _pg_conn
    sql = sql.replace("?", "%s")
    with _pg_lock:
        for attempt in (1, 2):
            try:
                if _pg_conn is None or _pg_conn.closed:
                    _pg_conn = _pg_connect()
                rows = _pg_conn.execute(sql, tuple(args)).fetchall()
                break
            except Exception:
                try:
                    if _pg_conn is not None:
                        _pg_conn.close()
                except Exception:
                    pass
                _pg_conn = None
                if attempt == 2:
                    raise
    return [{k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in r.items()} for r in rows]


def q(sql, args=()):
    if os.getenv(PG_URL_ENV):
        return _pg_rows(sql, args)
    with _lock:
        return [dict(r) for r in db().execute(sql, args).fetchall()]


def ex(sql, args=()):
    if os.getenv(PG_URL_ENV):
        raise PermissionError("read-only deployment: writes are disabled")
    with _lock:
        return db().execute(sql, args)


def state_get(key, default=None):
    r = q("SELECT value FROM engine_state WHERE key=?", (key,))
    return json.loads(r[0]["value"]) if r else default


def state_set(key, value):
    ex("INSERT INTO engine_state(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
       (key, json.dumps(value), now()))


def log_error(source, message):
    ex("INSERT INTO api_errors(ts,source,message) VALUES(?,?,?)", (now(), source, str(message)[:500]))
