"""Historical stock price downloader (Alpaca Market Data API) -> CSV.

Read-only: uses only the market-data client. No trading client is imported,
so no orders can be placed by this script.

Credentials come from environment variables (or a local .env file):
    ALPACA_API_KEY, ALPACA_SECRET_KEY
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from alpaca.data.enums import Adjustment, DataFeed

TIMEFRAMES = {
    "1min": TimeFrame(1, TimeFrameUnit.Minute),
    "5min": TimeFrame(5, TimeFrameUnit.Minute),
    "15min": TimeFrame(15, TimeFrameUnit.Minute),
    "1hour": TimeFrame(1, TimeFrameUnit.Hour),
    "1day": TimeFrame(1, TimeFrameUnit.Day),
    "1week": TimeFrame(1, TimeFrameUnit.Week),
    "1month": TimeFrame(1, TimeFrameUnit.Month),
}


def parse_date(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)


def get_client() -> StockHistoricalDataClient:
    load_dotenv()  # reads .env from the current directory if present
    key = os.getenv("ALPACA_API_KEY")
    secret = os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        sys.exit(
            "Missing ALPACA_API_KEY / ALPACA_SECRET_KEY. "
            "Copy .env.example to .env and fill it in, or set them as environment variables."
        )
    return StockHistoricalDataClient(key, secret)


def main() -> None:
    p = argparse.ArgumentParser(description="Download historical stock bars from Alpaca to CSV.")
    p.add_argument("symbols", nargs="+", help="Ticker symbols, e.g. AAPL MSFT")
    p.add_argument("--start", required=True, type=parse_date, help="YYYY-MM-DD")
    p.add_argument("--end", type=parse_date, default=None, help="YYYY-MM-DD (default: now)")
    p.add_argument("--timeframe", choices=TIMEFRAMES, default="1day")
    p.add_argument("--adjustment", choices=["raw", "split", "dividend", "all"], default="all",
                   help="Price adjustment (default: all)")
    p.add_argument("--feed", choices=["iex", "sip"], default="iex",
                   help="iex works on the free plan; sip needs a paid plan")
    p.add_argument("--out-dir", default="data", help="Output folder (default: data)")
    p.add_argument("--combined", action="store_true", help="Also write one combined CSV")
    args = p.parse_args()

    client = get_client()
    req = StockBarsRequest(
        symbol_or_symbols=[s.upper() for s in args.symbols],
        timeframe=TIMEFRAMES[args.timeframe],
        start=args.start,
        end=args.end,
        adjustment=Adjustment(args.adjustment),
        feed=DataFeed(args.feed),
    )
    df = client.get_stock_bars(req).df
    if df.empty:
        sys.exit("No data returned. Check symbols, dates and feed.")

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    df = df.reset_index()  # columns: symbol, timestamp, open, high, low, close, volume, ...

    for sym, g in df.groupby("symbol"):
        path = out / f"{sym}_{args.timeframe}.csv"
        g.drop(columns="symbol").to_csv(path, index=False)
        print(f"{sym}: {len(g)} rows -> {path}")

    if args.combined:
        path = out / f"combined_{args.timeframe}.csv"
        df.to_csv(path, index=False)
        print(f"combined: {len(df)} rows -> {path}")


if __name__ == "__main__":
    main()
