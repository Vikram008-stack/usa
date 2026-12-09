"""Daily price history for the stock panel. Read-only.
Cloud deployment: table price_daily in Supabase (loaded by scripts/load_prices.py). Local: the research parquet file.
Data is end-of-day research data; the response says exactly which date the last close is from (nothing is presented as live)."""
import os
import re

from . import store

SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
_local = {}


def _from_pg(sym):
    return [(str(r["d"]), r["close"], r["close_raw"]) for r in store.q("SELECT d, close, close_raw FROM price_daily WHERE symbol=? ORDER BY d", (sym,))]


def _from_parquet(sym):
    import pandas as pd
    from anchorline.common import ROOT
    if "df" not in _local:
        p = ROOT / "data" / "master" / "02_historical_daily_prices.parquet"
        _local["df"] = pd.read_parquet(p, columns=["symbol", "timestamp", "close", "close_raw"]) if p.exists() else None
    df = _local["df"]
    if df is None:
        return []
    x = df[df.symbol == sym].sort_values("timestamp")
    return [(str(pd.Timestamp(t).tz_convert("America/New_York").date()), c, r) for t, c, r in zip(x.timestamp, x.close, x.close_raw)]


def series(sym):
    rows = _from_pg(sym) if os.getenv(store.PG_URL_ENV) else _from_parquet(sym)
    return [r for r in rows if r[1] is not None]


def payload(sym):
    rows = series(sym)
    if not rows:
        return None
    last, prev = rows[-1], rows[-2] if len(rows) > 1 else None
    raw_last = last[2] if last[2] is not None else last[1]
    chg = (last[1] / prev[1] - 1) if prev and prev[1] else None
    return {"symbol": sym, "dates": [r[0] for r in rows], "close": [round(r[1], 4) for r in rows], "last_close_raw": raw_last,
            "as_of": last[0], "day_change_pct": chg, "source": "daily research data (adjusted close for the chart); not a live quote"}
