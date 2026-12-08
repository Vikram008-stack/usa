"""Read-only probe of what the configured Alpaca account can access. Prints no credentials."""
import os
from datetime import datetime, timezone, timedelta

from dotenv import load_dotenv
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.historical.news import NewsClient
from alpaca.data.requests import StockBarsRequest, StockQuotesRequest, NewsRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.data.enums import DataFeed

load_dotenv()
k, s = os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"]
stock = StockHistoricalDataClient(k, s)
news = NewsClient(k, s)
UTC = timezone.utc


def attempt(name, fn):
    try:
        print(f"[OK]   {name}: {fn()}")
    except Exception as e:  # report API restriction text, never keys
        print(f"[FAIL] {name}: {type(e).__name__}: {str(e)[:200]}")


def daily(start, feed):
    r = stock.get_stock_bars(StockBarsRequest(symbol_or_symbols="AAPL", timeframe=TimeFrame.Day,
                             start=start, end=start + timedelta(days=10), feed=feed))
    return f"{len(r.df)} rows"


def minute(start, feed):
    r = stock.get_stock_bars(StockBarsRequest(symbol_or_symbols="AAPL", timeframe=TimeFrame.Minute,
                             start=start, end=start + timedelta(days=2), feed=feed))
    return f"{len(r.df)} rows"


def quotes(start, feed):
    r = stock.get_stock_quotes(StockQuotesRequest(symbol_or_symbols="AAPL", start=start,
                               end=start + timedelta(minutes=5), feed=feed, limit=50))
    return f"{len(r.df)} rows"


def newsq(start):
    r = news.get_news(NewsRequest(symbols="AAPL", start=start, end=start + timedelta(days=30), limit=50))
    items = r.data.get("news", [])
    return f"{len(items)} articles; fields={sorted(items[0].model_dump().keys()) if items else None}"


for y in (2016, 2020, 2023):
    attempt(f"daily iex from {y}", lambda y=y: daily(datetime(y, 3, 6, tzinfo=UTC), DataFeed.IEX))
attempt("daily sip recent(>15min old)", lambda: daily(datetime(2024, 3, 4, tzinfo=UTC), DataFeed.SIP))
attempt("minute iex 2023", lambda: minute(datetime(2023, 3, 6, tzinfo=UTC), DataFeed.IEX))
attempt("minute sip 2023", lambda: minute(datetime(2023, 3, 6, tzinfo=UTC), DataFeed.SIP))
attempt("quotes iex 2024", lambda: quotes(datetime(2024, 3, 4, 15, 0, tzinfo=UTC), DataFeed.IEX))
attempt("quotes sip 2024", lambda: quotes(datetime(2024, 3, 4, 15, 0, tzinfo=UTC), DataFeed.SIP))
for y in (2016, 2021, 2024):
    attempt(f"news from {y}", lambda y=y: newsq(datetime(y, 3, 1, tzinfo=UTC)))
