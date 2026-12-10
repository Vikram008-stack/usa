"""Creates (or resets) an isolated copy of the production tables in Supabase schema `anchorline_test`, for dry-running the scheduled runner without
touching production. Run a pass against it with ANCHORLINE_PG_SCHEMA=anchorline_test. Usage: python scripts/make_test_schema.py [--drop]"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
from anchorline_app import cloud_sync, pg  # noqa: E402

S = "anchorline_test"
with pg.connect() as c:
    c.execute(f"CREATE SCHEMA IF NOT EXISTS {S}")
    if "--drop" in sys.argv:
        c.execute(f"DROP TABLE IF EXISTS {S}.worker_lease")
    for t in cloud_sync.TABLES:
        c.execute(f"DROP TABLE IF EXISTS {S}.{t}")
        c.execute(f"CREATE TABLE {S}.{t} (LIKE public.{t} INCLUDING ALL)")
        n = c.execute(f"INSERT INTO {S}.{t} SELECT * FROM public.{t}").rowcount
        print(f"{t}: {n} rows copied")
    c.commit()
