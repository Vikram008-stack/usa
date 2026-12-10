"""One place that opens Supabase Postgres connections for the worker side (cloud sync, lease, hydrate, research pack).

* GitHub-hosted runners (and some home networks) have no IPv6, but the free Supabase direct host db.<ref>.supabase.co is IPv6-only.
  normalize() rewrites such a URL to the free IPv4-capable session pooler (same password), so the same secret works everywhere.
* ANCHORLINE_PG_SCHEMA=<name> points a whole run at an isolated copy of the tables (used to test the cloud path without touching production)."""
import os
import re
from urllib.parse import quote, unquote, urlparse

SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")


def normalize(url: str) -> str:
    u = urlparse(url)
    h = u.hostname or ""
    if h.startswith("db.") and h.endswith(".supabase.co"):
        ref = h.split(".")[1]
        region = os.getenv("SUPABASE_REGION", "ap-south-1")
        user = u.username or "postgres"
        user = user if "." in user else f"{user}.{ref}"
        return f"postgresql://{user}:{quote(unquote(u.password or ''), safe='')}@aws-0-{region}.pooler.supabase.com:5432{u.path or '/postgres'}"
    return url


def schema() -> str | None:
    s = os.getenv("ANCHORLINE_PG_SCHEMA") or None
    if s and not SCHEMA_RE.match(s):
        raise ValueError("invalid ANCHORLINE_PG_SCHEMA")
    return s


def connect(**kw):
    import psycopg
    c = psycopg.connect(normalize(os.environ["DATABASE_URL"]), connect_timeout=15, **kw)
    s = schema()
    if s:
        c.autocommit, prev = True, c.autocommit
        c.execute(f"SET search_path TO {s}")
        c.autocommit = prev
    return c
