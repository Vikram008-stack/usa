"""Stage 0: daily + minute bars from Alpaca (SIP feed), cached per symbol, resumable.

Usage:
    python -m anchorline.prices daily  [--start 2021-01-01] [--end 2026-12-07]
    python -m anchorline.prices minute [--start 2026-04-01] [--end 2026-12-07]
"""
import argparse
from datetime import datetime, timezone
import pandas as pd
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame

from .common import OUT, RAW, log_provenance
import os

UTC = timezone.utc


def client() -> StockHistoricalDataClient:
    return StockHistoricalDataClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])


def fetch(c, sym, tf, start, end, adj):
    req = StockBarsRequest(symbol_or_symbols=sym, timeframe=tf, start=start, end=end,
                           adjustment=adj, feed=DataFeed.SIP)
    df = c.get_stock_bars(req).df
    return df.reset_index().drop(columns="symbol") if not df.empty else df


def run(kind: str, start: datetime, end: datetime) -> None:
    syms = pd.read_csv(OUT / "01_stock_universe.csv")["symbol"].tolist()
    c = client()
    cache = RAW / kind
    cache.mkdir(parents=True, exist_ok=True)
    missing = []
    for i, s in enumerate(syms, 1):
        f = cache / f"{s}.parquet"
        if f.exists():
            continue  # resumable
        try:
            if kind == "daily":
                adj = fetch(c, s, TimeFrame.Day, start, end, Adjustment.ALL)
                raw = fetch(c, s, TimeFrame.Day, start, end, Adjustment.RAW)
                if adj.empty:
                    missing.append(s); continue
                df = adj.merge(raw[["timestamp", "close", "volume"]].rename(
                    columns={"close": "close_raw", "volume": "volume_raw"}), on="timestamp", how="left")
            else:
                df = fetch(c, s, TimeFrame.Minute, start, end, Adjustment.RAW)
                if df.empty:
                    missing.append(s); continue
            df.insert(0, "symbol", s)
            df.to_parquet(f, index=False)
            print(f"[{i}/{len(syms)}] {s}: {len(df)} rows")
        except Exception as e:
            print(f"[{i}/{len(syms)}] {s}: FAILED {type(e).__name__}: {str(e)[:120]}")
            missing.append(s)
    files = sorted(cache.glob("*.parquet"))
    all_df = pd.concat([pd.read_parquet(p) for p in files], ignore_index=True).drop_duplicates(["symbol", "timestamp"])
    name = "02_historical_daily_prices" if kind == "daily" else "03_historical_minute_prices"
    all_df.to_parquet(OUT / f"{name}.parquet", index=False)
    all_df.head(2000).to_csv(OUT / f"{name}_sample.csv", index=False)
    if kind == "daily":
        all_df.to_csv(OUT / f"{name}.csv", index=False)
    log_provenance(name, "Alpaca Market Data v2 (SIP feed)",
                   {"rows": len(all_df), "symbols": all_df.symbol.nunique(), "start": start.isoformat(),
                    "end": end.isoformat(), "no_data": missing})
    print(f"{name}: {len(all_df)} rows, {all_df.symbol.nunique()} symbols; no data: {missing}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["daily", "minute"])
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default="2026-12-07")
    a = ap.parse_args()
    d = lambda s: datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=UTC)
    run(a.kind, d(a.start or ("2021-01-01" if a.kind == "daily" else "2026-04-01")), d(a.end))
