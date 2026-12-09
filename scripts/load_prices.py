"""One-off/refresh loader: copies the daily price history (research data) into Supabase table price_daily so the public dashboard can draw stock charts.
Needs DATABASE_URL (the worker's read/write URL) in .env. Grants SELECT only to the read-only role anchorline_ro."""
import os
import sys
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
df = pd.read_parquet(ROOT / "data" / "master" / "02_historical_daily_prices.parquet", columns=["symbol", "timestamp", "close", "close_raw", "volume_raw"])
df["d"] = pd.to_datetime(df["timestamp"]).dt.tz_convert("America/New_York").dt.date
df = df.drop_duplicates(["symbol", "d"]).sort_values(["symbol", "d"])
with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=20, autocommit=True) as c:
    c.execute("""CREATE TABLE IF NOT EXISTS price_daily(symbol text NOT NULL, d date NOT NULL, close double precision, close_raw double precision, volume double precision, PRIMARY KEY(symbol, d))""")
    c.execute("ALTER TABLE price_daily ENABLE ROW LEVEL SECURITY")
    c.execute("TRUNCATE price_daily")
    with c.cursor() as cur, cur.copy("COPY price_daily(symbol,d,close,close_raw,volume) FROM STDIN") as cp:
        for r in df.itertuples(index=False):
            cp.write_row((r.symbol, r.d, None if pd.isna(r.close) else float(r.close), None if pd.isna(r.close_raw) else float(r.close_raw), None if pd.isna(r.volume_raw) else float(r.volume_raw)))
    c.execute("GRANT SELECT ON price_daily TO anchorline_ro")
    c.execute("DROP POLICY IF EXISTS ro_select ON price_daily")
    c.execute("CREATE POLICY ro_select ON price_daily FOR SELECT TO anchorline_ro USING (true)")
    n = c.execute("SELECT COUNT(*), COUNT(DISTINCT symbol), MIN(d), MAX(d) FROM price_daily").fetchone()
print("price_daily rows/symbols/min/max:", n)
